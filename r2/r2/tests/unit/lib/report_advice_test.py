#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.lib import llm, report_advice
from r2.models import Link
from r2.tests import TipprTestCase

SITE = ["Spam or vote manipulation", "Harassment or threats"]
VAULT = SimpleNamespace(name="diy")


def post(**kw):
    t = MagicMock(spec=Link)
    t._fullname, t._id, t.title, t.is_self = "t3_a", 10, "My lathe", True
    t.selftext, t.reported, t._deleted, t._spam = "Look at it.", 2, False, False
    t.llm_report_advised = False
    t.__dict__.update(kw)
    return t


class TestMessage(TipprTestCase):
    def test_post(self):
        text = report_advice.message(
            post(), VAULT, [("Spam or vote manipulation", 2), (None, 1)],
            SITE, [("No selling", "No sales posts.")], "Be kind.")
        self.assertEqual(text, "\n".join([
            "Site rules:", "- Spam or vote manipulation",
            "- Harassment or threats", "",
            "Rules of /v/diy:", "- No selling: No sales posts.", "",
            "Content policy:", "Be kind.", "",
            "Reported item:", "A post titled: My lathe", "Text: Look at it.",
            "", "Reports:", "- Spam or vote manipulation (2)",
            "- no reason given (1)"]))

    def test_comment(self):
        comment = SimpleNamespace(body="You're an idiot.")
        text = report_advice.message(comment, VAULT, [], SITE, [], "",
                                     link=SimpleNamespace(title="My lathe"))
        self.assertIn('A comment on the post "My lathe":\nYou\'re an idiot.',
                      text)
        self.assertNotIn("Rules of /v/diy", text)
        self.assertNotIn("Content policy", text)

    def test_schema_and_advice(self):
        s = report_advice.schema(SITE + ["No selling"])
        self.assertEqual(s["properties"]["rule"]["enum"][-2:],
                         ["No selling", "none"])
        self.assertEqual(report_advice.advice(
            {"rule": "none", "reason": "a project post", "quote": ""}),
            "breaks no rule: a project post")
        self.assertEqual(report_advice.advice(
            {"rule": "No selling", "reason": "a sales post",
             "quote": "$200 or best offer"}),
            'breaks "No selling": a sales post ("$200 or best offer")')


class TestAdvise(TipprTestCase):
    def test_to_advise(self):
        fresh, done, cleared, gone = (post(), post(llm_report_advised=True),
                                      post(reported=0), post(_deleted=True))
        self.assertEqual(report_advice.to_advise([fresh, done, cleared, gone]),
                         [fresh])

    def test_advice_kept_on_the_thing(self):
        t = post()
        answer = {"rule": "Harassment or threats", "reason": "an insult",
                  "quote": "idiot"}
        with patch.object(llm, "ask", return_value=(answer, 4)) as ask, \
                patch.object(llm, "finish") as finish, \
                patch.object(report_advice, "vault_rules",
                             return_value=[("No selling", "")]), \
                patch.object(report_advice, "_reasons", return_value=[]):
            outcome = report_advice.advise(t, VAULT, None, SITE, "")
        self.assertEqual(outcome, "breaks_rule")
        self.assertTrue(t.llm_report_advised)
        self.assertEqual(t.llm_report_advice,
                         'breaks "Harassment or threats": an insult ("idiot")')
        self.assertEqual(ask.call_args[0][2]["properties"]["rule"]["enum"],
                         SITE + ["No selling", "none"])
        finish.assert_called_once_with(4, "breaks_rule", t.llm_report_advice,
                                       10, "Harassment or threats")

    def test_unreachable_leaves_it_for_next_time(self):
        t = post()
        with patch.object(llm, "ask", side_effect=llm.LLMUnreachable("x")), \
                patch.object(report_advice, "vault_rules", return_value=[]), \
                patch.object(report_advice, "_reasons", return_value=[]):
            with self.assertRaises(llm.LLMUnreachable):
                report_advice.advise(t, VAULT, None, SITE, "")
        self.assertFalse(t.llm_report_advised)

    def test_clear(self):
        t = post(llm_report_advised=True, llm_report_advice="breaks x")
        report_advice.clear(t)
        self.assertFalse(t.llm_report_advised)
        self.assertIsNone(t.llm_report_advice)

    def test_off_without_a_server(self):
        with patch.object(llm, "enabled", return_value=False), \
                patch.object(report_advice, "_reported") as reported:
            self.assertEqual(report_advice.run(), {})
        self.assertFalse(reported.called)
