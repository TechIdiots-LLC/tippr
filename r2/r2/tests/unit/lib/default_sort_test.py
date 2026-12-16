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
"""What a listing's own address shows (r2.lib.default_sort)."""

from unittest.mock import MagicMock, patch

from r2.lib import default_sort
from r2.models.vault import Frontpage, Vault
from r2.tests import TipprTestCase


def member(sort="", ignore=False):
    return MagicMock(pref_default_listing_sort=sort,
                     pref_ignore_suggested_sort=ignore)


class TestDefaultSort(TipprTestCase):
    def setUp(self):
        self.live = {}
        p = patch("r2.lib.default_sort.g", MagicMock(live_config=self.live))
        p.start()
        self.addCleanup(p.stop)
        self.vault = Vault(name="pics")

    def test_hot_unless_someone_chose(self):
        self.assertEqual(default_sort.for_listing(Frontpage), "hot")
        self.assertEqual(default_sort.for_listing(self.vault), "hot")
        self.assertEqual(default_sort.for_listing(self.vault, member()), "hot")

    def test_the_sites_choice(self):
        self.live["default_listing_sort"] = "new"
        self.assertEqual(default_sort.for_listing(Frontpage), "new")
        # not one of the sorts: hot
        self.live["default_listing_sort"] = "controversial"
        self.assertEqual(default_sort.site_default(), "hot")

    def test_the_vaults_choice_comes_first(self):
        self.live["default_listing_sort"] = "new"
        self.vault.default_listing_sort = "top"
        self.assertEqual(default_sort.for_listing(self.vault), "top")
        self.assertEqual(default_sort.for_listing(self.vault,
                                                  member("new")), "top")
        # not on the front page
        self.assertEqual(default_sort.for_listing(Frontpage, member("new")),
                         "new")

    def test_members_who_ignore_suggested_sorts_keep_their_own(self):
        self.vault.default_listing_sort = "top"
        self.assertEqual(
            default_sort.for_listing(self.vault, member("new", True)),
            "new")
        self.assertEqual(default_sort.for_listing(self.vault,
                                                  member("", True)), "hot")

    def test_the_members_choice_over_the_sites(self):
        self.live["default_listing_sort"] = "new"
        self.assertEqual(default_sort.for_listing(self.vault, member("top")),
                         "top")

    def test_rising_isnt_a_choice(self):
        # (often empty in a small vault)
        self.assertNotIn("rising", default_sort.SORTS)
        self.live["default_listing_sort"] = "rising"
        self.assertEqual(default_sort.for_listing(Frontpage, member("rising")),
                         "hot")

    def test_redirect_path(self):
        self.assertEqual(default_sort.redirect_path("/", "new"), "/new/")
        self.assertEqual(default_sort.redirect_path("/v/pics/", "top"),
                         "/v/pics/top/")
        self.assertEqual(default_sort.redirect_path("/v/pics", "new"),
                         "/v/pics/new/")
        self.assertEqual(
            default_sort.redirect_path("/user/a/m/b/?count=25&after=t3_x",
                                       "rising"),
            "/user/a/m/b/rising/?count=25&after=t3_x")

