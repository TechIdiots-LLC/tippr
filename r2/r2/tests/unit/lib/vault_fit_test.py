#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import llm, vault_fit
from r2.tests import TipprTestCase


def vault(_id, name, title="", description=""):
    return SimpleNamespace(_id=_id, name=name, title=title, public_description=description,
                           _spam=False)


BOOKS = vault(2, "books", "Books", "Reading, reviews and book news.")
SCIENCE = vault(3, "science", "Science", "Research and discoveries.")
GAMING = vault(1, "gaming", "Gaming", "Video game news and discussion.")


class TestCheck(TipprTestCase):
    def check(self, answer, error=None):
        link = SimpleNamespace(_fullname="t3_1", _id=1, title="A new fantasy novel", is_self=False,
                               url="https://example.com/novel", _commit=lambda: None)
        link.llm_vault_note = link.llm_poster_hint = None
        finished = []

        def ask(task, messages, schema, ref=None, subject=None):
            if error:
                raise error
            self.messages, self.schema = messages, schema
            return answer, 9
        with patch.object(llm, "ask", side_effect=ask), \
                patch.object(llm, "finish", side_effect=lambda *a: finished.append(a)), \
                patch.object(vault_fit, "_rules", return_value=""):
            outcome = vault_fit.check(link, GAMING, [GAMING, BOOKS, SCIENCE])
        return outcome, link, finished

    def test_off_topic_notes_the_moderators_and_hints_the_poster(self):
        outcome, link, finished = self.check(
            {"reason": "a novel, not a game", "on_topic": False, "also_fits": "books"})
        self.assertEqual(outcome, "off_topic")
        self.assertEqual(link.llm_vault_note, "seems off-topic here: a novel, not a game")
        self.assertEqual(link.llm_poster_hint, "books")
        self.assertEqual(finished[0][4], "off-topic, also fits /v/books")
        self.assertTrue(link.llm_vault_checked)

    def test_on_topic_leaves_no_note(self):
        outcome, link, _ = self.check({"reason": "a game", "on_topic": True, "also_fits": "none"})
        self.assertEqual((outcome, link.llm_vault_note, link.llm_poster_hint),
                         ("on_topic", None, None))

    def test_its_own_vault_is_never_offered(self):
        self.check({"reason": "x", "on_topic": True, "also_fits": "none"})
        self.assertEqual(self.schema["properties"]["also_fits"]["enum"],
                         ["none", "books", "science"])
        self.assertNotIn("- gaming:", self.messages[0]["content"])
        self.assertIn("- books: Books. Reading, reviews and book news.",
                      self.messages[0]["content"])

    def test_the_vault_list_leads_the_system_prompt_the_post_is_in_the_user_message(self):
        self.check({"reason": "x", "on_topic": True, "also_fits": "none"})
        self.assertNotIn("fantasy novel", self.messages[0]["content"])
        self.assertIn("Title: A new fantasy novel", self.messages[1]["content"])
        self.assertIn("Description: Video game news and discussion.", self.messages[1]["content"])

    def test_a_failed_answer_marks_it_checked(self):
        outcome, link, _ = self.check(None, error=llm.LLMError("bad json"))
        self.assertEqual((outcome, link.llm_vault_checked), ("error", True))

    def test_unreachable_stops_the_run(self):
        with self.assertRaises(llm.LLMUnreachable):
            self.check(None, error=llm.LLMUnreachable("down"))


class TestWhatsChecked(TipprTestCase):
    def link(self, **kw):
        return SimpleNamespace(**dict(dict(author_id=5, over_18=False, promoted=None), **kw))

    def test_members_posts_only(self):
        mine, bot, nsfw, ad, done = (self.link(), self.link(author_id=99),
                                     self.link(over_18=True), self.link(promoted=True),
                                     self.link(llm_vault_checked=True))
        self.assertEqual(vault_fit.to_check([mine, bot, nsfw, ad, done], {99}), [mine])

    def test_a_vault_without_a_topic_isnt_judged(self):
        self.assertFalse(vault_fit.has_topic(vault(4, "misc")))
        self.assertTrue(vault_fit.has_topic(BOOKS))


class TestPosterHintUrl(TipprTestCase):
    def test_link_and_self_posts(self):
        from r2.lib.pages.things import poster_hint_url
        link = SimpleNamespace(title="A novel", is_self=False, url="https://example.com/n")
        self.assertEqual(poster_hint_url(link, "books"),
                         "/v/books/submit?title=A+novel&url=https%3A%2F%2Fexample.com%2Fn"
                         "&resubmit=true")
        text = SimpleNamespace(title="Ask: best novels?", is_self=True)
        self.assertEqual(poster_hint_url(text, "books"),
                         "/v/books/submit?title=Ask%3A+best+novels%3F&selftext=true")
