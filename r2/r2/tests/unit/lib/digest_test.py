#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.lib import digest, llm
from r2.tests import TipprTestCase

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


class TestDue(TipprTestCase):
    def due(self, hours_ago):
        rows = [] if hours_ago is None else [dict(started=NOW - timedelta(hours=hours_ago))]
        with patch.object(llm, "recent", return_value=rows):
            return digest.due("digest:site", 24, NOW)

    def test_once_a_day(self):
        self.assertTrue(self.due(None))
        self.assertFalse(self.due(3))
        # (a few minutes' drift doesn't skip a day)
        self.assertTrue(self.due(23.5))


class TestSiteFacts(TipprTestCase):
    def test_numbers_against_the_day_before(self):
        def totals(kind, key, since=None, names=None):
            if since == NOW - timedelta(hours=24):
                return {"posts": 12, "failed_signups": 30, "failed_signup:USERNAME_TOO_SHORT": 28,
                        "failed_signup:BAD_CAPTCHA": 2}
            return {"posts": 20, "failed_signups": 31, "failed_signup:USERNAME_TOO_SHORT": 28,
                    "failed_signup:BAD_CAPTCHA": 3}
        feed_list = [dict(enabled=True, last_error=None, url="a"),
                     dict(enabled=True, last_error="HTTP 404", url="https://b.example/feed",
                          feed_title="B")]
        with patch("r2.lib.activity_counter.totals", side_effect=totals), \
                patch("r2.lib.report_advice._reported", return_value=[
                    SimpleNamespace(_spam=False, _deleted=False)] * 3), \
                patch("r2.lib.feeds.all_feeds", return_value=feed_list), \
                patch.object(digest, "g", SimpleNamespace(admins=[], log=MagicMock())), \
                patch.object(llm, "summary", return_value=dict(calls=40, errors=2)):
            lines = digest.site_facts(NOW)
        text = "\n".join(lines)
        self.assertIn("- posts: 12 (8)", text)
        self.assertIn("- failed sign-ups: 30 (1)", text)
        self.assertIn("failed sign-ups by why: username_too_short 28, bad_captcha 2", text)
        self.assertIn("Posts and comments with reports waiting: 3", text)
        self.assertIn("Feeds: 2 on, 1 failing", text)
        self.assertIn("- B: HTTP 404", text)
        self.assertIn("Language model calls: 40, 2 failed", text)

    def test_a_source_that_fails_is_left_out(self):
        with patch("r2.lib.activity_counter.totals", side_effect=RuntimeError), \
                patch("r2.lib.report_advice._reported", side_effect=RuntimeError), \
                patch("r2.lib.feeds.all_feeds", return_value=[]), \
                patch.object(digest, "g", SimpleNamespace(admins=[], log=MagicMock())), \
                patch.object(llm, "summary", return_value=dict(calls=0, errors=0)):
            self.assertEqual(digest.site_facts(NOW), ["Feeds: 0 on, 0 failing"])


class TestWrite(TipprTestCase):
    def test_the_numbers_go_under_the_models_words(self):
        with patch.object(llm, "ask", return_value=({"digest": "- 3 reports wait"}, 1)), \
                patch.object(llm, "finish") as finish:
            body = digest.write("sys", ["Reports waiting: 3"], "digest:site", "Daily")
        self.assertEqual(body, "- 3 reports wait\n\n---\n\n**The numbers**\n\nReports waiting: 3")
        self.assertEqual(finish.call_args[0][1], "digest_sent")


class TestRun(TipprTestCase):
    def test_off_without_a_server(self):
        with patch.object(llm, "enabled", return_value=False), \
                patch.object(digest, "site_digest") as site:
            self.assertEqual(digest.run(NOW), {})
        self.assertFalse(site.called)

    def test_the_site_digest_when_due(self):
        with patch.object(llm, "enabled", return_value=True), \
                patch.object(digest, "due", return_value=True), \
                patch.object(digest, "site_digest", return_value=2), \
                patch.object(digest, "vault_digests", return_value=1):
            self.assertEqual(digest.run(NOW), {"site": 2, "vaults": 1})

    def test_out_of_time_stops_quietly(self):
        with patch.object(llm, "enabled", return_value=True), \
                patch.object(digest, "due", return_value=True), \
                patch.object(digest, "site_digest", side_effect=llm.LLMUnreachable("time")):
            self.assertEqual(digest.run(NOW), {})
