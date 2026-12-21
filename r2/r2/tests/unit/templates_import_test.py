#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""Every template imports the helpers it calls.

Mako only looks a name up when it renders the line that uses it, so a
template calling js_click without importing it compiles and then fails
on the page that reaches that line. The generated code fetches a name it
wasn't given with context.get('name', UNDEFINED): none of those may be a
function from r2.lib.template_helpers or r2.lib.filters.
"""

import glob
import os
import re
import unittest

from mako import codegen
from mako.lexer import Lexer

import r2

ROOT = os.path.dirname(r2.__file__)
TEMPLATES = os.path.join(ROOT, "templates")
# what config/environment.py gives every template
IMPORTS = [
    "from r2.lib.filters import websafe, unsafe, conditional_websafe",
    "from pylons import request",
    "from pylons import tmpl_context as c",
    "from pylons import app_globals as g",
    "from pylons.i18n import _, ungettext",
]


def helper_names():
    names = set()
    for module in ("lib/template_helpers.py", "lib/filters.py"):
        with open(os.path.join(ROOT, module), encoding="utf-8") as f:
            names |= set(re.findall(r"^def ([a-z_][a-z0-9_]*)\(", f.read(), re.M))
    return names - {"websafe", "unsafe", "conditional_websafe"}


class TestTemplateImports(unittest.TestCase):
    def test_helpers_are_imported(self):
        names = helper_names()
        missing = []
        paths = sorted(glob.glob(os.path.join(TEMPLATES, "*.*")))
        for path in paths:
            if not path.endswith((".html", ".iframe", ".htmllite", ".xml")):
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()
            source = codegen.compile(
                Lexer(text).parse(), path, default_filters=["conditional_websafe"],
                buffer_filters=[], imports=IMPORTS, future_imports=None,
                source_encoding=None, generate_magic_comment=False,
                strict_undefined=False, enable_loop=True,
                reserved_names=frozenset())
            fetched = set(re.findall(r"context\.get\('(\w+)', UNDEFINED\)", source))
            missing += ["%s: %s" % (os.path.basename(path), name)
                        for name in sorted(fetched & names)]
        self.assertGreater(len(paths), 200)
        self.assertEqual(missing, [])
