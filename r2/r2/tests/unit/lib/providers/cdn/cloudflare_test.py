#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.tests import TipprTestCase


class TestCloudflareProvider(TipprTestCase):
    def setUp(self):
        super().setUp()
        from r2.lib.providers.cdn import cloudflare
        self.module = cloudflare
        self.provider = cloudflare.CloudFlareCdnProvider()

    def location(self, country, remote="127.0.0.1"):
        environ = {"REMOTE_ADDR": remote}
        if country is not None:
            environ["HTTP_X_TIPPR_CLOUDFLARE_COUNTRY"] = country
        return self.provider.get_client_location(environ)

    def test_country_from_nginx(self):
        self.assertEqual(self.location("DE"), "DE")
        self.assertEqual(self.location("gb"), "GB")

    def test_no_country(self):
        self.assertIsNone(self.location(None))
        self.assertIsNone(self.location(""))

    def test_codes_that_arent_countries(self):
        self.assertIsNone(self.location("XX"))
        self.assertIsNone(self.location("T1"))
        self.assertIsNone(self.location("DEU"))

    def test_only_from_the_local_proxy(self):
        # the header is nginx's; straight from the internet it's a guess
        self.assertIsNone(self.location("DE", remote="8.8.8.8"))
        self.assertEqual(self.location("DE", remote="10.0.0.5"), "DE")

    def test_the_address_is_left_to_nginx(self):
        self.assertIsNone(self.provider.get_client_ip(
            {"HTTP_CF_CONNECTING_IP": "203.0.113.9"}))

    def purge(self, url, zone="zone1", token="tok", ok=True):
        g = SimpleNamespace(
            cloudflare_zone_id=zone,
            secrets={"cloudflare_api_token": token} if token else {},
            stats=MagicMock(), log=MagicMock())
        response = SimpleNamespace(ok=ok, status_code=200 if ok else 403,
                                   text="")
        with patch.object(self.module, "g", g), \
                patch.object(self.module.requests, "post",
                             return_value=response) as post:
            return self.provider.purge_content(url), post

    def test_purge_both_schemes(self):
        done, post = self.purge("https://example.com/v/a/")
        self.assertTrue(done)
        args, kwargs = post.call_args
        self.assertEqual(
            args[0],
            "https://api.cloudflare.com/client/v4/zones/zone1/purge_cache")
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer tok"})
        self.assertEqual(kwargs["json"], {"files": [
            "https://example.com/v/a/", "http://example.com/v/a/"]})

    def test_purge_needs_zone_and_token(self):
        self.assertFalse(self.purge("https://example.com/", zone="")[0])
        self.assertFalse(self.purge("https://example.com/", token="")[0])

    def test_purge_refused(self):
        self.assertFalse(self.purge("https://example.com/", ok=False)[0])
