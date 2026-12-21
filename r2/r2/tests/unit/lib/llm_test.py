#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from unittest.mock import patch

from r2.lib import llm
from r2.tests import TipprTestCase

SCHEMA = {"type": "object",
          "properties": {"reason": {"type": "string"},
                         "vault": {"type": "string",
                                   "enum": ["maps", "diy", "none"]}},
          "required": ["reason", "vault"]}


def server(**changes):
    return llm._clean_server(dict(dict(
        id="a1", name="text", url="http://llm:11434/", model="gpt-oss:20b"),
        **changes))


class TestRequestBody(TipprTestCase):
    def test_plain(self):
        body = llm.request_body(server(), [{"role": "user", "content": "hi"}])
        self.assertEqual(body, {"model": "gpt-oss:20b", "stream": False,
                                "messages": [{"role": "user",
                                              "content": "hi"}]})

    def test_think_context_schema_images(self):
        messages = [{"role": "user", "content": "what's this?"}]
        body = llm.request_body(server(think="low", context=16384),
                                messages, SCHEMA, images=[b"\x89PNG"])
        self.assertEqual(body["think"], "low")
        self.assertEqual(body["options"], {"num_ctx": 16384})
        self.assertEqual(body["format"], SCHEMA)
        self.assertEqual(body["messages"][-1]["images"], ["iVBORw=="])
        # (the caller's messages are left alone)
        self.assertNotIn("images", messages[0])

    def test_think_on_off(self):
        msgs = [{"role": "user", "content": "x"}]
        self.assertIs(llm.request_body(server(think="off"), msgs)["think"],
                      False)
        self.assertIs(llm.request_body(server(think="on"), msgs)["think"],
                      True)
        self.assertNotIn("think", llm.request_body(server(think="bogus"),
                                                   msgs))


class TestCleanServer(TipprTestCase):
    def test_defaults_and_limits(self):
        s = server(timeout="9999", context="-5")
        self.assertEqual(s["url"], "http://llm:11434")
        self.assertEqual(s["timeout"], llm.MAX_TIMEOUT)
        self.assertEqual(s["context"], 0)
        self.assertEqual(server(timeout=None)["timeout"], llm.DEFAULT_TIMEOUT)


class TestParseAnswer(TipprTestCase):
    def test_json(self):
        self.assertEqual(
            llm.parse_answer('{"reason": "OSM", "vault": "maps"}', SCHEMA),
            {"reason": "OSM", "vault": "maps"})

    def test_wrapped_in_words(self):
        answer = llm.parse_answer(
            'Sure!\n```json\n{"reason": "x", "vault": "diy"}\n```', SCHEMA)
        self.assertEqual(answer["vault"], "diy")

    def test_not_json(self):
        with self.assertRaises(llm.LLMError):
            llm.parse_answer("maps", SCHEMA)

    def test_missing_field(self):
        with self.assertRaises(llm.LLMError):
            llm.parse_answer('{"vault": "maps"}', SCHEMA)

    def test_not_a_choice(self):
        with self.assertRaises(llm.LLMError):
            llm.parse_answer('{"reason": "x", "vault": "news"}', SCHEMA)

    def test_text_without_schema(self):
        self.assertEqual(llm.parse_answer("  hello \n"), "hello")


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self.data = status, data
        self.text = str(data)

    def json(self):
        return self.data


class TestChat(TipprTestCase):
    def test_answer_and_counts(self):
        reply = FakeResponse(200, {
            "message": {"content": '{"reason": "r", "vault": "maps"}',
                        "thinking": "hmm"},
            "prompt_eval_count": 218, "eval_count": 91})
        with patch.object(llm.requests, "post", return_value=reply) as post:
            result = llm.chat(server(key="sk-1"), [{"role": "user",
                                                    "content": "x"}], SCHEMA)
        self.assertEqual(post.call_args[0][0], "http://llm:11434/api/chat")
        self.assertEqual(post.call_args[1]["headers"]["Authorization"],
                         "Bearer sk-1")
        self.assertEqual(result["answer"]["vault"], "maps")
        self.assertEqual(result["thinking"], "hmm")
        self.assertEqual((result["prompt_tokens"], result["answer_tokens"]),
                         (218, 91))

    def test_server_error(self):
        reply = FakeResponse(404, {"error": "model 'x' not found"})
        with patch.object(llm.requests, "post", return_value=reply):
            with self.assertRaisesRegex(llm.LLMError, "not found"):
                llm.chat(server(), [{"role": "user", "content": "x"}])

    def test_timeout(self):
        with patch.object(llm.requests, "post",
                          side_effect=llm.requests.Timeout()):
            with self.assertRaisesRegex(llm.LLMError, "within 60 seconds"):
                llm.chat(server(), [{"role": "user", "content": "x"}])

    def test_images_need_an_image_server(self):
        with self.assertRaises(llm.LLMError):
            llm.chat(server(), [{"role": "user", "content": "x"}],
                     images=[b"x"])


class TestBackup(TipprTestCase):
    OK = FakeResponse(200, {"message": {"content": '{"sum": 5}'}})

    def setUp(self):
        llm._main_down.clear()

    def ask(self, s, **kw):
        return llm.chat(s, [{"role": "user", "content": "x"}], **kw)

    def test_backup_answers_when_main_is_down_then_goes_first(self):
        s = server(backup_url="http://llm2:11435/")
        self.assertEqual(s["backup_url"], "http://llm2:11435")

        def post(url, **kw):
            if url.startswith("http://llm:"):
                raise llm.requests.ConnectionError("no route to host")
            return self.OK
        with patch.object(llm.requests, "post", side_effect=post) as p:
            result = self.ask(s)
            self.assertTrue(result["backup"])
            self.assertEqual([c[0][0] for c in p.call_args_list],
                             ["http://llm:11434/api/chat",
                              "http://llm2:11435/api/chat"])
            # within two minutes the backup is asked first
            self.ask(s)
            self.assertEqual(p.call_args[0][0], "http://llm2:11435/api/chat")
            self.assertEqual(p.call_count, 3)

    def test_main_back_after_two_minutes(self):
        s = server(backup_url="http://llm2:11435")
        llm._main_down[s["id"]] = llm.time.time() - 1
        with patch.object(llm.requests, "post", return_value=self.OK) as p:
            result = self.ask(s)
        self.assertEqual(p.call_args[0][0], "http://llm:11434/api/chat")
        self.assertFalse(result["backup"])
        self.assertNotIn(s["id"], llm._main_down)

    def test_5xx_goes_to_backup_4xx_does_not(self):
        s = server(backup_url="http://llm2:11435")
        failing = FakeResponse(500, {"error": "model failed to load"})
        with patch.object(llm.requests, "post",
                          side_effect=[failing, self.OK]) as p:
            self.assertTrue(self.ask(s)["backup"])
        self.assertEqual(p.call_count, 2)
        llm._main_down.clear()
        refused = FakeResponse(400, {"error": "bad request"})
        with patch.object(llm.requests, "post", return_value=refused) as p:
            with self.assertRaisesRegex(llm.LLMError, "bad request"):
                self.ask(s)
        self.assertEqual(p.call_count, 1)

    def test_both_down_names_both(self):
        s = server(backup_url="http://llm2:11435")
        with patch.object(llm.requests, "post",
                          side_effect=llm.requests.Timeout()):
            with self.assertRaisesRegex(
                    llm.LLMUnreachable,
                    "the main address: no answer within 60 seconds; "
                    "the backup: no answer within 60 seconds"):
                self.ask(s)

    def test_no_backup_errors_read_as_before(self):
        with patch.object(llm.requests, "post",
                          side_effect=llm.requests.ConnectionError("refused")):
            with self.assertRaisesRegex(llm.LLMUnreachable,
                                        "^couldn't reach the server: refused$"):
                self.ask(server())
        self.assertEqual(llm._main_down, {})

    def test_test_server_tries_each_address_alone(self):
        s = server(backup_url="http://llm2:11435")
        tags = FakeResponse(200, {"models": [{"name": "gpt-oss:20b"}]})

        def post(url, **kw):
            if url.startswith("http://llm2:"):
                raise llm.requests.ConnectionError("refused")
            return self.OK
        with patch.object(llm.requests, "get", return_value=tags), \
                patch.object(llm.requests, "post", side_effect=post):
            worked, said = llm.test_server(s)
        self.assertFalse(worked)
        self.assertRegex(said, r"^gpt-oss:20b answered in .*; the backup: "
                               r"couldn't reach the server: refused$")


class TestExport(TipprTestCase):
    def test_csv(self):
        import csv
        import io
        from datetime import datetime, timezone
        row = dict(id=1, task="spam", server="text", model="gpt-oss:20b",
                   started=datetime(2026, 12, 1, 12, 30, tzinfo=timezone.utc),
                   ms=1500, prompt_tokens=300, answer_tokens=50, ref="t3_a",
                   subject="=HYPERLINK(\"x\")", request="[system]\nCheck.\n\n[user]\nhi",
                   answer='{"spam": true}', thinking="hmm", error=None,
                   outcome="spam_marked", note="a shop", link_id=10,
                   flags="spam, removed")
        with patch.object(llm, "recent", return_value=[row]) as recent, \
                patch.object(llm, "permalinks",
                             return_value={10: "https://tippr.test/v/a/1"}):
            text = llm.export(task="spam", days=7)
        self.assertEqual(recent.call_args[0][:3], ("spam", None, None))
        self.assertIsNotNone(recent.call_args[1]["since"])
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(tuple(rows[0]), llm.EXPORT_COLUMNS)
        got = dict(zip(rows[0], rows[1]))
        self.assertEqual(got["started"], "2026-12-01 12:30:00")
        self.assertEqual(got["link"], "https://tippr.test/v/a/1")
        # (a member's text can't run as a spreadsheet formula)
        self.assertEqual(got["subject"], "'=HYPERLINK(\"x\")")
        self.assertEqual(got["error"], "")
        self.assertEqual(got["request"], "[system]\nCheck.\n\n[user]\nhi")

    def test_prompt_text(self):
        self.assertEqual(llm.prompt_text([
            {"role": "system", "content": "Sort."},
            {"role": "user", "content": "Item"}]),
            "[system]\nSort.\n\n[user]\nItem")


class TestCallPages(TipprTestCase):
    def page(self, n, before=None):
        from r2.lib.pages import AdminLLM
        rows = [dict(id=100 - i, ref=None, link_id=None) for i in range(n)]
        with patch.object(llm, "servers", return_value=[]), \
                patch.object(llm, "task_settings",
                             return_value={"server": "", "mode": "advise"}), \
                patch.object(llm, "summary", return_value={}), \
                patch.object(llm, "permalinks", return_value={}), \
                patch.object(llm, "recent", return_value=rows) as recent:
            page = AdminLLM(task="spam", before=before)
        return page, recent

    def test_full_page_has_older(self):
        size = 50
        page, recent = self.page(size + 1, before=200)
        self.assertEqual(recent.call_args[1]["limit"], size + 1)
        self.assertEqual(recent.call_args[1]["before"], 200)
        self.assertEqual(len(page.calls), size)
        self.assertEqual(page.older, page.calls[-1]["id"])
        self.assertEqual(page.link(before=page.older),
                         "/admin/llm?task=spam&before=%d" % page.older)
        # (a filter starts from the newest again)
        self.assertEqual(page.link(outcome="error"),
                         "/admin/llm?task=spam&outcome=error")
        self.assertEqual(page.export_link(), "/admin/llm/export?task=spam")

    def test_last_page(self):
        page, _ = self.page(3)
        self.assertIsNone(page.older)


class TestFeedLinks(TipprTestCase):
    def test_calls_name_their_feeds(self):
        from types import SimpleNamespace
        from r2.lib import feeds
        from r2.lib.pages import AdminLLM
        from r2.models import Vault
        rows = [dict(id=12, feed_title="Hackaday", url="https://h.example/",
                     vault_id=5),
                dict(id=13, feed_title=None, url="https://x.example/",
                     vault_id=6)]
        refs = [dict(ref="feed:12"), dict(ref="feed:13"), dict(ref="t3_a"),
                dict(ref=None)]
        with patch.object(feeds, "all_feeds", return_value=rows), \
                patch.object(Vault, "_byID", return_value={
                    5: SimpleNamespace(name="electronics")}):
            names = llm.feed_names(refs)
            page_feeds = AdminLLM._feeds([r["ref"] for r in refs])
        self.assertEqual(names, {"feed:12": "Hackaday (/v/electronics)",
                                 "feed:13": "https://x.example/"})
        self.assertEqual(page_feeds["feed:12"]["edit"],
                         "/admin/feeds?edit=12#feed-12")
        self.assertEqual(page_feeds["feed:13"]["vault"], "")


class TestTimeLimit(TipprTestCase):
    SERVER = dict(name="s", model="m", key="", url="http://x", think="", context=0,
                  timeout=30, images=False)

    def test_no_call_starts_once_the_time_is_up(self):
        with patch.object(llm, "task_server", return_value=self.SERVER), \
                patch.object(llm, "chat") as chat:
            with llm.time_limit(-1):
                with self.assertRaises(llm.LLMUnreachable):
                    llm.ask("spam", [{"role": "user", "content": "hi"}])
            self.assertFalse(chat.called)
            self.assertIsNone(llm._deadline)

    def test_calls_go_ahead_within_it(self):
        result = dict(answer={"ok": 1}, ms=5, prompt_tokens=1, answer_tokens=1, thinking="")
        with patch.object(llm, "task_server", return_value=self.SERVER), \
                patch.object(llm, "chat", return_value=result), \
                patch.object(llm, "_log", return_value=9):
            with llm.time_limit(60):
                self.assertEqual(llm.ask("spam", [{"role": "user", "content": "hi"}]),
                                 ({"ok": 1}, 9))
