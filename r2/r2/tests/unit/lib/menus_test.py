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
"""The comment sorts of a vault without downvotes."""

from r2.lib.menus import CommentSortMenu
from r2.tests import TipprTestCase


class TestCommentSortsWithoutDownvotes(TipprTestCase):
    def test_controversial_is_hidden(self):
        self.assertIn("controversial",
                      CommentSortMenu(no_downvotes=True).hidden_options)
        self.assertNotIn("controversial", CommentSortMenu().hidden_options)
        # the class's own list is left alone
        self.assertEqual(CommentSortMenu.hidden_options, ["random"])
