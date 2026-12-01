#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pylons import app_globals as g

from r2.lib import llm, spam_check
from r2.models import Link, admintools
from r2.tests import TipprTestCase

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)


def account(id=1, karma=0, **kw):
    a = SimpleNamespace(_id=id, name="newbie", _deleted=False, _spam=False,
                        employee=False, feed_bot=False, link_karma=karma,
                        comment_karma=karma, _date=NOW - timedelta(days=2))
    a.__dict__.update(kw)
    return a


def thing(cls=Link, **kw):
    t = MagicMock(spec=cls)
    t.author_id, t._fullname, t._id = 1, "t3_a", 10
    t.llm_spam_checked, t.verdict = False, None
    t.title, t.url, t.is_self = "Cheap watches", "https://shop.example/", False
    t.__dict__.update(kw)
    return t


class TestWho(TipprTestCase):
    def test_untrusted(self):
        self.assertTrue(spam_check.untrusted(account()))
        high = max(g.live_config["captcha_exempt_link_karma"],
                   g.live_config["captcha_exempt_comment_karma"])
        self.assertFalse(spam_check.untrusted(account(karma=high)))
        self.assertFalse(spam_check.untrusted(account(employee=True)))
        self.assertFalse(spam_check.untrusted(account(feed_bot=True)))
        self.assertFalse(spam_check.untrusted(account(_spam=True)))

    def test_to_check(self):
        new, done, approved, staff = (thing(), thing(llm_spam_checked=True),
                                      thing(verdict="mod-approved"),
                                      thing(author_id=2))
        authors = {1: account(), 2: account(2, employee=True)}
        self.assertEqual(spam_check.to_check([new, done, approved, staff],
                                             authors), [new])


class TestMessage(TipprTestCase):
    def test_post_and_comment(self):
        vault = SimpleNamespace(name="diy")
        text = spam_check.message(thing(), account(karma=1), vault, now=NOW)
        self.assertEqual(text, "\n".join([
            "Where: /v/diy", "Account: newbie, 2 days old, karma 2",
            "Kind: post", "Title: Cheap watches",
            "Link: https://shop.example/"]))
        comment = SimpleNamespace(body="Buy now " * 400)
        text = spam_check.message(comment, account(), vault,
                                  link=SimpleNamespace(title="My lathe"),
                                  now=NOW)
        self.assertIn('Kind: comment, on the post "My lathe"', text)
        self.assertLess(len(text), spam_check.MAX_TEXT + 200)


class TestCheck(TipprTestCase):
    def check(self, said, mode):
        t = thing()
        with patch.object(llm, "ask", return_value=(
                {"reason": "a shop", "spam": said}, 9)), \
                patch.object(llm, "finish") as finish, \
                patch.object(admintools, "spam") as spam:
            outcome = spam_check.check(t, account(), None, None, mode)
        self.assertTrue(t.llm_spam_checked)
        return outcome, spam, finish

    def test_act(self):
        outcome, spam, finish = self.check(True, "act")
        self.assertEqual(outcome, "spam_marked")
        self.assertTrue(spam.called)
        self.assertEqual(spam.call_args[1]["banner"], spam_check.BANNER)
        finish.assert_called_once_with(9, "spam_marked", "a shop", 10,
                                       "spam, removed")

    def test_advise(self):
        outcome, spam, finish = self.check(True, "advise")
        self.assertEqual(outcome, "spam_advised")
        self.assertFalse(spam.called)

    def test_not_spam(self):
        outcome, spam, finish = self.check(False, "act")
        self.assertEqual(outcome, "not_spam")
        self.assertFalse(spam.called)

    def test_unreachable_isnt_marked_checked(self):
        t = thing()
        with patch.object(llm, "ask", side_effect=llm.LLMUnreachable("x")):
            with self.assertRaises(llm.LLMUnreachable):
                spam_check.check(t, account(), None, None, "act")
        self.assertFalse(t.llm_spam_checked)


class TestRun(TipprTestCase):
    def test_off_without_a_server(self):
        with patch.object(llm, "enabled", return_value=False), \
                patch.object(spam_check, "_recent") as recent:
            self.assertEqual(spam_check.run(), {})
        self.assertFalse(recent.called)

    def test_stops_when_the_server_is_down(self):
        things = [thing(_id=1), thing(_id=2)]
        for i, t in enumerate(things):
            t._date, t.vault_id = NOW + timedelta(minutes=i), 5
        with patch.object(llm, "enabled", return_value=True), \
                patch.object(llm, "task_settings",
                             return_value={"mode": "act", "server": "s"}), \
                patch.object(spam_check, "_recent", return_value=things), \
                patch("r2.models.Account._byID",
                      return_value={1: account()}), \
                patch("r2.models.Vault._byID", return_value={}), \
                patch.object(spam_check, "check",
                             side_effect=llm.LLMUnreachable("down")) as check:
            self.assertEqual(spam_check.run(now=NOW), {})
        self.assertEqual(check.call_count, 1)
