#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""Paywalled sources: the feed setting, the page detection, the (paywall)
tag, and a free copy of the story replacing or joining the paywalled
post."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup

from r2.lib import feed_list, feeds, media
from r2.tests import TipprTestCase


def page(head):
    return BeautifulSoup("<html><head>%s</head><body></body></html>" % head, "html.parser")


class TestPageDetection(TipprTestCase):
    def test_news_sites_markup(self):
        for head in (
                '<script type="application/ld+json">{"@type": "NewsArticle", '
                '"isAccessibleForFree": false}</script>',
                '<script type="application/ld+json">{"@graph": [{"@type": "WebPage"}, '
                '{"@type": "NewsArticle", "isAccessibleForFree": "False"}]}</script>',
                '<script type="application/ld+json">[{"hasPart": {"isAccessibleForFree": '
                '"false"}}]</script>',
                '<meta property="article:content_tier" content="locked">'):
            self.assertTrue(media.page_is_paywalled(page(head)), head)

    def test_free_and_metered_pages_arent(self):
        for head in (
                '<script type="application/ld+json">{"isAccessibleForFree": true}</script>',
                '<script type="application/ld+json">not json</script>',
                '<meta property="article:content_tier" content="metered">',
                ''):
            self.assertFalse(media.page_is_paywalled(page(head)), head)

    def test_noted_for_the_post(self):
        media._PAYWALLED.clear()
        media._note_paywall("https://a.example/x", page(
            '<meta property="article:content_tier" content="locked">'))
        self.assertTrue(media._PAYWALLED.pop("https://a.example/x"))


class TestFeedSetting(TipprTestCase):
    def test_a_line_and_a_csv_column(self):
        e, = feed_list.read_lines(["/v/news https://a.example/feed paywall"])
        self.assertTrue(e["paywall"])
        e, = feed_list.read_csv("vault,url,paywall\nnews,https://a.example/,yes\n")
        self.assertTrue(e["paywall"])
        self.assertNotIn("paywall", e["missing"])

    def test_export_has_it(self):
        text = feed_list.export([dict(
            id=1, url="https://a.example/", vault_id=1, vault_name="news",
            bot_name="news_bot", title_prefix=None, over_18=False, ai_content=None,
            enabled=True, interval_minutes=60, paywall=True)])
        e, = feed_list.read_csv(text)
        self.assertTrue(e["paywall"])

    def test_a_change_is_seen(self):
        values = feed_list._changes(
            dict(title_prefix=None, over_18=False, ai_content=None, enabled=True,
                 interval_minutes=60, paywall=False),
            dict(over_18=False, ai_label=None, paused=False, paywall=True),
            None, None, dict(sort_vaults=None, sort_mode=None, sort_none=None,
                             nsfw_check=None, ai_note=None))
        self.assertEqual(values, {"paywall": True})


class TestTag(TipprTestCase):
    def test_a_paywalled_feeds_posts_are_marked(self):
        link = MagicMock(over_18=False)
        with patch("r2.models.Link._submit", return_value=link), \
                patch("r2.lib.db.queries.new_link"), \
                patch("r2.lib.activity_counter.count"):
            feeds._post(dict(paywall=True), SimpleNamespace(name="news"), MagicMock(),
                        dict(title="Story", url="https://paper.example/s"))
        self.assertTrue(link.paywall)
        link._commit.assert_called()


class TestFreeCopy(TipprTestCase):
    ITEM = dict(title="Same story [free]", url="https://free.example/s")
    PLACES = [SimpleNamespace(_id=1)]

    def free_copy(self, feed=None, old=None, engaged=None):
        old = old or SimpleNamespace(_deleted=False, _spam=False, paywall=True,
                                     vault_id=1, _fullname="t3_old")
        with patch.object(feeds, "_posted_link", return_value=5), \
                patch("r2.models.Link._byID", return_value=old), \
                patch("r2.models.Vault._byID", return_value=SimpleNamespace()), \
                patch("r2.lib.post_cleanup.bot_ids", return_value=set()), \
                patch("r2.lib.post_cleanup._fails", return_value=engaged), \
                patch("r2.lib.post_cleanup.clean_up") as clean_up, \
                patch.object(feeds, "_comment_free_link") as comment:
            result = feeds._free_copy(feed or {}, MagicMock(), self.ITEM, "same story",
                                      self.PLACES)
        return result, clean_up, comment

    def test_replaces_a_paywalled_post_nobody_engaged_with(self):
        result, clean_up, comment = self.free_copy()
        self.assertEqual(result, "replaced")
        clean_up.assert_called_once()
        comment.assert_not_called()

    def test_leaves_the_free_link_on_one_people_are_talking_about(self):
        result, clean_up, comment = self.free_copy(engaged="has comments")
        self.assertEqual(result, "commented")
        clean_up.assert_not_called()
        comment.assert_called_once()

    def test_nothing_when_the_new_one_is_paywalled_too_or_the_old_one_is_free(self):
        self.assertIsNone(self.free_copy(feed=dict(paywall=True))[0])
        free = SimpleNamespace(_deleted=False, _spam=False, paywall=False, vault_id=1)
        self.assertIsNone(self.free_copy(old=free)[0])

    def test_the_comment_links_the_free_copy(self):
        link = SimpleNamespace(_fullname="t3_old")
        comment = MagicMock()
        with patch("r2.models.Comment._new", return_value=(comment, None)) as new, \
                patch("r2.lib.db.queries.new_comment"):
            feeds._comment_free_link(link, MagicMock(), self.ITEM)
        body = new.call_args[0][3]
        self.assertEqual(body, "Free to read: [Same story free](https://free.example/s)")
        self.assertFalse(comment.sendreplies)


class TestInTheFeedCheck(TipprTestCase):
    def check(self, free_copy, title="Same story told differently", posted_in=()):
        vault = SimpleNamespace(_id=1, name="news")
        item = dict(title=title, url="https://free.example/s", key="k",
                    feed_url="https://free.example/s")
        checker = SimpleNamespace(same=lambda feed, it, titles: "same story")
        with patch.object(feeds, "_collect", return_value=(vault, None, [item], "T")),                 patch.object(feeds, "_post", return_value=SimpleNamespace(_id=9)) as post,                 patch.object(feeds, "_mark_seen"), patch.object(feeds, "update"),                 patch.object(feeds, "_posted_in", return_value=set(posted_in)),                 patch.object(feeds, "_recent_titles", return_value={"same story"}),                 patch("r2.lib.feed_sorting.Sorter", return_value=SimpleNamespace(
                    wants=lambda f: False, others=lambda f, v: [])),                 patch("r2.lib.same_story.Checker", return_value=checker),                 patch.object(feeds, "_free_copy", return_value=free_copy) as asked:
            feeds.check_feeds([dict(id=1, posted=0)])
        return post.called, asked.called

    def test_in_other_words_posted_when_it_replaces(self):
        self.assertEqual(self.check("replaced"), (True, True))
        self.assertEqual(self.check("commented"), (False, True))
        self.assertEqual(self.check(None), (False, True))

    def test_the_same_title_from_another_page_too(self):
        # (syndicated stories often keep the title)
        self.assertEqual(self.check("replaced", title="Same story!"), (True, True))
        self.assertEqual(self.check("commented", title="Same story!"), (False, True))

    def test_the_same_address_again_is_just_a_duplicate(self):
        self.assertEqual(self.check("replaced", title="Same story", posted_in={1}),
                         (False, False))
