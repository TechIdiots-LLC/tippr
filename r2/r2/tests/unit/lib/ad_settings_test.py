#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""Which pages may show ads (r2.lib.ad_settings.ads_allowed_here)."""

from types import SimpleNamespace
from unittest.mock import patch

from r2.lib import ad_settings
from r2.tests import TipprTestCase


class TestAdsAllowedHere(TipprTestCase):
    def allowed(self, path="/v/pics/", admin_page="", user=None):
        c = SimpleNamespace(admin_page=admin_page, user_is_loggedin=bool(user),
                            user=user,
                            site=SimpleNamespace(allow_ads=True, over_18=False))
        with patch.object(ad_settings, "c", c), \
                patch.object(ad_settings, "request", SimpleNamespace(path=path)), \
                patch.object(ad_settings, "g", SimpleNamespace(disable_ads=False)):
            return ad_settings.ads_allowed_here()

    def test_ordinary_pages(self):
        self.assertTrue(self.allowed())

    def test_never_on_admin_pages(self):
        self.assertFalse(self.allowed("/admin/feeds"))
        self.assertFalse(self.allowed("/admin"))
        # (an AdminPage wherever it's served)
        self.assertFalse(self.allowed("/elsewhere", admin_page=True))

    def test_gold_is_ad_free_unless_the_member_opts_in(self):
        gold = SimpleNamespace(gold=True, pref_hide_ads=True)
        self.assertFalse(self.allowed(user=gold))
        gold.pref_hide_ads = False
        self.assertTrue(self.allowed(user=gold))
        self.assertTrue(self.allowed(user=SimpleNamespace(gold=False, pref_hide_ads=True)))

    def test_hide_ads_is_on_for_every_account_until_changed(self):
        from r2.models import Account
        self.assertIs(Account._defaults["pref_hide_ads"], True)
