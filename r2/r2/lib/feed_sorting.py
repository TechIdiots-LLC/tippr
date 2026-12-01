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
"""Sorting a feed's items into vaults with a language model (r2.lib.llm's
"feed_vaults" task).

A feed with other vaults (sort_vaults) has the model pick, for each new
item, its own vault, one of the others or none. sort_mode says what's done
with the pick:

- "advise": the item goes to the feed's vault as always; the pick is only
  kept in the log (/admin/llm), to judge the model by.
- "act": the item goes to the vault the model picked. When none fits it
  goes to the feed's vault, or with sort_none "skip" isn't posted.

A pick the feed's AI label isn't accepted in, a failed call, or the task
being off, all leave the item in the feed's vault. After the server fails
to answer, the rest of the run doesn't ask it again.
"""

import re

from r2.lib import ai_content, llm

TASK = "feed_vaults"
MODES = ("advise", "act")
NONE_CHOICES = ("post", "skip")
NONE = "none"
MAX_VAULTS = 20
MAX_DESCRIPTION = 300

SYSTEM = (
    "You sort items from a news or blog feed into the communities, called "
    "vaults, of a link-sharing site. Read the item and pick the one vault "
    "from the list whose topic it fits best. Pick a vault only if the item "
    "is clearly on its topic; if it fits none of them, answer \"none\". "
    "When it fits the feed's own vault as well as another, pick the feed's "
    "own vault. Give a short reason first, then the vault's name exactly "
    "as listed.")

_NAME_RE = re.compile(r"[A-Za-z0-9_]{2,21}")


def vault_names(text):
    """The vault names in text ("a, /v/b c"), each once, in order."""
    names, seen = [], set()
    for word in re.split(r"[\s,;]+", text or ""):
        word = word.strip().removeprefix("/").removeprefix("v/")
        if _NAME_RE.fullmatch(word) and word.lower() not in seen:
            seen.add(word.lower())
            names.append(word)
    return names[:MAX_VAULTS]


def _one_line(text, limit):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def describe(vault):
    """A vault as a line of the prompt: its name, title and description."""
    about = _one_line(getattr(vault, "public_description", "") or
                      getattr(vault, "description", "") or "",
                      MAX_DESCRIPTION)
    title = _one_line(getattr(vault, "title", "") or "", 100)
    line = "- %s" % vault.name
    if title and title.lower() != vault.name.lower():
        line += ": %s" % title
    if about:
        line += (". " if title else ": ") + about
    return line


def messages(feed_title, item, own, others):
    """The chat messages asking where item goes: own (the feed's vault)
    first, then others."""
    from urllib.parse import urlparse
    lines = ["Vaults:"] + [describe(v) for v in [own] + others]
    lines += ["", "The feed's own vault: %s" % own.name, "", "Item:"]
    if feed_title:
        lines.append("Feed: %s" % _one_line(feed_title, 200))
    lines.append("Title: %s" % item["title"])
    if item.get("categories"):
        lines.append("Categories: %s" % ", ".join(item["categories"]))
    if item.get("summary"):
        lines.append("Summary: %s" % item["summary"])
    host = urlparse(item["url"]).hostname
    if host:
        lines.append("Link: %s" % host.removeprefix("www."))
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "\n".join(lines)}]


def schema(names):
    return {"type": "object",
            "properties": {
                "reason": {"type": "string"},
                "vault": {"type": "string", "enum": list(names) + [NONE]}},
            "required": ["reason", "vault"]}


class Decision:
    """Where an item goes (vault, or None: not posted), what's noted in the
    log (outcome, note) and the call it came from."""
    def __init__(self, vault, outcome=None, note=None, call_id=None):
        self.vault, self.outcome = vault, outcome
        self.note, self.call_id = note, call_id

    def finish(self, outcome=None, link=None):
        if self.call_id:
            llm.finish(self.call_id, outcome or self.outcome, self.note,
                       link._id if link is not None else None)


def decide(feed, own, others, answer, call_id=None):
    """The Decision for the model's answer ({"vault", "reason"})."""
    picked = answer["vault"]
    by_name = {v.name: v for v in others}
    reason = _one_line(answer.get("reason"), 300)
    said = ("none fits" if picked == NONE else "/v/%s" % picked)
    note = "the model said %s: %s" % (said, reason) if reason else \
        "the model said %s" % said
    if picked == own.name:
        return Decision(own, "same", note, call_id)
    if (feed.get("sort_mode") or "advise") != "act":
        return Decision(own, "advised", note, call_id)
    if picked not in by_name:
        if feed.get("sort_none") == "skip":
            return Decision(None, "skipped", note, call_id)
        return Decision(own, "kept", note, call_id)
    target = by_name[picked]
    label = feed.get("ai_content")
    if label and label not in ai_content.allowed_labels(target.ai_policy):
        return Decision(own, "kept", note + " (/v/%s doesn't accept the "
                        "feed's AI label)" % target.name, call_id)
    return Decision(target, "moved", note, call_id)


class Sorter:
    """Picks vaults for one run of feeds (feeds.check_feeds)."""
    def __init__(self):
        self.down = None
        self._on = None
        self._vaults = {}

    def wants(self, feed):
        if not feed.get("sort_vaults"):
            return False
        if self._on is None:
            self._on = llm.enabled(TASK)
        return self._on

    def _vault(self, name):
        from r2.lib.db.thing import NotFound
        from r2.models import Vault
        key = name.lower()
        if key not in self._vaults:
            try:
                vault = Vault._by_name(name)
            except NotFound:
                vault = None
            ok = (getattr(vault, "_id", None) and not vault._spam
                  and not getattr(vault, "_deleted", False))
            self._vaults[key] = vault if ok else None
        return self._vaults[key]

    def others(self, feed, own):
        found = []
        for name in vault_names(feed.get("sort_vaults")):
            vault = self._vault(name)
            if vault and vault._id not in {own._id} | {v._id for v in found}:
                found.append(vault)
        return found

    def choose(self, feed, own, item):
        others = self.others(feed, own)
        if not others or self.down:
            return Decision(own)
        try:
            answer, call_id = llm.ask(
                TASK, messages(feed.get("feed_title"), item, own, others),
                schema([own.name] + [v.name for v in others]),
                ref="feed:%d" % feed["id"], subject=item["title"])
        except llm.LLMError as e:
            if isinstance(e, llm.LLMUnreachable):
                self.down = str(e)
            return Decision(own, "error", str(e), getattr(e, "call_id", None))
        return decide(feed, own, others, answer, call_id)
