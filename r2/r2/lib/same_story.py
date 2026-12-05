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
"""The same story from another feed, in other words (r2.lib.llm's
"same_story" task).

The feeds catch the same address and the same title (r2.lib.feeds
_duplicate). Two sites rarely use the same title, though: "Apple's iPhone
Air 2 could get a battery boost" and "iPhone Air 2 rumored to last
longer". When a new item's title shares enough words with one posted to
its vaults lately, a language model is asked whether it's the same story;
if it is, the item isn't posted. Titles that share little are never
asked about, and a run asks at most MAX_PER_RUN times, so the model isn't
kept busy. A failed call posts the item, as with no model.
"""

import re

from r2.lib import llm

TASK = "same_story"
MAX_PER_RUN = 20
MAX_CANDIDATES = 3
# a title is a candidate when it shares this many words with the item's,
# and they're this share of the shorter title's words
MIN_SHARED = 3
MIN_OVERLAP = 0.5
MAX_SUMMARY = 400

STOP_WORDS = frozenset("""
    a an and are as at be been but by can could do does for from get gets
    had has have how if in into is it its just more new no not now of on
    or our out over says say than that the their them then there these
    this to up us was we were what when where which who why will with you
    your about after again all also any because before being both each
    first here just like make most much off one only other own same she he
    so some still such too two very way while would yet
""".split())

SYSTEM = (
    "You compare headlines for a link-sharing site that posts items from "
    "many news and blog feeds. Say whether the new item reports the same "
    "story as one already posted: the same event, announcement, release "
    "or finding, even in other words or from another site. Judge what "
    "happened, not the wording: a company or its brand, a rounded number, "
    "or \"a report says\" doesn't make it another story. Two stories "
    "about the same company, product, person or topic are different "
    "stories unless they report the same thing, and so are a different "
    "version, a release candidate and the final release, or a later "
    "development of the story. Give a short reason first.")


def _words(title):
    """The words of a title worth comparing: no stop words, plurals
    folded."""
    words = set()
    for word in re.findall(r"[a-z0-9]+", (title or "").lower()):
        if word in STOP_WORDS or (len(word) < 3 and not word.isdigit()):
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.add(word)
    return words


def candidates(title, titles, limit=MAX_CANDIDATES):
    """The titles that share enough words with title to maybe be the same
    story, most alike first."""
    mine = _words(title)
    if len(mine) < MIN_SHARED:
        return []
    found = []
    for other in titles:
        theirs = _words(other)
        shared = mine & theirs
        if len(shared) < MIN_SHARED:
            continue
        overlap = len(shared) / min(len(mine), len(theirs))
        if overlap >= MIN_OVERLAP:
            found.append((overlap, len(shared), other))
    found.sort(key=lambda f: (-f[0], -f[1], f[2]))
    return [other for _, _, other in found[:limit]]


def messages(item, found):
    summary = re.sub(r"\s+", " ", item.get("summary") or "").strip()
    if len(summary) > MAX_SUMMARY:
        summary = summary[:MAX_SUMMARY - 1].rstrip() + "…"
    lines = ["New item:", "Title: %s" % item["title"]]
    if summary:
        lines.append("Summary: %s" % summary)
    lines += ["", "Posted lately:"]
    lines += ["%d. %s" % (i, title) for i, title in enumerate(found, 1)]
    lines += ["", "Is the new item the same story as one of these? Answer "
              "its number, or \"none\"."]
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "\n".join(lines)}]


def schema(found):
    props = {"reason": {"type": "string"},
             "same": {"type": "string",
                      "enum": [str(i) for i in range(1, len(found) + 1)]
                      + ["none"]}}
    return {"type": "object", "properties": props, "required": list(props)}


class Checker:
    """Asks about one run of feeds' items (r2.lib.feeds.check_feeds)."""
    def __init__(self):
        # (whether the task has a server: looked up when first needed)
        self.on = None
        self.asked = 0

    def same(self, feed, item, titles):
        """The one of titles (the normalised titles posted to its vaults
        lately) the item is the same story as, or False."""
        if self.on is False or self.asked >= MAX_PER_RUN:
            return False
        found = candidates(item["title"], titles)
        if not found:
            return False
        if self.on is None:
            self.on = llm.enabled(TASK)
            if not self.on:
                return False
        self.asked += 1
        try:
            answer, call_id = llm.ask(
                TASK, messages(item, found), schema(found),
                ref="feed:%d" % feed["id"], subject=item["title"])
        except llm.LLMError:
            # (the server's away: don't wait on it for every item)
            self.on = False
            return False
        if not isinstance(answer, dict):
            llm.finish(call_id, "different", note="no answer")
            return False
        reason = re.sub(r"\s+", " ", str(answer.get("reason") or ""))[:300]
        same = str(answer.get("same") or "none")
        if same.isdigit() and 1 <= int(same) <= len(found):
            llm.finish(call_id, "same_story",
                       note="%s (%s)" % (reason, found[int(same) - 1]))
            return found[int(same) - 1]
        llm.finish(call_id, "different", note=reason)
        return False
