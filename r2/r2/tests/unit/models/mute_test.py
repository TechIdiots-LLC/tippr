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
"""How long moderators mute for (MutedAccountsByVault), and the note
moderators can add when approving a submitter."""

import datetime
from unittest.mock import MagicMock, patch

from r2.lib import system_messages
from r2.models.vault import MutedAccountsByVault
from r2.tests import TipprTestCase


class TestMuteDurations(TipprTestCase):
    def setUp(self):
        self.vault = MagicMock(_id36="v1")
        self.vault.name = "pics"
        self.user = MagicMock(_id36="u1")
        self.user.name = "someone"
        self.user.has_interacted_with.return_value = False
        self.muter = MagicMock(_id36="m1")
        p = patch("r2.models.vault.TryLaterBySubject")
        self.trylater = p.start()
        self.addCleanup(p.stop)
        self.when = datetime.datetime(2026, 12, 20)
        self.trylater.schedule.return_value = {self.when: "data"}

    def test_days(self):
        self.assertEqual(MutedAccountsByVault.days("7"), 7)
        self.assertEqual(MutedAccountsByVault.days("28"), 28)
        self.assertIsNone(MutedAccountsByVault.days("permanent"))
        # not given: 3 days, as every mute was before
        self.assertEqual(MutedAccountsByVault.days(None), 3)
        for duration in MutedAccountsByVault.DURATIONS:
            MutedAccountsByVault.days(duration)

    def test_a_timed_mute_is_scheduled_to_end(self):
        result = MutedAccountsByVault.mute(self.vault, self.user, self.muter,
                                           days=7)
        delay = self.trylater.schedule.call_args[0][3]
        self.assertEqual(delay, datetime.timedelta(days=7))
        self.assertEqual(result, {"someone": self.when})

    def test_changing_a_mute_cancels_its_old_end(self):
        # (POST_friend and POST_mute_message_author unschedule, then mute
        # again with the new length)
        MutedAccountsByVault.unschedule(self.vault, self.user)
        self.trylater.unschedule.assert_called_once_with(
            "vmute:pics", "someone", "vmute")
        self.trylater.unschedule.reset_mock()
        MutedAccountsByVault.unmute(self.vault, self.user)
        self.trylater.unschedule.assert_called_once_with(
            "vmute:pics", "someone", "vmute")

    def test_a_permanent_mute_has_no_end(self):
        result = MutedAccountsByVault.mute(self.vault, self.user, self.muter,
                                           days=None)
        self.trylater.schedule.assert_not_called()
        self.assertEqual(result, {})

    @patch("r2.models.vault.request", MagicMock(ip="1.2.3.4"))
    @patch("r2.lib.db.queries.new_message")
    @patch("r2.models.Message._new")
    def test_the_member_is_told_how_long(self, new, new_message):
        new.return_value = (MagicMock(), MagicMock())
        self.user.has_interacted_with.return_value = True
        MutedAccountsByVault.mute(self.vault, self.user, self.muter, days=28)
        self.assertIn("for 28 days", new.call_args[0][3])
        MutedAccountsByVault.mute(self.vault, self.user, self.muter,
                                  days=None)
        self.assertIn("until they unmute you", new.call_args[0][3])

    @patch("r2.models.vault.request", MagicMock(ip="1.2.3.4"))
    @patch("r2.lib.db.queries.new_message")
    @patch("r2.models.Message._new")
    def test_a_changed_mute_says_when_it_ends_now(self, new, new_message):
        new.return_value = (MagicMock(), MagicMock())
        self.user.has_interacted_with.return_value = True
        MutedAccountsByVault.mute(self.vault, self.user, self.muter, days=7,
                                  changed=True)
        subject, text = new.call_args[0][2], new.call_args[0][3]
        self.assertEqual(subject, "Your mute from v/pics has changed")
        self.assertIn("now ends on ", text)
        self.assertNotIn("You have been", text)
        MutedAccountsByVault.mute(self.vault, self.user, self.muter,
                                  days=None, changed=True)
        self.assertIn("no longer ends on its own", new.call_args[0][3])


class TestApprovedSubmitterNote(TipprTestCase):
    def setUp(self):
        for target in ("r2.lib.system_messages.queries",
                       "r2.lib.system_messages.request"):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)
        p = patch("r2.lib.system_messages.Message")
        self.message = p.start()
        self.addCleanup(p.stop)
        self.message._new.return_value = (MagicMock(), MagicMock())
        self.mod = MagicMock()
        self.mod.name = "amod"
        self.user = MagicMock()
        self.user.name = "someone"
        self.vault = MagicMock(path="/v/pics/", title="Pictures")

    def sent_text(self):
        return self.message._new.call_args[0][3]

    def test_without_a_note(self):
        system_messages.notify_user_added("contributor", self.mod, self.user,
                                          self.vault)
        self.assertNotIn("Note from the moderators", self.sent_text())

    def test_the_note_is_quoted(self):
        system_messages.notify_user_added("contributor", self.mod, self.user,
                                          self.vault,
                                          message="Welcome!\nRead the wiki.")
        text = self.sent_text()
        self.assertIn("approved submitter", text)
        self.assertIn("Note from the moderators:", text)
        self.assertIn("> Welcome!", text)
        self.assertIn("> Read the wiki.", text)
