# The contents of this file are subject to the Common Public Attribution
# License Version 1.0; see r2/r2/lib/antispam.py.
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.lib import antispam
from r2.tests import TipprTestCase

VAULT = SimpleNamespace(name="skincare", title="Skincare")
URL = "https://blog.example/looks"


class TestContent(TipprTestCase):
    def sent(self, token="", answer=None, **kw):
        """(what CleanTalk is sent for a post, the context after)"""
        ctx = SimpleNamespace()
        req = SimpleNamespace(
            ip="192.0.2.1", referer="", user_agent="x",
            headers={"User-Agent": "x", "Cookie": "tippr_session=s",
                     "Authorization": "bearer t"},
            POST={antispam.CLEANTALK_TOKEN_FIELD: token} if token else {})
        user = SimpleNamespace(name="newbie", email="a@example.invalid")
        reply = MagicMock()
        reply.json.return_value = answer or {"allow": 1, "id": "r1"}
        with patch.object(antispam, "c", ctx), \
                patch.object(antispam, "request", req), \
                patch.object(antispam, "should_check_content",
                             return_value=True), \
                patch.object(antispam, "settings",
                             return_value={"cleantalk_auth_key": "k"}), \
                patch.object(antispam, "_record"), \
                patch.object(antispam.requests, "post",
                             return_value=reply) as post:
            result = antispam.check_content(user, URL, "link", **kw)
            thing = MagicMock()
            with patch.object(antispam, "mark_spam") as mark:
                antispam.after_check(thing, *result)
        return post.call_args[1]["json"], mark

    def test_a_link_comes_with_its_title_and_vault(self):
        body, _ = self.sent(title="10 looks", vault=VAULT)
        self.assertEqual(body["message"],
                         "10 looks\n\nShared in the skincare community: "
                         "Skincare\n\n" + URL)
        self.assertEqual(json.loads(body["post_info"])["post_title"],
                         "10 looks")

    def test_a_comment_is_only_its_text(self):
        self.assertEqual(antispam.content_message("Nice!"), "Nice!")
        self.assertEqual(antispam.content_message("", "A title"), "A title")

    def test_the_bot_detector_is_only_named_when_it_ran(self):
        self.assertEqual(self.sent()[0]["event_token_enabled"], 0)
        body, _ = self.sent(token="t")
        self.assertEqual((body["event_token_enabled"], body["event_token"]),
                         (1, "t"))

    def test_links_are_expected_only_where_said(self):
        self.assertNotIn("allow_links", self.sent()[0])
        self.assertEqual(self.sent(allow_links=True)[0]["allow_links"], 1)

    def test_headers_without_what_signs_a_member_in(self):
        self.assertEqual(json.loads(self.sent()[0]["all_headers"]),
                         {"User-Agent": "x"})

    def test_an_account_problem_isnt_the_members(self):
        for codes in ("DENIED KEY_NOT_FOUND", "TRIAL_EXPIRED"):
            _, mark = self.sent(answer={"allow": 0, "codes": codes})
            self.assertFalse(mark.called)

    def test_moderators_see_why(self):
        _, mark = self.sent(answer={"allow": 0, "id": "r1",
                                    "comment": "Forbidden.",
                                    "codes": "DENIED BL"})
        self.assertEqual(mark.call_args[0][1], "Forbidden. [DENIED BL]")
