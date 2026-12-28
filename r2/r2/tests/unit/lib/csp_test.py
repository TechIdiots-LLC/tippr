#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""The Content Security Policy pages carry, and the reports kept for
/admin/errors (r2.lib.csp)."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.lib import csp


class FakeHardcache:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, time=None):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


def report_uri(blocked, document="https://tippr.test/v/pics/?token=x",
               sample="", source=None, line=None):
    return json.dumps({"csp-report": {
        "document-uri": document, "violated-directive": "script-src-elem",
        "effective-directive": "script-src-elem", "blocked-uri": blocked,
        "source-file": source, "line-number": line, "script-sample": sample,
        "disposition": "report"}})


class CspTestCase(unittest.TestCase):
    def setUp(self):
        self.hardcache = FakeHardcache()
        self.g = SimpleNamespace(config={}, static_domain=None,
                                 hardcache=self.hardcache, log=MagicMock(),
                                 google_analytics_id=None, uncompressedJS=False)
        self.spam = {"captcha_provider": "builtin", "cleantalk_enabled": False}
        self.ads = False
        csp._pending.clear()
        csp._last_flush = 0.0
        for p in (patch.object(csp, "g", self.g),
                  patch("r2.lib.antispam.settings", lambda: self.spam),
                  patch("r2.lib.ad_settings.adsense_configured",
                        lambda: self.ads)):
            p.start()
            self.addCleanup(p.stop)


class TestPolicy(CspTestCase):
    def test_only_the_site_by_default(self):
        self.assertEqual(
            csp.policy(),
            "script-src 'self' 'report-sample'; object-src 'none'; "
            "base-uri 'self'; report-uri /csp-report")

    def test_the_services_the_site_uses(self):
        self.g.static_domain = "static.tippr.test"
        self.g.google_analytics_id = "G-1"
        self.spam = {"captcha_provider": "turnstile", "cleantalk_enabled": True}
        self.ads = True
        self.assertEqual(csp.script_sources(),
            ["'self'", "static.tippr.test", "https://challenges.cloudflare.com",
             "https://moderate.cleantalk.org",
             "https://fd.cleantalk.org"] + csp.ADSENSE_SOURCES +
            ["https://www.googletagmanager.com"])

    def test_a_captcha_and_what_it_loads(self):
        self.spam = {"captcha_provider": "hcaptcha", "cleantalk_enabled": False}
        self.assertEqual(csp.script_sources(),
                         ["'self'", "https://js.hcaptcha.com", "https://*.hcaptcha.com"])


class TestHeader(CspTestCase):
    def header(self, content_type="text/html; charset=UTF-8", **c):
        response = SimpleNamespace(content_type=content_type, headers={})
        with patch.object(csp, "c", SimpleNamespace(**c)):
            csp.add_header(response)
        return response.headers

    def test_admins_always_get_it(self):
        self.g.config["csp_report_sample"] = "0"
        headers = self.header(user_is_admin=True)
        self.assertIn("script-src 'self'",
                      headers["Content-Security-Policy-Report-Only"])
        self.assertNotIn("Content-Security-Policy", headers)

    def test_a_share_of_other_pages(self):
        self.g.config["csp_report_sample"] = "0"
        self.assertEqual(self.header(), {})
        self.g.config["csp_report_sample"] = "1"
        self.assertIn("Content-Security-Policy-Report-Only", self.header())

    def test_enforced_on_every_page(self):
        self.g.config["csp_mode"] = "enforce"
        self.g.config["csp_report_sample"] = "0"
        headers = self.header()
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Content-Security-Policy-Report-Only", headers)

    def test_not_in_development(self):
        self.g.config["csp_report_sample"] = "1"
        self.g.uncompressedJS = True
        self.assertEqual(self.header(user_is_admin=True), {})

    def test_not_off_exempt_or_other_types(self):
        self.g.config["csp_report_sample"] = "1"
        self.assertEqual(self.header(content_type="application/json"), {})
        self.assertEqual(self.header(csp_exempt=True), {})
        self.g.config["csp_mode"] = "off"
        self.assertEqual(self.header(user_is_admin=True), {})


class TestReports(CspTestCase):
    def test_report_uri_reports(self):
        self.assertEqual(csp.record(report_uri(
            "https://evil.test/x.js?k=secret", source="https://tippr.test/a.js?v=1",
            line=3)), 1)
        [entry] = csp.recent()
        self.assertEqual(entry["directive"], "script-src-elem")
        self.assertEqual(entry["blocked"], "https://evil.test/x.js")
        self.assertEqual(entry["source"], "https://tippr.test/a.js")
        self.assertEqual(entry["line"], 3)
        self.assertEqual(entry["document"], "https://tippr.test/v/pics/")
        self.assertEqual(entry["count"], 1)

    def test_reporting_api_reports(self):
        body = json.dumps([
            {"type": "csp-violation", "url": "https://tippr.test/",
             "body": {"effectiveDirective": "script-src-attr",
                      "blockedURL": "inline", "sample": "return vote(this)",
                      "documentURL": "https://tippr.test/", "lineNumber": 9}},
            {"type": "deprecation", "body": {}},
        ])
        self.assertEqual(csp.record(body), 1)
        [entry] = csp.recent()
        self.assertEqual((entry["directive"], entry["blocked"], entry["sample"]),
                         ("script-src-attr", "inline", "return vote(this)"))

    def test_the_same_inline_code_on_two_pages_is_one_group(self):
        csp.record(report_uri("inline", "https://tippr.test/a", "share(this)"))
        csp.record(report_uri("inline", "https://tippr.test/b", "share(this)"))
        csp.record(report_uri("inline", "https://tippr.test/b", "vote(this)"))
        counts = sorted((e["sample"], e["count"]) for e in csp.recent())
        self.assertEqual(counts, [("share(this)", 2), ("vote(this)", 1)])
        self.assertEqual(
            [e["document"] for e in csp.recent() if e["count"] == 2],
            ["https://tippr.test/b"])

    def test_junk_is_ignored(self):
        for body in (b"\xff", "not json", "[]", "{}", json.dumps({"csp-report": {}}),
                     json.dumps([{"type": "csp-violation", "body": "x"}])):
            self.assertEqual(csp.record(body), 0)
        self.assertEqual(csp.recent(), [])

    def test_written_out_every_half_minute(self):
        clock = [1000.0]
        with patch.object(csp.time, "time", lambda: clock[0]):
            csp.record(report_uri("https://a.test/a.js"))
            self.assertEqual(len(self.hardcache.data[csp.KEY]), 1)
            csp.record(report_uri("https://b.test/b.js"))
            csp.record(report_uri("https://a.test/a.js"))
            self.assertEqual(len(self.hardcache.data[csp.KEY]), 1)
            clock[0] += csp.FLUSH_SECONDS
            csp.record(report_uri("https://c.test/c.js"))
            counts = {k: v["count"] for k, v in self.hardcache.data[csp.KEY].items()}
            self.assertEqual(sorted(counts.values()), [1, 1, 2])
            # a page served later writes out what came in since
            csp.record(report_uri("https://d.test/d.js"))
            clock[0] += csp.FLUSH_SECONDS
            with patch.object(csp, "c", SimpleNamespace()):
                csp.add_header(SimpleNamespace(content_type="text/html",
                                               headers={}))
            self.assertEqual(len(self.hardcache.data[csp.KEY]), 4)

    def test_capped(self):
        for i in range(csp.MAX_GROUPS + 5):
            csp.record(report_uri("https://x%d.test/a.js" % i))
        self.assertEqual(len(csp.recent()), csp.MAX_GROUPS)
        csp.clear()
        self.assertEqual(csp.recent(), [])
