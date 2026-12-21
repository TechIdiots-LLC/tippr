#!/usr/bin/env python3
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""Fetch the GeoIP service's country database (scripts/geoip_service.py):

    update_geoip.py [--force] [PATH]

PATH is TIPPR_GEOIP_DB's file (/var/lib/tippr/geoip/country.mmdb unless
set). A copy older than MAX_AGE_DAYS (or none, or --force) is replaced by a
fresh one from TIPPR_GEOIP_SOURCE (ip-location-db's user-country, public
domain, unless set; any MMDB country database, .gz unpacked), but only once
the new file opens and knows a country: a failed fetch leaves the copy there
as it was. The service picks the new copy up by itself.

Exits 0 when the copy is up to date or was replaced, 1 when none could be
fetched.
"""

import argparse
import gzip
import os
import shutil
import sys
import time
import urllib.request

import maxminddb

SOURCE = ("https://github.com/sapics/ip-location-db/releases/download/"
          "latest/user-country.mmdb")
DEFAULT_PATH = "/var/lib/tippr/geoip/country.mmdb"
MAX_AGE_DAYS = 6
# a whole database is several MB; less is an error page or a cut-off download
MIN_BYTES = 1024 * 1024


def country_code(found):
    """The code in a database's answer (country.iso_code, or country_code)."""
    if not isinstance(found, dict):
        return None
    place = found.get("country")
    code = (place.get("iso_code") if isinstance(place, dict) else None) \
        or found.get("country_code")
    return code if isinstance(code, str) and len(code) == 2 else None


def download(url, path):
    request = urllib.request.Request(
        url, headers={"User-Agent": "tippr-geoip-update"})
    with urllib.request.urlopen(request, timeout=300) as response, \
            open(path, "wb") as out:
        shutil.copyfileobj(response, out)


def check(path):
    """Raises unless path is a country database; returns its type."""
    size = os.path.getsize(path)
    if size < MIN_BYTES:
        raise ValueError("too small to be the database (%d bytes)" % size)
    reader = maxminddb.open_database(path)
    try:
        kind = reader.metadata().database_type
        # one that can't place Google's resolver isn't a country database
        if country_code(reader.get("8.8.8.8")) is None:
            raise ValueError("it doesn't give countries (%s)" % kind)
    finally:
        reader.close()
    return kind


def update(path, source=SOURCE, force=False, now=None, fetch=None):
    """What was done; raises RuntimeError when nothing could be fetched."""
    now = time.time() if now is None else now
    fetch = fetch or download
    if (not force and os.path.isfile(path)
            and os.path.getmtime(path) > now - MAX_AGE_DAYS * 86400):
        return "up to date"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fetched, part = path + ".download", path + ".part"
    try:
        fetch(source, fetched)
        if source.split("?")[0].endswith(".gz"):
            with gzip.open(fetched, "rb") as src, open(part, "wb") as out:
                shutil.copyfileobj(src, out)
        else:
            os.replace(fetched, part)
        kind = check(part)
        os.replace(part, path)
        return "fetched %s (%s)" % (source, kind)
    except Exception as e:
        raise RuntimeError("No country database could be fetched from %s: %s"
                           % (source, e))
    finally:
        for leftover in (fetched, part):
            if os.path.exists(leftover):
                os.remove(leftover)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("path", nargs="?",
                   default=os.environ.get("TIPPR_GEOIP_DB") or DEFAULT_PATH)
    p.add_argument("--force", action="store_true",
                   help="fetch a new copy however recent this one is")
    args = p.parse_args(argv)
    source = os.environ.get("TIPPR_GEOIP_SOURCE") or SOURCE
    try:
        print(update(args.path, source, force=args.force))
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
