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
"""Language models the site's own staff run (/admin/llm).

Admins add model servers (Ollama's API, directly or through Open WebUI's
/ollama pass-through with a key) and give each task a server. A task is
off until it has one. Every call is kept in llm_calls for KEEP_DAYS, with
what tippr did with the answer, so the answers can be judged on
/admin/llm before a task is let act on them.

Callers treat a failed call (LLMError) as if no model were set up: the
model never stands between the site and what it would do without one.
"""

import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests
import sqlalchemy as sa
from pylons import app_globals as g
from pylons.i18n import N_

from r2.lib import site_settings
from r2.lib.db.tdb_sql import create_table, index_str, make_metadata

GROUP = "llm"
KEEP_DAYS = 30
CONNECT_TIMEOUT = 5
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
MAX_KEPT_TEXT = 20000

# task -> its name on /admin/llm
TASKS = {
    "feed_vaults": N_("check feed items: their vault, NSFW"),
    "spam": N_("second opinion on new members' posts and comments"),
    "second_look": N_("a second look at what CleanTalk held as spam"),
    "reports": N_("advice on reported posts and comments"),
    "support": N_("draft replies to support tickets"),
    "feed_review": N_("review a feed: how much fits its vaults"),
    "same_story": N_("the same story from another feed, in other words"),
    "vault_fit": N_("off-topic posts: a note to moderators, another vault for the poster"),
    "modmail": N_("draft replies to moderator mail"),
    "digest": N_("digests: daily for admins, weekly for moderators with something waiting"),
    "admin_help": N_("admin help: sum up an account, draft a vault's description"),
}
TASK_ORDER = ["feed_vaults", "same_story", "feed_review", "spam",
              "second_look", "reports", "vault_fit", "modmail", "support", "digest", "admin_help"]
# the tasks set here to only advise or to act (feeds choose their own)
TASK_MODES = {
    "spam": ("advise", "act"),
    "second_look": ("advise", "act"),
}
# what a task did with an answer (llm_calls.outcome) -> its name
OUTCOMES = {
    # feed_vaults (r2.lib.feed_sorting)
    "same": N_("the feed's own vault"),
    "advised": N_("advice only"),
    "moved": N_("moved to the model's vault"),
    "kept": N_("kept in the feed's vault"),
    "skipped": N_("not posted: no vault fits"),
    "duplicate": N_("not posted: already there"),
    "error": N_("the call failed: carried on without it"),
    "retry": N_("the call failed: asked again at the next check"),
    # same_story (r2.lib.same_story)
    "same_story": N_("not posted: the same story is there"),
    "different": N_("posted: a different story"),
    # vault_fit (r2.lib.vault_fit)
    "on_topic": N_("on topic"),
    "off_topic": N_("note to moderators: seems off-topic"),
    # (a feed checked for NSFW only)
    "nsfw_marked": N_("marked NSFW"),
    "nsfw_advised": N_("NSFW, advice only"),
    "not_nsfw": N_("not NSFW"),
    # spam (r2.lib.spam_check)
    "spam_marked": N_("spam: put in the spam queue"),
    "spam_advised": N_("spam, advice only"),
    "not_spam": N_("not spam"),
    # second_look (r2.lib.second_look)
    "looks_fine": N_("looks fine: note to moderators, still held"),
    "let_out": N_("looks fine: let out of the spam queue"),
    "stays_held": N_("stays in the spam queue"),
    "dealt_with": N_("a moderator was first"),
    # reports (r2.lib.report_advice)
    "breaks_rule": N_("breaks a rule"),
    "no_rule": N_("breaks no rule"),
    # feed_review (r2.lib.feed_review)
    "reviewed": N_("reviewed"),
    # support (r2.lib.support_help)
    "drafted": N_("note left on the ticket"),
    # modmail (r2.lib.modmail_help)
    "modmail_drafted": N_("draft shown to the moderators"),
    # digest (r2.lib.digest)
    "digest_sent": N_("digest sent"),
    # admin_help (r2.lib.admin_help)
    "shown": N_("shown on the admin page"),
}

# Ollama's "think": "" leaves it to the model; gpt-oss takes low, medium
# or high, other thinking models true or false
THINK_CHOICES = ("", "off", "on", "low", "medium", "high")

SERVER_FIELDS = ("name", "url", "backup_url", "key", "model", "think",
                 "context", "timeout", "images")

# after a server's main address fails, its backup is asked first this long
MAIN_DOWN_SECONDS = 120

ENGINE = g.dbm.get_engine("main")
METADATA = make_metadata(ENGINE)

calls = sa.Table(
    "llm_calls", METADATA,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("task", sa.String, nullable=False),
    sa.Column("server", sa.String, nullable=True),
    sa.Column("model", sa.String, nullable=True),
    sa.Column("started", sa.DateTime(timezone=True), nullable=False),
    sa.Column("ms", sa.Integer, nullable=True),
    sa.Column("prompt_tokens", sa.Integer, nullable=True),
    sa.Column("answer_tokens", sa.Integer, nullable=True),
    # what it was about, for finding it again (e.g. "feed:12")
    sa.Column("ref", sa.String, nullable=True),
    sa.Column("subject", sa.Text, nullable=True),
    sa.Column("request", sa.Text, nullable=True),
    sa.Column("answer", sa.Text, nullable=True),
    sa.Column("thinking", sa.Text, nullable=True),
    sa.Column("error", sa.Text, nullable=True),
    # what tippr did with the answer (a code of the task's) and a note
    sa.Column("outcome", sa.String, nullable=True),
    sa.Column("note", sa.Text, nullable=True),
    sa.Column("link_id", sa.BigInteger, nullable=True),
    # what else the answer said, as words ("nsfw", "spam"), shown with it
    sa.Column("flags", sa.String, nullable=True),
)
create_table(calls, [index_str(calls, "started", "started"),
                     index_str(calls, "ref", "ref")])


def _add_new_columns():
    """create_table doesn't change a table that exists."""
    if not g.db_create_tables:
        return
    try:
        have = {col["name"] for col in sa.inspect(ENGINE).get_columns(
            "llm_calls")}
        with ENGINE.begin() as conn:
            if "flags" not in have:
                conn.execute(sa.text(
                    "ALTER TABLE llm_calls ADD COLUMN flags varchar"))
    except sa.exc.SQLAlchemyError as e:
        g.log.warning("llm: couldn't add the new columns: %s", e)


_add_new_columns()


class LLMError(Exception):
    pass


class LLMUnreachable(LLMError):
    """The server didn't answer (or answered with an error), as opposed to
    an answer that didn't make sense."""


# when a job's time is up (time_limit): ask() starts no call after it
_deadline = None

# server id -> until when its backup address goes first (this process only)
_main_down = {}


class time_limit:
    """with time_limit(seconds): no call starts after that many seconds;
    ask() raises LLMUnreachable instead, which the jobs treat as "stop for
    now" and go on with next run. So a backlog doesn't keep the one model
    busy for an hour."""
    def __init__(self, seconds):
        self.seconds = seconds

    def __enter__(self):
        global _deadline
        self.previous, _deadline = _deadline, time.time() + self.seconds
        return self

    def __exit__(self, *exc):
        global _deadline
        _deadline = self.previous



def _now():
    return datetime.now(g.tz)


###############################################################################
# Settings
###############################################################################

def _settings():
    data = site_settings.get_settings(GROUP)
    data.setdefault("servers", [])
    data.setdefault("tasks", {})
    return data


def _clean_server(server):
    try:
        context = max(0, int(server.get("context") or 0))
    except (TypeError, ValueError):
        context = 0
    try:
        timeout = int(server.get("timeout") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    think = server.get("think") or ""
    return dict(
        id=server.get("id") or "",
        name=(server.get("name") or "").strip(),
        url=(server.get("url") or "").strip().rstrip("/"),
        backup_url=(server.get("backup_url") or "").strip().rstrip("/"),
        key=server.get("key") or "",
        model=(server.get("model") or "").strip(),
        think=think if think in THINK_CHOICES else "",
        context=context,
        timeout=min(MAX_TIMEOUT, max(5, timeout)),
        images=bool(server.get("images")),
    )


def servers():
    return [_clean_server(s) for s in _settings()["servers"]]


def get_server(server_id):
    for server in servers():
        if server["id"] == server_id:
            return server
    return None


def save_server(values, server_id=None):
    """Add a server (no server_id) or change one; a blank key keeps the
    saved one. Returns its id."""
    data = _settings()
    values = {k: v for k, v in values.items() if k in SERVER_FIELDS}
    if server_id:
        for server in data["servers"]:
            if server.get("id") == server_id:
                if not values.get("key"):
                    values.pop("key", None)
                server.update(values)
                break
        else:
            raise LLMError("no such server")
    else:
        server_id = uuid.uuid4().hex[:8]
        data["servers"].append(dict(values, id=server_id))
    site_settings.save_settings(GROUP, data)
    return server_id


def forget_key(server_id):
    data = _settings()
    for server in data["servers"]:
        if server.get("id") == server_id:
            server["key"] = ""
    site_settings.save_settings(GROUP, data)


def remove_server(server_id):
    """Take a server off; the tasks that used it are left without one
    (off)."""
    data = _settings()
    data["servers"] = [s for s in data["servers"] if s.get("id") != server_id]
    for task in data["tasks"].values():
        if task.get("server") == server_id:
            task["server"] = ""
    site_settings.save_settings(GROUP, data)


def task_settings(task):
    """{"server": its id or "", "mode": "advise" or, for a task that can
    act (TASK_MODES), what's saved}."""
    saved = _settings()["tasks"].get(task) or {}
    mode = saved.get("mode")
    return dict(server=saved.get("server") or "",
                mode=mode if mode in TASK_MODES.get(task, ()) else "advise")


def save_task(task, server_id, mode=None):
    if task not in TASKS:
        raise LLMError("no such task")
    data = _settings()
    data["tasks"][task] = dict(
        server=server_id or "",
        mode=mode if mode in TASK_MODES.get(task, ()) else "advise")
    site_settings.save_settings(GROUP, data)


def task_server(task):
    """The server the task uses, or None while it's off."""
    server_id = task_settings(task)["server"]
    return get_server(server_id) if server_id else None


def enabled(task):
    return task_server(task) is not None


###############################################################################
# Calling a model
###############################################################################

def _headers(server):
    headers = {"Content-Type": "application/json"}
    if server["key"]:
        headers["Authorization"] = "Bearer %s" % server["key"]
    return headers


def request_body(server, messages, schema=None, images=None):
    """The body of an Ollama /api/chat request. images (bytes) go with the
    last message."""
    import base64
    body = {"model": server["model"], "messages": [dict(m) for m in messages],
            "stream": False}
    if schema:
        body["format"] = schema
    think = server["think"]
    if think in ("on", "off"):
        body["think"] = think == "on"
    elif think:
        body["think"] = think
    if server["context"]:
        body["options"] = {"num_ctx": server["context"]}
    if images:
        body["messages"][-1]["images"] = [
            base64.b64encode(image).decode("ascii") for image in images]
    return body


_OBJECT_RE = re.compile(r"\{.*\}", re.S)


def parse_answer(content, schema=None):
    """The model's answer: with a schema, the JSON object it was asked
    for (also when it's wrapped in a code fence or other words), checked
    for the schema's required fields and enums; otherwise the text."""
    content = (content or "").strip()
    if not schema:
        return content
    try:
        answer = json.loads(content)
    except ValueError:
        found = _OBJECT_RE.search(content)
        try:
            answer = json.loads(found.group(0)) if found else None
        except ValueError:
            answer = None
    if not isinstance(answer, dict):
        raise LLMError("the model didn't answer with JSON")
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in answer:
            raise LLMError("the answer has no %s" % name)
    for name, prop in properties.items():
        if "enum" in prop and name in answer and answer[name] not in prop["enum"]:
            raise LLMError("the answer's %s, %r, isn't one of the choices"
                           % (name, answer[name]))
    return answer


def _post(url, server, body):
    try:
        return requests.post(url + "/api/chat", json=body,
                             headers=_headers(server),
                             timeout=(CONNECT_TIMEOUT, server["timeout"]))
    except requests.Timeout:
        raise LLMUnreachable("no answer within %d seconds" % server["timeout"])
    except requests.RequestException as e:
        raise LLMUnreachable("couldn't reach the server: %s" % e)


def chat(server, messages, schema=None, images=None):
    """Ask the server's model. Returns a dict: answer (parse_answer's),
    thinking, prompt_tokens, answer_tokens, ms, backup (whether the backup
    address answered). Raises LLMError.

    The backup address (same model and key) is asked only when the main
    one can't be reached, times out or fails (5xx); a 4xx is the request's
    fault. After the main one fails, the backup goes first for
    MAIN_DOWN_SECONDS, so each call doesn't wait on a server that's down."""
    if not server["url"] or not server["model"]:
        raise LLMError("the server needs an address and a model")
    if images and not server["images"]:
        raise LLMError("this server isn't set to read images")
    body = request_body(server, messages, schema, images)
    main, backup = server["url"], server.get("backup_url") or ""
    urls = [main, backup] if backup and backup != main else [main]
    if len(urls) > 1 and _main_down.get(server["id"], 0) > time.time():
        urls.reverse()

    def named(url, what):
        if len(urls) == 1:
            return what
        return "%s: %s" % ("the main address" if url == main
                           else "the backup", what)

    def main_failed(url):
        if url == main and len(urls) > 1:
            _main_down[server["id"]] = time.time() + MAIN_DOWN_SECONDS

    started = time.monotonic()
    failed = []
    for i, url in enumerate(urls):
        last = i == len(urls) - 1
        try:
            resp = _post(url, server, body)
        except LLMUnreachable as e:
            failed.append(named(url, str(e)))
            main_failed(url)
            if last:
                raise LLMUnreachable("; ".join(failed))
            continue
        if resp.status_code >= 500 and not last:
            failed.append(named(url, "the server said %s" % resp.status_code))
            main_failed(url)
            continue
        if url == main:
            _main_down.pop(server["id"], None)
        break
    ms = int((time.monotonic() - started) * 1000)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200:
        raise LLMUnreachable("; ".join(failed + [named(url, "the server said %s: %s" % (
            resp.status_code, data.get("error") or resp.text[:300]))]))
    message = data.get("message") or {}
    return dict(answer=parse_answer(message.get("content"), schema),
                thinking=message.get("thinking") or "",
                prompt_tokens=data.get("prompt_eval_count"),
                answer_tokens=data.get("eval_count"), ms=ms,
                backup=url != main)


def _kept(text):
    return text[:MAX_KEPT_TEXT] if text else text


def prompt_text(messages):
    """The whole prompt as kept in the log: each message under its role."""
    return "\n\n".join("[%s]\n%s" % (m["role"], m["content"])
                       for m in messages)


def ask(task, messages, schema=None, images=None, ref=None, subject=None):
    """chat() with the task's server, kept in the log. Returns (the answer,
    the log entry's id, for finish()). Raises LLMError when the task is
    off or the call fails (that's logged too, with the id on the error)."""
    server = task_server(task)
    if not server:
        raise LLMError("no server is set for this task")
    if _deadline is not None and time.time() >= _deadline:
        raise LLMUnreachable("this run's time is up; the rest wait for the "
                             "next one")
    row = dict(task=task, server=server["name"], model=server["model"],
               started=_now(), ref=ref, subject=_kept(subject),
               request=_kept(prompt_text(messages)))
    try:
        result = chat(server, messages, schema, images)
    except LLMError as e:
        e.call_id = _log(dict(row, error=str(e)[:1000]))
        raise
    answer = result["answer"]
    if result.get("backup"):
        row["server"] = "%s (backup)" % server["name"]
    call_id = _log(dict(
        row, ms=result["ms"], prompt_tokens=result["prompt_tokens"],
        answer_tokens=result["answer_tokens"],
        thinking=_kept(result["thinking"]),
        answer=_kept(answer if isinstance(answer, str)
                     else json.dumps(answer, ensure_ascii=False))))
    return answer, call_id


def _log(row):
    try:
        with ENGINE.begin() as conn:
            return conn.execute(calls.insert().values(**row)
                                ).inserted_primary_key[0]
    except Exception:
        g.log.exception("llm: couldn't log a %s call", row.get("task"))
        return None


def finish(call_id, outcome, note=None, link_id=None, flags=None):
    """Note what tippr did with a call's answer."""
    if not call_id:
        return
    try:
        with ENGINE.begin() as conn:
            conn.execute(calls.update().where(calls.c.id == call_id).values(
                outcome=outcome, note=(note or None) and note[:1000],
                link_id=link_id, flags=flags or None))
    except Exception:
        g.log.exception("llm: couldn't note call %s's outcome", call_id)


def test_server(server):
    """(worked, what to show): test_address() for the main address, and the
    backup's when there is one."""
    worked, said = test_address(dict(server, backup_url=""))
    if not server.get("backup_url"):
        return worked, said
    backup_worked, backup_said = test_address(
        dict(server, url=server["backup_url"], backup_url=""))
    return worked and backup_worked, "%s; %s" % (
        said, "the backup: %s" % backup_said)


def test_address(server):
    """(worked, what to show): whether the model is on the server, then a
    small question with a schema."""
    try:
        resp = requests.get(server["url"] + "/api/tags",
                            headers=_headers(server),
                            timeout=(CONNECT_TIMEOUT, 15))
        names = {m.get("name") for m in resp.json().get("models", [])}
    except (requests.RequestException, ValueError, AttributeError) as e:
        return False, "couldn't list the server's models: %s" % e
    model = server["model"]
    if model not in names and model + ":latest" not in names:
        return False, "the server doesn't have %s; it has %s" % (
            model, ", ".join(sorted(n for n in names if n)) or "no models")
    schema = {"type": "object",
              "properties": {"sum": {"type": "integer"}},
              "required": ["sum"]}
    try:
        result = chat(server, [{"role": "user", "content":
                                "What is 2 + 3? Answer as JSON."}], schema)
    except LLMError as e:
        return False, str(e)
    if result["answer"].get("sum") != 5:
        return False, "the model answered %r to 2 + 3" % result["answer"]
    return True, "%s answered in %.1f s" % (model, result["ms"] / 1000.0)


###############################################################################
# The log
###############################################################################

def recent(task=None, ref=None, outcome=None, limit=100, since=None,
           before=None):
    """The calls, newest logged first; before: only those older than that
    call id (the next page)."""
    query = sa.select(calls).order_by(calls.c.id.desc()).limit(limit)
    if before:
        query = query.where(calls.c.id < before)
    if task:
        query = query.where(calls.c.task == task)
    if ref:
        query = query.where(calls.c.ref == ref)
    if outcome:
        query = query.where(calls.c.outcome == outcome)
    if since:
        query = query.where(calls.c.started >= since)
    with ENGINE.connect() as conn:
        return [dict(r) for r in conn.execute(query).mappings()]


def permalinks(rows, full=False):
    """{link id or ref: the address of what each call was about}: its post
    (link_id), the post or comment it names (ref t3_/t1_), or its ticket.
    full: with the site's domain, for use outside the site."""
    from r2.models import Link
    found = {}
    link_ids = list({r["link_id"] for r in rows if r["link_id"]})
    for link in (Link._byID(link_ids, data=True, return_dict=False,
                            ignore_missing=True) if link_ids else []):
        found[link._id] = link.make_permalink_slow(force_domain=full)
    names = list({r["ref"] for r in rows
                  if r["ref"] and r["ref"].startswith(("t1_", "t3_"))})
    if names:
        from r2.lib.db.thing import Thing
        things = Thing._by_fullname(names, data=True, return_dict=True,
                                    ignore_missing=True)
        for name, thing in things.items():
            try:
                found[name] = thing.make_permalink_slow(force_domain=full)
            except Exception:
                g.log.exception("llm: no address for %s", name)
    site = ("https://%s" % g.domain) if full else ""
    for r in rows:
        if (r["ref"] or "").startswith("ticket:"):
            found[r["ref"]] = "%s/admin/support/%s" % (site, r["ref"][7:])
    return found


EXPORT_LIMIT = 20000
EXPORT_COLUMNS = (
    "started", "task", "ref", "feed", "subject", "outcome", "flags", "note",
    "link", "model", "server", "ms", "prompt_tokens", "answer_tokens",
    "error", "request", "answer", "thinking")


def feed_names(rows):
    """{"feed:id": "its title (/v/its vault)"} for the calls about feeds."""
    from r2.lib import feeds
    from r2.models import Vault
    ids = {int(r["ref"][5:]) for r in rows
           if (r["ref"] or "").startswith("feed:") and r["ref"][5:].isdigit()}
    if not ids:
        return {}
    found = [f for f in feeds.all_feeds() if f["id"] in ids]
    vaults = Vault._byID(list({f["vault_id"] for f in found}), data=True,
                         return_dict=True, ignore_missing=True)
    names = {}
    for f in found:
        vault = vaults.get(f["vault_id"])
        names["feed:%d" % f["id"]] = "%s%s" % (
            f["feed_title"] or f["url"],
            " (/v/%s)" % vault.name if vault else "")
    return names


def export(task=None, ref=None, outcome=None, days=None):
    """The calls as a CSV (newest first), narrowed like /admin/llm, for
    reading in a spreadsheet or handing to someone to judge the answers."""
    import csv
    import io

    from r2.lib.vault_list import _safe
    since = _now() - timedelta(days=days) if days else None
    rows = recent(task, ref, outcome, limit=EXPORT_LIMIT, since=since)
    links = permalinks(rows, full=True)
    feeds = feed_names(rows)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    for r in rows:
        link = links.get(r["link_id"] or r["ref"]) or ""
        values = dict(r, link=link, feed=feeds.get(r["ref"], ""),
                      started=r["started"].astimezone(
                          timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
        writer.writerow([_safe("" if values[c] is None else str(values[c]))
                         for c in EXPORT_COLUMNS])
    return out.getvalue()


def latest(task, ref_prefix, answered=True):
    """{ref: the task's latest call about it (answered: only the ones the
    model answered), for the refs that start with ref_prefix (e.g.
    "feed:")."""
    query = (sa.select(calls)
             .where(calls.c.task == task,
                    calls.c.ref.startswith(ref_prefix))
             .order_by(calls.c.ref, calls.c.started.desc())
             .distinct(calls.c.ref))
    if answered:
        query = query.where(calls.c.error.is_(None))
    with ENGINE.connect() as conn:
        return {r["ref"]: dict(r) for r in conn.execute(query).mappings()}


def summary(days=7, task=None, ref=None):
    """{"calls", "errors", "ms" (average), "outcomes": {outcome: count}}
    for the last days."""
    since = _now() - timedelta(days=days)
    where = [calls.c.started >= since]
    if task:
        where.append(calls.c.task == task)
    if ref:
        where.append(calls.c.ref == ref)
    with ENGINE.connect() as conn:
        rows = conn.execute(
            sa.select(calls.c.outcome, calls.c.error.isnot(None),
                      sa.func.count(), sa.func.avg(calls.c.ms))
            .where(*where)
            .group_by(calls.c.outcome, calls.c.error.isnot(None))).all()
    result = dict(calls=0, errors=0, ms=None, outcomes={})
    total_ms, timed = 0.0, 0
    for outcome, failed, count, avg_ms in rows:
        result["calls"] += count
        if failed:
            result["errors"] += count
        elif avg_ms is not None:
            total_ms += float(avg_ms) * count
            timed += count
        if outcome:
            result["outcomes"][outcome] = (
                result["outcomes"].get(outcome, 0) + count)
    if timed:
        result["ms"] = int(total_ms / timed)
    return result


def sweep():
    """Forget calls older than KEEP_DAYS."""
    with ENGINE.begin() as conn:
        conn.execute(calls.delete().where(
            calls.c.started < _now() - timedelta(days=KEEP_DAYS)))
