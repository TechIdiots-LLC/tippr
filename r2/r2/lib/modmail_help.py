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
"""A language model's draft reply to moderator mail (r2.lib.llm's
"modmail" task), as support_help does for messages to the admins.

tippr-job-llm looks at messages members sent a vault's moderators in the
last WINDOW_MINUTES, at most MAX_PER_RUN a run, and asks once about each
one's conversation: a summary and a draft of the moderators' next reply, in
the member's language. Both are kept on the message (llm_modmail_summary,
llm_modmail_reply) and shown only to the vault's moderators, under it. It's
never sent: a moderator copies, edits or ignores it. Messages moderators
send, messages to the admins' own vault (the support queue has its own
drafts) and spam are left out.
"""

import re
from datetime import datetime, timedelta

from pylons import app_globals as g

from r2.lib import llm

TASK = "modmail"
WINDOW_MINUTES = 120
MAX_RECENT = 300
MAX_PER_RUN = 10
MAX_MESSAGES = 10
MAX_MESSAGE = 2000
MAX_DESCRIPTION = 600
MAX_RULES = 1500

SYSTEM = (
    "You help the moderators of /v/%(vault)s, a community on a "
    "link-sharing site, answer messages members send them. Read the "
    "conversation and: sum it up in a sentence or two; and draft the "
    "moderators' next reply, in the language the member uses (given with "
    "the conversation). Keep the reply short, plain and kind. Don't promise "
    "anything the moderators haven't decided (unbanning, approving or "
    "removing a post), and don't make up facts about the vault, its rules "
    "or the member: where the moderators need to check something, say so "
    "in the summary and leave it open in the reply.")

SCHEMA = {"type": "object",
          "properties": {"summary": {"type": "string"},
                         "reply": {"type": "string"}},
          "required": ["summary", "reply"]}


def _cut(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def wanted(message, vault):
    """A member's message to the vault's moderators not drafted for yet."""
    if (not message.vault_id or message.to_id or message._spam
            or getattr(message, "from_vault", False)
            or getattr(message, "distinguished", None) in ("yes", "admin")
            or getattr(message, "llm_modmail_drafted", False)):
        return False
    return vault is not None and (
        "/v/%s" % vault.name != g.admin_message_acct)


def conversation(message):
    """The messages of message's conversation, oldest first (at most
    MAX_MESSAGES, the latest)."""
    from r2.lib.db.operators import asc
    from r2.models import Message
    root_id = message.first_message or message._id
    root = message if root_id == message._id else Message._byID(
        root_id, data=True)
    replies = list(Message._query(Message.c.first_message == root_id,
                                  sort=asc("_date"), data=True))
    return ([root] + replies)[-MAX_MESSAGES:]


def messages(message, vault, thread, authors):
    from r2.lib import report_advice, support_help
    member = authors.get(message.author_id)
    lines = ["Vault: /v/%s" % vault.name]
    title = (getattr(vault, "title", "") or "").strip()
    if title:
        lines.append("Title: %s" % title)
    description = _cut(re.sub(r"\s+", " ", getattr(vault, "public_description",
                                                  "") or ""), MAX_DESCRIPTION)
    if description:
        lines.append("Description: %s" % description)
    try:
        rules = report_advice.vault_rules(vault)
    except Exception:
        rules = []
    if rules:
        lines.append("Rules: %s" % _cut("; ".join(
            "%s: %s" % (name, text) if text else name
            for name, text in rules), MAX_RULES))
    lines += ["", "The member's language: %s" % support_help.language_name(
        getattr(member, "pref_lang", None)), "", "Conversation:"]
    for m in thread:
        who = authors.get(m.author_id)
        name = who.name if who else "[deleted]"
        if getattr(m, "distinguished", None) in ("yes", "admin"):
            name += " (moderator)"
        lines.append("--- %s, subject \"%s\":" % (name, m.subject))
        lines.append(_cut(m.body, MAX_MESSAGE))
    return [{"role": "system", "content": SYSTEM % {"vault": vault.name}},
            {"role": "user", "content": "\n".join(lines)}]


def draft(message, vault):
    """Ask about one message's conversation and keep the draft on it.
    Returns the outcome. Raises LLMUnreachable when the server doesn't
    answer (or the run's time is up)."""
    from r2.models import Account
    thread = conversation(message)
    ids = list({m.author_id for m in thread})
    authors = Account._byID(ids, data=True, return_dict=True,
                            ignore_missing=True)
    try:
        answer, call_id = llm.ask(
            TASK, messages(message, vault, thread, authors), SCHEMA,
            ref=message._fullname, subject=message.subject)
    except llm.LLMUnreachable:
        raise
    except llm.LLMError:
        message.llm_modmail_drafted = True
        message._commit()
        return "error"
    message.llm_modmail_drafted = True
    message.llm_modmail_summary = _cut(answer.get("summary"), 600)
    message.llm_modmail_reply = _cut(answer.get("reply"), 4000)
    message._commit()
    llm.finish(call_id, "modmail_drafted", message.llm_modmail_summary)
    return "modmail_drafted"


def run(now=None):
    """Draft for members' new moderator mail (tippr-job-llm). Returns
    {outcome: count}."""
    from r2.lib.db.operators import desc
    from r2.models import Message, Vault
    if not llm.enabled(TASK):
        return {}
    now = now or datetime.now(g.tz)
    since = now - timedelta(minutes=WINDOW_MINUTES)
    found = [m for m in Message._query(Message.c._date >= since,
                                       Message.c._spam == False,
                                       sort=desc("_date"), limit=MAX_RECENT,
                                       data=True)
             if m.vault_id and not m.to_id]
    if not found:
        return {}
    vaults = Vault._byID(list({m.vault_id for m in found}), data=True,
                         return_dict=True, ignore_missing=True)
    found = [m for m in found if wanted(m, vaults.get(m.vault_id))]
    counts = {}
    # oldest first, so a backlog is worked through in order
    for message in sorted(found, key=lambda m: m._date)[:MAX_PER_RUN]:
        try:
            outcome = draft(message, vaults[message.vault_id])
        except llm.LLMUnreachable as e:
            g.log.warning("modmail_help: stopped: %s", e)
            break
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
