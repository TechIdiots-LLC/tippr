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
"""A language model's note to moderators when a member's post seems
off-topic for its vault, and a hint to the member about another vault it
fits (r2.lib.llm's "vault_fit" task).

tippr-job-llm looks at members' posts from the last WINDOW_MINUTES, at most
MAX_PER_RUN a run, and asks once about each: given the vault's title,
description and rules, is it on topic? Only a post it calls clearly
off-topic gets a note (llm_vault_note), shown to that vault's moderators
under the post's buttons, for them to leave, remove or comment on (posts
can't be moved between vaults, so they aren't told of another). The same
call names one of the front page or featured vaults the post clearly fits
too, if any, and only the member who posted it sees that, on their post,
as somewhere they could post it as well (llm_poster_hint). It never acts.
Feed bots' posts are left out (a feed sorts its own items:
r2.lib.feed_sorting), and so are NSFW and sponsored posts and posts in a
vault with no title or description to judge by.

One call per post, at most MAX_PER_RUN a run, within tippr-job-llm's time
limit: posts left over past WINDOW_MINUTES are never asked about, so a busy
site sheds the load rather than queueing it. The vault list leads the
system prompt, the same for every call, so the model server can reuse it.
"""

import re
from datetime import datetime, timedelta

from pylons import app_globals as g

from r2.lib import llm

TASK = "vault_fit"
WINDOW_MINUTES = 120
MAX_RECENT = 500
MAX_PER_RUN = 15
MAX_TEXT = 1500
MAX_DESCRIPTION = 600
MAX_RULES = 1500
MAX_VAULT_DESCRIPTION = 150
NONE = "none"

SYSTEM = (
    "You help the moderators of a link-sharing site whose communities are "
    "called vaults. A member posted the item below in a vault. Say whether "
    "it's on the vault's topic, as its title, description and rules set "
    "it out. Call it off-topic only when it clearly has nothing to do with "
    "the vault's topic; anything related, loosely related or in doubt is "
    "on topic. Low quality, rude or wrong isn't off-topic. Then, only if "
    "it would clearly fit one of the site's other vaults listed below as "
    "well or better, name that vault as also_fits, for the member to post "
    "it there too; otherwise \"none\". Give a short reason first.")


def _cut(text, limit):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def has_topic(vault):
    return bool((getattr(vault, "title", "") or "").strip() or
                (getattr(vault, "public_description", "") or "").strip())


def _rules(vault):
    from r2.lib import report_advice
    try:
        rules = report_advice.vault_rules(vault)
    except Exception:
        return ""
    return _cut("; ".join("%s: %s" % (name, text) if text else name
                          for name, text in rules), MAX_RULES)


def message(link, vault):
    lines = ["Vault: /v/%s" % vault.name]
    title = (getattr(vault, "title", "") or "").strip()
    if title:
        lines.append("Title: %s" % title)
    description = _cut(getattr(vault, "public_description", ""),
                       MAX_DESCRIPTION)
    if description:
        lines.append("Description: %s" % description)
    rules = _rules(vault)
    if rules:
        lines.append("Rules: %s" % rules)
    lines += ["", "Item:", "Title: %s" % link.title]
    if getattr(link, "is_self", False):
        text = _cut(getattr(link, "selftext", ""), MAX_TEXT)
        if text:
            lines.append("Text: %s" % text)
    else:
        lines.append("Link: %s" % link.url)
    return "\n".join(lines)


def candidate_vaults():
    """The vaults a member could be pointed to: the front page defaults and
    the featured ones, not banned or 18+."""
    from r2.lib import vault_admin
    from r2.models import Vault
    ids = list(vault_admin.default_ids() | vault_admin.featured_ids())
    if not ids:
        return []
    vaults = Vault._byID(ids, data=True, return_dict=False,
                         ignore_missing=True)
    return sorted((v for v in vaults
                   if not v._spam and not getattr(v, "over_18", False)),
                  key=lambda v: v.name.lower())


def system_prompt(candidates):
    lines = [SYSTEM, "", "The site's other vaults:"]
    for v in candidates:
        about = ". ".join(part for part in (
            (getattr(v, "title", "") or "").strip(),
            _cut(getattr(v, "public_description", ""),
                 MAX_VAULT_DESCRIPTION)) if part)
        lines.append("- %s: %s" % (v.name, about or v.name))
    return "\n".join(lines)


def schema(names):
    props = {"reason": {"type": "string"},
             "on_topic": {"type": "boolean"},
             "also_fits": {"type": "string", "enum": [NONE] + names}}
    return {"type": "object", "properties": props, "required": list(props)}


def to_check(links, bot_ids):
    """Members' posts not asked about yet, not NSFW, sponsored or a feed
    bot's."""
    return [l for l in links
            if not getattr(l, "llm_vault_checked", False)
            and not getattr(l, "over_18", False)
            and l.author_id not in bot_ids
            and getattr(l, "promoted", None) is None]


def check(link, vault, candidates=()):
    """Ask about one post: a note to moderators if it's off-topic, a hint
    to its poster if it fits another vault too. Returns the outcome.
    Raises LLMUnreachable when the server doesn't answer (or the run's
    time is up)."""
    names = [v.name for v in candidates if v._id != vault._id]
    try:
        answer, call_id = llm.ask(
            TASK, [{"role": "system", "content": system_prompt(
                        [v for v in candidates if v._id != vault._id])},
                   {"role": "user", "content": message(link, vault)}],
            schema(names), ref=link._fullname, subject=link.title)
    except llm.LLMUnreachable:
        raise
    except llm.LLMError:
        link.llm_vault_checked = True
        link._commit()
        return "error"
    link.llm_vault_checked = True
    reason = _cut(answer.get("reason"), 300)
    flags = []
    if answer.get("on_topic") is False:
        link.llm_vault_note = "seems off-topic here: %s" % reason
        outcome = "off_topic"
        flags.append("off-topic")
    else:
        outcome = "on_topic"
    also = str(answer.get("also_fits") or NONE)
    if also in names:
        link.llm_poster_hint = also
        flags.append("also fits /v/%s" % also)
    link._commit()
    llm.finish(call_id, outcome, reason, link._id, ", ".join(flags) or None)
    return outcome


def run(now=None):
    """Look at members' new posts (tippr-job-llm). Returns
    {outcome: count}."""
    from r2.lib import feeds
    from r2.lib.db.operators import desc
    from r2.models import Link, Vault
    if not llm.enabled(TASK):
        return {}
    now = now or datetime.now(g.tz)
    since = now - timedelta(minutes=WINDOW_MINUTES)
    links = list(Link._query(Link.c._date >= since, Link.c._spam == False,
                             Link.c._deleted == False, sort=desc("_date"),
                             limit=MAX_RECENT, data=True))
    links = to_check(links, set(feeds._bot_ids()))
    if not links:
        return {}
    vaults = Vault._byID(list({l.vault_id for l in links}), data=True,
                         return_dict=True, ignore_missing=True)
    candidates = candidate_vaults()
    counts = {}
    # oldest first, so a backlog is worked through in order
    for link in sorted(links, key=lambda l: l._date)[:MAX_PER_RUN]:
        vault = vaults.get(link.vault_id)
        if vault is None or not has_topic(vault):
            continue
        try:
            outcome = check(link, vault, candidates)
        except llm.LLMUnreachable as e:
            g.log.warning("vault_fit: stopped: %s", e)
            break
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
