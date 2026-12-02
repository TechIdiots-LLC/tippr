#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import llm, modmail_help
from r2.tests import TipprTestCase

VAULT = SimpleNamespace(_id=3, name="books", title="Books", public_description="Reading.")


def message(**kw):
    values = dict(_id=10, _fullname="t4_a", vault_id=3, to_id=None, _spam=False,
                  from_vault=False, distinguished=None, first_message=None, author_id=5,
                  subject="my post was removed", body="Why was my review removed?",
                  _commit=lambda: None)
    values.update(kw)
    return SimpleNamespace(**values)


class TestWanted(TipprTestCase):
    def test_a_members_message_to_the_moderators(self):
        self.assertTrue(modmail_help.wanted(message(), VAULT))

    def test_left_out(self):
        for kw in (dict(to_id=8), dict(distinguished="yes"), dict(distinguished="admin"),
                   dict(from_vault=True), dict(_spam=True), dict(llm_modmail_drafted=True),
                   dict(vault_id=None)):
            self.assertFalse(modmail_help.wanted(message(**kw), VAULT), kw)

    def test_not_the_admins_own_vault(self):
        admins = SimpleNamespace(_id=4, name="tippr")
        with patch.object(modmail_help, "g", SimpleNamespace(admin_message_acct="/v/tippr")):
            self.assertFalse(modmail_help.wanted(message(vault_id=4), admins))


class TestDraft(TipprTestCase):
    def draft(self, answer=None, error=None):
        msg = message()
        member = SimpleNamespace(name="reader", pref_lang="de")
        sent = {}

        def ask(task, messages, schema, ref=None, subject=None):
            if error:
                raise error
            sent["messages"] = messages
            return answer, 4
        with patch.object(modmail_help, "conversation", return_value=[msg]), \
                patch("r2.models.Account._byID", return_value={5: member}), \
                patch("r2.lib.report_advice.vault_rules", return_value=[("No spoilers", "")]), \
                patch.object(llm, "ask", side_effect=ask), \
                patch.object(llm, "finish") as finish:
            outcome = modmail_help.draft(msg, VAULT)
        return outcome, msg, sent.get("messages"), finish

    def test_keeps_the_summary_and_reply_for_the_moderators(self):
        outcome, msg, messages, finish = self.draft(
            {"summary": "Asks why their review was removed.", "reply": "Hallo! ..."})
        self.assertEqual(outcome, "modmail_drafted")
        self.assertEqual((msg.llm_modmail_summary, msg.llm_modmail_reply),
                         ("Asks why their review was removed.", "Hallo! ..."))
        self.assertTrue(msg.llm_modmail_drafted)
        self.assertIn("/v/books", messages[0]["content"])
        user = messages[1]["content"]
        self.assertIn("The member's language: German", user)
        self.assertIn("Rules: No spoilers", user)
        self.assertIn("--- reader, subject \"my post was removed\":", user)

    def test_a_bad_answer_isnt_asked_again(self):
        outcome, msg, _, _ = self.draft(error=llm.LLMError("bad json"))
        self.assertEqual((outcome, msg.llm_modmail_drafted), ("error", True))

    def test_unreachable_stops_the_run(self):
        with self.assertRaises(llm.LLMUnreachable):
            self.draft(error=llm.LLMUnreachable("down"))
