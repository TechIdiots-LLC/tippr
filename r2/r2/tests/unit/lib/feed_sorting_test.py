#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import ai_content, feed_sorting, feeds, llm
from r2.tests import TipprTestCase


def vault(id, name, title="", about="", ai_policy="any"):
    return SimpleNamespace(_id=id, name=name, title=title,
                           public_description=about, description="",
                           ai_policy=ai_policy, _spam=False, _deleted=False)


TECH = vault(1, "technology", "Technology", "Tech news.")
RETRO = vault(2, "retrocomputing", "Retro computing",
              "Old computers and consoles.")
MAPS = vault(3, "maps", "", "Open mapping.",
             ai_policy=ai_content.POLICY_NO_GENERATED)
ITEM = {"key": "k", "url": "https://www.hackaday.com/pet", "title":
        "Restoring a Commodore PET", "summary": "New key plungers.",
        "categories": ["Retrocomputing", "3D printing"]}


def feed(**changes):
    return dict(dict(id=7, sort_vaults="retrocomputing, maps",
                     sort_mode="advise", sort_none="post", ai_content=None,
                     feed_title="Hackaday"), **changes)


class TestVaultNames(TipprTestCase):
    def test_forms(self):
        self.assertEqual(feed_sorting.vault_names(
            "retro, /v/maps v/diy;maps  x"), ["retro", "maps", "diy"])
        self.assertEqual(feed_sorting.vault_names(None), [])


class TestPrompt(TipprTestCase):
    def test_messages(self):
        system, user = feed_sorting.messages("Hackaday", ITEM, TECH,
                                             [RETRO, MAPS])
        self.assertEqual(system["role"], "system")
        self.assertEqual(user["content"], "\n".join([
            "Vaults:",
            "- technology: Tech news.",
            "- retrocomputing: Retro computing. Old computers and consoles.",
            "- maps: Open mapping.",
            "",
            "The feed's own vault: technology",
            "",
            "Item:",
            "Feed: Hackaday",
            "Title: Restoring a Commodore PET",
            "Categories: Retrocomputing, 3D printing",
            "Summary: New key plungers.",
            "Link: hackaday.com"]))

    def test_schema(self):
        s = feed_sorting.schema(["technology", "maps"])
        self.assertEqual(s["properties"]["vault"]["enum"],
                         ["technology", "maps", "none"])
        self.assertNotIn("nsfw", s["properties"])
        s = feed_sorting.schema([], nsfw=True)
        self.assertEqual(s["required"], ["reason", "nsfw"])
        self.assertNotIn("vault", s["properties"])

    def test_nsfw_only(self):
        system, user = feed_sorting.messages("Travel", ITEM, TECH, [],
                                             nsfw=True)
        self.assertIn("NSFW", system["content"])
        self.assertNotIn("vault", system["content"])
        self.assertTrue(user["content"].startswith("Item:\nFeed: Travel"))


class TestDecide(TipprTestCase):
    def decide(self, picked, **changes):
        return feed_sorting.decide(feed(**changes), TECH, [RETRO, MAPS],
                                   {"vault": picked, "reason": "old PC"}, 5)

    def test_own_vault(self):
        d = self.decide("technology", sort_mode="act")
        self.assertEqual((d.vault, d.outcome), (TECH, "same"))

    def test_advise_keeps_it_here(self):
        d = self.decide("retrocomputing")
        self.assertEqual((d.vault, d.outcome), (TECH, "advised"))
        self.assertEqual(d.note, "the model said /v/retrocomputing: old PC")

    def test_act_moves_it(self):
        d = self.decide("retrocomputing", sort_mode="act")
        self.assertEqual((d.vault, d.outcome), (RETRO, "moved"))

    def test_none_fits(self):
        d = self.decide("none", sort_mode="act")
        self.assertEqual((d.vault, d.outcome), (TECH, "kept"))
        d = self.decide("none", sort_mode="act", sort_none="skip")
        self.assertEqual((d.vault, d.outcome), (None, "skipped"))
        # (advising, nothing is skipped)
        d = self.decide("none", sort_none="skip")
        self.assertEqual((d.vault, d.outcome), (TECH, "advised"))

    def nsfw(self, said, others=(), **changes):
        answer = {"reason": "beach photos", "nsfw": said}
        if others:
            answer["vault"] = "retrocomputing"
        return feed_sorting.decide(feed(sort_vaults=None, **changes), TECH,
                                   list(others), answer, 5)

    def test_nsfw_only(self):
        d = self.nsfw(True, nsfw_check="act")
        self.assertEqual((d.vault, d.outcome, d.mark_nsfw, d.flags),
                         (TECH, "nsfw_marked", True, "nsfw marked"))
        d = self.nsfw(True, nsfw_check="advise")
        self.assertEqual((d.outcome, d.mark_nsfw, d.flags),
                         ("nsfw_advised", False, "nsfw"))
        d = self.nsfw(False, nsfw_check="act")
        self.assertEqual((d.outcome, d.mark_nsfw, d.flags),
                         ("not_nsfw", False, None))

    def test_nsfw_with_sorting(self):
        d = self.nsfw(True, others=[RETRO], nsfw_check="act", sort_mode="act")
        self.assertEqual((d.vault, d.outcome, d.mark_nsfw),
                         (RETRO, "moved", True))
        self.assertTrue(d.note.endswith("; NSFW, marked"))

    def test_nsfw_check_needs_nothing_when_all_marked(self):
        self.assertFalse(feed_sorting.checks_nsfw(
            dict(nsfw_check="act", over_18=True)))
        self.assertTrue(feed_sorting.checks_nsfw(dict(nsfw_check="advise")))
        self.assertFalse(feed_sorting.checks_nsfw(dict(nsfw_check="")))

    def test_ai_label_not_accepted(self):
        d = self.decide("maps", sort_mode="act", ai_content="generated")
        self.assertEqual((d.vault, d.outcome), (TECH, "kept"))
        self.assertIn("AI label", d.note)


class TestSorter(TipprTestCase):
    def sorter(self, **vaults):
        sorter = feed_sorting.Sorter()
        sorter._on = True
        sorter._vaults = {"retrocomputing": RETRO, "maps": MAPS,
                          "technology": TECH}
        sorter._vaults.update(vaults)
        return sorter

    def test_asks_and_decides(self):
        with patch.object(llm, "ask", return_value=(
                {"vault": "retrocomputing", "reason": "r"}, 11)) as ask:
            d = self.sorter().choose(feed(sort_mode="act"), TECH, ITEM)
        self.assertEqual((d.vault, d.outcome, d.call_id), (RETRO, "moved", 11))
        args, kwargs = ask.call_args
        self.assertEqual(args[0], "feed_vaults")
        self.assertEqual(args[2]["properties"]["vault"]["enum"],
                         ["technology", "retrocomputing", "maps", "none"])
        self.assertEqual(kwargs["ref"], "feed:7")

    def test_missing_and_own_vaults_left_out(self):
        sorter = self.sorter(maps=None)
        self.assertEqual(sorter.others(
            feed(sort_vaults="maps, technology, retrocomputing"), TECH),
            [RETRO])
        with patch.object(llm, "ask") as ask:
            d = sorter.choose(feed(sort_vaults="maps"), TECH, ITEM)
        self.assertFalse(ask.called)
        self.assertEqual((d.vault, d.outcome), (TECH, None))

    def test_unreachable_stops_asking(self):
        error = llm.LLMUnreachable("no answer within 60 seconds")
        error.call_id = 3
        sorter = self.sorter()
        with patch.object(llm, "ask", side_effect=error) as ask:
            first = sorter.choose(feed(sort_mode="act"), TECH, ITEM)
            second = sorter.choose(feed(sort_mode="act"), TECH, ITEM)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual((first.vault, first.outcome, first.call_id, first.retry),
                         (TECH, "error", 3, True))
        # (the rest of the run waits for the next check too, without a call)
        self.assertEqual((second.vault, second.outcome, second.call_id, second.retry),
                         (TECH, "error", None, True))

    def test_bad_answer_asks_again_next_time(self):
        sorter = self.sorter()
        with patch.object(llm, "ask",
                          side_effect=llm.LLMError("no JSON")) as ask:
            sorter.choose(feed(), TECH, ITEM)
            sorter.choose(feed(), TECH, ITEM)
        self.assertEqual(ask.call_count, 2)

    def test_only_feeds_with_other_vaults(self):
        sorter = feed_sorting.Sorter()
        with patch.object(llm, "enabled", return_value=False):
            self.assertFalse(sorter.wants(feed()))
        self.assertFalse(self.sorter().wants(feed(sort_vaults=None)))
        self.assertTrue(self.sorter().wants(feed()))


RSS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Example</title>
<item><title>One</title><link>https://example.com/1</link>
  <description>&lt;p&gt;A &lt;b&gt;short&lt;/b&gt; summary.&lt;img src="https://example.com/%s.jpg"&gt;&lt;/p&gt;</description>
  <category>Maps</category><category>OSM</category><category>Maps</category></item>
<item><title>Two</title><link>https://example.com/2</link>
  <content:encoded><![CDATA[<p>From content.</p>]]></content:encoded></item>
</channel></rss>""" % (b"x" * 300)

ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom</title>
<entry><id>x</id><link href="https://example.com/x"/><title>X</title>
  <summary>%s</summary><category term="Retro"/></entry>
</feed>""" % (b"word " * 200)


class TestItemSummaries(TipprTestCase):
    def test_rss(self):
        _, items = feeds.parse(RSS)
        self.assertEqual(items[0]["summary"], "A short summary.")
        self.assertEqual(items[0]["categories"], ["Maps", "OSM"])
        self.assertEqual(items[1]["summary"], "From content.")
        self.assertEqual(items[1]["categories"], [])

    def test_atom_cut_short(self):
        _, items = feeds.parse(ATOM)
        self.assertEqual(len(items[0]["summary"]), feeds.MAX_SUMMARY)
        self.assertTrue(items[0]["summary"].endswith("…"))
        self.assertEqual(items[0]["categories"], ["Retro"])


class TestCheckFeedsSorting(TipprTestCase):
    """check_feeds posts where the Sorter's decision says."""
    def run_feed(self, decision):
        account = SimpleNamespace()
        posted, seen = [], []
        link = SimpleNamespace(_id=99)
        the_feed = dict(feed(), posted=0)

        def post(feed_, target, account_, item, nsfw=False):
            posted.append(target.name + (" nsfw" if nsfw else ""))
            return link

        with patch.object(feeds, "_collect",
                          return_value=(TECH, account, [dict(ITEM)], "Hack")), \
                patch.object(feeds, "_post", side_effect=post), \
                patch.object(feeds, "_mark_seen",
                             side_effect=lambda *a, **k: seen.append(a)), \
                patch.object(feeds, "_posted_in", return_value=set()), \
                patch.object(feeds, "_recent_titles", return_value=set()), \
                patch.object(feed_sorting.Sorter, "others", return_value=[]), \
                patch.object(feeds, "update"), \
                patch.object(feed_sorting.Sorter, "wants", return_value=True), \
                patch.object(feed_sorting.Sorter, "choose",
                             return_value=decision), \
                patch.object(llm, "finish") as finish:
            result = feeds.check_feeds([the_feed])
        return result, posted, seen, finish

    def test_moved(self):
        result, posted, seen, finish = self.run_feed(
            feed_sorting.Decision(RETRO, "moved", "n", 4))
        self.assertEqual(posted, ["retrocomputing"])
        self.assertEqual(result, {7: 1})
        finish.assert_called_once_with(4, "moved", "n", 99, None)

    def test_skipped(self):
        result, posted, seen, finish = self.run_feed(
            feed_sorting.Decision(None, "skipped", "n", 4))
        self.assertEqual(posted, [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(result, {7: 0})
        finish.assert_called_once_with(4, "skipped", "n", None, None)

    def test_marked_nsfw(self):
        decision = feed_sorting.Decision(TECH, "nsfw_marked", "n", 4)
        decision.mark_nsfw, decision.flags = True, "nsfw marked"
        result, posted, seen, finish = self.run_feed(decision)
        self.assertEqual(posted, ["technology nsfw"])
        finish.assert_called_once_with(4, "nsfw_marked", "n", 99,
                                       "nsfw marked")


class TestNote(TipprTestCase):
    def test_note_in_the_prompt(self):
        system, user = feed_sorting.messages("Hackaday", ITEM, TECH, [RETRO],
                                             note="Old phones count as retro.")
        self.assertIn(feed_sorting.NOTE_PROMPT, system["content"])
        self.assertIn("Note from the site's admins about this feed: Old phones "
                      "count as retro.\n\nItem:", user["content"])
        system, user = feed_sorting.messages("Hackaday", ITEM, TECH, [RETRO])
        self.assertNotIn("Note from", user["content"])
        self.assertNotIn(feed_sorting.NOTE_PROMPT, system["content"])

    def test_sorter_sends_the_feeds_note(self):
        sorter = feed_sorting.Sorter()
        sorter._on = True
        sorter._vaults = {"retrocomputing": RETRO, "maps": MAPS}
        with patch.object(llm, "ask", return_value=(
                {"vault": "technology", "reason": "r"}, 1)) as ask:
            sorter.choose(feed(ai_note="Skip sponsored posts."), TECH, ITEM)
        self.assertIn("Skip sponsored posts.", ask.call_args[0][1][1]["content"])
