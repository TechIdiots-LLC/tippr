# The contents of this file are subject to the Common Public Attribution
# License Version 1.0; see r2/r2/lib/mod_queue.py.
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from r2.lib import mod_queue, site_settings
from r2.tests import TipprTestCase


def thing(id=1, **kw):
    return SimpleNamespace(**dict(dict(
        _id=id, _fullname="t3_%d" % id, _spam=False, _deleted=False,
        _date=id, verdict=None, reported=0, ignore_reports=False,
        vault_id=5, title="A [look](x)", ban_info={},
        _commit=MagicMock()), **kw))


HELD = dict(_spam=True, ban_info={"auto": True, "banner": "CleanTalk"})


class TestWaiting(TipprTestCase):
    def test_kinds(self):
        self.assertTrue(mod_queue.is_held(thing(**HELD)))
        self.assertFalse(mod_queue.is_held(
            thing(**dict(HELD, verdict="mod-removed"))))
        self.assertFalse(mod_queue.is_held(
            thing(_spam=True, ban_info={"auto": False})))
        self.assertTrue(mod_queue.is_reported(thing(reported=2)))
        self.assertFalse(mod_queue.is_reported(
            thing(reported=2, ignore_reports=True)))
        out = thing(llm_second_look="released")
        self.assertTrue(mod_queue.is_let_out(out))
        out.verdict = "admin-approved"
        self.assertFalse(mod_queue.is_let_out(out))

    def test_gather_lists_each_once_newest_first(self):
        both = thing(2, reported=1, llm_second_look="released")
        with patch.object(mod_queue, "held", return_value=[thing(1, **HELD)]), \
                patch.object(mod_queue, "reported", return_value=[both]), \
                patch.object(mod_queue, "let_out", return_value=[both]):
            found = mod_queue.gather()
        self.assertEqual([t._id for t in found["waiting"]], [2, 1])


class TestAlert(TipprTestCase):
    def alert(self, things, data, now=10000.0):
        with patch.object(site_settings, "get_settings",
                          side_effect=lambda group: dict(data)), \
                patch.object(site_settings, "save_settings",
                             side_effect=lambda group, d: data.update(d)), \
                patch.object(mod_queue, "gather",
                             return_value={"waiting": things}), \
                patch.object(mod_queue, "g", SimpleNamespace(
                    admins=["boss"], log=MagicMock())), \
                patch("r2.models.Account._by_name"), \
                patch("r2.models.Vault._byID", return_value={
                    5: SimpleNamespace(name="skincare")}), \
                patch("r2.models.admintools.send_system_message") as send:
            return mod_queue.alert(now), send

    def test_once_each_and_once_an_hour(self):
        data, first = {}, thing(1, **HELD)
        told, send = self.alert([first], data)
        self.assertEqual((told, send.call_count), (1, 1))
        body = send.call_args[0][2]
        self.assertIn('/v/skincare, post: "A look x"', body)
        self.assertIn("held as spam by CleanTalk", body)
        second = thing(2, **HELD)
        self.assertEqual(self.alert([first, second], data, 10060.0)[0], 0)
        self.assertEqual(self.alert([first, second], data, 13700.0)[0], 1)
        self.assertEqual(self.alert([first, second], data, 99999.0)[0], 0)

    def test_off(self):
        told, send = self.alert([thing(1, **HELD)], {"alert": "off"})
        self.assertEqual(told, 0)
        self.assertFalse(send.called)
