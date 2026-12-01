#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import feed_review, feeds, llm
from r2.tests import TipprTestCase

TECH = SimpleNamespace(_id=1, name="technology", title="Technology",
                       public_description="Tech news.", description="",
                       _spam=False)
ITEMS = [{"title": "New phone", "url": "https://a.example/1",
          "summary": "It folds.", "categories": ["Phones"]},
         {"title": "Cake recipe", "url": "https://a.example/2"},
         {"title": "Old Amiga", "url": "https://a.example/3"}]


class TestReview(TipprTestCase):
    def test_message(self):
        text = feed_review.message("Gadgets", ITEMS, [TECH])
        self.assertEqual(text, "\n".join([
            "Vaults:", "- technology: Tech news.", "", "Feed: Gadgets", "",
            "Items:", "1. New phone [Phones] — It folds.", "2. Cake recipe",
            "3. Old Amiga"]))

    def test_tally_and_note(self):
        answer = {"items": [{"n": 1, "fits": "technology"},
                            {"n": 2, "fits": "none"},
                            {"n": 3, "fits": "retrocomputing"},
                            {"n": 9, "fits": "technology"}],
                  "summary": "Mostly gadgets."}
        fit, by_vault, off = feed_review.tally(answer, ITEMS)
        self.assertEqual((fit, by_vault, off),
                         (2, {"technology": 1, "retrocomputing": 1},
                          ["Cake recipe"]))
        self.assertEqual(
            feed_review.note(fit, 3, by_vault, off, answer["summary"]),
            "2 of 3 fit (/v/technology 1, /v/retrocomputing 1). Mostly "
            "gadgets. Not fitting: Cake recipe")

    def test_a_skipped_item_doesnt_fit(self):
        fit, _, off = feed_review.tally({"items": [{"n": 1, "fits": "x"}]},
                                        ITEMS)
        self.assertEqual((fit, len(off)), (1, 2))

    def test_review(self):
        feed = dict(id=4, url="https://a.example/feed", vault_id=1,
                    sort_vaults=None)
        answer = {"items": [{"n": 1, "fits": "technology"}],
                  "summary": "Gadgets."}
        with patch.object(feeds, "fetch", return_value=("Gadgets", ITEMS)), \
                patch("r2.models.Vault._byID", return_value=TECH), \
                patch.object(llm, "ask", return_value=(answer, 3)) as ask, \
                patch.object(llm, "finish") as finish:
            text = feed_review.review(feed)
        self.assertTrue(text.startswith("1 of 3 fit. Gadgets."))
        self.assertEqual(ask.call_args[1]["ref"], "feed:4")
        self.assertEqual(
            ask.call_args[0][2]["properties"]["items"]["items"]
            ["properties"]["fits"]["enum"], ["technology", "none"])
        finish.assert_called_once_with(3, "reviewed", text, flags="33% fit")

    def test_latest_by_feed(self):
        with patch.object(llm, "latest", return_value={
                "feed:4": {"note": "a"}, "feed:x": {"note": "b"}}):
            self.assertEqual(feed_review.latest(), {4: {"note": "a"}})
