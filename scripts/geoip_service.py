#!/usr/bin/env python3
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
"""
The GeoIP service: a visitor's country from their IP address, looked up in
a local copy of ip-location-db's user-country database
(https://github.com/sapics/ip-location-db, public domain under the PDDL, so
nothing needs crediting). Nothing about the visitor is sent anywhere.

    GET /geoip/1.2.3.4+5.6.7.8  ->  {"1.2.3.4": {"country_code": "US",
                                     "country_name": "United States"}, ...}

An address the database doesn't know (a private one) is null. The database
is TIPPR_GEOIP_DB's file (/var/lib/tippr/geoip/country.mmdb unless set);
scripts/update_geoip.py keeps it up to date (the tippr-job-update_geoip
timer), and a new copy is picked up without a restart. Any MMDB country
database works (MaxMind's GeoLite2 and DB-IP's too, but those need
crediting). r2 asks it at geoip_location in the ini.
"""

import json
import os

import maxminddb
from babel import Locale
from flask import Flask, make_response

DB_PATH = os.environ.get("TIPPR_GEOIP_DB", "/var/lib/tippr/geoip/country.mmdb")

# English names for the codes (the database has only the codes)
COUNTRY_NAMES = Locale("en").territories

application = Flask(__name__)


class CountryDatabase:
    """The database file, opened again when a new copy replaces it."""

    def __init__(self, path):
        self.path = path
        self.reader = None
        self.mtime = None

    def get(self):
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            return self.reader
        if mtime != self.mtime:
            try:
                self.reader = maxminddb.open_database(self.path)
                self.mtime = mtime
            except (OSError, maxminddb.InvalidDatabaseError) as e:
                application.logger.warning("can't open %s: %s", self.path, e)
        return self.reader


database = CountryDatabase(DB_PATH)


def country(reader, ip):
    """{"country_code", "country_name"} for an address, or None."""
    try:
        found = reader.get(ip)
    except ValueError:  # not an IP address
        return None
    if not isinstance(found, dict):
        return None
    place = found.get("country")
    place = place if isinstance(place, dict) else {}
    # country.iso_code (older files and IPinfo's: country_code)
    code = place.get("iso_code") or found.get("country_code")
    if not isinstance(code, str) or len(code) != 2:
        return None
    code = code.upper()
    name = (place.get("names") or {}).get("en") or COUNTRY_NAMES.get(code, code)
    return {"country_code": code, "country_name": name}


def json_response(result):
    json_output = json.dumps(result, ensure_ascii=False)
    response = make_response(json_output.encode('utf-8'), 200)
    response.headers['Content-Type'] = 'application/json; charset=utf-8'
    return response


@application.route('/geoip/<ips>')
def get_record(ips):
    reader = database.get()
    if reader is None:
        return json_response({})
    return json_response({ip: country(reader, ip) for ip in ips.split('+')})


if __name__ == "__main__":
    application.run()
