#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""/admin/feeds' import and export (r2.lib.feed_list)."""

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import feed_list, feeds
from r2.lib.db.thing import NotFound
from r2.models import Account, Vault
from r2.tests import TipprTestCase

VAULTS = {"news": 1, "technology": 2}


def vault_by_name(name):
    if name not in VAULTS:
        raise NotFound
    return SimpleNamespace(_id=VAULTS[name], name=name, ai_policy="any")


def feed(_id, url, vault="news", bot="news_bot", **kw):
    row = dict(id=_id, url=url, vault_id=VAULTS[vault], vault_name=vault,
               bot_name=bot, title_prefix=None, over_18=False, ai_content=None,
               enabled=True, interval_minutes=60)
    row.update(kw)
    return row


class TestReadAndExport(TipprTestCase):
    def read(self, *lines):
        return feed_list.read_lines(lines)

    def test_the_starter_list_format(self):
        e, = self.read("/v/news\t[BBC]\thttps://bbc.example/rss.xml\n")
        self.assertEqual((e["vault"], e["prefix"], e["url"]),
                         ("news", "[BBC]", "https://bbc.example/rss.xml"))
        self.assertFalse(e["over_18"] or e["paused"] or e["bot"] or e["every"])

    def test_vault_carries_down_and_comments_skip(self):
        entries = self.read("/v/news", "# https://no.example/",
                            "https://a.example/", "https://b.example/")
        self.assertEqual([e["vault"] for e in entries], ["news", "news"])
        self.assertIsNone(self.read("https://a.example/")[0]["vault"])

    def test_the_settings_on_a_line(self):
        e, = self.read("/v/news https://a.example/ nsfw ai:generated "
                       "bot:feed_bot every:30 paused")
        self.assertTrue(e["over_18"] and e["paused"])
        self.assertEqual((e["ai_label"], e["bot"], e["every"]),
                         ("generated", "feed_bot", 30))

    def test_a_prefix_isnt_read_as_settings(self):
        e, = self.read("/v/news\tprefix:nsfw /v/other paused\thttps://a.example/")
        self.assertEqual((e["prefix"], e["vault"]),
                         ("nsfw /v/other paused", "news"))
        self.assertFalse(e["over_18"] or e["paused"])



class TestCsv(TipprTestCase):
    def read(self, text):
        self.assertTrue(feed_list.is_csv(text))
        return feed_list.read_csv(text)

    def test_export_comes_back_the_same(self):
        original = feed(1, "https://a.example/x,y", title_prefix="=Blog: new",
                        over_18=True, ai_content="assisted", enabled=False,
                        bot="feed_bot", interval_minutes=90,
                        sort_vaults="technology, maps", sort_mode="act",
                        sort_none="skip", nsfw_check="advise",
                        feed_title="Blog", posted=3, last_error="timed out")
        text = feed_list.export([original])
        self.assertTrue(text.startswith(",".join(
            feed_list.CSV_COLUMNS + feed_list.INFO_COLUMNS)))
        e, = self.read(text)
        self.assertEqual(
            (e["vault"], e["url"], e["prefix"], e["over_18"], e["ai_label"],
             e["paused"], e["bot"], e["every"], e["sort"], e["sort_mode"],
             e["sort_none"], e["nsfw_check"], e["missing"], e["problem"]),
            ("news", "https://a.example/x,y", "=Blog: new", True, "assisted",
             True, "feed_bot", 90, ["technology", "maps"], "act", "skip",
             "advise", set(), None))

    def test_export_leaves_out_feeds_going_and_vaults_gone(self):
        text = feed_list.export([
            feed(1, "https://a.example/"),
            feed(2, "https://b.example/", removing="all"),
            dict(feed(3, "https://c.example/"), vault_name=""),
        ])
        self.assertEqual([e["url"] for e in self.read(text)],
                         ["https://a.example/"])

    def test_columns_left_out_are_missing(self):
        e, = self.read("﻿vault,url,sort_mode\r\n/v/news,https://a.example/,act\r\n")
        self.assertEqual((e["vault"], e["sort_mode"]), ("news", "act"))
        self.assertEqual(e["missing"], {"prefix", "over_18", "ai_label",
                                        "paused", "paywall", "sort",
                                        "sort_none", "nsfw_check", "ai_note"})

    def test_bad_values(self):
        for header, value in (("nsfw", "maybe"), ("sort_mode", "always"),
                              ("every", "hourly"), ("ai_label", "robot")):
            e, = self.read("vault,url,%s\nnews,https://a.example/,%s\n"
                           % (header, value))
            self.assertEqual(e["problem"], ("bad_value", header))

    def test_the_old_list_isnt_csv(self):
        self.assertFalse(feed_list.is_csv("/v/news https://a.example/\n"))
        self.assertFalse(feed_list.is_csv("# One feed per line\n/v/news x"))


class TestPlan(TipprTestCase):
    def setUp(self):
        for target, name, kw in ((Vault, "_by_name", dict(side_effect=vault_by_name)),
                                 (Account, "_by_name", dict(side_effect=NotFound))):
            p = patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)

    def actions(self, result):
        return [(r["action"], r["url"]) for r in result["rows"]]

    def test_adds_what_isnt_there(self):
        result = feed_list.plan(
            "/v/news https://a.example/\n/v/news https://b.example/ bot:other",
            "news_bot", [feed(1, "https://a.example")])
        self.assertEqual(self.actions(result), [("same", "https://a.example/"),
                                                ("add", "https://b.example/")])
        self.assertEqual(result["rows"][1]["bot"], "other")

    def test_a_feed_on_another_vault_is_another_feed(self):
        result = feed_list.plan("/v/technology https://a.example/", "b",
                                [feed(1, "https://a.example/")])
        self.assertEqual(result["counts"], {"add": 1})

    def test_a_repeated_line_adds_once(self):
        result = feed_list.plan("/v/news https://a.example/\n"
                                "/v/news https://a.example/", "b", [])
        self.assertEqual(result["counts"], {"add": 1, "same": 1})

    def test_problems(self):
        cases = (("https://a.example/", "no_vault"),
                 ("/v/nope https://a.example/", "no_such_vault"),
                 ("/v/news https://a.example/", "no_bot"),
                 ("/v/news https://a.example/ bot:b!d", "bad_bot"))
        for line, code in cases:
            row = feed_list.plan(line, "", [])["rows"][0]
            self.assertEqual((row["action"], row["problem"]), ("problem", code))

    def test_only_changes_when_asked(self):
        existing = [feed(1, "https://a.example/")]
        line = "/v/news [New] https://a.example/ nsfw paused every:120 bot:other"
        self.assertEqual(feed_list.plan(line, "b", existing)["counts"], {"same": 1})
        row = feed_list.plan(line, "b", existing, update=True)["rows"][0]
        self.assertEqual(row["action"], "change")
        self.assertEqual(row["values"], dict(
            title_prefix="[New]", over_18=True, enabled=False,
            interval_minutes=120))
        self.assertEqual(row["new_bot"], "other")

    def test_sorting(self):
        existing = [feed(1, "https://a.example/")]
        row = feed_list.plan("/v/news https://a.example/ sort:technology+news",
                             "b", existing, update=True)["rows"][0]
        # (its own vault is left out; advising and posting are the defaults)
        self.assertEqual(row["values"], dict(
            sort_vaults="technology", sort_mode="advise", sort_none="post"))
        sorted_feed = [feed(1, "https://a.example/", sort_vaults="technology",
                            sort_mode="act", sort_none="post")]
        row = feed_list.plan("/v/news https://a.example/", "b", sorted_feed,
                             update=True)["rows"][0]
        self.assertEqual(row["values"], dict(sort_vaults=None, sort_mode=None,
                                             sort_none=None))
        row = feed_list.plan("/v/news https://a.example/ sort:nope", "b",
                             existing, update=True)["rows"][0]
        self.assertEqual(row["problem"], "no_such_sort_vault")

    def test_a_line_not_naming_the_bot_or_interval_keeps_them(self):
        existing = [feed(1, "https://a.example/", bot="old_bot", interval_minutes=30)]
        result = feed_list.plan("/v/news https://a.example/", "b", existing,
                                update=True)
        self.assertEqual(result["counts"], {"same": 1})

    def test_removes_only_from_the_view(self):
        everything = [feed(1, "https://a.example/"), feed(2, "https://b.example/"),
                      feed(3, "https://c.example/", vault="technology")]
        result = feed_list.plan("/v/news https://a.example/", "b", everything,
                                remove_from=everything[:2])
        self.assertEqual(self.actions(result),
                         [("same", "https://a.example/"),
                          ("remove", "https://b.example/")])

    def test_nothing_removed_from_a_list_with_problems_or_nothing_in_it(self):
        everything = [feed(1, "https://a.example/")]
        for text in ("/v/typo https://a.example/", "just some words"):
            result = feed_list.plan(text, "b", everything, remove_from=everything)
            self.assertTrue(result["remove_blocked"], text)
            self.assertNotIn("remove", result["counts"])

    def test_a_feed_being_deleted_is_left_to_it(self):
        going = [feed(1, "https://a.example/", removing="all")]
        result = feed_list.plan("/v/news https://b.example/", "b", going,
                                remove_from=going)
        self.assertEqual(result["counts"], {"add": 1})

    def test_apply(self):
        existing = [feed(1, "https://a.example/"), feed(2, "https://b.example/")]
        planned = feed_list.plan(
            "/v/news [X] https://a.example/\n"
            "/v/technology https://c.example/ paused every:5 sort:news "
            "sort-mode:act",
            "bot_one", existing, update=True, remove_from=existing)
        with patch.object(feeds, "add") as add, \
                patch.object(feeds, "update") as update, \
                patch.object(feeds, "remove") as remove, \
                patch.object(feeds, "bot_account") as bot_account:
            feed_list.apply(planned)
        update.assert_called_once_with(1, title_prefix="[X]")
        remove.assert_called_once_with(2)
        bot_account.assert_called_once_with("bot_one")
        args, kw = add.call_args
        self.assertEqual(args[0], "https://c.example/")
        # (the interval is raised to the least allowed)
        self.assertEqual(args[3], feeds.MIN_INTERVAL_MINUTES)
        self.assertFalse(kw["enabled"])
        self.assertEqual((kw["sort_vaults"], kw["sort_mode"], kw["sort_none"]),
                         ("news", "act", "post"))

    def test_csv_changes_only_its_columns(self):
        existing = [feed(1, "https://a.example/", title_prefix="[A]",
                         over_18=True, sort_vaults="technology",
                         sort_mode="advise", sort_none="skip")]
        row = feed_list.plan("vault,url,sort_mode\nnews,https://a.example/,act\n",
                             "b", existing, update=True)["rows"][0]
        self.assertEqual(row["values"], dict(sort_mode="act"))

    def test_csv_blank_clears_what_can_be_empty(self):
        existing = [feed(1, "https://a.example/", title_prefix="[A]",
                         bot="old_bot", interval_minutes=30)]
        row = feed_list.plan("vault,url,title_prefix,bot,every\n"
                             "news,https://a.example/,,,\n",
                             "b", existing, update=True)["rows"][0]
        self.assertEqual(row["values"], dict(title_prefix=None))
        self.assertIsNone(row["new_bot"])

    def test_csv_adds_with_defaults_for_what_it_leaves_out(self):
        row = feed_list.plan("vault,url\nnews,https://new.example/\n",
                             "news_bot", [])["rows"][0]
        self.assertEqual((row["action"], row["bot"], row["over_18"],
                          row["paused"], row["sorting"]["sort_vaults"]),
                         ("add", "news_bot", False, False, None))

    def test_csv_problem_names_its_column(self):
        row = feed_list.plan("vault,url,paused\nnews,https://a.example/,sometimes\n",
                             "b", [])["rows"][0]
        self.assertEqual((row["action"], row["problem"], row["column"]),
                         ("problem", "bad_value", "paused"))

    def test_note_from_csv_and_kept_by_a_list_of_lines(self):
        existing = [feed(1, "https://a.example/", ai_note="Meat never goes to plantbased.")]
        row = feed_list.plan('vault,url,ai_note\nnews,https://a.example/,"=No ads"\n',
                             "b", existing, update=True)["rows"][0]
        self.assertEqual(row["values"], dict(ai_note="=No ads"))
        row = feed_list.plan("/v/news https://a.example/", "b", existing,
                             update=True)["rows"][0]
        self.assertNotIn("ai_note", row["values"])
