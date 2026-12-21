# The contents of this file are subject to the Common Public Attribution
# License Version 1.0. (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://code.reddit.com/LICENSE. The License is based on the Mozilla Public
# License Version 1.1, but Sections 14 and 15 have been added to cover use of
# software over a computer network and provide for limited attribution for the
# Original Developer. In addition, Exhibit A has been modified to be consistent
# with Exhibit B.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is reddit.
#
# The Original Developer is the Initial Developer.  The Initial Developer of
# the Original Code is reddit Inc.
#
# All portions of the code written by reddit are Copyright (c) 2006-2015 reddit
# Inc. All Rights Reserved.
# 
# Portions created by TechIdiots LLC (Tippr) are Copyright (c) 2026
# TechIdiots LLC. All Rights Reserved.
###############################################################################

import ipaddress
import re

import requests
from pylons import app_globals as g

from r2.lib.providers.cdn import CdnProvider

# nginx sets this from Cloudflare's CF-IPCountry, only for connections from
# Cloudflare's addresses (install/tippr.sh, tippr-realip.conf), and always
# overwrites what a client sent
COUNTRY_HEADER = "HTTP_X_TIPPR_CLOUDFLARE_COUNTRY"
COUNTRY_RE = re.compile(r"\A[A-Z]{2}\Z")
# Cloudflare's codes that aren't countries: unknown, Tor
NOT_COUNTRIES = {"XX", "T1"}

PURGE_URL = "https://api.cloudflare.com/client/v4/zones/%s/purge_cache"


def _from_local_proxy(environ):
    try:
        address = ipaddress.ip_address(environ.get("REMOTE_ADDR", ""))
    except ValueError:
        return False
    return address.is_loopback or address.is_private


class CloudFlareCdnProvider(CdnProvider):
    """A site behind Cloudflare (TIPPR_BEHIND_CLOUDFLARE=1).

    nginx already takes the client's address from Cloudflare
    (CF-Connecting-IP, from Cloudflare's ranges only), so this gives the
    visitor's country, saving a GeoIP lookup, and purges cached pages.
    """

    def get_client_ip(self, environ):
        # nginx's X-Forwarded-For (trust_local_proxies) has it
        return None

    def get_client_location(self, environ):
        if not _from_local_proxy(environ):
            return None
        country = environ.get(COUNTRY_HEADER, "").strip().upper()
        if COUNTRY_RE.match(country) and country not in NOT_COUNTRIES:
            return country
        return None

    def purge_content(self, url):
        """Purge a URL (http and https) from Cloudflare's cache: needs
        cloudflare_zone_id and the cloudflare_api_token secret (a token
        with the zone's Cache Purge permission)."""
        zone = getattr(g, "cloudflare_zone_id", None)
        token = g.secrets.get("cloudflare_api_token")
        if not zone or not token:
            return False

        if url.startswith("https://"):
            other = "http://" + url[len("https://"):]
        else:
            other = "https://" + url[len("http://"):]

        with g.stats.get_timer("providers.cloudflare.content_purge"):
            response = requests.post(
                PURGE_URL % zone,
                headers={"Authorization": "Bearer %s" % token},
                json={"files": [url, other]},
                timeout=10,
            )
        if not response.ok:
            g.log.warning("cloudflare: purging %s failed: %s %s",
                          url, response.status_code, response.text[:200])
            return False
        return True
