# The contents of this file are subject to the Common Public Attribution
# License Version 1.0 (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# https://github.com/TechIdiots-LLC/tippr/blob/master/LICENSE.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is Tippr.
#
# The Initial Developer of the Original Code is TechIdiots LLC.
# Copyright (c) 2026 TechIdiots LLC. All Rights Reserved.
###############################################################################
"""Lists of feeds: /admin/feeds' import and export, and
scripts/import_feeds.py.

The export is a CSV, as /admin/vaults' (r2.lib.vault_list): a header row
naming CSV_COLUMNS, yes and no for what's on or off, and INFO_COLUMNS to
read, which an import ignores. Importing one, a column left out isn't
touched, so a file can be just vault,url,sort_mode; a blank cell clears a
setting that can be empty (the prefix, the AI label, the other vaults) and
leaves alone one a feed always has (the bot and the interval).

The older form, read by read_lines() for imports and the starter list, is
a list of lines. Each line has a vault (/v/name), a feed address and, if you like, a [prefix]
for the posts' titles, separated by tabs, commas or spaces, and any of:
nsfw, ai:human, ai:assisted, ai:generated, bot:name, every:minutes, paused,
and for a language model's checks (r2.lib.feed_sorting), sort:vault+vault,
sort-mode:act, sort-none:skip and nsfw-check:advise or nsfw-check:act. A
prefix that isn't in square brackets is a tab-separated prefix:text. A line
without a vault uses the vault of the line above, anything else on a line
is ignored, and lines starting with # are skipped.

A list is matched to the feeds by vault and address. plan() works out what
a list would do and changes nothing; apply() does it. Importing doesn't
fetch the feeds, so a long list fits in a request: an address that isn't a
feed shows on /admin/feeds as an error at its first check.
"""

import csv
import io
import re

from r2.lib import ai_content

URL_RE = re.compile(r"https?://[^\s|<>\"',]+")
WHOLE_URL_RE = re.compile(r"https?://\S+$")
VALID_URL_RE = re.compile(r"https?://[^\s/]+")
VAULT_RE = re.compile(r"(?:^|[\s|,;])/?v/([A-Za-z0-9_]{2,21})\b")
PREFIX_RE = re.compile(r"(\[[^\[\]\t|]{1,38}\])")
PREFIX_FIELD_RE = re.compile(r"(?:^|\t)prefix:([^\t]+)(?=\t|$)")
NSFW_RE = re.compile(r"(?:^|[\s|,;])nsfw(?=$|[\s|,;])", re.I)
AI_RE = re.compile(r"(?:^|[\s|,;])ai[:=](%s)(?=$|[\s|,;])"
                   % "|".join(ai_content.LABELS), re.I)
BOT_RE = re.compile(r"(?:^|[\s|,;])bot[:=](\S+)", re.I)
EVERY_RE = re.compile(r"(?:^|[\s|,;])every[:=](\d{1,6})(?=$|[\s|,;])", re.I)
PAUSED_RE = re.compile(r"(?:^|[\s|,;])paused(?=$|[\s|,;])", re.I)
# the source puts its articles behind a paywall (r2.lib.feeds)
PAYWALL_RE = re.compile(r"(?:^|[\s|,;])paywall(?=$|[\s|,;])", re.I)
# sorting with a language model (r2.lib.feed_sorting): sort:a+b
SORT_RE = re.compile(r"(?:^|[\s|,;])sort[:=]([A-Za-z0-9_+]+)", re.I)
SORT_MODE_RE = re.compile(
    r"(?:^|[\s|,;])sort-mode[:=](advise|act)(?=$|[\s|,;])", re.I)
SORT_NONE_RE = re.compile(
    r"(?:^|[\s|,;])sort-none[:=](post|skip)(?=$|[\s|,;])", re.I)
NSFW_CHECK_RE = re.compile(
    r"(?:^|[\s|,;])nsfw-check[:=](advise|act)(?=$|[\s|,;])", re.I)

MAX_PREFIX = 40
MAX_NOTE = 500
MAX_URL = 2000
MAX_INTERVAL_MINUTES = 10080


def _address(line):
    """(the line's feed address, the text to take out of the line); a
    tab-separated field that's all address is taken whole, so an address
    with a comma in it comes back from an export as it went."""
    for field in line.split("\t"):
        if WHOLE_URL_RE.match(field.strip()):
            return field.strip(), field
    found = URL_RE.search(line)
    if found:
        return found.group(0).rstrip(".;)"), found.group(0)
    return None, None


def read_lines(lines):
    """Each line with a feed address on it, as a dict: number, vault (None
    with no vault on or above it), url, prefix, over_18, ai_label, bot,
    every and paused."""
    entries, vault = [], None
    for number, line in enumerate(lines, 1):
        line = line.rstrip("\r\n")
        if line.lstrip().startswith("#"):
            continue
        # what's free text comes out first, so it isn't read as the rest
        prefix = None
        field = PREFIX_FIELD_RE.search(line)
        if field:
            prefix = field.group(1).strip()
            line = line[:field.start()] + line[field.end():]
        url, text = _address(line)
        rest = line.replace(text, " ") if url else line
        if not prefix:
            bracketed = PREFIX_RE.search(rest)
            if bracketed:
                prefix = bracketed.group(1)
                rest = rest.replace(prefix, " ")
        vault_match = VAULT_RE.search(" " + rest)
        if vault_match:
            vault = vault_match.group(1)
        if not url:
            continue
        ai_label = AI_RE.search(rest)
        bot = BOT_RE.search(rest)
        every = EVERY_RE.search(rest)
        sort = SORT_RE.search(rest)
        sort_mode = SORT_MODE_RE.search(rest)
        sort_none = SORT_NONE_RE.search(rest)
        nsfw_check = NSFW_CHECK_RE.search(rest)
        entries.append(dict(
            number=number, vault=vault, url=url, prefix=prefix,
            over_18=bool(NSFW_RE.search(rest)),
            ai_label=ai_label.group(1).lower() if ai_label else None,
            bot=bot.group(1) if bot else None,
            every=int(every.group(1)) if every else None,
            paused=bool(PAUSED_RE.search(rest)),
            paywall=bool(PAYWALL_RE.search(rest)),
            sort=[n for n in sort.group(1).split("+") if n] if sort else [],
            sort_mode=sort_mode.group(1).lower() if sort_mode else None,
            sort_none=sort_none.group(1).lower() if sort_none else None,
            nsfw_check=nsfw_check.group(1).lower() if nsfw_check else None,
            # (a list of lines has no note: an import keeps the feed's)
            ai_note=None, missing={"ai_note"}))
    return entries


CSV_COLUMNS = ("vault", "url", "title_prefix", "bot", "every", "nsfw",
               "ai_label", "paused", "sort_vaults", "sort_mode", "sort_none",
               "nsfw_check", "ai_note", "paywall")
# in the export to read; an import ignores them
INFO_COLUMNS = ("feed_title", "posted", "last_checked", "last_error")
# an entry's setting: the column it's read from
_SETTING_COLUMNS = {
    "prefix": "title_prefix", "over_18": "nsfw", "ai_label": "ai_label",
    "paused": "paused", "paywall": "paywall", "sort": "sort_vaults",
    "sort_mode": "sort_mode",
    "sort_none": "sort_none", "nsfw_check": "nsfw_check",
    "ai_note": "ai_note"}
CHOICES = {"ai_label": ai_content.LABELS, "sort_mode": ("advise", "act"),
           "sort_none": ("post", "skip"), "nsfw_check": ("advise", "act")}


def _yes_no(value):
    return "yes" if value else "no"


def export(feeds):
    """The feeds as a CSV to import (CSV_COLUMNS, then INFO_COLUMNS).
    Feeds being deleted, or whose vault has gone, aren't in it."""
    from r2.lib.vault_list import _safe
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS + INFO_COLUMNS)
    for feed in feeds:
        if feed.get("removing") or not feed["vault_name"]:
            continue
        checked = feed.get("last_checked")
        writer.writerow([
            feed["vault_name"], feed["url"], _safe(feed["title_prefix"] or ""),
            feed["bot_name"] or "", feed["interval_minutes"],
            _yes_no(feed["over_18"]), feed["ai_content"] or "",
            _yes_no(not feed["enabled"]), feed.get("sort_vaults") or "",
            feed.get("sort_mode") or "", feed.get("sort_none") or "",
            feed.get("nsfw_check") or "", _safe(feed.get("ai_note") or ""),
            _yes_no(feed.get("paywall")), _safe(feed.get("feed_title") or ""), feed.get("posted") or 0,
            checked.strftime("%Y-%m-%d %H:%M") if checked else "",
            _safe(feed.get("last_error") or "")])
    return out.getvalue()


def is_csv(text):
    """Whether text is a CSV (a header naming vault and url), not a list
    of lines."""
    first = text.lstrip("﻿").split("\n", 1)[0].strip().lower()
    delimiter = max((",", ";", "\t"), key=first.count)
    return {"vault", "url"} <= {c.strip() for c in first.split(delimiter)}


def read_csv(text):
    """Each row of a CSV as read_lines' entries are, with missing: the
    settings whose columns the file leaves out (plan() keeps the feed's),
    and problem: (code, column) for a cell tippr can't use."""
    from r2.lib.feed_sorting import vault_names
    from r2.lib.vault_list import NO, YES, _cell
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    delimiter = max((",", ";", "\t"), key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = [h.strip().lower() for h in next(reader, [])]
    entries = []
    for number, cells in enumerate(reader, 2):
        if not any(c.strip() for c in cells):
            continue
        row = {h: _cell(c) for h, c in zip(header, cells)}
        entry = dict(
            number=number, problem=None,
            vault=re.sub(r"^/?v/", "", row.get("vault", "")) or None,
            url=row.get("url") or None, bot=row.get("bot") or None,
            every=None, prefix=row.get("title_prefix") or None,
            over_18=False, ai_label=None, paused=False, paywall=False,
            sort=vault_names(row.get("sort_vaults")),
            sort_mode=None, sort_none=None, nsfw_check=None,
            ai_note=row.get("ai_note") or None,
            missing={setting for setting, column in _SETTING_COLUMNS.items()
                     if column not in header})
        if row.get("every"):
            if row["every"].isdigit():
                entry["every"] = int(row["every"])
            else:
                entry["problem"] = ("bad_value", "every")
        for setting, column in (("over_18", "nsfw"), ("paused", "paused"),
                                ("paywall", "paywall")):
            value = row.get(column, "").lower()
            if value and value not in YES + NO:
                entry["problem"] = ("bad_value", column)
            entry[setting] = value in YES
        for column, choices in CHOICES.items():
            value = row.get(column, "").lower()
            if value in ("none", "off"):
                value = ""
            if value and value not in choices:
                entry["problem"] = ("bad_value", column)
            entry[column] = value or None
        entries.append(entry)
    return entries


def _fill(entry, feed):
    """The settings a CSV leaves out, as the feed has them (or a new
    feed's)."""
    from r2.lib.feed_sorting import vault_names
    have = feed or {}
    current = dict(
        prefix=have.get("title_prefix"), over_18=bool(have.get("over_18")),
        ai_label=have.get("ai_content"),
        paused=bool(feed) and not have.get("enabled"),
        paywall=bool(have.get("paywall")),
        sort=vault_names(have.get("sort_vaults")),
        sort_mode=have.get("sort_mode"), sort_none=have.get("sort_none"),
        nsfw_check=have.get("nsfw_check"), ai_note=have.get("ai_note"))
    for setting in entry.get("missing") or ():
        entry[setting] = current[setting]


def _key(vault_id, url):
    return (vault_id, url.rstrip("/").lower())


class _Lookups:
    """Vaults and bots by name, each looked up once in a list."""
    def __init__(self):
        self.vaults, self.bots = {}, {}

    def vault(self, name):
        from r2.lib.db.thing import NotFound
        from r2.models import Vault
        if name not in self.vaults:
            try:
                vault = Vault._by_name(name)
            except NotFound:
                vault = None
            # (/v/all and the like are no place to post)
            self.vaults[name] = vault if getattr(vault, "_id", None) else None
        return self.vaults[name]

    def bot_problem(self, name):
        """Why this name can't post feeds, or None (one that doesn't exist
        yet is made)."""
        from r2.lib.db.thing import NotFound
        from r2.lib.validator import chkuser
        from r2.models import Account
        if name not in self.bots:
            problem = None
            if not name:
                problem = "no_bot"
            elif not chkuser(name):
                problem = "bad_bot"
            else:
                try:
                    account = Account._by_name(name, allow_deleted=True)
                    if account._banned or account._deleted:
                        problem = "bot_suspended"
                except NotFound:
                    pass
            self.bots[name] = problem
        return self.bots[name]


def _changes(feed, entry, prefix, interval, sorting):
    """The settings that differ between a feed and its line, with the line's
    values. Whether it's paused, and its prefix, labels and sorting, are as
    the line has them; the interval only changes if the line names it (the bot is
    plan()'s, as it's an account to look up)."""
    values = {}
    if (feed["title_prefix"] or None) != prefix:
        values["title_prefix"] = prefix
    if bool(feed["over_18"]) != entry["over_18"]:
        values["over_18"] = entry["over_18"]
    if (feed["ai_content"] or None) != entry["ai_label"]:
        values["ai_content"] = entry["ai_label"]
    if bool(feed.get("paywall")) != bool(entry.get("paywall")):
        values["paywall"] = bool(entry.get("paywall"))
    if bool(feed["enabled"]) == entry["paused"]:
        values["enabled"] = not entry["paused"]
    if interval and interval != feed["interval_minutes"]:
        values["interval_minutes"] = interval
    for name in ("sort_vaults", "sort_mode", "sort_none", "nsfw_check",
                 "ai_note"):
        if (feed.get(name) or None) != sorting[name]:
            values[name] = sorting[name]
    return values


def _sorting(entry, vault, lookups):
    """(the feed's sort_vaults, sort_mode, sort_none and nsfw_check as the
    line has them, or a problem's code)."""
    sorting, code = _sort_vaults(entry, vault, lookups)
    if sorting is not None:
        sorting["nsfw_check"] = entry["nsfw_check"]
        sorting["ai_note"] = (entry["ai_note"] or "").strip()[:MAX_NOTE] or None
    return sorting, code


def _sort_vaults(entry, vault, lookups):
    names = []
    for name in entry["sort"]:
        other = lookups.vault(name)
        if not other:
            return None, "no_such_sort_vault"
        if (entry["ai_label"] and entry["ai_label"] not in
                ai_content.allowed_labels(other.ai_policy)):
            return None, "sort_ai_label"
        if other._id != vault._id and other.name not in names:
            names.append(other.name)
    if not names:
        return dict(sort_vaults=None, sort_mode=None, sort_none=None), None
    return dict(sort_vaults=", ".join(names),
                sort_mode=entry["sort_mode"] or "advise",
                sort_none=entry["sort_none"] or "post"), None


def plan(text, default_bot, everything, update=False, remove_from=()):
    """What a list would do, changing nothing: a dict with rows, in the
    order they'd happen, each with action ("add", "change", "same", "remove"
    or "problem"), number (the line), vault and url; counts of the actions;
    and remove_blocked, when feeds weren't going to be removed because the
    list has problems or no feeds in it.

    everything: the feeds, with vault_name and bot_name. update: change the
    feeds already there to match their lines. remove_from: the feeds to
    remove from if they aren't in the list."""
    from r2.lib import feeds
    default_bot = (default_bot or "").strip()
    lookups = _Lookups()
    existing = {_key(f["vault_id"], f["url"]): f for f in everything}
    rows, listed, planned = [], set(), set()

    def problem(row, code):
        row.update(action="problem", problem=code)
        rows.append(row)

    entries = (read_csv(text) if is_csv(text)
               else read_lines(text.splitlines()))
    for entry in entries:
        row = dict(entry, action=None, changes=[])
        if entry.get("problem"):
            row["column"] = entry["problem"][1]
            problem(row, entry["problem"][0])
            continue
        if not entry["vault"]:
            problem(row, "no_vault")
            continue
        if (not entry["url"] or not VALID_URL_RE.match(entry["url"])
                or len(entry["url"]) > MAX_URL):
            problem(row, "bad_address")
            continue
        vault = lookups.vault(entry["vault"])
        if not vault:
            problem(row, "no_such_vault")
            continue
        row["vault"] = vault.name
        key = _key(vault._id, entry["url"])
        feed = existing.get(key)
        if feed:
            listed.add(feed["id"])
        if key in planned or (feed and (not update or feed.get("removing"))):
            planned.add(key)
            row["action"] = "same"
            rows.append(row)
            continue
        planned.add(key)
        _fill(entry, feed)
        row.update({k: entry[k] for k in _SETTING_COLUMNS})
        prefix = (entry["prefix"] or "").strip()[:MAX_PREFIX] or None
        interval = (max(feeds.MIN_INTERVAL_MINUTES,
                        min(MAX_INTERVAL_MINUTES, entry["every"]))
                    if entry["every"] else None)
        row.update(prefix=prefix, interval=interval, vault_obj=vault)
        if (entry["ai_label"] and entry["ai_label"] not in
                ai_content.allowed_labels(vault.ai_policy)):
            problem(row, "ai_label")
            continue
        sorting, code = _sorting(entry, vault, lookups)
        if code:
            problem(row, code)
            continue
        row["sorting"] = sorting
        if feed:
            row["feed"] = feed
            row["values"] = _changes(feed, entry, prefix, interval, sorting)
            row["changes"] = list(row["values"])
            row["new_bot"] = None
            if entry["bot"] and entry["bot"].lower() != feed["bot_name"].lower():
                row["new_bot"] = entry["bot"]
                row["changes"].append("bot")
                if lookups.bot_problem(row["new_bot"]):
                    problem(row, lookups.bot_problem(row["new_bot"]))
                    continue
            row["action"] = "change" if row["changes"] else "same"
        else:
            row["bot"] = entry["bot"] or default_bot
            if lookups.bot_problem(row["bot"]):
                problem(row, lookups.bot_problem(row["bot"]))
                continue
            row["action"] = "add"
        rows.append(row)

    # a mistyped vault would otherwise delete the feeds it was meant to keep
    remove_blocked = bool(remove_from) and (
        not entries or any(r["action"] == "problem" for r in rows))
    if not remove_blocked:
        for feed in remove_from:
            if feed["id"] not in listed and not feed.get("removing"):
                rows.append(dict(action="remove", number=None, feed=feed,
                                 vault=feed["vault_name"], url=feed["url"],
                                 changes=[]))
    counts = {}
    for row in rows:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
    return dict(rows=rows, counts=counts, remove_blocked=remove_blocked)


def apply(planned):
    """Do what plan() worked out. Removed feeds' posts stay."""
    from r2.lib import feeds
    for row in planned["rows"]:
        if row["action"] == "add":
            feeds.add(row["url"], row["vault_obj"],
                      feeds.bot_account(row["bot"]),
                      row["interval"] or feeds.DEFAULT_INTERVAL_MINUTES,
                      row["prefix"], over_18=row["over_18"],
                      ai_content=row["ai_label"],
                      enabled=not row["paused"],
                      paywall=bool(row.get("paywall")), **row["sorting"])
        elif row["action"] == "change":
            values = dict(row["values"])
            if row["new_bot"]:
                values["account_id"] = feeds.bot_account(row["new_bot"])._id
            feeds.update(row["feed"]["id"], **values)
        elif row["action"] == "remove":
            feeds.remove(row["feed"]["id"])
