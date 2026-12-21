from unittest.mock import ANY, MagicMock, call
from urllib.parse import quote

from r2.lib.loid import LOID_COOKIE, LOID_CREATED_COOKIE, LoId, isodate
from r2.tests import TipprTestCase


class LoidTests(TipprTestCase):

    def setUp(self):
        super().setUp()
        self.mock_events()

    def test_ftue_autocreate(self):
        request = MagicMock()
        context = MagicMock()
        request.cookies = {}
        loid = LoId.load(request, context, create=True)
        self.assertIsNotNone(loid.loid)
        self.assertIsNotNone(loid.created)
        self.assertTrue(loid.new)

        loid.save()

        context.cookies.add.assert_has_calls([
            call(
                LOID_COOKIE,
                quote(loid.loid),
                expires=ANY,
            ),
            call(
                LOID_CREATED_COOKIE,
                isodate(loid.created),
                expires=ANY,
            )
        ])
        self.events.loid_event.assert_called_once_with(
            loid=loid, action_name="create_loid",
            request=request, context=context)

    def test_ftue_nocreate(self):
        request = MagicMock()
        context = MagicMock()
        request.cookies = {}
        loid = LoId.load(request, context, create=False)
        self.assertFalse(loid.new)
        self.assertFalse(loid.serializable)
        loid.save()
        self.assertFalse(bool(context.cookies.add.called))

    def test_returning(self):
        request = MagicMock()
        context = MagicMock()
        request.cookies = {LOID_COOKIE: "foo", LOID_CREATED_COOKIE: "bar"}
        loid = LoId.load(request, context, create=False)
        self.assertEqual(loid.loid, "foo")
        self.assertNotEqual(loid.created, "bar")
        self.assertFalse(loid.new)
        self.assertTrue(loid.serializable)
        loid.save()
        self.assertFalse(bool(context.cookies.add.called))
