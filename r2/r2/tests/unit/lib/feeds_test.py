#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import feeds
from r2.tests import TipprTestCase

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Example</title>
<item><title>Elon Musk&#8217;s plan for &amp;#8216;Trump Accounts&amp;#8217;</title>
  <link>https://example.com/a</link><guid>a</guid></item>
<item><title><![CDATA[Ben &amp; Jerry's <b>new</b> flavour]]></title>
  <link>https://example.com/b</link><guid>b</guid></item>
<item><title>Why 2 &lt; 3 &gt; 1</title>
  <link>https://example.com/c</link><guid>c</guid></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom</title>
<entry><id>x</id><link href="https://example.com/x"/>
  <title type="html">Caf&amp;eacute; &amp;lt;i&amp;gt;news&amp;lt;/i&amp;gt;</title></entry>
</feed>"""


class TestFeedTitles(TipprTestCase):
    def test_double_escaped_and_html_titles(self):
        _, items = feeds.parse(RSS)
        self.assertEqual([i["title"] for i in items], [
            "Elon Musk’s plan for ‘Trump Accounts’",
            "Ben & Jerry's new flavour",
            "Why 2 < 3 > 1",
        ])

    def test_atom_html_title(self):
        _, items = feeds.parse(ATOM)
        self.assertEqual(items[0]["title"], "Café news")


class TestInterleave(TipprTestCase):
    def test_spreads_vaults_and_feeds(self):
        sports1, sports2, anime = {"id": 1}, {"id": 2}, {"id": 3}
        order = feeds._interleave([
            ("sports", sports1, ["s1a", "s1b", "s1c"]),
            ("sports", sports2, ["s2a", "s2b"]),
            ("anime", anime, ["a1", "a2"]),
        ])
        self.assertEqual([item for _, item in order],
                         ["s1a", "a1", "s2a", "a2", "s1b", "s2b", "s1c"])

    def test_empty(self):
        self.assertEqual(feeds._interleave([]), [])
        self.assertEqual(feeds._interleave([("v", {"id": 1}, [])]), [])


class TestReportReasons(TipprTestCase):
    def test_reasons_are_trimmed_and_named(self):
        self.assertEqual(feeds._reason("  spam "), "spam")
        self.assertEqual(feeds._reason(None), "no reason given")
        self.assertEqual(feeds._reason(""), "no reason given")
        self.assertEqual(len(feeds._reason("x" * 500)), feeds.REPORT_REASON_LENGTH)


class TestHideFeedBots(TipprTestCase):
    def hides(self, pref, author_id):
        user = SimpleNamespace(pref_hide_feed_bots=pref)
        fake_c = SimpleNamespace()
        with patch.object(feeds, "c", fake_c), \
                patch.object(feeds, "_bot_ids", return_value=[7]) as bots:
            first = feeds.hides(user, SimpleNamespace(author_id=author_id))
            # (looked up once a request)
            feeds.hides(user, SimpleNamespace(author_id=author_id))
        return first, bots.call_count

    def test_only_the_bots_and_only_when_chosen(self):
        self.assertEqual(self.hides(True, 7), (True, 1))
        self.assertEqual(self.hides(True, 8)[0], False)
        self.assertEqual(self.hides(False, 7), (False, 0))
        self.assertFalse(feeds.hides(None, SimpleNamespace(author_id=7)))


class TestFeedStats(TipprTestCase):
    def test_adding_up(self):
        totals = dict(posts=0, ups=0, downs=0, comments=0, interested=0)
        feeds._add_up(totals, SimpleNamespace(_ups=1, _downs=0, num_comments=0))
        feeds._add_up(totals, SimpleNamespace(_ups=4, _downs=1, num_comments=2))
        # (the bot's own upvote isn't counted; taken back, it's not negative)
        feeds._add_up(totals, SimpleNamespace(_ups=0, _downs=0, num_comments=0))
        self.assertEqual(totals, dict(posts=3, ups=3, downs=1, comments=2,
                                      interested=1))


class TestDue(TipprTestCase):
    NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)

    def feed(self, _id=1, minutes_ago=None, interval=60):
        return dict(id=_id, interval_minutes=interval,
                    last_checked=(self.NOW - timedelta(minutes=minutes_ago)
                                  if minutes_ago is not None else None))

    def test_never_checked(self):
        self.assertTrue(feeds.is_due(self.feed(), self.NOW))

    def test_interval_plus_its_jitter(self):
        f = self.feed(minutes_ago=0)
        jitter = feeds._jitter(f)
        self.assertTrue(0 <= jitter <= feeds.JITTER_MINUTES)
        wait = 60 + jitter - feeds.DUE_SLACK_MINUTES
        # (a check stamped a few seconds into the last run still counts)
        self.assertTrue(feeds.is_due(self.feed(minutes_ago=wait), self.NOW))
        self.assertFalse(feeds.is_due(self.feed(minutes_ago=wait - 1), self.NOW))

    def test_a_check_asked_for_goes_on_the_next_run(self):
        asked = dict(self.feed(minutes_ago=0), enabled=False, check_asked=self.NOW)
        self.assertTrue(feeds.wanted(asked, self.NOW))
        self.assertFalse(feeds.wanted(dict(asked, check_asked=None, enabled=True), self.NOW))

    def test_disabled_and_deleting_feeds_wait(self):
        self.assertFalse(feeds.wanted(dict(self.feed(), enabled=False), self.NOW))
        self.assertFalse(feeds.wanted(dict(self.feed(), enabled=False, check_asked=self.NOW,
                                           removing="all"), self.NOW))

    def test_feeds_spread_out(self):
        jitters = {feeds._jitter(self.feed(_id=i, minutes_ago=0))
                   for i in range(1, 50)}
        self.assertGreater(len(jitters), 5)


class TestCleanUrl(TipprTestCase):
    def test_tracking_tags_go(self):
        self.assertEqual(
            feeds.clean_url("https://a.example/story?utm_source=rss&id=7&UTM_Medium=x&fbclid=1"),
            "https://a.example/story?id=7")
        self.assertEqual(feeds.clean_url("https://a.example/s?utm_campaign=feed#top"),
                         "https://a.example/s#top")

    def test_other_addresses_are_left_as_they_are(self):
        for url in ("https://a.example/story", "https://a.example/?p=12&amp=1",
                    "https://a.example/watch?v=abc&t=30s"):
            self.assertEqual(feeds.clean_url(url), url)

    def test_items_get_the_clean_address_and_keep_their_key(self):
        rss = (b'<rss version="2.0"><channel><title>T</title><item><title>A</title>'
               b'<link>https://a.example/a?utm_source=rss</link></item></channel></rss>')
        item = feeds.parse(rss)[1][0]
        self.assertEqual((item["key"], item["url"], item["feed_url"]),
                         ("https://a.example/a?utm_source=rss", "https://a.example/a",
                          "https://a.example/a?utm_source=rss"))


class FakeSorter:
    """feed_sorting.Sorter for check_feeds: picks are {item title: vault or None}."""
    def __init__(self, picks=None, others=()):
        self.picks, self._others, self.asked = picks or {}, list(others), []

    def wants(self, feed):
        return bool(feed.get("sort_vaults"))

    def others(self, feed, own):
        return self._others

    def choose(self, feed, own, item):
        self.asked.append(item["title"])
        return SimpleNamespace(vault=self.picks.get(item["title"], own), mark_nsfw=False, retry=False,
                               finish=lambda *a, **kw: None)


class TestCheckFeeds(TipprTestCase):
    NEWS, TECH = SimpleNamespace(_id=1, name="news"), SimpleNamespace(_id=2, name="technology")

    def item(self, title, url=None):
        url = url or "https://a.example/" + title.lower().replace(" ", "-")
        return dict(key=url, url=url, feed_url=url, title=title)

    def check(self, batches, sorter=None, posted_in=None, recent=None):
        """batches: [(feed, vault, [item])]; posted_in: {url: vault ids}; recent: {vault id:
        titles posted lately}. Returns ([(vault name, title) posted], sorter)."""
        sorter = sorter or FakeSorter()
        by_id = {f["id"]: (v, items) for f, v, items in batches}
        made = []

        def post(feed, target, account, item, nsfw=False):
            made.append((target.name, item["title"]))
            return SimpleNamespace(_id=len(made))

        with patch.object(feeds, "_collect", side_effect=lambda f: (
                by_id[f["id"]][0], None, by_id[f["id"]][1], "T")), \
                patch.object(feeds, "_post", side_effect=post), \
                patch.object(feeds, "_mark_seen"), patch.object(feeds, "update") as update, \
                patch.object(feeds, "_posted_in",
                             side_effect=lambda item: (posted_in or {}).get(item["url"], set())), \
                patch.object(feeds, "_recent_titles",
                             side_effect=lambda v: set((recent or {}).get(v, ()))), \
                patch.object(feeds, "_free_copy", return_value=None), \
                patch("r2.lib.feed_sorting.Sorter", return_value=sorter):
            feeds.check_feeds([f for f, _, _ in batches])
        self.updates = update.call_args_list
        return made, sorter

    def feed(self, _id, **kw):
        return dict(id=_id, posted=0, **kw)

    def test_a_check_clears_its_ask(self):
        self.check([(self.feed(1), self.NEWS, [self.item("Story")])])
        self.assertIsNone(self.updates[-1][1]["check_asked"])
        with patch.object(feeds, "_collect", side_effect=feeds.FeedError("gone")), \
                patch.object(feeds, "update") as update, \
                patch("r2.lib.feed_sorting.Sorter", return_value=FakeSorter()):
            feeds.check_feeds([self.feed(1)])
        self.assertIsNone(update.call_args[1]["check_asked"])

    def test_the_same_title_from_two_feeds_posts_once(self):
        made, _ = self.check([(self.feed(1), self.NEWS, [self.item("Big news", "https://a.example/1")]),
                            (self.feed(2), self.NEWS, [self.item("Big News!", "https://b.example/2")])])
        self.assertEqual(made, [("news", "Big news")])

    def test_already_posted_items_never_reach_the_model(self):
        sorter = FakeSorter(others=[self.TECH])
        old, new = self.item("Old story"), self.item("New story")
        made, sorter = self.check([(self.feed(1, sort_vaults="technology"), self.NEWS, [old, new])],
                                sorter, posted_in={old["url"]: {self.TECH._id}})
        self.assertEqual(sorter.asked, ["New story"])
        self.assertEqual(made, [("news", "New story")])

    def test_a_vault_the_feed_cant_sort_into_doesnt_count(self):
        item = self.item("Story")
        made, _ = self.check([(self.feed(1), self.NEWS, [item])], posted_in={item["url"]: {99}})
        self.assertEqual(made, [("news", "Story")])

    def test_the_title_counts_in_the_vault_it_went_to(self):
        sorter = FakeSorter(picks={"Gadget": self.TECH}, others=[self.TECH])
        made, sorter = self.check([(self.feed(1, sort_vaults="technology"), self.NEWS,
                                  [self.item("Gadget", "https://a.example/g")]),
                                 (self.feed(2), self.TECH, [self.item("Gadget", "https://b.example/g")])],
                                sorter)
        self.assertEqual(made, [("technology", "Gadget")])

    def test_a_title_posted_on_an_earlier_run_isnt_posted_again(self):
        made, _ = self.check([(self.feed(1), self.NEWS, [self.item("Big News", "https://b.example/2"),
                                                         self.item("Other", "https://b.example/3")])],
                             recent={self.NEWS._id: {"big news"}})
        self.assertEqual(made, [("news", "Other")])

    def test_titles_are_looked_up_once_a_vault(self):
        with patch.object(feeds, "_recent_titles", return_value=set()) as recent:
            titles = feeds._VaultTitles()
            titles[1].add("a")
            self.assertEqual(titles[1], {"a"})
        recent.assert_called_once_with(1)


class TestRetry(TipprTestCase):
    """An item the model couldn't be asked about waits for the next check, SORT_TRIES times."""
    VAULT = SimpleNamespace(_id=1, name="news")

    def check(self, tries):
        item = dict(key="k", url="https://a.example/", feed_url="https://a.example/",
                    title="Story", tries=tries)
        sorter = SimpleNamespace(wants=lambda f: True, others=lambda f, v: [],
                                 choose=lambda f, v, i: decision)
        decision = SimpleNamespace(vault=self.VAULT, mark_nsfw=False, retry=True, outcomes=[])
        decision.finish = lambda outcome=None, link=None: decision.outcomes.append(outcome)
        with patch.object(feeds, "_collect", return_value=(self.VAULT, None, [item], "T")), \
                patch.object(feeds, "_post", return_value=SimpleNamespace(_id=5)) as post, \
                patch.object(feeds, "_mark_seen") as seen, \
                patch.object(feeds, "_mark_waiting") as waiting, \
                patch.object(feeds, "update"), \
                patch.object(feeds, "_posted_in", return_value=set()), \
                patch.object(feeds, "_recent_titles", return_value=set()), \
                patch("r2.lib.feed_sorting.Sorter", return_value=sorter):
            feeds.check_feeds([dict(id=1, posted=0)])
        return post.called, seen.called, waiting.call_args, decision.outcomes

    def test_waits_then_goes_to_the_feeds_vault(self):
        posted, seen, waiting, outcomes = self.check(0)
        self.assertEqual((posted, seen, waiting[0][2], outcomes), (False, False, 1, ["retry"]))
        posted, seen, waiting, outcomes = self.check(feeds.SORT_TRIES - 1)
        self.assertEqual((posted, seen, waiting, outcomes), (True, True, None, [None]))

    def test_a_waiting_item_isnt_seen_and_keeps_its_tries(self):
        conn = SimpleNamespace(execute=lambda q: [("a", "https://a.example/", False, 0),
                                                  ("b", "https://b.example/", True, 2)])
        keys, urls, waiting = feeds._seen_keys(conn, 1)
        self.assertEqual((keys, urls, waiting), ({"a"}, {"https://a.example/"}, {"b": 2}))
