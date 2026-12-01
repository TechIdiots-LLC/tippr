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
"""A language model's second opinion on new members' posts and comments
(r2.lib.llm's "spam" task), after CleanTalk let them through.

tippr-job-llm (every 5 minutes) looks at the posts and comments of the last
WINDOW_MINUTES by untrusted accounts (as for CleanTalk: no staff, no feed
bots, below the captcha_exempt_* karma), each once. The task's mode says
what happens to what the model calls spam: "advise" only logs it on
/admin/llm; "act" puts it in the moderators' spam queue, where approving
it brings it back.
"""

from datetime import datetime, timedelta

from pylons import app_globals as g

from r2.lib import llm

TASK = "spam"
WINDOW_MINUTES = 60
MAX_RECENT = 1000
MAX_TEXT = 2000
BANNER = "spam check (language model)"

SYSTEM = (
    "You check new posts and comments on a link-sharing site for spam, "
    "before moderators see them. Spam is: advertising or self-promotion "
    "with nothing else to it, links to shops, scams and phishing, crypto or "
    "investment pitches, links dropped for search engines, adverts for "
    "adult sites, and the same promotional text posted again and again. "
    "Off-topic, rude, wrong or low-effort posts are not spam, and neither "
    "is someone sharing their own blog or project as part of a "
    "conversation. Give a short reason first.")

SCHEMA = {"type": "object",
          "properties": {"reason": {"type": "string"},
                         "spam": {"type": "boolean"}},
          "required": ["reason", "spam"]}


def _cut(text, limit=MAX_TEXT):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def untrusted(account):
    """Whether the account's posts get a second opinion: as CleanTalk's
    (antispam.should_check_content), without needing CleanTalk on."""
    if (account._deleted or account._spam or getattr(account, "employee", False)
            or getattr(account, "feed_bot", False)):
        return False
    return (account.link_karma < g.live_config["captcha_exempt_link_karma"]
            and account.comment_karma <
            g.live_config["captcha_exempt_comment_karma"])


def message(thing, author, vault, link=None, now=None):
    """What the model reads about a post (thing is a Link) or a comment
    (link: the post it's on)."""
    now = now or datetime.now(g.tz)
    age = max(0, (now - author._date).days)
    lines = ["Where: /v/%s" % vault.name if vault else "Where: unknown",
             "Account: %s, %d days old, karma %d" % (
                 author.name, age,
                 author.link_karma + author.comment_karma)]
    if link is None:
        lines.append("Kind: post")
        lines.append("Title: %s" % thing.title)
        if getattr(thing, "is_self", False):
            lines.append("Text: %s" % _cut(getattr(thing, "selftext", "")))
        else:
            lines.append("Link: %s" % thing.url)
    else:
        lines.append("Kind: comment, on the post \"%s\"" % link.title)
        lines.append("Text: %s" % _cut(thing.body))
    return "\n".join(lines)


def _recent(since):
    from r2.lib.db.operators import desc
    from r2.models import Comment, Link
    found = []
    for cls in (Link, Comment):
        found.extend(cls._query(cls.c._date >= since, cls.c._spam == False,
                                cls.c._deleted == False, sort=desc("_date"),
                                limit=MAX_RECENT, data=True))
    return found


def _approved(thing):
    return getattr(thing, "verdict", None) in ("mod-approved",
                                                "admin-approved")


def to_check(things, authors):
    """The things a second opinion is wanted on: not checked yet, not
    approved by a moderator, by an untrusted author."""
    return [t for t in things
            if not getattr(t, "llm_spam_checked", False) and not _approved(t)
            and t.author_id in authors and untrusted(authors[t.author_id])]


def check(thing, author, vault, link, mode):
    """Ask about one thing and do what mode says. Returns the outcome.
    Raises LLMUnreachable when the server doesn't answer."""
    from r2.models import Link, admintools
    try:
        answer, call_id = llm.ask(
            TASK, [{"role": "system", "content": SYSTEM},
                   {"role": "user",
                    "content": message(thing, author, vault, link)}],
            SCHEMA, ref=thing._fullname,
            subject=_cut(getattr(thing, "title", None) or thing.body, 200))
    except llm.LLMUnreachable:
        raise
    except llm.LLMError:
        thing.llm_spam_checked = True
        thing._commit()
        return "error"
    thing.llm_spam_checked = True
    thing._commit()
    reason = _cut(answer.get("reason"), 300)
    if not answer["spam"]:
        outcome, flags = "not_spam", None
    elif mode == "act":
        admintools.spam(thing, auto=True, moderator_banned=False,
                        banner=BANNER)
        outcome, flags = "spam_marked", "spam, removed"
    else:
        outcome, flags = "spam_advised", "spam"
    llm.finish(call_id, outcome, reason,
               thing._id if isinstance(thing, Link) else None, flags)
    return outcome


def run(now=None):
    """Check the window's new posts and comments (tippr-job-llm). Returns
    {outcome: count}."""
    from r2.models import Account, Link, Vault
    if not llm.enabled(TASK):
        return {}
    mode = llm.task_settings(TASK)["mode"]
    now = now or datetime.now(g.tz)
    things = _recent(now - timedelta(minutes=WINDOW_MINUTES))
    author_ids = {t.author_id for t in things}
    authors = (Account._byID(list(author_ids), data=True, return_dict=True,
                             ignore_missing=True) if author_ids else {})
    things = to_check(things, authors)
    if not things:
        return {}
    vault_ids = {t.vault_id for t in things}
    vaults = Vault._byID(list(vault_ids), data=True, return_dict=True,
                         ignore_missing=True)
    link_ids = {t.link_id for t in things if not isinstance(t, Link)}
    links = (Link._byID(list(link_ids), data=True, return_dict=True,
                        ignore_missing=True) if link_ids else {})
    counts = {}
    # oldest first, so a backlog is worked through in order
    for thing in sorted(things, key=lambda t: t._date):
        link = None
        if not isinstance(thing, Link):
            link = links.get(thing.link_id)
            if link is None:
                continue
        try:
            outcome = check(thing, authors[thing.author_id],
                            vaults.get(thing.vault_id), link, mode)
        except llm.LLMUnreachable as e:
            g.log.warning("spam_check: the model server didn't answer: %s", e)
            break
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
