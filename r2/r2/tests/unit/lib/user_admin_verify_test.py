#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

from unittest import mock

from r2.tests import TipprTestCase


class TestMarkEmailVerified(TipprTestCase):
    def test_marks_it_and_logs_it(self):
        from r2.lib import user_admin
        account = mock.Mock(email="someone@example.com", email_verified=False)
        admin = mock.Mock()
        with mock.patch.object(user_admin, "_log") as log:
            user_admin.mark_email_verified(account, admin, "mail bounces")
        self.assertTrue(account.email_verified)
        account._commit.assert_called_once_with()
        log.assert_called_once_with(account, admin, "verify_email",
                                    "someone@example.com; mail bounces")
        self.assertEqual(user_admin.ACTION_NAMES["verify_email"],
                         "email marked verified")
