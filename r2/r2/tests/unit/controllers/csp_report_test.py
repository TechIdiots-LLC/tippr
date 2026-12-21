#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""POST /csp-report (r2.controllers.csp_report)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.tests import TipprControllerTestCase


class TestCspReport(TipprControllerTestCase):
    def setUp(self):
        super().setUp()
        from r2.controllers import csp_report
        self.module = csp_report
        self.recorded = []
        self.allowed = True

    def post(self, body=b"{}", length=None, mode="report-only"):
        request = SimpleNamespace(
            body=body, ip="192.0.2.1",
            content_length=len(body) if length is None else length)
        response = SimpleNamespace(headers={}, status_code=200,
                                   content_type=None)
        limit = MagicMock()
        limit.record_and_check.return_value = self.allowed
        patches = [
            patch.object(self.module, "request", request),
            patch.object(self.module, "response", response),
            patch.object(self.module, "g", SimpleNamespace(disable_ratelimit=False)),
            patch.object(self.module.csp, "mode", lambda: mode),
            patch.object(self.module.csp, "record", self.recorded.append),
            patch.object(self.module.ratelimit, "SimpleRateLimit",
                         return_value=limit),
        ]
        for p in patches:
            p.start()
        try:
            controller = self.module.CspReportController.__new__(
                self.module.CspReportController)
            self.module.CspReportController.POST_report(controller)
        finally:
            for p in reversed(patches):
                p.stop()
        return response

    def test_a_report_is_kept(self):
        response = self.post(b'{"csp-report": {}}')
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.recorded, [b'{"csp-report": {}}'])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_too_big(self):
        self.assertEqual(self.post(length=10 ** 6).status_code, 413)
        self.assertEqual(self.recorded, [])

    def test_too_many(self):
        self.allowed = False
        self.assertEqual(self.post().status_code, 429)
        self.assertEqual(self.recorded, [])

    def test_off(self):
        self.assertEqual(self.post(mode="off").status_code, 404)
        self.assertEqual(self.recorded, [])
