# The contents of this file are subject to the Common Public Attribution
# License Version 1.0. (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://code.reddit.com/LICENSE. The License is based on the Mozilla Public
# License Version 1.1, but Sections 14 and 15 have been added to cover use of
# software over a computer network and provide for limited attribution for the
# Original Developer. In addition, Exhibit A has been modified to be consistent
# with Exhibit B.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is reddit.
#
# The Original Developer is the Initial Developer.  The Initial Developer of
# the Original Code is reddit Inc.
#
# All portions of the code written by reddit are Copyright (c) 2006-2015 reddit
# Inc. All Rights Reserved.
# 
# Portions created by TechIdiots LLC (Tippr) are Copyright (c) 2026
# TechIdiots LLC. All Rights Reserved.
###############################################################################
import re

from pylons import app_globals as g
from pylons import request
from pylons import tmpl_context as c

from r2.lib import utils
from r2.lib.pages.things import hot_links_by_url_listing
from r2.lib.template_helpers import add_vault
from r2.lib.validator import nop, validate
from r2.models.admintools import is_shamed_domain

from .tippr_base import TipprController

# strips /v/foo/, /s/, or both
strip_sr          = re.compile(r'\A/v/[a-zA-Z0-9_-]+')
strip_s_path      = re.compile(r'\A/s/')
leading_slash     = re.compile(r'\A/+')
has_protocol      = re.compile(r'\A[a-zA-Z_-]+:')
allowed_protocol  = re.compile(r'\Ahttps?:')
need_insert_slash = re.compile(r'\Ahttps?:/[^/]')
def demangle_url(path):
    # there's often some URL mangling done by the stack above us, so
    # let's clean up the URL before looking it up
    path = strip_sr.sub('', path)
    path = strip_s_path.sub('', path)
    path = leading_slash.sub("", path)

    if has_protocol.match(path):
        if not allowed_protocol.match(path):
            return None
    else:
        path = '{}://{}'.format(g.default_scheme, path)

    if need_insert_slash.match(path):
        path = path.replace('/', '//', 1)

    try:
        path = utils.sanitize_url(path)
    except TypeError:
        return None

    return path


class UrlLookupController(TipprController):
    """/s/<url> and /<url>: the post for a URL, or the submit form for it."""

    @validate(urloid=nop('urloid'))
    def GET_s(self, urloid):
        # the target's extension (.png, .json) isn't a render style here
        c.render_style = 'html'
        c.extension = None
        c.content_type = 'text/html; charset=UTF-8'

        path = demangle_url(request.fullpath)
        if not path:
            self.abort404()

        if is_shamed_domain(path)[0]:
            self.abort404()

        listing = hot_links_by_url_listing(path, vault=c.site, num=1)
        link = listing.things[0] if listing.things else None

        if link and link.vault_slow.can_view(c.user):
            return self.redirect(link.make_permalink_slow())
        qs = utils.query_string({"url": path})
        return self.redirect(add_vault("/submit" + qs))
