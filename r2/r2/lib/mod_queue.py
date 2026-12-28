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
"""What waits for a moderator in every vault (/admin/queue).

A vault's own queue (/v/<vault>/about/modqueue) is for its moderators, and
"vaults you moderate" leaves an admin out of vaults they don't moderate. This
is the whole site's: what filters held as spam (CleanTalk, automod, a banned
domain, a language model), what's reported, and what a language model let
out (r2.lib.second_look), until a moderator or admin approves or removes it.

Admins are told of it by a number beside their name on every page
(waiting_count) and a message, at most one an hour (alert, run by
tippr-job-llm). Which vaults count for that is set on the page: every vault,
those with no moderators of their own (what a site grows into), or none.
"""

import re
import time

from pylons import app_globals as g
from pylons.i18n import N_

from r2.lib import site_settings
from r2.lib.memoize import memoize

GROUP = "mod_queue"
# the newest of each kind looked through
MAX_SCAN = 1000
ALERT_SECONDS = 60 * 60
MAX_LISTED = 10

VIEWS = {
    "waiting": N_("everything waiting"),
    "held": N_("held as spam"),
    "reported": N_("reported"),
    "let_out": N_("let out by the model"),
}
VIEW_ORDER = ["waiting", "held", "reported", "let_out"]

ALERTS = {
    "all": N_("in every vault"),
    "unmoderated": N_("only in vaults with no moderators of their own"),
    "off": N_("nothing"),
}


def alert_setting():
    value = site_settings.get_settings(GROUP).get("alert")
    return value if value in ALERTS else "all"


def save_alert(value):
    data = site_settings.get_settings(GROUP)
    data["alert"] = value
    site_settings.save_settings(GROUP, data)
    waiting_count(_update=True)


###############################################################################
# What's waiting
###############################################################################

def is_held(thing):
    """Removed by a filter, with no moderator's verdict yet."""
    ban_info = getattr(thing, "ban_info", None) or {}
    return bool(thing._spam and not thing._deleted
                and ban_info.get("auto", True)
                and not getattr(thing, "verdict", None))


def is_reported(thing):
    return bool(getattr(thing, "reported", 0) > 0 and not thing._spam
                and not thing._deleted
                and not getattr(thing, "ignore_reports", False))


def is_let_out(thing):
    return bool(getattr(thing, "llm_second_look", None) == "released"
                and not thing._spam and not thing._deleted
                and not getattr(thing, "verdict", None))


def _query(*rules):
    """The newest posts and comments matching rules (given the class)."""
    from r2.lib.db.operators import desc
    from r2.models import Comment, Link
    found = []
    for cls in (Link, Comment):
        found.extend(cls._query(*[rule(cls) for rule in rules],
                                sort=desc("_date"), limit=MAX_SCAN,
                                data=True))
    return found


def _shown(things):
    """Without what a vault leaves out of its own queue: banned accounts'
    posts, where it's set to (exclude_banned_modqueue)."""
    from r2.models import Account, Vault
    if not things:
        return []
    vaults = Vault._byID(list({t.vault_id for t in things}), data=True,
                         return_dict=True, ignore_missing=True)
    authors = Account._byID(list({t.author_id for t in things}), data=True,
                            return_dict=True, ignore_missing=True)
    kept = []
    for t in things:
        vault, author = vaults.get(t.vault_id), authors.get(t.author_id)
        if vault is None or (author is not None and author._spam and
                             vault.exclude_banned_modqueue):
            continue
        kept.append(t)
    return kept


def held():
    return _shown([t for t in _query(lambda cls: cls.c._spam == True)
                   if is_held(t)])


def reported():
    return [t for t in _query(lambda cls: cls.c.reported != 0,
                              lambda cls: cls.c._spam == False)
            if is_reported(t)]


def let_out():
    return [t for t in _query(
        lambda cls: cls.c.llm_second_look == "released") if is_let_out(t)]


def _not_moderators():
    """Accounts whose being a moderator doesn't mean someone looks after
    the vault: the admins, feed bots and automod."""
    from r2.lib import feeds
    from r2.models import Account, NotFound
    ids = set(feeds._bot_ids())
    for name in list(g.admins) + [g.automoderator_account, g.system_user]:
        try:
            if name:
                ids.add(Account._by_name(name)._id)
        except NotFound:
            pass
    return ids


def unmoderated(things):
    """Those of things in vaults with no moderators of their own."""
    from r2.models import Vault
    if not things:
        return []
    skip = _not_moderators()
    vaults = Vault._byID(list({t.vault_id for t in things}), data=True,
                         return_dict=True, ignore_missing=True)
    alone = {i for i, v in vaults.items() if not set(v.moderators) - skip}
    return [t for t in things if t.vault_id in alone]


def gather(only_unmoderated=False):
    """{view: its things, newest first}"""
    found = {"held": held(), "reported": reported(), "let_out": let_out()}
    if only_unmoderated:
        found = {k: unmoderated(v) for k, v in found.items()}
    # (one the model let out may be reported too)
    every = {t._fullname: t for things in found.values() for t in things}
    found["waiting"] = list(every.values())
    for things in found.values():
        things.sort(key=lambda t: t._date, reverse=True)
    return found


###############################################################################
# Telling the admins
###############################################################################

@memoize("mod_queue.waiting_count", time=120)
def _waiting_count():
    setting = alert_setting()
    if setting == "off":
        return 0
    return len(gather(setting == "unmoderated")["waiting"])


def waiting_count(_update=False):
    """How many things wait, for the number beside an admin's name; kept 2
    minutes. 0 when it can't be told: no page fails for it."""
    try:
        return _waiting_count(_update=_update)
    except Exception:
        g.log.exception("mod_queue: couldn't count what's waiting")
        return 0


def _plain(text, limit=120):
    """A member's words in a message, without their markdown."""
    text = re.sub(r"[\[\]()<>*_`#|\\]+", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def why(thing):
    if thing._spam:
        banner = (getattr(thing, "ban_info", None) or {}).get("banner")
        said = "held as spam" + (" by %s" % _plain(str(banner))
                                 if banner else "")
    elif is_reported(thing):
        said = "reported (%d)" % thing.reported
    else:
        said = "let out by the language model"
    note = getattr(thing, "llm_queue_note", None)
    return "%s; language model: %s" % (said, _plain(note, 300)) if note else said


def message(things, vaults):
    """The body of the message to the admins."""
    lines = ["Waiting for a moderator, new since the last message like this:",
             ""]
    for t in things[:MAX_LISTED]:
        title = getattr(t, "title", None)
        lines.append("- /v/%s, %s: \"%s\" (%s)" % (
            vaults[t.vault_id].name if t.vault_id in vaults else "?",
            "post" if title is not None else "comment",
            _plain(title if title is not None else t.body), why(t)))
    if len(things) > MAX_LISTED:
        lines.append("- and %d more" % (len(things) - MAX_LISTED))
    lines += ["", "[See and approve or remove them](/admin/queue). That page "
              "also sets which vaults you're told about."]
    return "\n".join(lines)


def alert(now=None):
    """Tell the admins about what's new in the queue (tippr-job-llm), each
    thing once and at most one message an hour. Returns how many things it
    told of."""
    from r2.models import Account, Vault
    from r2.models.admintools import send_system_message
    setting = alert_setting()
    if setting == "off":
        return 0
    now = now or time.time()
    data = site_settings.get_settings(GROUP)
    if now - (data.get("last_alert") or 0) < ALERT_SECONDS:
        return 0
    things = [t for t in gather(setting == "unmoderated")["waiting"]
              if not getattr(t, "queue_alerted", False)]
    if not things:
        return 0
    vaults = Vault._byID(list({t.vault_id for t in things}), data=True,
                         return_dict=True, ignore_missing=True)
    subject = ("1 thing waits for a moderator" if len(things) == 1 else
               "%d things wait for a moderator" % len(things))
    body, sent = message(things, vaults), 0
    for name in g.admins:
        try:
            send_system_message(Account._by_name(name), subject, body)
            sent += 1
        except Exception:
            g.log.exception("mod_queue: couldn't tell %s", name)
    if not sent:
        return 0
    for t in things:
        t.queue_alerted = True
        t._commit()
    data = site_settings.get_settings(GROUP)
    data["last_alert"] = now
    site_settings.save_settings(GROUP, data)
    return len(things)
