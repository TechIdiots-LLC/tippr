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
"""A language model's digest of what needs attention (r2.lib.llm's
"digest" task).

Once a day tippr-job-llm gathers the site's numbers (the last 24 hours'
activity against the day before, reports waiting, failing feeds, support
tickets needing a reply, the model calls) and has the model write a few
lines on what changed and what to look at first; each admin gets it as a
message, with the numbers under it, so nothing rests on the model's word
alone. Once a week, each vault with something waiting (reports, posts the
off-topic check noted) gets the same for its moderators, in its moderator
mail, at most MAX_VAULTS_PER_RUN a run. A digest is one call; a run that
can't finish it tries again next run.
"""

from datetime import datetime, timedelta

from pylons import app_globals as g

from r2.lib import llm

TASK = "digest"
SITE_REF = "digest:site"
SITE_HOURS = 24
VAULT_DAYS = 7
MAX_VAULTS_PER_RUN = 5
MAX_LISTED = 5

ACTIVITY = (("new_visitors", "new visitors"), ("signups", "sign-ups"),
            ("failed_signups", "failed sign-ups"), ("logins", "logins"),
            ("failed_logins", "failed logins"), ("posts", "posts"),
            ("comments", "comments"), ("upvotes", "upvotes"),
            ("downvotes", "downvotes"), ("reports", "reports"))

SITE_SYSTEM = (
    "You write a short daily digest for the admins of a link-sharing site "
    "from the numbers below: what changed since the day before, and what "
    "needs their attention first (reports waiting, failing feeds, support "
    "tickets needing a reply, unusual jumps in failed sign-ups or logins). "
    "Use only these numbers, and don't guess at causes they don't show. "
    "Write 3 to 6 short bullet points, the most urgent first.")

VAULT_SYSTEM = (
    "You write a short weekly note for the moderators of /v/%(vault)s, a "
    "community on a link-sharing site, from the numbers below: what's "
    "waiting for them and what to look at first. Use only these numbers. "
    "Write 2 to 4 short bullet points.")

SCHEMA = {"type": "object", "properties": {"digest": {"type": "string"}},
          "required": ["digest"]}


def _now():
    return datetime.now(g.tz)


def due(ref, hours, now):
    """Whether ref's digest is due: none in the last hours (less one, so a
    run's few minutes' drift doesn't skip a day)."""
    rows = llm.recent(TASK, ref, limit=1)
    if not rows:
        return True
    started = rows[0]["started"]
    if started.tzinfo is None:
        started = started.replace(tzinfo=now.tzinfo)
    return now - started >= timedelta(hours=hours - 1)


def _activity(kind, key, now, hours):
    from r2.lib import activity_counter
    span = timedelta(hours=hours)
    recent = activity_counter.totals(kind, key, since=now - span)
    both = activity_counter.totals(kind, key, since=now - 2 * span)
    before = {name: both.get(name, 0) - recent.get(name, 0) for name in both}
    return recent, before


def site_facts(now):
    """The site's numbers, as lines for the model and the message."""
    lines = []
    try:
        recent, before = _activity("site", "", now, SITE_HOURS)
        lines.append("Last 24 hours (the day before):")
        for name, label in ACTIVITY:
            lines.append("- %s: %d (%d)" % (label, recent.get(name, 0),
                                            before.get(name, 0)))
        reasons = sorted(((n, name.split(":", 1)[1]) for name, n in
                          recent.items() if name.startswith("failed_signup:")),
                         reverse=True)
        if reasons:
            lines.append("- failed sign-ups by why: " + ", ".join(
                "%s %d" % (why.lower(), n) for n, why in reasons[:MAX_LISTED]))
    except Exception:
        g.log.exception("digest: couldn't read the activity counts")
    try:
        from r2.lib import report_advice
        waiting = [t for t in report_advice._reported(now - timedelta(days=7))
                   if not t._spam and not t._deleted]
        lines.append("Posts and comments with reports waiting: %d" %
                     len(waiting))
    except Exception:
        g.log.exception("digest: couldn't count the reports")
    try:
        from r2.lib import mod_queue
        lines.append("Posts and comments held as spam, waiting for a "
                     "moderator: %d" % len(mod_queue.held()))
    except Exception:
        g.log.exception("digest: couldn't count what's held")
    try:
        from r2.lib import feeds
        active = [f for f in feeds.all_feeds() if f["enabled"]]
        failing = [f for f in active if f["last_error"]]
        lines.append("Feeds: %d on, %d failing" % (len(active), len(failing)))
        for f in failing[:MAX_LISTED]:
            lines.append("- %s: %s" % (f.get("feed_title") or f["url"],
                                       (f["last_error"] or "")[:120]))
    except Exception:
        g.log.exception("digest: couldn't read the feeds")
    try:
        from r2.lib import support
        from r2.models import Account
        admin = Account._by_name(g.admins[0]) if g.admins else None
        if admin is not None:
            lines.append("Support tickets needing a reply: %d" %
                         support.counts(admin)["needs_reply"])
    except Exception:
        g.log.exception("digest: couldn't count the support tickets")
    try:
        calls = llm.summary(days=1)
        if calls["calls"]:
            lines.append("Language model calls: %d, %d failed" % (
                calls["calls"], calls["errors"]))
    except Exception:
        g.log.exception("digest: couldn't read the model calls")
    return lines


def vault_facts(vault, waiting, noted, now):
    lines = ["Reports waiting on posts and comments: %d" % len(waiting)]
    if noted:
        lines.append("Posts the off-topic check noted this week: %d" %
                     len(noted))
        lines += ["- %s" % l.title for l in noted[:MAX_LISTED]]
    try:
        recent, before = _activity("vault", vault.name, now, VAULT_DAYS * 24)
        lines.append("This week (the week before): posts %d (%d), comments "
                     "%d (%d)" % (recent.get("posts", 0),
                                  before.get("posts", 0),
                                  recent.get("comments", 0),
                                  before.get("comments", 0)))
    except Exception:
        g.log.exception("digest: couldn't read /v/%s's counts", vault.name)
    return lines


def write(system, facts, ref, subject):
    """The model's digest of facts, with the facts under it. Raises
    LLMError (LLMUnreachable to stop the run)."""
    answer, call_id = llm.ask(
        TASK, [{"role": "system", "content": system},
               {"role": "user", "content": "\n".join(facts)}],
        SCHEMA, ref=ref, subject=subject)
    text = str(answer.get("digest") or "").strip()
    llm.finish(call_id, "digest_sent", text[:1000])
    return "%s\n\n---\n\n**The numbers**\n\n%s" % (text, "\n\n".join(facts))


def site_digest(now):
    from r2.models import Account
    from r2.models.admintools import send_system_message
    subject = "Daily digest, %s" % now.strftime("%Y-%m-%d")
    body = write(SITE_SYSTEM, site_facts(now), SITE_REF, subject)
    sent = 0
    for name in g.admins:
        try:
            send_system_message(Account._by_name(name), subject, body)
            sent += 1
        except Exception:
            g.log.exception("digest: couldn't send %s the digest", name)
    return sent


def _vaults_waiting(now):
    """{vault id: ([reported things], [noted posts])} for the vaults with
    something waiting."""
    from r2.lib import report_advice
    from r2.lib.db.operators import desc
    from r2.models import Link
    found = {}
    for t in report_advice._reported(now - timedelta(days=7)):
        if not t._spam and not t._deleted:
            found.setdefault(t.vault_id, ([], []))[0].append(t)
    since = now - timedelta(days=VAULT_DAYS)
    for link in Link._query(Link.c._date >= since, Link.c._spam == False,
                            Link.c._deleted == False, sort=desc("_date"),
                            limit=1000, data=True):
        if getattr(link, "llm_vault_note", None):
            found.setdefault(link.vault_id, ([], []))[1].append(link)
    return found


def vault_digests(now):
    from r2.models import Vault
    from r2.models.admintools import send_system_message
    waiting = _vaults_waiting(now)
    if not waiting:
        return 0
    vaults = Vault._byID(list(waiting), data=True, return_dict=True,
                         ignore_missing=True)
    sent = 0
    for vault_id in sorted(waiting, key=lambda v: -len(waiting[v][0])):
        vault = vaults.get(vault_id)
        ref = "digest:vault:%d" % vault_id
        if vault is None or vault._spam or not due(ref, VAULT_DAYS * 24, now):
            continue
        if sent >= MAX_VAULTS_PER_RUN:
            break
        subject = "Weekly digest for /v/%s" % vault.name
        try:
            body = write(VAULT_SYSTEM % {"vault": vault.name},
                         vault_facts(vault, *waiting[vault_id], now=now),
                         ref, subject)
        except llm.LLMUnreachable:
            raise
        except llm.LLMError:
            continue
        send_system_message(vault, subject, body)
        sent += 1
    return sent


def run(now=None):
    """The digests that are due (tippr-job-llm). Returns {what: count}."""
    if not llm.enabled(TASK):
        return {}
    now = now or _now()
    counts = {}
    try:
        if due(SITE_REF, SITE_HOURS, now):
            counts["site"] = site_digest(now)
        vaults = vault_digests(now)
        if vaults:
            counts["vaults"] = vaults
    except llm.LLMUnreachable as e:
        g.log.warning("digest: stopped: %s", e)
    except llm.LLMError as e:
        g.log.warning("digest: %s", e)
    return counts
