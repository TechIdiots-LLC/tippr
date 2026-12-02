#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""Which sign-ins reach /traffic's counts (r2.lib.activity_counter), and
what a refused sign-up leaves in the log."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.tests import TipprControllerTestCase


class TestLoginCounts(TipprControllerTestCase):
    def setUp(self):
        super().setUp()
        # (imported here: the controllers need the test case's setUp first)
        from r2.controllers import linked_logins, login
        self.login, self.linked = login, linked_logins
        self.events = MagicMock()
        self.log = MagicMock()

    def patches(self, module, c, request):
        g = SimpleNamespace(events=self.events, log=self.log, config={},
                            disable_captcha=False)
        return [patch.object(module, "g", g), patch.object(module, "c", c),
                patch.object(module, "request", request)]

    def run_patched(self, patches, fn):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return fn()

    def password_login(self, pending):
        c = SimpleNamespace(errors=set())

        def two_factor_ok(responder, user, rem):
            c.two_factor_pending = pending
            return False
        request = SimpleNamespace(urlvars={}, user_agent="browser", params={}, POST={})
        responder = MagicMock()
        responder.has_errors.return_value = False
        hook = MagicMock()
        hook.call_until_return.return_value = None
        self.run_patched(self.patches(self.login, c, request) + [
            patch.object(self.login, "_two_factor_ok", two_factor_ok),
            patch.object(self.login.hooks, "get_hook", return_value=hook)],
            lambda: self.login.handle_login(None, None, responder, MagicMock()))

    def test_asking_for_the_code_next_isnt_a_failed_login(self):
        self.password_login(pending=True)
        self.events.login_event.assert_not_called()

    def test_a_wrong_code_with_the_password_is(self):
        self.password_login(pending=False)
        self.assertEqual(self.events.login_event.call_args[1]["error_msg"],
                         "TWO_FACTOR_REQUIRED")

    def test_a_linked_sign_in_counts(self):
        controller = self.linked.LinkedLoginsController.__new__(
            self.linked.LinkedLoginsController)
        controller.login = MagicMock()
        controller.redirect = MagicMock(return_value="redirected")
        account = SimpleNamespace(name="someone")
        self.run_patched(
            self.patches(self.linked, SimpleNamespace(cookies={}), SimpleNamespace()) +
            [patch.object(self.linked, "linked_logins", MagicMock(safe_dest=lambda d: d))],
            lambda: controller._finish_login(account, False, "/", "google", "sub"))
        args, kwargs = self.events.login_event.call_args
        self.assertEqual((args[0], kwargs["error_msg"], kwargs["user_name"]),
                         ("login_attempt", None, "someone"))

    def test_a_refused_sign_up_logs_its_fields_not_their_values(self):
        from r2.lib.errors import errors
        request = SimpleNamespace(
            urlvars={}, ip="198.51.100.7", path="/api/register", user_agent="bot/1.0",
            POST={"user": "", "passwd": "hunter2", "email": "x@example.com"})
        responder = MagicMock()
        responder.has_errors.side_effect = lambda field, error: (
            (field, error) == ("user", errors.USERNAME_TOO_SHORT))
        self.run_patched(self.patches(self.login, SimpleNamespace(errors=set()), request),
                         lambda: self.login.handle_register(
                             None, None, responder, "", "", "hunter2"))
        line = self.log.info.call_args[0][0] % self.log.info.call_args[0][1:]
        self.assertIn("USERNAME_TOO_SHORT", line)
        self.assertIn("fields=email,passwd,user", line)
        self.assertIn("user=0 chars", line)
        self.assertNotIn("hunter2", line)
        self.assertNotIn("x@example.com", line)
