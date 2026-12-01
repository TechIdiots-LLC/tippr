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
"""Reviewing a feed with a language model (r2.lib.llm's "feed_review"
task): how much of what it posts fits its vaults.

review() fetches the feed and gives the model its newest MAX_ITEMS items
and the feed's vaults (its own and the ones it sorts into); the model says
which vault each fits, or none. The result is kept in the call log, and
/admin/feeds shows each feed's latest ("review" on its row). To review
every feed, a few seconds each:
  tippr-run -c 'from r2.lib import feed_review; feed_review.review_all()'
"""

from pylons import app_globals as g

from r2.lib import feed_sorting, llm

TASK = "feed_review"
MAX_ITEMS = 20
MAX_SUMMARY = 200
NONE = feed_sorting.NONE

SYSTEM = (
    "You review a news or blog feed for a link-sharing site, to see how "
    "well it fits the communities, called vaults, it posts to. For each "
    "numbered item, say which vault from the list it fits, or \"none\" if "
    "it fits none of them. Then sum the feed up in a sentence or two: what "
    "it mostly posts, and what doesn't fit, naming items by their titles, "
    "not their numbers.")


def schema(names):
    return {"type": "object",
            "properties": {
                "items": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "n": {"type": "integer"},
                        "fits": {"type": "string",
                                 "enum": list(names) + [NONE]}},
                    "required": ["n", "fits"]}},
                "summary": {"type": "string"}},
            "required": ["items", "summary"]}


def message(feed_title, items, vaults, ai_note=None):
    lines = ["Vaults:"] + [feed_sorting.describe(v) for v in vaults]
    lines += ["", "Feed: %s" % (feed_title or "(no title)"), ""]
    lines += feed_sorting.note_lines(ai_note) + ["Items:"]
    for n, item in enumerate(items, 1):
        line = "%d. %s" % (n, item["title"])
        if item.get("categories"):
            line += " [%s]" % ", ".join(item["categories"])
        if item.get("summary"):
            line += " — %s" % feed_sorting._one_line(item["summary"],
                                                     MAX_SUMMARY)
        lines.append(line)
    return "\n".join(lines)


def tally(answer, items):
    """(how many fit, {vault: count}, [titles that fit none]) from the
    answer; an item the model skipped counts as not fitting."""
    fits = {}
    for entry in answer.get("items") or []:
        n = entry.get("n")
        if isinstance(n, int) and 1 <= n <= len(items):
            fits[n] = entry.get("fits")
    by_vault, off = {}, []
    for n, item in enumerate(items, 1):
        vault = fits.get(n)
        if vault and vault != NONE:
            by_vault[vault] = by_vault.get(vault, 0) + 1
        else:
            off.append(item["title"])
    return len(items) - len(off), by_vault, off


def note(fit, total, by_vault, off, summary):
    """The line /admin/feeds and /admin/llm show."""
    text = "%d of %d fit" % (fit, total)
    if len(by_vault) > 1:
        text += " (%s)" % ", ".join("/v/%s %d" % (v, n) for v, n in
                                    sorted(by_vault.items(),
                                           key=lambda vn: -vn[1]))
    if summary:
        text += ". %s" % feed_sorting._one_line(summary, 300)
    if off:
        text += " Not fitting: %s" % "; ".join(
            feed_sorting._one_line(t, 80) for t in off[:5])
        if len(off) > 5:
            text += "; and %d more" % (len(off) - 5)
    return text


def review(feed):
    """Review one feed (an r2.lib.feeds row). Returns the note, or raises
    LLMError (or feeds.FeedError when the feed can't be fetched)."""
    from r2.lib import feeds
    from r2.models import Vault
    title, items = feeds.fetch(feed["url"])
    items = items[:MAX_ITEMS]
    if not items:
        raise llm.LLMError("the feed has no items")
    own = Vault._byID(feed["vault_id"], data=True)
    vaults = [own] + feed_sorting.Sorter().others(feed, own)
    answer, call_id = llm.ask(
        TASK, [{"role": "system", "content": SYSTEM + (
                    " " + feed_sorting.NOTE_PROMPT if feed.get("ai_note") else "")},
               {"role": "user", "content": message(
                   title, items, vaults, feed.get("ai_note"))}],
        schema([v.name for v in vaults]), ref="feed:%d" % feed["id"],
        subject=title or feed["url"])
    fit, by_vault, off = tally(answer, items)
    text = note(fit, len(items), by_vault, off, answer.get("summary"))
    llm.finish(call_id, "reviewed", text,
               flags="%d%% fit" % round(100.0 * fit / len(items)))
    return text


def latest():
    """{feed id: its latest review's log entry}."""
    found = {}
    for ref, row in llm.latest(TASK, "feed:").items():
        try:
            found[int(ref.split(":", 1)[1])] = row
        except ValueError:
            pass
    return found


def review_all(feed_ids=None):
    """Review every feed (or those in feed_ids), printing each result."""
    from r2.lib import feeds
    for feed in feeds.all_feeds():
        if feed_ids and feed["id"] not in feed_ids:
            continue
        if feed.get("removing"):
            continue
        try:
            print("%s: %s" % (feed["url"], review(feed)))
        except llm.LLMUnreachable as e:
            print("the model server didn't answer: %s" % e)
            return
        except (llm.LLMError, feeds.FeedError) as e:
            print("%s: %s" % (feed["url"], e))
        except Exception:
            g.log.exception("feed_review: %s failed", feed["url"])
