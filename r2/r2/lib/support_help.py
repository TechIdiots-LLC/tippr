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
"""A language model's help with the support queue (r2.lib.llm's "support"
task): for a ticket, the category it seems to belong in, a summary and a
draft reply, left as a note for the staff (r2.lib.support.add_note). It
never answers the member: staff copy what they want into their reply.

tippr-job-llm drafts one for each new ticket once; "ask the model" on a
ticket's page asks again (after the member writes back, say). Tickets in
the EXCLUDED categories (privacy, legal) are never sent to the model.
"""

from datetime import datetime, timedelta

import sqlalchemy as sa
from pylons import app_globals as g

from r2.lib import llm

TASK = "support"
EXCLUDED = ("privacy", "legal")
NEW_WITHIN_DAYS = 2
MAX_PER_RUN = 10
MAX_TRIES = 3
MAX_MESSAGES = 10
MAX_MESSAGE = 2000
MAX_POLICY = 6000
HEADING = "**Language model's suggestion** (not sent; check it first)"

SYSTEM = (
    "You help the staff of a link-sharing site, %(site)s, answer messages "
    "members send them. Read the conversation and: pick the category it "
    "belongs in; sum it up in a sentence or two; and draft the staff's "
    "next reply, in the language the member uses (given with the "
    "conversation). Keep the reply "
    "short, plain and kind. Don't promise anything the staff haven't "
    "decided (unbanning, refunds, removing or restoring content), and "
    "don't make up facts about the site or the member's account: where "
    "the staff need to check something, say so in the summary and leave "
    "it open in the reply.")


# what each of r2.lib.support's categories is for, as the model reads it
CATEGORY_HINTS = {
    "general": "anything that fits none of the others",
    "report": "reporting someone or something seriously breaking the rules",
    "appeal": "asking to undo a suspension, ban, timeout or removal",
    "privacy": "their personal data, exporting it or deleting their account",
    "legal": "copyright, takedowns and other legal requests",
    "moderators": "help moderating a vault, or with its moderators",
    "ratelimit": "being held back by rate limits",
    "gold": "gold and payments",
}


def _cut(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def language_name(code):
    """A member's interface language (pref_lang, e.g. "en" or "pt-BR") by
    its English name."""
    from babel import Locale, UnknownLocaleError
    try:
        return Locale.parse((code or "en").replace("-", "_")).english_name
    except (UnknownLocaleError, ValueError):
        return "English"


def allowed(ticket):
    return ticket["category"] not in EXCLUDED


def schema():
    from r2.lib import support
    return {"type": "object",
            "properties": {
                "category": {"type": "string",
                             "enum": list(support.CATEGORY_ORDER)},
                "summary": {"type": "string"},
                "reply": {"type": "string"}},
            "required": ["category", "summary", "reply"]}


def message(ticket, messages, policy, language="English"):
    """What the model reads: the categories, the content policy, and the
    conversation's last MAX_MESSAGES messages, the member's and staff's."""
    from r2.lib import support
    lines = ["Categories:"]
    lines += ["- %s: %s" % (cat, CATEGORY_HINTS.get(
        cat, support.CATEGORIES[cat][0])) for cat in support.CATEGORY_ORDER]
    if policy:
        lines += ["", "The site's content policy:", policy]
    lines += ["", "It came in as: %s" % ticket["category"],
              "Subject: %s" % (ticket["subject"] or "(none)"),
              "The member's language: %s" % language, "",
              "Conversation, oldest first:"]
    for m in messages[-MAX_MESSAGES:]:
        staff = (bool(getattr(m, "from_vault", False))
                 or m.author_id != ticket["account_id"])
        lines += ["", "%s:" % ("Staff" if staff else "Member"),
                  _cut(m.body, MAX_MESSAGE)]
    return "\n".join(lines)


def note(ticket, answer):
    """The note left on the ticket."""
    from r2.lib import support
    lines = [HEADING, ""]
    cat = answer["category"]
    if cat != ticket["category"]:
        lines.append("Category: probably **%s** (it came in as %s)" % (
            support.CATEGORIES[cat][0], ticket["category"]))
        lines.append("")
    lines += ["Summary: %s" % _cut(answer["summary"], 600), "",
              "Draft reply:", ""]
    lines += ["> %s" % line if line else ">"
              for line in _cut(answer["reply"], 3000).splitlines()]
    return "\n".join(lines)


def suggest(ticket):
    """Ask about a ticket and leave the note. Returns the note; raises
    LLMError (for an excluded category too)."""
    from r2.lib import report_advice, support
    from r2.models import Account
    if not allowed(ticket):
        raise llm.LLMError("privacy and legal tickets aren't sent to the "
                           "model")
    author = Account.system_user()
    if author is None:
        raise llm.LLMError("there's no system account to leave the note")
    site = (g.site_name or g.domain or "").strip()
    member = (Account._byID(ticket["account_id"], data=True,
                            ignore_missing=True)
              if ticket["account_id"] else None)
    answer, call_id = llm.ask(
        TASK, [{"role": "system", "content": SYSTEM % dict(site=site)},
               {"role": "user", "content": message(
                   ticket, support.thread(ticket),
                   _cut(report_advice.content_policy(), MAX_POLICY),
                   language_name(getattr(member, "pref_lang", None)))}],
        schema(), ref="ticket:%d" % ticket["id"],
        subject=ticket["subject"])
    text = note(ticket, answer)
    support.add_note(ticket["id"], author, text)
    llm.finish(call_id, "drafted", answer["summary"][:1000],
               flags=None if answer["category"] == ticket["category"]
               else "category: %s" % answer["category"])
    return text


def new_tickets(now):
    """New tickets of the last NEW_WITHIN_DAYS without a suggestion yet."""
    from r2.lib import support
    since = now - timedelta(days=NEW_WITHIN_DAYS)
    with support.ENGINE.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            sa.select(support.tickets)
            .where(support.tickets.c.status == "new",
                   support.tickets.c.created >= since,
                   support.tickets.c.category.notin_(EXCLUDED))
            .order_by(support.tickets.c.created)).mappings()]
    done = llm.latest(TASK, "ticket:")
    rows = [t for t in rows if "ticket:%d" % t["id"] not in done]
    # (a ticket the model keeps failing on waits for "ask the model")
    return [t for t in rows if len(llm.recent(
        TASK, "ticket:%d" % t["id"], limit=MAX_TRIES)) < MAX_TRIES]


def run(now=None):
    """Draft for the new tickets (tippr-job-llm). Returns {outcome: n}."""
    if not llm.enabled(TASK):
        return {}
    now = now or datetime.now(g.tz)
    counts = {}
    for ticket in new_tickets(now)[:MAX_PER_RUN]:
        try:
            suggest(ticket)
            outcome = "drafted"
        except llm.LLMUnreachable as e:
            g.log.warning("support_help: the model server didn't answer: %s",
                          e)
            break
        except llm.LLMError as e:
            g.log.warning("support_help: ticket %s: %s", ticket["id"], e)
            outcome = "error"
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
