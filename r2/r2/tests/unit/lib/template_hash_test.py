#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""The render cache's template hash covers the templates a template draws
on (r2.lib.manager.tp_manager.template_hash)."""

import os
import tempfile
import unittest

from mako.lookup import TemplateLookup

from r2.lib.manager.tp_manager import template_hash


class TestTemplateHash(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.write("utils.html", '<%def name="link()">a</%def>')
        self.write("printable.html",
                   '<%namespace file="utils.html" import="link"/>${next.body()}')
        self.write("skeleton.html", '<%inherit file="printable.html"/>${next.body()}')
        self.write("comment.html",
                   '<%inherit file="skeleton.html"/>\n'
                   '<%namespace name="u" file="utils.html"/>\n'
                   '<%include file="${name}.html"/>c')
        self.write("other.html", "o")
        self.lookup = TemplateLookup(directories=[self.dir])

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def hash(self, name="comment.html"):
        return template_hash(os.path.join(self.dir, name), self.lookup)

    def test_a_parent_two_levels_up(self):
        before = self.hash()
        self.write("printable.html",
                   '<%namespace file="utils.html" import="link"/>${next.body()}!')
        self.assertNotEqual(self.hash(), before)

    def test_an_imported_namespace(self):
        before = self.hash()
        self.write("utils.html", '<%def name="link()">b</%def>')
        self.assertNotEqual(self.hash(), before)

    def test_not_unrelated_templates(self):
        before = self.hash()
        self.write("other.html", "changed")
        self.assertEqual(self.hash(), before)

    def test_a_missing_template_is_skipped(self):
        self.write("comment.html", '<%inherit file="nope.html"/>c')
        self.assertEqual(len(self.hash()), 40)
