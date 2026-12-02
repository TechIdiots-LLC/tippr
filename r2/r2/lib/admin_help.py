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
"""A language model's help on admin pages, one call when an admin clicks
(r2.lib.llm's "admin_help" task):

- "sum up this account" on /admin/users: what the account seems to be and
  anything that looks like trouble, from its status, notes, admin log,
  related accounts, tickets and newest posts and comments. Addresses
  aren't sent, only how many accounts share them.
- "draft a description" on /admin/vaults: a short description and a
  sidebar for a vault, from its name, title, what it says now, its rules
  and its newest post titles, for the admin to copy, edit or ignore.

Nothing is saved or changed: the answer is shown on the page.
"""

import re

from pylons import app_globals as g

from r2.lib import llm

TASK = "admin_help"
MAX_CONTENT = 10
MAX_TEXT = 300
MAX_TITLES = 25

ACCOUNT_SYSTEM = (
    "You help the admins of a link-sharing site look into an account. From "
    "the facts below, write a short summary: what the account seems to be "
    "and what it posts; anything that looks like spam, ban evasion, "
    "harassment or other trouble; and anything in its favour. Use only "
    "these facts, and say so when they're too few to tell. 4 to 6 short "
    "bullet points.")

ACCOUNT_SCHEMA = {"type": "object",
                  "properties": {"summary": {"type": "string"}},
                  "required": ["summary"]}

VAULT_SYSTEM = (
    "You help the admins of a link-sharing site whose communities are "
    "called vaults. From the vault's name, title, what it says now, its "
    "rules and its newest post titles, draft: a public description of one "
    "or two sentences (under 300 characters) saying what the vault is for, "
    "for listings and search; and a sidebar in Markdown, a short welcome "
    "and what belongs there, with the rules if it has any. Keep to what "
    "the vault is plainly about; don't invent rules, events or people.")

VAULT_SCHEMA = {"type": "object",
                "properties": {"public_description": {"type": "string"},
                               "sidebar": {"type": "string"}},
                "required": ["public_description", "sidebar"]}


def _cut(text, limit=MAX_TEXT):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def account_facts(account):
    from datetime import datetime
    from r2.lib import user_admin
    now = datetime.now(g.tz)
    lines = ["Account: %s, %d days old, post karma %d, comment karma %d" % (
        account.name, max(0, (now - account._date).days),
        account.link_karma, account.comment_karma)]
    status = user_admin.status(account)
    if status:
        lines.append("Status: %s" % ", ".join(status))
    lines.append("Email: %s" % ("verified" if getattr(
        account, "email_verified", False) else
        "given, not verified" if getattr(account, "email", None) else "none"))
    label, note = user_admin.internal_status(account)
    if label or note:
        lines.append("Admins' note: %s %s" % (label, _cut(note)))
    try:
        ips = user_admin.ip_history(account)
        related = user_admin.related_accounts(account, ips)
        others = sorted({a.name for accounts in related.values()
                         for a in accounts})
        lines.append("Addresses used lately: %d; other accounts on them: %s" % (
            len(ips), ", ".join(others[:10]) if others else "none"))
    except Exception:
        g.log.exception("admin_help: couldn't read %s's addresses",
                        account.name)
    vaults = user_admin.moderated_vaults(account)
    if vaults:
        lines.append("Moderates: %s" % ", ".join(
            "/v/" + v.name for v in vaults[:10]))
    for t in user_admin.support_tickets(account)[:5]:
        lines.append("Support ticket (%s, %s): %s" % (
            t.get("category"), t.get("status"), _cut(t.get("subject"), 120)))
    for a in user_admin.action_log(account)[:10]:
        lines.append("Admin action: %s %s" % (a.get("action"),
                                              _cut(a.get("detail"), 120)))
    things = user_admin._content(account, limit=MAX_CONTENT)
    for t in things:
        removed = " (removed)" if t._spam else ""
        reported = (" (reported %d times)" % t.reported
                    if getattr(t, "reported", 0) else "")
        vault = getattr(t, "vault_slow", None)
        where = " in /v/%s" % vault.name if vault else ""
        if hasattr(t, "title"):
            lines.append("Post%s%s%s: %s" % (where, removed, reported,
                                             _cut(t.title, 200)))
        else:
            lines.append("Comment%s%s%s: %s" % (where, removed, reported,
                                                _cut(t.body)))
    if not things:
        lines.append("No posts or comments.")
    return lines


def account_summary(account):
    """The model's summary of an account. Raises LLMError."""
    answer, call_id = llm.ask(
        TASK, [{"role": "system", "content": ACCOUNT_SYSTEM},
               {"role": "user", "content": "\n".join(account_facts(account))}],
        ACCOUNT_SCHEMA, ref=account._fullname,
        subject="sum up %s" % account.name)
    text = str(answer.get("summary") or "").strip()
    llm.finish(call_id, "shown", text[:1000])
    return text


def vault_facts(vault):
    from r2.lib import report_advice
    from r2.lib.db.operators import desc
    from r2.models import Link
    lines = ["Vault: /v/%s" % vault.name]
    for label, attr in (("Title", "title"),
                        ("Public description now", "public_description"),
                        ("Sidebar now", "description")):
        value = _cut(getattr(vault, attr, "") or "", 800)
        if value:
            lines.append("%s: %s" % (label, value))
    try:
        rules = report_advice.vault_rules(vault)
    except Exception:
        rules = []
    for name, text in rules:
        lines.append("Rule: %s%s" % (name, ": " + text if text else ""))
    titles = [l.title for l in Link._query(
        Link.c.vault_id == vault._id, Link.c._spam == False,
        Link.c._deleted == False, sort=desc("_date"), limit=MAX_TITLES,
        data=True)]
    if titles:
        lines.append("Newest posts:")
        lines += ["- %s" % _cut(t, 150) for t in titles]
    return lines


def vault_draft(vault):
    """(public description, sidebar) the model drafts. Raises LLMError."""
    answer, call_id = llm.ask(
        TASK, [{"role": "system", "content": VAULT_SYSTEM},
               {"role": "user", "content": "\n".join(vault_facts(vault))}],
        VAULT_SCHEMA, ref=vault._fullname,
        subject="draft a description for /v/%s" % vault.name)
    public = str(answer.get("public_description") or "").strip()
    sidebar = str(answer.get("sidebar") or "").strip()
    llm.finish(call_id, "shown", public[:1000])
    return public, sidebar
