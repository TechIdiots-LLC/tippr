#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

import json
from types import SimpleNamespace
from unittest.mock import patch

from r2.tests import TipprControllerTestCase


class TestHealth(TipprControllerTestCase):
    def call(self, action, ip):
        # (imported here: the controllers need the test case's setUp first)
        from r2.controllers import health
        controller = health.HealthController.__new__(health.HealthController)
        with patch.object(health, "request", SimpleNamespace(ip=ip, environ={})), \
                patch.object(health, "response", SimpleNamespace()), \
                patch.object(health, "abort", side_effect=LookupError), \
                patch.object(health, "g", SimpleNamespace(versions={"r2": "abc123"})), \
                patch.object(health.promote, "health_check", return_value={}):
            return getattr(controller, action)()

    def test_the_internet_gets_ok_and_no_versions(self):
        self.assertEqual(json.loads(self.call("GET_health", "93.184.216.34")), {"status": "ok"})

    def test_the_proxy_and_the_server_get_versions(self):
        for ip in ("127.0.0.1", "10.0.0.5"):
            self.assertEqual(json.loads(self.call("GET_health", ip)), {"r2": "abc123"})

    def test_cache_and_ad_health_are_inside_only(self):
        for action in ("GET_cachehealth", "GET_promohealth"):
            with self.assertRaises(LookupError):
                self.call(action, "93.184.216.34")
        self.assertEqual(json.loads(self.call("GET_promohealth", "10.0.0.5")), {})
