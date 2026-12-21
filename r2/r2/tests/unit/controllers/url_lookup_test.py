#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from r2.tests import TipprControllerTestCase


class TestDemangleUrl(TipprControllerTestCase):
    def demangle(self, path):
        # (imported here: the controllers need the test case's setUp first)
        from r2.controllers.url_lookup import demangle_url
        return demangle_url(path)

    def test_full_url(self):
        self.assertEqual(self.demangle("/s/https://example.com/a"),
                         "https://example.com/a")

    def test_collapsed_slashes(self):
        # nginx merges // in paths: tippr.net/https://x arrives as /https:/x
        self.assertEqual(self.demangle("/https:/example.com/a"),
                         "https://example.com/a")

    def test_vault_prefix(self):
        self.assertEqual(self.demangle("/v/pics/s/https://example.com/"),
                         "https://example.com/")

    def test_other_protocols_refused(self):
        self.assertIsNone(self.demangle("/s/javascript:alert(1)"))
