#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import admin_help, llm, user_admin
from r2.tests import TipprTestCase


class TestAccountFacts(TipprTestCase):
    def facts(self):
        account = SimpleNamespace(
            name="spammy", _date=datetime.now(timezone.utc) - timedelta(days=3),
            link_karma=1, comment_karma=0, email_verified=False, email="a@b.example",
            _fullname="t2_x")
        post = SimpleNamespace(title="Cheap watches here", _spam=True, reported=2,
                               vault_slow=SimpleNamespace(name="gadgets"))
        comment = SimpleNamespace(body="visit my shop " * 3, _spam=False, reported=0,
                                  vault_slow=None)
        with patch.object(user_admin, "status", return_value=["spammer"]), \
                patch.object(user_admin, "internal_status", return_value=("watch", "seen before")), \
                patch.object(user_admin, "ip_history", return_value=[("203.0.113.5", None)]), \
                patch.object(user_admin, "related_accounts", return_value={
                    "203.0.113.5": [SimpleNamespace(name="spammy2")]}), \
                patch.object(user_admin, "moderated_vaults", return_value=[]), \
                patch.object(user_admin, "support_tickets", return_value=[]), \
                patch.object(user_admin, "action_log", return_value=[
                    dict(action="timeout", detail="3 days")]), \
                patch.object(user_admin, "_content", return_value=[post, comment]):
            return "\n".join(admin_help.account_facts(account))

    def test_what_the_model_reads(self):
        text = self.facts()
        self.assertIn("Account: spammy, 3 days old, post karma 1, comment karma 0", text)
        self.assertIn("Status: spammer", text)
        self.assertIn("Email: given, not verified", text)
        self.assertIn("Admins' note: watch seen before", text)
        self.assertIn("other accounts on them: spammy2", text)
        self.assertIn("Admin action: timeout 3 days", text)
        self.assertIn("Post in /v/gadgets (removed) (reported 2 times): Cheap watches here", text)
        self.assertIn("Comment: visit my shop", text)

    def test_addresses_themselves_arent_sent(self):
        self.assertNotIn("203.0.113.5", self.facts())


class TestCalls(TipprTestCase):
    def test_summary_and_draft_are_shown_not_saved(self):
        account = SimpleNamespace(name="x", _fullname="t2_x")
        with patch.object(admin_help, "account_facts", return_value=["Account: x"]), \
                patch.object(llm, "ask", return_value=({"summary": "- new account"}, 3)), \
                patch.object(llm, "finish") as finish:
            self.assertEqual(admin_help.account_summary(account), "- new account")
        self.assertEqual(finish.call_args[0][1], "shown")
        vault = SimpleNamespace(name="books", _fullname="t5_b")
        with patch.object(admin_help, "vault_facts", return_value=["Vault: /v/books"]), \
                patch.object(llm, "ask", return_value=(
                    {"public_description": "Books.", "sidebar": "Welcome"}, 4)), \
                patch.object(llm, "finish"):
            self.assertEqual(admin_help.vault_draft(vault), ("Books.", "Welcome"))
