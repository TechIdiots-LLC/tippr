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
"""Checking a feed's items with a language model before they're posted
(r2.lib.llm's "feed_vaults" task): which vault each goes to, and whether
it's NSFW. One call an item does both.

A feed with other vaults (sort_vaults) has the model pick, for each new
item, its own vault, one of the others or none. sort_mode says what's done
with the pick:

- "advise": the item goes to the feed's vault as always; the pick is only
  kept in the log (/admin/llm), to judge the model by.
- "act": the item goes to the vault the model picked. When none fits it
  goes to the feed's vault, or with sort_none "skip" isn't posted.

A feed with nsfw_check has the model say whether each item is NSFW:
"advise" only logs it, "act" marks the post NSFW. (A feed marking every
post NSFW has nothing to check.) The model reads the item's words, not its
pictures.

A pick the feed's AI label isn't accepted in, a failed call, or the task
being off, all leave the item in the feed's vault, posted as the feed's
own settings say. After the server fails to answer, the rest of the run
doesn't ask it again.
"""

import re

from r2.lib import ai_content, llm

TASK = "feed_vaults"
MODES = ("advise", "act")
NONE_CHOICES = ("post", "skip")
NONE = "none"
MAX_VAULTS = 20
MAX_DESCRIPTION = 300

INTRO = ("You check items from a news or blog feed before a link-sharing "
         "site posts them.")
SORT_PROMPT = (
    "Sort the item into the communities, called vaults: pick the one vault "
    "from the list whose topic it fits best. A vault's description can say "
    "which items belong there instead of in their topic's vault; follow it. "
    "Pick a vault only if the item is clearly on its topic; if it fits none "
    "of them, answer \"none\". Only when the item fits the feed's own vault "
    "and another equally well, pick the feed's own vault. Give the vault's "
    "name exactly as listed.")
NSFW_PROMPT = (
    "Say whether the item is NSFW (not safe for work): it shows or "
    "describes nudity or sex, or graphic gore. An item that is only about "
    "such a subject, like news about a law or a health story, isn't NSFW. "
    "You see only its words, so judge by what they say it contains.")
NOTE_PROMPT = ("The site's admins may add a note about the feed; follow it, "
               "as it knows the feed better than its items show.")
REASON_PROMPT = "Give a short reason first."
MAX_NOTE = 500

_NAME_RE = re.compile(r"[A-Za-z0-9_]{2,21}")


def vault_names(text):
    """The vault names in text ("a, /v/b c+d"), each once, in order."""
    names, seen = [], set()
    for word in re.split(r"[\s,;+]+", text or ""):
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
    if title.lower() == vault.name.lower():
        title = ""
    line = "- %s" % vault.name
    if title:
        line += ": %s" % title
    if about:
        line += (". " if title else ": ") + about
    return line


def checks_nsfw(feed):
    return (feed.get("nsfw_check") in MODES) and not feed.get("over_18")


def note_lines(note):
    """The site's note about a feed, as lines of the prompt."""
    note = _one_line(note, MAX_NOTE)
    return ["Note from the site's admins about this feed: %s" % note, ""] \
        if note else []


def messages(feed_title, item, own, others, nsfw=False, note=None):
    """The chat messages asking about item: where it goes, if there are
    others besides own (the feed's vault), and whether it's NSFW; note:
    the site's own guidance about the feed (feeds.ai_note)."""
    from urllib.parse import urlparse
    system = [INTRO]
    lines = []
    if others:
        system.append(SORT_PROMPT)
        lines += ["Vaults:"] + [describe(v) for v in [own] + others]
        lines += ["", "The feed's own vault: %s" % own.name, ""]
    if nsfw:
        system.append(NSFW_PROMPT)
    if note:
        system.append(NOTE_PROMPT)
        lines += note_lines(note)
    system.append(REASON_PROMPT)
    lines.append("Item:")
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
    return [{"role": "system", "content": " ".join(system)},
            {"role": "user", "content": "\n".join(lines)}]


def schema(names, nsfw=False):
    """The answer's shape: a reason, the vault if there are names to pick
    from, and nsfw if asked."""
    properties = {"reason": {"type": "string"}}
    required = ["reason"]
    if names:
        properties["vault"] = {"type": "string",
                               "enum": list(names) + [NONE]}
        required.append("vault")
    if nsfw:
        properties["nsfw"] = {"type": "boolean"}
        required.append("nsfw")
    return {"type": "object", "properties": properties, "required": required}


class Decision:
    """Where an item goes (vault, or None: not posted), whether to mark it
    NSFW, what's noted in the log (outcome, note, flags), the call it came
    from, and retry: the model couldn't answer, so ask again later."""
    def __init__(self, vault, outcome=None, note=None, call_id=None):
        self.vault, self.outcome = vault, outcome
        self.note, self.call_id = note, call_id
        self.mark_nsfw = False
        self.flags = None
        self.retry = False

    def finish(self, outcome=None, link=None):
        if self.call_id:
            llm.finish(self.call_id, outcome or self.outcome, self.note,
                       link._id if link is not None else None, self.flags)


def _sort(feed, own, others, answer, reason, call_id):
    picked = answer["vault"]
    by_name = {v.name: v for v in others}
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


def decide(feed, own, others, answer, call_id=None):
    """The Decision for the model's answer ({"reason", and "vault" and/or
    "nsfw"})."""
    reason = _one_line(answer.get("reason"), 300)
    if others:
        decision = _sort(feed, own, others, answer, reason, call_id)
    else:
        decision = Decision(own, None, reason, call_id)
    if not checks_nsfw(feed):
        return decision
    nsfw = bool(answer.get("nsfw"))
    act = feed.get("nsfw_check") == "act"
    if nsfw:
        decision.mark_nsfw = act
        decision.flags = "nsfw marked" if act else "nsfw"
    if not others:
        decision.outcome = ("not_nsfw" if not nsfw else
                            "nsfw_marked" if act else "nsfw_advised")
    elif nsfw:
        decision.note += "; NSFW" + (", marked" if act else "")
    return decision


class Sorter:
    """Checks items for one run of feeds (feeds.check_feeds)."""
    def __init__(self):
        self.down = None
        self._on = None
        self._vaults = {}

    def wants(self, feed):
        if not (feed.get("sort_vaults") or checks_nsfw(feed)):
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
        nsfw = checks_nsfw(feed)
        if not (others or nsfw):
            return Decision(own)
        if self.down:
            decision = Decision(own, "error", self.down)
            decision.retry = True
            return decision
        names = [own.name] + [v.name for v in others] if others else []
        try:
            answer, call_id = llm.ask(
                TASK, messages(feed.get("feed_title"), item, own, others,
                               nsfw, feed.get("ai_note")),
                schema(names, nsfw),
                ref="feed:%d" % feed["id"], subject=item["title"])
        except llm.LLMError as e:
            if isinstance(e, llm.LLMUnreachable):
                self.down = str(e)
            decision = Decision(own, "error", str(e),
                                getattr(e, "call_id", None))
            decision.retry = True
            return decision
        return decide(feed, own, others, answer, call_id)
