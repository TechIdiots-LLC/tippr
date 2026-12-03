#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import feeds, llm, same_story
from r2.tests import TipprTestCase

FEED = dict(id=7)


def item(title, summary=""):
    return dict(title=title, summary=summary, key=title, url="https://x.example/" + title,
                feed_url="https://x.example/" + title)


class TestCandidates(TipprTestCase):
    def test_the_same_story_in_other_words(self):
        found = same_story.candidates(
            "Apple's iPhone Air 2 could get a battery boost",
            {"iphone air 2 rumored battery life boost", "apple watch series 12 review",
             "best iphone cases 2026"})
        self.assertEqual(found, ["iphone air 2 rumored battery life boost"])

    def test_a_shared_topic_isnt_enough(self):
        self.assertEqual(same_story.candidates(
            "Apple reports record quarter", {"apple announces new ipad", "apple tv gets games"}), [])

    def test_short_titles_are_never_asked_about(self):
        self.assertEqual(same_story.candidates("Big news", {"big news today folks"}), [])

    def test_at_most_three_most_alike_first(self):
        titles = {"nasa artemis launch delayed weather %d" % i for i in range(5)}
        titles.add("nasa artemis launch delayed")
        found = same_story.candidates("NASA Artemis launch delayed", titles)
        self.assertEqual(len(found), 3)
        self.assertEqual(found[0], "nasa artemis launch delayed")


class TestChecker(TipprTestCase):
    TITLES = {"iphone air 2 rumored battery life boost"}

    def ask(self, answer=None, error=False, enabled=True):
        checker = same_story.Checker()
        finished = []

        def fake_ask(task, messages, schema, ref=None, subject=None):
            if error:
                raise llm.LLMError("down")
            self.schema = schema
            return answer, 42
        with patch.object(llm, "enabled", return_value=enabled), \
                patch.object(llm, "ask", side_effect=fake_ask) as asked, \
                patch.object(llm, "finish", side_effect=lambda *a, **kw: finished.append(a[1])):
            result = checker.same(FEED, item("Apple's iPhone Air 2 could get a battery boost"),
                                  self.TITLES)
        return result, finished, asked.call_count, checker

    def test_same(self):
        result, finished, _, _ = self.ask({"reason": "both the rumour", "same": "1"})
        self.assertEqual((result, finished), ("iphone air 2 rumored battery life boost", ["same_story"]))
        self.assertEqual(self.schema["properties"]["same"]["enum"], ["1", "none"])

    def test_different(self):
        result, finished, _, _ = self.ask({"reason": "other news", "same": "none"})
        self.assertEqual((result, finished), (False, ["different"]))

    def test_a_failed_call_posts_it_and_stops_asking(self):
        result, _, _, checker = self.ask(error=True)
        self.assertEqual((result, checker.on), (False, False))

    def test_off_without_a_server(self):
        result, _, calls, _ = self.ask(enabled=False)
        self.assertEqual((result, calls), (False, 0))

    def test_nothing_alike_never_asks_or_reads_settings(self):
        checker = same_story.Checker()
        with patch.object(llm, "enabled") as enabled, patch.object(llm, "ask") as asked:
            self.assertFalse(checker.same(FEED, item("Something else entirely here"), self.TITLES))
        self.assertEqual((enabled.called, asked.called), (False, False))

    def test_a_run_asks_at_most_max_per_run(self):
        checker = same_story.Checker()
        checker.on, checker.asked = True, same_story.MAX_PER_RUN
        with patch.object(llm, "ask") as asked:
            self.assertFalse(checker.same(
                FEED, item("Apple's iPhone Air 2 could get a battery boost"), self.TITLES))
        self.assertFalse(asked.called)


class TestInTheFeedCheck(TipprTestCase):
    def test_the_same_story_isnt_posted(self):
        vault = SimpleNamespace(_id=1, name="news")
        new = item("Apple's iPhone Air 2 could get a battery boost")
        title = "iphone air 2 rumored battery life boost"
        checker = SimpleNamespace(same=lambda feed, it, titles: (
            title if title in titles else False))
        with patch.object(feeds, "_collect", return_value=(vault, None, [new], "T")), \
                patch.object(feeds, "_post") as post, \
                patch.object(feeds, "_mark_seen") as seen, patch.object(feeds, "update"), \
                patch.object(feeds, "_posted_in", return_value=set()), \
                patch.object(feeds, "_recent_titles",
                             return_value={"iphone air 2 rumored battery life boost"}), \
                patch("r2.lib.feed_sorting.Sorter", return_value=SimpleNamespace(
                    wants=lambda f: False, others=lambda f, v: [])), \
                patch.object(same_story, "Checker", return_value=checker), \
                patch.object(feeds, "_posted_link", return_value=None):
            feeds.check_feeds([dict(id=1, posted=0)])
        self.assertFalse(post.called)
        self.assertTrue(seen.called)
