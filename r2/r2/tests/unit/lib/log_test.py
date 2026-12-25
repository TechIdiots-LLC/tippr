#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.tests import TipprTestCase


def exc_info_of(exc):
    try:
        raise exc
    except Exception:
        return sys.exc_info()


class TestSentryReporting(TipprTestCase):
    def setUp(self):
        super().setUp()
        from r2.lib import log
        self.log = log
        self.addCleanup(setattr, log, "SENTRY_ENABLED", log.SENTRY_ENABLED)

    def test_no_dsn_no_sentry(self):
        with patch.object(self.log.sentry_sdk, "init") as init:
            self.log.init_sentry({"sentry.dsn": ""})
        init.assert_not_called()
        self.assertFalse(self.log.SENTRY_ENABLED)

    def test_dsn_sets_it_up(self):
        with patch.object(self.log.sentry_sdk, "init") as init:
            self.log.init_sentry({
                "sentry.dsn": "https://key@sentry.example/1",
                "sentry.environment": "staging",
                "sentry.sample_rate": "25%",
                "sentry.ignore_errors": "KeyError, ValueError",
                "domain": "example.com",
            }, release="abc123")
        self.assertTrue(self.log.SENTRY_ENABLED)
        options = init.call_args.kwargs
        self.assertEqual(options["dsn"], "https://key@sentry.example/1")
        self.assertEqual(options["environment"], "staging")
        self.assertEqual(options["release"], "abc123")
        self.assertEqual(options["sample_rate"], 0.25)
        self.assertEqual(options["ignore_errors"], ["KeyError", "ValueError"])
        self.assertFalse(options["send_default_pii"])
        self.assertIs(options["before_send"], self.log._before_send)
        no_locals = (options.get("include_local_variables") is False or
                     options.get("data_collection", {}).get(
                         "stack_frame_variables") is False)
        self.assertTrue(no_locals)

    def test_outages_are_not_sent(self):
        import sqlalchemy.exc
        event = {"event_id": "1"}
        outage = exc_info_of(sqlalchemy.exc.OperationalError("x", {}, None))
        self.assertIsNone(self.log._before_send(event, {"exc_info": outage}))
        bug = exc_info_of(KeyError("x"))
        self.assertIs(self.log._before_send(event, {"exc_info": bug}), event)
        self.assertIs(self.log._before_send(event, {}), event)

    def test_report_does_nothing_without_sentry(self):
        self.log.SENTRY_ENABLED = False
        with patch.object(self.log.sentry_sdk, "capture_exception") as capture:
            self.log.report_exception(KeyError("x"))
        capture.assert_not_called()

    def test_report_with_the_request(self):
        self.log.SENTRY_ENABLED = True
        scope = MagicMock()
        new_scope = MagicMock()
        new_scope.return_value.__enter__.return_value = scope
        request = SimpleNamespace(
            path="/v/pics/comments/abc",
            method="GET",
            GET={},
            headers={"User-Agent": "test", "Cookie": "session=secret",
                     "Authorization": "Bearer secret"},
            environ={"pylons.routes_dict": {"controller": "front",
                                            "action": "GET_comments"}},
        )
        c = SimpleNamespace(
            render_style="html", lang="en",
            site=SimpleNamespace(name="pics"),
            user_is_loggedin=True, user=SimpleNamespace(_id36="2a"),
            oauth2_client=None,
        )
        g = SimpleNamespace(versions={"r2": "0123456789abcdef"})
        exc = KeyError("x")
        with patch.object(self.log, "request", request), \
                patch.object(self.log, "c", c), \
                patch.object(self.log, "g", g), \
                patch.object(self.log.sentry_sdk, "new_scope", new_scope), \
                patch.object(self.log.sentry_sdk,
                             "capture_exception") as capture:
            self.log.report_exception(exc)

        capture.assert_called_once_with(exc)
        self.assertEqual(scope.transaction, "front.GET_comments")
        context = scope.set_context.call_args.args[1]
        self.assertEqual(context["headers"], {"User-Agent": "test"})
        scope.set_tag.assert_any_call("vault", "pics")
        scope.set_tag.assert_any_call("version.r2", "0123456")
        scope.set_user.assert_called_once_with({"id": "2a"})

    def test_report_never_raises(self):
        self.log.SENTRY_ENABLED = True
        with patch.object(self.log.sentry_sdk, "new_scope",
                          side_effect=RuntimeError("boom")):
            self.log.report_exception(KeyError("x"))
