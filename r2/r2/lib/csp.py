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
"""The Content Security Policy pages are sent with, and what browsers report
about it, for /admin/errors.

The policy limits where scripts may come from: this site, its static
domain and the outside services it's set up to use; the pages have no
inline scripts or handlers (data-click, page-setup.js and JSON blocks
instead) and nothing evals. `csp_mode`:

- report-only (the default): Content-Security-Policy-Report-Only, which
  blocks nothing; browsers report to /csp-report what it would have
  blocked. `csp_report_sample` is the share of pages that carry it
  (admins' pages always do).
- enforce: Content-Security-Policy on every page, still reporting what
  it blocks. Once a site's reports are quiet.
- off: nothing.

Reports are grouped by what was blocked and where, with a count, when they
were first and last seen and the last page, in the hardcache, capped at
MAX_GROUPS; each process adds up its own and writes them out every
FLUSH_SECONDS.
"""

import hashlib
import json
import random
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from pylons import app_globals as g
from pylons import tmpl_context as c

REPORT_PATH = "/csp-report"
KEY = "csp-reports"
MAX_GROUPS = 100
KEEP_SECONDS = 30 * 86400
MAX_BODY = 64 * 1024
FLUSH_SECONDS = 30
DEFAULT_SAMPLE = 0.1

MODES = ("off", "report-only", "enforce")
# its bot detector: a small script that adds the real one from fd.
CLEANTALK_SOURCES = ["https://moderate.cleantalk.org",
                     "https://fd.cleantalk.org"]
GOOGLE_TAG_ORIGIN = "https://www.googletagmanager.com"
# a captcha's widget script, and what it loads in turn
CAPTCHA_SOURCES = {
    "turnstile": ["https://challenges.cloudflare.com"],
    "hcaptcha": ["https://js.hcaptcha.com", "https://*.hcaptcha.com"],
    "recaptcha": ["https://www.google.com/recaptcha/",
                  "https://www.gstatic.com/recaptcha/"],
}
# AdSense's loader and the scripts it adds (the reports on /admin/errors
# show any it adds that these miss)
ADSENSE_SOURCES = [
    "https://pagead2.googlesyndication.com",
    "https://*.googlesyndication.com",
    "https://*.doubleclick.net",
    "https://*.googleadservices.com",
    "https://adservice.google.com",
    "https://*.adtrafficquality.google",
]


def mode():
    value = (g.config.get("csp_mode") or "report-only").strip().lower()
    return value if value in MODES else "report-only"


def _sample():
    try:
        return float(g.config.get("csp_report_sample", DEFAULT_SAMPLE))
    except (TypeError, ValueError):
        return DEFAULT_SAMPLE



def script_sources():
    """Where the pages' scripts may come from, as CSP sources."""
    from r2.lib import ad_settings, antispam

    sources = ["'self'"]
    if g.static_domain:
        sources.append(g.static_domain)

    spam = antispam.settings()
    sources += CAPTCHA_SOURCES.get(spam["captcha_provider"], [])
    if spam["cleantalk_enabled"]:
        sources += CLEANTALK_SOURCES

    if ad_settings.adsense_configured():
        sources += ADSENSE_SOURCES
    if getattr(g, "google_analytics_id", None):
        sources.append(GOOGLE_TAG_ORIGIN)
    return sources


def policy():
    return "; ".join((
        # report-sample: the reports quote the start of an inline script
        "script-src %s 'report-sample'" % " ".join(script_sources()),
        "object-src 'none'",
        "base-uri 'self'",
        # not report-to: Chrome then skips report-uri, and Firefox lacks it
        "report-uri " + REPORT_PATH,
    ))


def add_header(response):
    """Add the policy to an HTML page, if this one carries it."""
    if mode() == "off":
        return
    _maybe_flush()
    if g.uncompressedJS:
        # development: each file's own script tag, the data and
        # translations inline (r2.lib.js), and less.js in the browser
        return
    if getattr(c, "csp_exempt", False):
        return
    if not (response.content_type or "").startswith("text/html"):
        return
    enforce = mode() == "enforce"
    # (enforced, every page has it; reported only, a share of them)
    if not (enforce or getattr(c, "user_is_admin", False) or
            random.random() < _sample()):
        return
    try:
        value = policy()
    except Exception:
        g.log.exception("csp: couldn't build the policy")
        return
    name = ("Content-Security-Policy" if enforce else
            "Content-Security-Policy-Report-Only")
    response.headers[name] = value


def _without_query(url):
    """A URL without its query and fragment (they can hold tokens)."""
    url = str(url or "")[:500]
    if url.startswith(("data:", "blob:")):
        return url.split(":", 1)[0]
    if "://" not in url:
        # "inline", "eval" and the like
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return "?"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _reports(body):
    """The violations in a report request, in one shape: one
    {"csp-report": {...}} (report-uri), or a list of {"type":
    "csp-violation", "body": {...}} (the Reporting API's format)."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError, UnicodeDecodeError):
        return []

    found = []
    if isinstance(data, dict) and isinstance(data.get("csp-report"), dict):
        r = data["csp-report"]
        found.append({
            "directive": r.get("effective-directive") or
                r.get("violated-directive"),
            "blocked": r.get("blocked-uri"),
            "document": r.get("document-uri"),
            "source": r.get("source-file"),
            "line": r.get("line-number"),
            "sample": r.get("script-sample"),
        })
    elif isinstance(data, list):
        for item in data[:20]:
            if not (isinstance(item, dict) and
                    item.get("type") == "csp-violation" and
                    isinstance(item.get("body"), dict)):
                continue
            r = item["body"]
            found.append({
                "directive": r.get("effectiveDirective"),
                "blocked": r.get("blockedURL"),
                "document": r.get("documentURL") or item.get("url"),
                "source": r.get("sourceFile"),
                "line": r.get("lineNumber"),
                "sample": r.get("sample"),
            })

    cleaned = []
    for r in found:
        directive = str(r["directive"] or "").split(" ")[0][:40]
        if not directive:
            continue
        try:
            line = int(r["line"]) if r["line"] is not None else None
        except (TypeError, ValueError):
            line = None
        cleaned.append({
            "directive": directive,
            "blocked": _without_query(r["blocked"]) or "?",
            "document": _without_query(r["document"]),
            "source": _without_query(r["source"]),
            "line": line,
            "sample": str(r["sample"] or "")[:80],
        })
    return cleaned


def _group_key(report):
    if report["blocked"] in ("inline", "eval", "wasm-eval"):
        # the same inline code on many pages is one thing to fix
        what = report["sample"] or report["source"]
    else:
        what = report["blocked"]
    raw = "%s|%s|%s" % (report["directive"], report["blocked"], what)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# a page can break the policy dozens of times, each its own report: each
# process adds them up here and writes them out every FLUSH_SECONDS
_pending = {}
_last_flush = 0.0
_lock = threading.Lock()


def record(body):
    """Add a report request's violations to the groups. Never raises;
    returns how many it added."""
    try:
        reports = _reports(body)
        now = time.time()
        with _lock:
            for report in reports:
                key = _group_key(report)
                entry = _pending.get(key) or {"count": 0, "first": now}
                entry.update(report)
                entry["count"] += 1
                entry["last"] = now
                _pending[key] = entry
        _maybe_flush(now)
        return len(reports)
    except Exception:
        g.log.exception("csp: couldn't record a report")
        return 0


def _maybe_flush(now=None):
    """Write out this process's reports if it's time (pages call this too,
    so they don't wait for the next report)."""
    now = now or time.time()
    if not _pending or now - _last_flush < FLUSH_SECONDS:
        return
    try:
        with _lock:
            if _pending and now - _last_flush >= FLUSH_SECONDS:
                _flush(now)
    except Exception:
        g.log.exception("csp: couldn't write out the reports")


def _flush(now):
    global _last_flush
    _last_flush = now
    if not _pending:
        return
    groups = g.hardcache.get(KEY) or {}
    for key, new in _pending.items():
        entry = groups.get(key) or {"count": 0, "first": new["first"]}
        count = entry["count"] + new["count"]
        entry.update(new)
        entry["count"] = count
        groups[key] = entry
    _pending.clear()
    if len(groups) > MAX_GROUPS:
        newest = sorted(groups.items(), key=lambda kv: kv[1]["last"],
                        reverse=True)[:MAX_GROUPS]
        groups = dict(newest)
    g.hardcache.set(KEY, groups, KEEP_SECONDS)


def recent():
    """The report groups, most recently seen first (this process's are
    written out first; other processes' can be FLUSH_SECONDS behind)."""
    with _lock:
        _flush(time.time())
    groups = g.hardcache.get(KEY) or {}
    return sorted(({"id": k, **v} for k, v in groups.items()),
                  key=lambda e: e["last"], reverse=True)


def clear():
    with _lock:
        _pending.clear()
    g.hardcache.delete(KEY)
