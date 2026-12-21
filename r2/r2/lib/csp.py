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
domain and the outside services it's set up to use. With `csp_mode =
report-only` (the default) it's sent as Content-Security-Policy-Report-Only,
which blocks nothing: browsers report to /csp-report what it would have
blocked, such as the pages' inline scripts and onclick handlers, so they
can be moved into the static scripts before the policy is enforced.
`csp_report_sample` is the share of pages that carry it (admins' pages
always do); `csp_mode = off` sends nothing.

Reports are grouped by what was blocked and where, with a count, when they
were first and last seen and the last page, in the hardcache, capped at
MAX_GROUPS.
"""

import hashlib
import json
import random
import time
from urllib.parse import urlsplit, urlunsplit

from pylons import app_globals as g
from pylons import tmpl_context as c

REPORT_PATH = "/csp-report"
KEY = "csp-reports"
MAX_GROUPS = 100
KEEP_SECONDS = 30 * 86400
MAX_BODY = 64 * 1024
DEFAULT_SAMPLE = 0.1

CLEANTALK_ORIGIN = "https://moderate.cleantalk.org"
ADSENSE_ORIGIN = "https://pagead2.googlesyndication.com"
GOOGLE_TAG_ORIGIN = "https://www.googletagmanager.com"


def mode():
    value = (g.config.get("csp_mode") or "report-only").strip().lower()
    return value if value in ("off", "report-only") else "report-only"


def _sample():
    try:
        return float(g.config.get("csp_report_sample", DEFAULT_SAMPLE))
    except (TypeError, ValueError):
        return DEFAULT_SAMPLE


def _origin(url):
    parts = urlsplit(url)
    return "%s://%s" % (parts.scheme, parts.netloc)


def script_sources():
    """Where the pages' scripts may come from, as CSP sources."""
    from r2.lib import ad_settings, antispam

    sources = ["'self'"]
    if g.static_domain:
        sources.append(g.static_domain)

    spam = antispam.settings()
    widget = antispam.PROVIDERS[spam["captcha_provider"]][1]
    if widget:
        sources.append(_origin(widget))
    if spam["cleantalk_enabled"]:
        sources.append(CLEANTALK_ORIGIN)

    if ad_settings.adsense_configured():
        sources.append(ADSENSE_ORIGIN)
    if getattr(g, "google_analytics_id", None):
        sources.append(GOOGLE_TAG_ORIGIN)
    return sources


def policy():
    return "; ".join((
        # report-sample: the reports quote the start of an inline script
        "script-src %s 'report-sample'" % " ".join(script_sources()),
        "object-src 'none'",
        "base-uri 'self'",
        "report-uri " + REPORT_PATH,
        "report-to csp",
    ))


def add_header(response):
    """Add the policy to an HTML page, if this one carries it."""
    if mode() == "off" or getattr(c, "csp_exempt", False):
        return
    if not (response.content_type or "").startswith("text/html"):
        return
    if not (getattr(c, "user_is_admin", False) or random.random() < _sample()):
        return
    try:
        value = policy()
    except Exception:
        g.log.exception("csp: couldn't build the policy")
        return
    response.headers["Content-Security-Policy-Report-Only"] = value
    response.headers["Reporting-Endpoints"] = 'csp="%s"' % REPORT_PATH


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
    """The violations in a report request, in one shape. Browsers send
    either one {"csp-report": {...}} (report-uri) or a list of
    {"type": "csp-violation", "body": {...}} (report-to)."""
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


def record(body):
    """Add a report request's violations to the groups. Never raises;
    returns how many it added."""
    try:
        reports = _reports(body)
        if not reports:
            return 0
        now = time.time()
        groups = g.hardcache.get(KEY) or {}
        for report in reports:
            key = _group_key(report)
            entry = groups.get(key) or {"count": 0, "first": now}
            entry.update(report)
            entry["count"] += 1
            entry["last"] = now
            groups[key] = entry
        if len(groups) > MAX_GROUPS:
            newest = sorted(groups.items(), key=lambda kv: kv[1]["last"],
                            reverse=True)[:MAX_GROUPS]
            groups = dict(newest)
        g.hardcache.set(KEY, groups, KEEP_SECONDS)
        return len(reports)
    except Exception:
        g.log.exception("csp: couldn't record a report")
        return 0


def recent():
    """The report groups, most recently seen first."""
    groups = g.hardcache.get(KEY) or {}
    return sorted(({"id": k, **v} for k, v in groups.items()),
                  key=lambda e: e["last"], reverse=True)


def clear():
    g.hardcache.delete(KEY)
