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

from datetime import datetime

from pylons import app_globals as g
from pylons import response
from pylons import tmpl_context as c
from pylons.i18n import _

from r2.controllers.tippr_base import MinimalController
from r2.lib import embeds
from r2.lib.base import abort
from r2.lib.errors import ForbiddenError, errors
from r2.lib.filters import _force_unicode, scriptsafe_dumps, websafe
from r2.lib.template_helpers import embed_scheme, format_html
from r2.lib.utils import url_to_thing
from r2.lib.validator import VBoolean, VUrl, can_view_link_comments, validate
from r2.models import Comment, Frontpage, Link, Vault

def _site_url(path):
    return "%s://%s%s" % (embed_scheme(), g.domain, path)


def _oembed_base():
    # (rich embeds must say a size: the frame resizes itself to fit)
    return {
        "version": "1.0",
        "provider_name": g.site_name,
        "provider_url": _site_url("/"),
        "width": 800,
        "height": 200,
    }


def _oembed_for(thing, **embed_options):
    """Given a Thing, return a dict of oEmbed data for that thing.

    Raises NotImplementedError if this Thing type does not yet support oEmbeds.
    """

    if isinstance(thing, Comment):
        return _oembed_comment(thing, **embed_options)
    elif isinstance(thing, Link):
        return _oembed_post(thing, **embed_options)

    raise NotImplementedError("Unable to render oembed for thing '%r'", thing)


def _oembed_post(thing, **embed_options):
    vault = thing.vault_slow
    if (not can_view_link_comments(thing) or
            vault.type in Vault.private_types):
        raise ForbiddenError(errors.POST_NOT_ACCESSIBLE)

    if not thing.is_embeddable:
        raise ForbiddenError(errors.POST_NOT_ACCESSIBLE)

    author_name = ""
    if not thing._deleted:
        author = thing.author_slow
        if author._deleted:
            author_name = _("[account deleted]")
        else:
            author_name = author.name

    html = format_html(
        embeds.get_inject_template(embed_options.get('omitscript'), post=True),
        media=g.media_domain,
        created=datetime.now(g.tz).isoformat(),
        link=thing.make_permalink_slow(force_domain=True),
        title=websafe(thing.title),
        vault_url=_site_url(vault.path),
        vault_name="v/" + vault.name,
    )

    oembed_response = dict(_oembed_base(),
                           type="rich",
                           title=thing.title,
                           author_name=author_name,
                           html=html,
                           )

    if author_name and not thing._deleted and not author._deleted:
        oembed_response['author_url'] = _site_url('/user/' + author_name)

    return oembed_response


def _oembed_comment(thing, **embed_options):
    link = thing.link_slow
    vault = link.vault_slow
    if (not can_view_link_comments(link) or
            vault.type in Vault.private_types):
        raise ForbiddenError(errors.COMMENT_NOT_ACCESSIBLE)

    if not thing._deleted:
        author = thing.author_slow
        if author._deleted:
            author_name = _("[account deleted]")
        else:
            author_name = author.name

        title = _('%(author)s\'s comment from discussion "%(title)s"') % {
            "author": author_name,
            "title": _force_unicode(link.title),
        }
    else:
        author_name = ""
        title = ""

    html = format_html(embeds.get_inject_template(embed_options.get('omitscript')),
                       media=g.media_domain,
                       parent="true" if embed_options.get('parent') else "false",
                       live="true" if embed_options.get('live') else "false",
                       created=datetime.now(g.tz).isoformat(),
                       comment=thing.make_permalink_slow(force_domain=True),
                       link=link.make_permalink_slow(force_domain=True),
                       title=websafe(link.title),
                       )

    oembed_response = dict(_oembed_base(),
                           type="rich",
                           title=title,
                           author_name=author_name,
                           html=html,
                           )

    if author_name and not author._deleted:
        oembed_response['author_url'] = _site_url('/user/' + author_name)

    return oembed_response


class OEmbedController(MinimalController):
    def pre(self):
        # (MinimalController.pre isn't run: static addresses need a site)
        c.site = Frontpage
        c.user = g.auth_provider.get_authenticated_account()
        if c.user and c.user._deleted:
            c.user = None
        c.user_is_loggedin = bool(c.user)

    @validate(
        url=VUrl('url'),
        parent=VBoolean("parent", default=False),
        live=VBoolean("live", default=False),
        omitscript=VBoolean("omitscript", default=False)
    )
    def GET_oembed(self, url, parent, live, omitscript):
        """Get the oEmbed response for a URL, if any exists.

        Spec: http://www.oembed.com/

        Optional parameters (parent, live) are passed through as embed options
        to oEmbed renderers.
        """
        response.content_type = "application/json"

        thing = url_to_thing(url)
        if not thing:
            abort(404)

        embed_options = {
            "parent": parent,
            "live": live,
            "omitscript": omitscript
        }

        try:
            return scriptsafe_dumps(_oembed_for(thing, **embed_options))
        except ForbiddenError:
            abort(403)
        except NotImplementedError:
            abort(404)
