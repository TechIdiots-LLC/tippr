#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################

import json
import unittest
from decimal import Decimal

from r2.lib.filters import json_dumps, scriptsafe_dumps


class TestJsonDumps(unittest.TestCase):
    def test_what_simplejson_encoded(self):
        self.assertEqual(json.loads(json_dumps({"a": b"caf\xc3\xa9"})),
                         {"a": "café"})
        self.assertEqual(json_dumps([Decimal("2"), Decimal("1.50")]),
                         "[2, 1.5]")

    def test_other_objects_still_fail(self):
        with self.assertRaises(TypeError):
            json_dumps({"a": object()})

    def test_scriptsafe_keeps_the_callers_default(self):
        out = scriptsafe_dumps({"a": {1, 2}, "b": b"x", "c": Decimal("3")},
                               default=sorted)
        self.assertEqual(json.loads(out), {"a": [1, 2], "b": "x", "c": 3})
        self.assertNotIn("<", scriptsafe_dumps("</script>"))
