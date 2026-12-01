#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import llm, report_advice, support, support_help
from r2.models import Account
from r2.tests import TipprTestCase

TICKET = dict(id=12, category="general", subject="[general] my post vanished",
              account_id=5)


def msg(author_id, body, from_vault=False):
    return SimpleNamespace(author_id=author_id, body=body,
                           from_vault=from_vault)


class TestMessage(TipprTestCase):
    def test_conversation(self):
        text = support_help.message(TICKET, [
            msg(5, "My post about my lathe is gone, why?"),
            msg(1, "Which post?", from_vault=True),
            msg(5, "The one from Tuesday.")], "")
        self.assertIn("- appeal: asking to undo a suspension", text)
        self.assertNotIn("content policy", text)
        self.assertTrue(text.endswith(
            "It came in as: general\nSubject: [general] my post vanished\n"
            "The member's language: English\n\n"
            "Conversation, oldest first:\n\nMember:\nMy post about my lathe "
            "is gone, why?\n\nStaff:\nWhich post?\n\nMember:\nThe one from "
            "Tuesday."))

    def test_schema_offers_every_category(self):
        self.assertEqual(
            support_help.schema()["properties"]["category"]["enum"],
            support.CATEGORY_ORDER)


class TestNote(TipprTestCase):
    def test_note(self):
        text = support_help.note(TICKET, {
            "category": "appeal", "summary": "Asks why a post was removed.",
            "reply": "Hi!\n\nWe'll look into it."})
        self.assertEqual(text, "\n".join([
            support_help.HEADING, "",
            "Category: probably **appeals** (it came in as general)", "",
            "Summary: Asks why a post was removed.", "", "Draft reply:", "",
            "> Hi!", ">", "> We'll look into it."]))

    def test_same_category_isnt_mentioned(self):
        text = support_help.note(TICKET, {"category": "general",
                                          "summary": "s", "reply": "r"})
        self.assertNotIn("Category:", text)


class TestSuggest(TipprTestCase):
    def test_privacy_and_legal_never_sent(self):
        for category in support_help.EXCLUDED:
            with patch.object(llm, "ask") as ask:
                with self.assertRaises(llm.LLMError):
                    support_help.suggest(dict(TICKET, category=category))
            self.assertFalse(ask.called)

    def test_leaves_a_note(self):
        system = SimpleNamespace(_id=1)
        answer = {"category": "appeal", "summary": "Removed post.",
                  "reply": "We'll check."}
        member = SimpleNamespace(pref_lang="sv")
        with patch.object(Account, "system_user", return_value=system), \
                patch.object(Account, "_byID", return_value=member), \
                patch.object(support, "thread", return_value=[
                    msg(5, "Where's my post?")]), \
                patch.object(report_advice, "content_policy",
                             return_value=""), \
                patch.object(llm, "ask", return_value=(answer, 7)) as ask, \
                patch.object(llm, "finish") as finish, \
                patch.object(support, "add_note") as add_note:
            text = support_help.suggest(TICKET)
        add_note.assert_called_once_with(12, system, text)
        self.assertEqual(ask.call_args[1]["ref"], "ticket:12")
        self.assertIn("The member's language: Swedish",
                      ask.call_args[0][1][1]["content"])
        finish.assert_called_once_with(7, "drafted", "Removed post.",
                                       flags="category: appeal")


class TestRun(TipprTestCase):
    def test_off_without_a_server(self):
        with patch.object(llm, "enabled", return_value=False), \
                patch.object(support_help, "new_tickets") as new:
            self.assertEqual(support_help.run(), {})
        self.assertFalse(new.called)

    def test_stops_when_the_server_is_down(self):
        with patch.object(llm, "enabled", return_value=True), \
                patch.object(support_help, "new_tickets",
                             return_value=[TICKET, dict(TICKET, id=13)]), \
                patch.object(support_help, "suggest",
                             side_effect=llm.LLMUnreachable("down")) as s:
            self.assertEqual(support_help.run(), {})
        self.assertEqual(s.call_count, 1)


class TestLanguage(TipprTestCase):
    def test_names(self):
        self.assertEqual(support_help.language_name("en"), "English")
        self.assertEqual(support_help.language_name("sv"), "Swedish")
        self.assertEqual(support_help.language_name("pt-BR"),
                         "Portuguese (Brazil)")
        self.assertEqual(support_help.language_name("zz-nope"), "English")
