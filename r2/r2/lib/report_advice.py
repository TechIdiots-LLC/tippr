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
"""A language model's advice on reported posts and comments (r2.lib.llm's
"reports" task): which rule, if any, it breaks.

tippr-job-llm (every 5 minutes) looks at the posts and comments with
reports waiting from the last WINDOW_DAYS and asks once about each: given
the site's rules, the vault's rules and the content policy, does it break
one? The answer is kept on the thing (llm_report_advice) and shown to its
moderators with the reports (Report.get_reports), as "language model".
It never acts: moderators decide. Dealing with the reports (approving or
removing) clears it, so a new report later gets fresh advice.
"""

from datetime import datetime, timedelta

from pylons import app_globals as g

from r2.lib import llm

TASK = "reports"
WINDOW_DAYS = 7
MAX_REPORTS = 500
MAX_PER_RUN = 30
MAX_TEXT = 3000
MAX_POLICY = 6000
NONE = "none"

SYSTEM = (
    "You help the moderators of a link-sharing site with reported posts "
    "and comments. Read the rules, the content policy and the reported "
    "item, and say which one rule it most clearly breaks, or \"none\" if it "
    "breaks none. The reporters' reasons are what they thought; judge the "
    "item yourself. Rude, wrong or unpopular isn't against the rules unless "
    "a rule says so. Quote the words of the item that break the rule (empty "
    "if none), and give a short reason first.")


def _cut(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def site_rules():
    """The reasons anyone can report anything for, in English."""
    from r2.models.rules import sitewide_rules
    return [value for value, label in sitewide_rules()]


def vault_rules(vault):
    """[(name, description)] of the vault's own rules."""
    from r2.models.rules import VaultRules
    try:
        rules = VaultRules.get_rules(vault)
    except Exception:
        g.log.exception("report_advice: couldn't read /v/%s's rules",
                        vault.name)
        return []
    return [(r["short_name"], _cut(r.get("description"), 300))
            for r in rules if r.get("short_name")]


def content_policy():
    """The content policy's text, as the wiki has it."""
    from r2.models.vault import Frontpage
    from r2.models.wiki import WikiPage
    try:
        page = WikiPage.get(Frontpage, g.wiki_page_content_policy)
    except Exception:
        return ""
    return _cut(page.content, MAX_POLICY)


def schema(rule_names):
    return {"type": "object",
            "properties": {
                "reason": {"type": "string"},
                "rule": {"type": "string", "enum": list(rule_names) + [NONE]},
                "quote": {"type": "string"}},
            "required": ["reason", "rule", "quote"]}


def message(thing, vault, reasons, site, own, policy, link=None):
    """What the model reads: the rules, the policy, the item (thing, a
    Link, or a Comment on link) and the reports' reasons."""
    lines = ["Site rules:"] + ["- %s" % r for r in site]
    if own:
        lines += ["", "Rules of /v/%s:" % vault.name]
        lines += ["- %s%s" % (name, ": " + about if about else "")
                  for name, about in own]
    if policy:
        lines += ["", "Content policy:", policy]
    lines += ["", "Reported item:"]
    if link is None:
        lines.append("A post titled: %s" % thing.title)
        if getattr(thing, "is_self", False):
            lines.append("Text: %s" % _cut(getattr(thing, "selftext", ""),
                                            MAX_TEXT))
        else:
            lines.append("Link: %s" % thing.url)
    else:
        lines.append("A comment on the post \"%s\":" % link.title)
        lines.append(_cut(thing.body, MAX_TEXT))
    lines += ["", "Reports:"]
    lines += ["- %s (%d)" % (reason or "no reason given", count)
              for reason, count in reasons]
    return "\n".join(lines)


def advice(answer):
    """The line moderators see."""
    reason = _cut(answer.get("reason"), 300)
    if answer["rule"] == NONE:
        return "breaks no rule: %s" % reason
    quote = _cut(answer.get("quote"), 150)
    return "breaks \"%s\": %s%s" % (
        answer["rule"], reason, " (\"%s\")" % quote if quote else "")


def _reasons(thing):
    from collections import Counter

    from r2.models import Report
    found = Counter(getattr(r, "reason", None) for r in Report.for_thing(thing)
                    if r._name == "0")
    return found.most_common(10)


def _reported(since):
    """The posts and comments with reports waiting, made since since."""
    from r2.lib.db.operators import desc
    from r2.models import Account, Comment, Link, Report
    found = []
    for cls in (Link, Comment):
        rel = Report.rel(Account, cls)
        ids = {r._thing2_id for r in rel._query(
            rel.c._date >= since, rel.c._name == "0", sort=desc("_date"),
            limit=MAX_REPORTS)}
        if ids:
            found.extend(cls._byID(list(ids), data=True, return_dict=False,
                                   ignore_missing=True))
    return found


def to_advise(things):
    return [t for t in things
            if getattr(t, "reported", 0) > 0 and not t._deleted
            and not t._spam and not getattr(t, "llm_report_advised", False)]


def advise(thing, vault, link, site, policy):
    """Ask about one thing and keep the advice on it. Returns the outcome.
    Raises LLMUnreachable when the server doesn't answer."""
    from r2.models import Link
    own = vault_rules(vault) if vault else []
    names = site + [name for name, _ in own if name not in site]
    try:
        answer, call_id = llm.ask(
            TASK, [{"role": "system", "content": SYSTEM},
                   {"role": "user", "content": message(
                       thing, vault, _reasons(thing), site, own, policy,
                       link)}],
            schema(names), ref=thing._fullname,
            subject=_cut(getattr(thing, "title", None) or thing.body, 200))
    except llm.LLMUnreachable:
        raise
    except llm.LLMError:
        thing.llm_report_advised = True
        thing._commit()
        return "error"
    text = advice(answer)
    thing.llm_report_advice = text
    thing.llm_report_advised = True
    thing._commit()
    outcome = "no_rule" if answer["rule"] == NONE else "breaks_rule"
    llm.finish(call_id, outcome, text,
               thing._id if isinstance(thing, Link) else None,
               None if outcome == "no_rule" else answer["rule"])
    return outcome


def clear(thing):
    """Forget the advice once the reports are dealt with (Report.accept);
    the caller commits."""
    if getattr(thing, "llm_report_advised", False):
        thing.llm_report_advised = False
        thing.llm_report_advice = None


def run(now=None):
    """Advise on what's been reported (tippr-job-llm). Returns
    {outcome: count}."""
    from r2.models import Link, Vault
    if not llm.enabled(TASK):
        return {}
    now = now or datetime.now(g.tz)
    things = to_advise(_reported(now - timedelta(days=WINDOW_DAYS)))
    things = sorted(things, key=lambda t: t._date)[:MAX_PER_RUN]
    if not things:
        return {}
    vaults = Vault._byID(list({t.vault_id for t in things}), data=True,
                         return_dict=True, ignore_missing=True)
    link_ids = {t.link_id for t in things if not isinstance(t, Link)}
    links = (Link._byID(list(link_ids), data=True, return_dict=True,
                        ignore_missing=True) if link_ids else {})
    site, policy = site_rules(), content_policy()
    counts = {}
    for thing in things:
        link = None
        if not isinstance(thing, Link):
            link = links.get(thing.link_id)
            if link is None:
                continue
        try:
            outcome = advise(thing, vaults.get(thing.vault_id), link, site,
                             policy)
        except llm.LLMUnreachable as e:
            g.log.warning("report_advice: the model server didn't answer: %s",
                          e)
            break
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
