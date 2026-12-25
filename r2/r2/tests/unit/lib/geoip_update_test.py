#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""scripts/update_geoip.py and scripts/geoip_service.py."""

import gzip
import importlib.util
import os
import tempfile
import time
import unittest
from unittest import mock

import r2

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(r2.__file__)))), "scripts")


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(SCRIPTS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeReader:
    """A country database: answers from a dict, as maxminddb's reader."""

    def __init__(self, answers, kind="Country"):
        self.answers = answers
        self.kind = kind

    def get(self, ip):
        if ip == "not an ip":
            raise ValueError(ip)
        return self.answers.get(ip)

    def metadata(self):
        return mock.Mock(database_type=self.kind)

    def close(self):
        pass


COUNTRY_DB = FakeReader({"8.8.8.8": {"country": {"iso_code": "US"}}})


class TestUpdateGeoip(unittest.TestCase):
    def setUp(self):
        self.updater = load("update_geoip")
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "geoip", "country.mmdb")
        self.opened = mock.patch.object(
            self.updater.maxminddb, "open_database", return_value=COUNTRY_DB)
        self.opened.start()
        self.addCleanup(self.opened.stop)

    def fetch_writing(self, data):
        def fetch(url, path):
            self.fetched = url
            with open(path, "wb") as f:
                f.write(data)
        return fetch

    def files_left(self):
        return sorted(os.listdir(os.path.dirname(self.path)))

    def test_fetches_when_missing(self):
        done = self.updater.update(
            self.path, "https://example.test/c.mmdb",
            fetch=self.fetch_writing(b"x" * self.updater.MIN_BYTES))
        self.assertIn("fetched https://example.test/c.mmdb", done)
        self.assertEqual(os.path.getsize(self.path), self.updater.MIN_BYTES)
        self.assertEqual(self.files_left(), ["country.mmdb"])

    def test_a_recent_copy_is_kept(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path, "wb").close()
        fetch = mock.Mock()
        self.assertEqual(self.updater.update(self.path, fetch=fetch),
                         "up to date")
        fetch.assert_not_called()
        # an old one is replaced, and so is a recent one with force
        for force, age in ((False, 7 * 86400), (True, 0)):
            os.utime(self.path, (time.time() - age,) * 2)
            self.updater.update(self.path, force=force, fetch=self.fetch_writing(
                b"y" * self.updater.MIN_BYTES))
            self.assertEqual(os.path.getsize(self.path),
                             self.updater.MIN_BYTES)
            os.truncate(self.path, 0)

    def test_gz_is_unpacked(self):
        data = gzip.compress(b"z" * self.updater.MIN_BYTES)
        self.updater.update(self.path, "https://example.test/c.mmdb.gz",
                            fetch=self.fetch_writing(data))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(3), b"zzz")

    def test_a_bad_download_leaves_the_copy_there(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(b"old")
        os.utime(self.path, (0, 0))
        not_countries = FakeReader({"8.8.8.8": {"asn": 15169}}, kind="ASN")
        cases = [
            (b"<html>error</html>", COUNTRY_DB, "too small"),
            (b"x" * self.updater.MIN_BYTES, not_countries, "doesn't give"),
        ]
        for data, reader, why in cases:
            with mock.patch.object(self.updater.maxminddb, "open_database",
                                   return_value=reader):
                with self.assertRaisesRegex(RuntimeError, why):
                    self.updater.update(self.path,
                                        fetch=self.fetch_writing(data))
            with open(self.path, "rb") as f:
                self.assertEqual(f.read(), b"old")
            self.assertEqual(self.files_left(), ["country.mmdb"])

    def test_main_exits_1_when_nothing_could_be_fetched(self):
        def fail(url, path):
            raise OSError("no network")
        with mock.patch.object(self.updater, "download", fail), \
                mock.patch("sys.stderr"):
            self.assertEqual(self.updater.main([self.path]), 1)


class TestGeoipService(unittest.TestCase):
    def setUp(self):
        self.service = load("geoip_service")

    def test_country(self):
        reader = FakeReader({
            "1.1.1.1": {"country": {"iso_code": "au"}, "country_code": "AU"},
            "2.2.2.2": {"country_code": "FR"},
            "3.3.3.3": {"country": {"iso_code": "DE",
                                    "names": {"en": "Germany!"}}},
        })
        country = self.service.country
        self.assertEqual(country(reader, "1.1.1.1"),
                         {"country_code": "AU", "country_name": "Australia"})
        self.assertEqual(country(reader, "2.2.2.2")["country_name"], "France")
        self.assertEqual(country(reader, "3.3.3.3")["country_name"],
                         "Germany!")
        self.assertIsNone(country(reader, "10.0.0.1"))
        self.assertIsNone(country(reader, "not an ip"))

    def test_the_route(self):
        reader = FakeReader({"8.8.8.8": {"country": {"iso_code": "US"}}})
        client = self.service.application.test_client()
        with mock.patch.object(self.service.database, "get",
                               return_value=reader):
            data = client.get("/geoip/8.8.8.8+10.0.0.1").get_json()
        self.assertEqual(data, {
            "8.8.8.8": {"country_code": "US",
                        "country_name": "United States"},
            "10.0.0.1": None})
        with mock.patch.object(self.service.database, "get",
                               return_value=None):
            self.assertEqual(client.get("/geoip/8.8.8.8").get_json(), {})

    def test_a_new_copy_is_opened(self):
        path = os.path.join(tempfile.mkdtemp(), "country.mmdb")
        database = self.service.CountryDatabase(path)
        opened = []

        def open_database(p):
            opened.append(p)
            return FakeReader({})
        with mock.patch.object(self.service.maxminddb, "open_database",
                               open_database):
            self.assertIsNone(database.get())       # no file yet
            open(path, "wb").close()
            first = database.get()
            self.assertIs(database.get(), first)    # same file: kept open
            os.utime(path, (time.time() + 60,) * 2)
            self.assertIsNot(database.get(), first)
        self.assertEqual(opened, [path, path])
