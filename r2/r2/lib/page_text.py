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
"""The text of a page a member linked to, for a language model to read
(r2.lib.second_look).

read(url) fetches the page (public addresses only, r2.lib.safe_fetch) and
gives its title, description and the start of its article text, without
menus, scripts and what the page hides from visitors. PageUnread says why
when there's nothing to judge: it didn't load, isn't a web page, is
paywalled, or has next to no text (a page drawn by scripts, a bot check).
"""

import re
import time
import urllib.error
import urllib.request

from bs4 import BeautifulSoup
from pylons import app_globals as g

from r2.lib import safe_fetch

TIMEOUT = 10
# the whole page, however slowly it comes
MAX_SECONDS = 20
MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 4000
MIN_TEXT = 200

_NOT_TEXT = ["script", "style", "noscript", "template", "svg", "iframe",
             "nav", "header", "footer", "aside", "form", "button"]
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|"
                     r"font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?![.\d])",
                     re.I)


class PageUnread(Exception):
    """There's no text to judge; str() says why."""


def _squeeze(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _meta(soup, *names):
    for name in names:
        tag = (soup.find("meta", property=name) or
               soup.find("meta", attrs={"name": name}))
        if tag and _squeeze(tag.get("content")):
            return _squeeze(tag["content"])
    return ""


def _hidden(tag):
    return (tag.has_attr("hidden") or tag.get("aria-hidden") == "true" or
            bool(_HIDDEN.search(tag.get("style") or "")))


def extract(content):
    """{"title", "description", "text"} of a page's HTML (bytes)."""
    from r2.lib.media import page_is_paywalled
    soup = BeautifulSoup(content, "html.parser")
    if page_is_paywalled(soup):
        raise PageUnread("it's behind a paywall")
    title = _meta(soup, "og:title")
    if not title and soup.title:
        title = _squeeze(soup.title.get_text())
    description = _meta(soup, "og:description", "description")
    for tag in soup.find_all(_NOT_TEXT):
        tag.decompose()
    for tag in soup.find_all(_hidden):
        # (one inside another that's gone already)
        if not tag.decomposed:
            tag.decompose()
    text = ""
    for part in (soup.find("article"), soup.find("main"), soup.body, soup):
        if part is not None:
            text = _squeeze(part.get_text(" "))
            if len(text) >= MIN_TEXT:
                break
    if len(text) + len(description) < MIN_TEXT:
        raise PageUnread("it has next to no text")
    return {"title": title[:300], "description": description[:500],
            "text": text[:MAX_TEXT]}


def _fetch(url):
    """(the page's address after redirects, its first MAX_BYTES)"""
    if not url.startswith(("http://", "https://")):
        raise PageUnread("it isn't a web address")
    headers = {"Accept": "text/html,application/xhtml+xml"}
    if g.useragent:
        headers["User-Agent"] = g.useragent
    deadline = time.monotonic() + MAX_SECONDS
    try:
        response = safe_fetch.urlopen(
            urllib.request.Request(url, headers=headers), timeout=TIMEOUT)
        try:
            kind = (response.headers.get("Content-Type") or "").lower()
            if "html" not in kind:
                raise PageUnread("it isn't a web page (%s)" % (
                    kind.split(";")[0][:60] or "no type"))
            chunks, size = [], 0
            while size < MAX_BYTES:
                if time.monotonic() > deadline:
                    raise PageUnread("it took too long to load")
                chunk = response.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            return response.geturl() or url, b"".join(chunks)
        finally:
            response.close()
    except urllib.error.HTTPError as e:
        raise PageUnread("it answered with an error (%s)" % e.code)
    except PageUnread:
        raise
    except Exception as e:
        # (a member's address: whatever goes wrong, it's just not readable)
        g.log.info("page_text: couldn't read %s: %s", url, e)
        raise PageUnread("it couldn't be loaded")


def read(url):
    """{"url" (after redirects), "title", "description", "text"}. Raises
    PageUnread."""
    final_url, content = _fetch(url)
    try:
        page = extract(content)
    except PageUnread:
        raise
    except Exception as e:
        g.log.info("page_text: couldn't make sense of %s: %s", url, e)
        raise PageUnread("it couldn't be made sense of")
    return dict(page, url=final_url)
