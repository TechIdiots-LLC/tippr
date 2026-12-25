#!/usr/bin/env python
# Copyright (c) 2026 TechIdiots LLC (Tippr). All Rights Reserved.
#
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0, as described in the LICENSE file in this repository.
###############################################################################
"""The API answers ?jsonp= with plain JSON: other sites read it through CORS."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from r2.tests import TipprControllerTestCase


class TestNoJsonp(TipprControllerTestCase):
    def test_the_request_keeps_its_member_and_type(self):
        from r2.controllers import tippr_base
        member = object()
        c = SimpleNamespace(user=member, user_is_loggedin=True)
        request = SimpleNamespace(
            environ={"render_style": "api",
                     "content_type": "application/json; charset=UTF-8"},
            GET={"jsonp": "alert"}, params={}, method="GET")
        response = SimpleNamespace(content_type=None)
        with patch.object(tippr_base, "c", c), \
                patch("r2.config.extensions.c", c), \
                patch.object(tippr_base, "request", request), \
                patch.object(tippr_base, "response", response), \
                patch.object(tippr_base.LoId, "load", return_value=None):
            tippr_base.set_content_type()
        self.assertIs(c.user, member)
        self.assertTrue(c.user_is_loggedin)
        self.assertEqual(response.content_type,
                         "application/json; charset=UTF-8")

    def test_the_body_is_not_wrapped(self):
        from r2.lib.pages import pages
        c = SimpleNamespace(render_style="api")
        with patch.object(pages, "c", c), \
                patch("r2.config.extensions.c", c), \
                patch.object(pages, "request", SimpleNamespace(environ={})), \
                patch.object(pages, "g", SimpleNamespace(template_debug=False)):
            out = pages.responsive({"kind": "Listing"})
        self.assertEqual(json.loads(out), {"kind": "Listing"})
