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
"""What a listing's own address (/, /v/name/, a multi) shows: hot, new or
top. Not rising: it only has posts getting votes right now, so a small
vault would often open on an empty page.

In order: the vault's choice (Vault.default_listing_sort), unless the
member ignores suggested sorts, as they can for comment sorts; the
member's own (pref_default_listing_sort); the site's (default_listing_sort
in the live config); hot. Anything but hot is a redirect from the bare
address to that sort's own (HotController), for pages only: /.json and
/.rss stay hot, as the API documents.
"""

from pylons import app_globals as g

SORTS = ("hot", "new", "top")
DEFAULT = "hot"


def site_default():
    value = g.live_config.get("default_listing_sort") or DEFAULT
    return value if value in SORTS else DEFAULT


def for_listing(site, user=None):
    """The sort site's own address shows user (None: logged out)."""
    from r2.models.vault import Vault
    ignore_vault = bool(user and getattr(user, "pref_ignore_suggested_sort",
                                         False))
    if isinstance(site, Vault) and not ignore_vault:
        vault_sort = getattr(site, "default_listing_sort", None)
        if vault_sort in SORTS:
            return vault_sort
    pref = getattr(user, "pref_default_listing_sort", None) if user else None
    if pref in SORTS:
        return pref
    return site_default()


def redirect_path(fullpath, sort):
    """The bare listing address fullpath (with its query) at sort's own:
    "/v/pics/?count=25" -> "/v/pics/new/?count=25"."""
    path, sep, query = fullpath.partition("?")
    return path.rstrip("/") + "/" + sort + "/" + sep + query
