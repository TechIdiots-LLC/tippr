#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""The data-click attributes tippr.js's click handler reads in place of an
inline onclick (r2.lib.template_helpers.js_click)."""

import html
import json
import re
import unittest

from r2.lib.template_helpers import js_click, js_fn


class TestJsClick(unittest.TestCase):
    def attrs(self, text):
        return {k: html.unescape(v)
                for k, v in re.findall(r'(data-click(?:-args)?)="([^"]*)"', text)}

    def test_a_name(self):
        self.assertEqual(str(js_click("reply")), 'data-click="reply"')

    def test_arguments_survive_quotes(self):
        text = str(js_click("toggle", js_fn("friend", 'a"b\'<c>', "t2_x"), None))
        self.assertNotIn("<", text)
        self.assertEqual(text.count('"'), 4)
        attrs = self.attrs(text)
        self.assertEqual(attrs["data-click"], "toggle")
        self.assertEqual(json.loads(attrs["data-click-args"]),
                         [{"fn": "friend", "args": ['a"b\'<c>', "t2_x"]}, None])

    def test_a_function_alone(self):
        self.assertEqual(js_fn("hide_thing"), {"fn": "hide_thing"})

    def test_a_change(self):
        from r2.lib.template_helpers import js_change
        self.assertEqual(str(js_change("pick", 1)),
                         'data-change="pick" data-change-args="[1]"')

    def test_a_js_button(self):
        from r2.lib.menus import JsButton
        button = JsButton("tab", tab_name="t", click=("select_tab_menu", "t"),
                          data={"x": "1"})
        self.assertEqual(button.data, {"x": "1", "click": "select_tab_menu",
                                       "click-args": '["t"]'})
        self.assertIsNone(JsButton("plain").data)
