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


import csv
import datetime
import hashlib
import hmac
import io
import json
import random
import re
import time
from collections import defaultdict, namedtuple
from ipaddress import ip_address
from itertools import chain
from urllib.parse import quote, urlencode, urlparse

from babel.numbers import format_currency
from pylons import app_globals as g
from pylons import request
from pylons import tmpl_context as c
from pylons.i18n import N_, _, ungettext

from r2.config import feature
from r2.config.extensions import is_api
from r2.lib import default_sort, hooks, inventory, media, promote
from r2.lib.cache import MemcachedError, make_key_id
from r2.lib.captcha import get_iden
from r2.lib.db import queries, tdb_cassandra
from r2.lib.db.operators import asc
from r2.lib.filters import (
    _force_unicode,
    _force_utf8,
    json_dumps,
    markdown_text,
    scriptsafe_dumps,
    spaceCompress,
    unsafe,
    websafe,
    websafe_json,
    wikimarkdown,
)
from r2.lib.feed_view import FeedView
from r2.lib.ip_events import ips_by_account_id
from r2.lib.memoize import memoize
from r2.lib.menus import (
    CommentSortMenu,
    JsButton,
    JsNavMenu,
    ModeratorMailButton,
    NamedButton,
    NavButton,
    NavMenu,
    OffsiteButton,
    PageNameNav,
    VaultButton,
    VaultMenu,
    menu,
)
from r2.lib.normalized_hot import normalized_hot
from r2.lib.providers import image_resizing
from r2.lib.strings import (
    Score,
    get_funny_translated_string,
    strings,
)
from r2.lib.vault_search import popular_searches
from r2.lib.template_helpers import (
    add_vault,
    comment_label,
    format_number,
    get_domain,
    make_url_https,
    make_url_protocol_relative,
    static,
)
from r2.lib.utils import (
    Storage,
    UrlParser,
    feature_utils,
    precise_format_timedelta,
    query_string,
    timeuntil,
    title_to_url,
    tup,
    url_is_embeddable_image,
    url_links_builder,
)
from r2.lib.utils import trunc_string as _truncate
from r2.lib.wrapped import CachedTemplate, Templated, Wrapped
from r2.models import (
    LINK_FLAIR,
    sitewide_rules,
    USER_FLAIR,
    Account,
    All,
    AllMinus,
    AllSR,
    Comment,
    DefaultVault,
    DomainVault,
    FakeVault,
    Filtered,
    Flair,
    FlairListBuilder,
    FlairTemplate,
    FlairTemplateByVaultIndex,
    Friends,
    Frontpage,
    IDBuilder,
    LabeledMulti,
    Link,
    Mod,
    ModSR,
    MultiVault,
    NotFound,
    PromoCampaign,
    PromotionPrices,
    Random,
    RandomNSFW,
    RandomSubscription,
    ReadNextLink,
    ReadNextListing,
    StylesheetsEverywhere,
    Vault,
    VaultRules,
    Thing,
    Trophy,
    traffic,
)
from r2.models.bidding import Bid
from r2.models.gold import (
    TIMEZONE as GOLD_TIMEZONE,
)
from r2.models.gold import (
    calculate_server_seconds,
    days_to_pennies,
    get_current_value_of_month,
    gold_goal_on,
    gold_payments_by_user,
    gold_received_by_user,
    gold_revenue_steady,
    gold_revenue_volatile,
)
from r2.models.promo import (
    PROMOTE_COST_BASIS,
    PROMOTE_PRIORITIES,
    Collection,
    PromotionLog,
)
from r2.models.token import OAuth2AccessToken, OAuth2Client
from r2.models.wiki import ImagesByWikiPage, WikiPage

from .things import default_thing_wrapper, wrap_links, wrap_things

datefmt = _force_utf8(_('%d %b %Y'))

MAX_DESCRIPTION_LENGTH = 150

def get_captcha():
    if not c.user_is_loggedin or c.user.needs_captcha():
        # on a page a shared cache may keep, the browser fetches its own
        # (captcha.js: r.captcha.fill)
        if c.defer_captcha:
            return ""
        return get_iden()

def responsive(res, space_compress=None):
    """
    Use in places where the template is returned as the result of the
    controller so that it becomes compatible with the page cache.
    """
    if space_compress is None:
        space_compress = not g.template_debug

    if is_api():
        res = res or ''
        if request.environ.get("WANT_RAW_JSON"):
            res = scriptsafe_dumps(res)
        else:
            res = websafe_json(json_dumps(res))
    elif space_compress:
        res = spaceCompress(res)
    return res


class Robots(Templated):

    def __init__(self, **context):
        Templated.__init__(self, **context)
        # served by the site itself (r2.lib.sitemaps.live)
        self.Vault_sitemap = g.https_endpoint.rstrip("/") + "/sitemap.xml"

class CrossDomain(Templated):
    pass


def default_robots(site):
    """The robots meta tag of a page on this site, when the page doesn't
    set its own.

    /v/all-a-b-c is /all with some vaults left out, one for every set of
    vaults: the same posts as /all to a search engine. /domain/example.com
    is a tool for members (what's been posted from a site) and only links
    elsewhere; the site is found through its vaults and posts."""
    if isinstance(site, (AllMinus, DomainVault)):
        return "noindex"
    return None


class Tippr(Templated):
    '''Base class for rendering a page on tippr.  Handles toolbar creation,
    content of the footers, and content of the corner buttons.

    Constructor arguments:

        space_compress -- run r2.lib.filters.spaceCompress on render
        loginbox -- enable/disable rendering of the small login box in the right margin
          (only if no user is logged in; login box will be disabled for a logged in user)
        show_sidebar -- enable/disable content in the right margin

        infotext -- text to display in a <p class="infotext"> above the content
        nav_menus -- list of Menu objects to be shown in the area below the header
        content -- renderable object to fill the main content well in the page.

    settings determined at class-declaration time

      create_tippr_box -- enable/disable display of the "Create a tippr" box
      submit_box        -- enable/disable display of the "Submit" box
      searchbox         -- enable/disable the "search" box in the header
      extension_handling -- enable/disable rendering using non-html templates
                            (e.g. js, xml for rss, etc.)
    '''

    create_tippr_box  = True
    submit_box         = True
    header             = True
    searchbox          = True
    extension_handling = True
    enable_login_cover = True
    site_tracking      = True
    show_infobar       = True
    content_id         = None
    css_class          = None
    extra_page_classes = None
    extra_stylesheets  = []

    def __init__(self, space_compress=None, nav_menus=None, loginbox=True,
                 infotext='', infotext_class=None, infotext_show_icon=False,
                 content=None, short_description='', title='',
                 robots=None, show_sidebar=True, show_chooser=False,
                 header=True, srbar=True, page_classes=None, short_title=None,
                 show_wiki_actions=False, extra_js_config=None,
                 show_locationbar=False, auction_announcement=False,
                 show_newsletterbar=False, canonical_link=None,
                 **context):
        Templated.__init__(self, **context)
        self.title = title
        self.short_title = short_title
        self.short_description = short_description
        if robots is None:
            robots = default_robots(c.site)
        self.robots = robots
        self.infotext = infotext
        self.extra_js_config = extra_js_config
        self.show_wiki_actions = show_wiki_actions
        self.loginbox = loginbox
        self.show_sidebar = show_sidebar
        self.space_compress = space_compress
        self.dnt_enabled = feature.is_enabled("do_not_track")
        self.header = header
        self.footer = TipprFooter()
        self.debug_footer = DebugFooter()
        self.supplied_page_classes = page_classes or []
        self.show_newsletterbar = show_newsletterbar

        self.auction_announcement = auction_announcement

        #put the sort menus at the top
        self.nav_menu = MenuArea(menus = nav_menus) if nav_menus else None

        #add the infobar
        self.welcomebar = None
        self.newsletterbar = None
        self.locationbar = None
        self.infobar = None
        self.show_timeout_modal = False

        if feature.is_enabled("new_expando_icons"):
            self.feature_new_expando_icons = True

        # generate a canonical link for google
        # request.url has lost the vault's /v/name (the middleware strips
        # it); fullurl is the address as requested
        canonical_url = UrlParser(canonical_link or
                                  getattr(request, "fullurl", None) or
                                  request.url)
        canonical_url.canonicalize()
        self.canonical_link = canonical_url.unparse()
        if c.render_style != "html":
            u = UrlParser(request.fullpath)
            u.set_extension("")
            u.hostname = g.domain
            u.scheme = g.default_scheme
            if g.domain_prefix:
                u.hostname = "{}.{}".format(g.domain_prefix, u.hostname)
            self.canonical_link = u.unparse()

        if self.show_infobar:
            if not infotext:
                if g.heavy_load_mode:
                    # heavy load mode message overrides read only
                    infotext = strings.heavy_load_msg
                elif g.read_only_mode:
                    infotext = strings.read_only_msg
                elif g.live_config.get("announcement_message"):
                    infotext = g.live_config["announcement_message"]
            if not infotext and c.user_is_loggedin:
                # moderator and staff tools wait for two-factor sign-in
                from r2.lib import two_factor
                if (two_factor.staff_tools_closed(c.user) and
                        two_factor.is_staff_or_moderator(c.user)):
                    infotext = _("This site asks moderators and staff to "
                                 "use two-factor sign-in. Turn it on under "
                                 "[preferences, security](/prefs/security) "
                                 "to use your moderator tools.")
            if c.user_is_loggedin and c.user.in_timeout:
                timeout_days_remaining = c.user.days_remaining_in_timeout

                if timeout_days_remaining:
                    days = ungettext('day', 'days', timeout_days_remaining)
                    days_str = '{num} {days}'.format(
                        num=timeout_days_remaining,
                        days=days,
                    )
                    message = strings.in_temp_timeout_msg % {'days': days_str}
                else:
                    message = strings.in_perma_timeout_msg

                self.infobar = TipprInfoBar(
                    message=message,
                    extra_class='timeout-infobar',
                    show_icon=True,
                )
            elif infotext:
                self.infobar = TipprInfoBar(
                    message=infotext,
                    extra_class=infotext_class,
                    show_icon=infotext_show_icon,
                )
            elif isinstance(c.site, AllMinus) and not c.user.gold:
                self.infobar = TipprInfoBar(message=strings.all_minus_gold_only,
                                       extra_class="gold")

            if not c.user_is_loggedin:
                if getattr(self, "show_welcomebar", True):
                    self.welcomebar = WelcomeBar()
                if self.show_newsletterbar:
                    from r2.lib import newsletter
                    if newsletter.enabled():
                        self.newsletterbar = NewsletterBar()

            show_locationbar &= not c.user.pref_hide_locationbar
            if (show_locationbar and c.used_localized_defaults and
                    (not c.user_is_loggedin or
                     not c.user.has_subscribed)):
                self.locationbar = LocationBar()

        self.srtopbar = None
        if srbar and not is_api():
            self.srtopbar = VaultTopBar()

        panes = [content]

        if c.user_is_loggedin and not is_api() and not self.show_wiki_actions:
            # insert some form templates for js to use
            # TODO: move these to client side templates
            gold_link = GoldPayment("gift",
                                    "monthly",
                                    months=1,
                                    signed=False,
                                    recipient="",
                                    giftmessage=None,
                                    passthrough=None,
                                    thing=None,
                                    clone_template=True,
                                    thing_type="link",
                                   )
            gold_comment = GoldPayment("gift",
                                       "monthly",
                                       months=1,
                                       signed=False,
                                       recipient="",
                                       giftmessage=None,
                                       passthrough=None,
                                       thing=None,
                                       clone_template=True,
                                       thing_type="comment",
                                      )

            report_form_templates = ReportFormTemplates()

            panes.append(report_form_templates)

            if self.show_sidebar:
                panes.extend([gold_comment, gold_link])

            if c.user_is_sponsor:
                panes.append(FraudForm())

        if c.user_is_loggedin and c.user.in_timeout:
            self.show_timeout_modal = True
            self.timeout_days_remaining = c.user.days_remaining_in_timeout

        self.popup_panes = self.build_popup_panes()
        panes.append(self.popup_panes)

        self._content = PaneStack(panes)

        self.show_chooser = (
            show_chooser and
            c.render_style == "html" and
            c.user_is_loggedin and
            (
                isinstance(c.site, (DefaultVault, AllSR, ModSR, LabeledMulti)) or
                c.site.name == g.live_config["listing_chooser_explore_vault"]
            )
        )

        self.toolbars = self.build_toolbars()

        has_style_override = (c.user_is_loggedin and
            c.user.pref_default_theme_vault and
                feature.is_enabled('stylesheets_everywhere') and
                c.user.pref_enable_default_themes)
        # if there is no style or the style is disabled for this vault
        self.no_sr_styles = (isinstance(c.site, DefaultVault) or
            (not self.get_Vault_stylesheet_url(c.site) and not c.site.header) or
            (c.user and not c.user.use_Vault_style(c.site)))

        self.default_theme_sr = DefaultVault()
        # use override stylesheet if they have custom styles disabled or
        # this vault has no custom stylesheet (or is the front page)
        if self.no_sr_styles:
            self.Vault_stylesheet_url = self.get_Vault_stylesheet_url(
                self.default_theme_sr)
        else:
            self.Vault_stylesheet_url = self.get_Vault_stylesheet_url(c.site)

        if has_style_override and self.no_sr_styles:
            vault = Vault._by_name(c.user.pref_default_theme_vault)
            # make sure they can still view their override vault
            if vault.can_view(c.user) and vault.stylesheet_url:
                self.Vault_stylesheet_url = self.get_Vault_stylesheet_url(vault)
                if c.can_apply_styles and c.allow_styles and vault.header:
                    self.default_theme_sr = vault


    @staticmethod
    def get_Vault_stylesheet_url(vault):
        if not g.css_killswitch and c.can_apply_styles and c.allow_styles:
            if c.secure:
                if vault.stylesheet_url:
                    return make_url_https(vault.stylesheet_url)
                elif vault.stylesheet_url_https:
                    return vault.stylesheet_url_https
            else:
                if vault.stylesheet_url:
                    return vault.stylesheet_url
                elif vault.stylesheet_url_http:
                    return vault.stylesheet_url_http

    def wiki_actions_menu(self, moderator=False):
        data_attrs = lambda event: (
            {'type': 'vault', 'event-action': 'pageview', 'event-detail': event})

        buttons = []

        buttons.append(NamedButton(
            "wikirecentrevisions",
            css_class="wikiaction-revisions",
            dest="/wiki/revisions",
            data=data_attrs('wikirevisions')))
        buttons.append(NamedButton(
            "wikipageslist",
            css_class="wikiaction-pages",
            dest="/wiki/pages",
            data=data_attrs('wikipages')))

        if moderator:
            buttons.append(NamedButton(
                'wikibanned',
                css_class='tippr-ban access-required',
                dest='/about/wikibanned',
                data=data_attrs('wikibanned')))
            buttons.append(NamedButton(
                'wikicontributors',
                css_class='tippr-contributors access-required',
                dest='/about/wikicontributors',
                data=data_attrs('wikicontributors')))

        return SideContentBox(_('wiki tools'),
                      [NavMenu(buttons,
                               type="flat_vert",
                               css_class="icon-menu",
                               separator="")],
                      _id="wikiactions",
                      collapsible=True)

    def vault_admin_menu(self):
        buttons = []
        is_single_Vault = not isinstance(c.site, (ModSR, MultiVault))
        is_admin = c.user_is_loggedin and c.user_is_admin
        is_moderator_with_perms = lambda *perms: (
            is_admin or c.site.is_moderator_with_perms(c.user, *perms))
        data_attrs = lambda event: (
            {'type': 'vault', 'event-action': 'pageview', 'event-detail': event})

        if is_single_Vault and is_moderator_with_perms('config'):
            buttons.append(NavButton(
                menu.community_settings,
                css_class="tippr-edit access-required",
                dest="edit",
                data=data_attrs('editVault')))
            buttons.append(NavButton(
                menu.edit_stylesheet,
                css_class="edit-stylesheet access-required",
                dest="stylesheet",
                data=data_attrs('stylesheet')))
            if feature.is_enabled("Vault_rules", vault=c.site.name):
                buttons.append(NavButton(
                    menu.community_rules,
                    css_class="community-rules access-required",
                    dest="rules",
                    data=data_attrs('rules')))

        if is_moderator_with_perms('mail'):
            buttons.append(NamedButton(
                "modmail",
                dest="message/inbox",
                css_class="moderator-mail access-required",
                data=data_attrs('modmail')))

        if is_single_Vault:
            if is_moderator_with_perms('access'):
                buttons.append(NamedButton(
                    "moderators",
                    css_class="tippr-moderators",
                    data=data_attrs('moderators')))

                if not c.site.hide_contributors:
                    buttons.append(NavButton(
                        menu.contributors,
                        "contributors",
                        css_class="tippr-contributors access-required",
                        data=data_attrs('contributors')))

            buttons.append(NamedButton(
                "traffic",
                css_class="tippr-traffic access-required",
                data=data_attrs('traffic')))

        if is_moderator_with_perms('posts'):
            buttons.append(NamedButton(
                "modqueue",
                css_class="tippr-modqueue access-required",
                data=data_attrs('modqueue')))
            buttons.append(NamedButton(
                "reports",
                css_class="tippr-reported access-required",
                data=data_attrs('reports')))
            buttons.append(NamedButton(
                "spam",
                css_class="tippr-spam access-required",
                data=data_attrs('spam')))
            buttons.append(NamedButton(
                "edited",
                css_class="tippr-edited access-required",
                data=data_attrs('edited')))

        if is_single_Vault:
            if is_moderator_with_perms('access'):
                buttons.append(NamedButton(
                    "banned",
                    css_class="tippr-ban access-required",
                    data=data_attrs('banned')))
            if is_moderator_with_perms('access', 'mail'):
                buttons.append(NamedButton(
                    "muted",
                    css_class="tippr-mute access-required",
                    data=data_attrs('muted')))
            if is_moderator_with_perms('flair'):
                buttons.append(NamedButton(
                    "flair",
                    css_class="tippr-flair access-required",
                    data=data_attrs('flair')))

        # append AutoMod button if it's enabled and they have perms to change it
        if (g.automoderator_account and
                is_single_Vault and
                is_moderator_with_perms('config')):
            # link to their config if they have one, or the docs if not
            try:
                WikiPage.get(c.site, "config/automoderator")
                buttons.append(NamedButton(
                    "automod",
                    dest="../wiki/edit/config/automoderator",
                    css_class="tippr-automod access-required",
                    data=data_attrs('automoderator')))
            except tdb_cassandra.NotFound:
                buttons.append(NamedButton(
                    "new_automod",
                    vault_path=False,
                    dest="../wiki/automoderator",
                    css_class="tippr-automod access-required",
                ))

        buttons.append(NamedButton(
            "log",
            css_class="tippr-moderationlog access-required",
            data=data_attrs('moderationlog')))
        if is_moderator_with_perms('posts'):
            buttons.append(NamedButton(
                    "unmoderated",
                    css_class="tippr-unmoderated access-required",
                    data=data_attrs('unmoderated')))

        return SideContentBox(_('moderation tools'),
                              [NavMenu(buttons,
                                       type="flat_vert",
                                       base_path="/about/",
                                       css_class="icon-menu",
                                       separator="")],
                              _id="moderation_tools",
                              collapsible=True)

    def rightbox(self):
        """generates content in <div class="rightbox">"""

        ps = PaneStack(css_class='spacer')

        if self.searchbox:
            ps.append(SearchForm())

        sidebar_message = g.live_config.get("sidebar_message")
        if sidebar_message and isinstance(c.site, DefaultVault):
            ps.append(SidebarMessage(sidebar_message[0]))

        gold_sidebar_message = g.live_config.get("gold_sidebar_message")
        if (c.user_is_loggedin and c.user.gold and
                gold_sidebar_message and isinstance(c.site, DefaultVault)):
            ps.append(SidebarMessage(gold_sidebar_message[0],
                                     extra_class="gold"))

        if not c.user_is_loggedin and self.loginbox and not g.read_only_mode:
            ps.append(LoginFormWide())

        if isinstance(c.site, DomainVault) and c.user_is_admin:
            from r2.lib.pages.admin_pages import AdminNotesSidebar
            notebar = AdminNotesSidebar('domain', c.site.domain)
            ps.append(notebar)

        if isinstance(c.site, Vault) and c.user_is_admin:
            from r2.lib.pages.admin_pages import AdminNotesSidebar
            notebar = AdminNotesSidebar('vault', c.site.name)
            ps.append(notebar)

        if not c.user.pref_hide_ads or not c.user.gold:
            ps.append(SponsorshipBox())

        if (isinstance(c.site, Filtered) and not
            (isinstance(c.site, AllSR) and not c.user.gold)):
            ps.append(FilteredInfoBar())
        elif isinstance(c.site, AllSR):
            ps.append(AllInfoBar(c.site, c.user))
        elif isinstance(c.site, ModSR):
            ps.append(ModSRInfoBar())

        if isinstance(c.site, (MultiVault, ModSR)):
            vaults = Vault._byID(c.site.vault_ids, data=True,
                                  return_dict=False, stale=True)

            if (vaults and c.user_is_loggedin and
                    (c.user_is_admin or c.site.is_moderator(c.user))):
                ps.append(self.vault_admin_menu())

            if isinstance(c.site, LabeledMulti):
                ps.append(MultiInfoBar(c.site, vaults, c.user))
                c.js_preload.set_wrapped(
                    '/api/multi/%s' % c.site.path.lstrip('/'), c.site)
            elif vaults:
                if isinstance(c.site, ModSR):
                    box = SubscriptionBox(vaults, multi_text=strings.mod_multi)
                else:
                    box = SubscriptionBox(vaults)
                ps.append(SideContentBox(_('these vaults'), [box]))

        user_banned = c.user_is_loggedin and c.site.is_banned(c.user)

        if (self.submit_box
                and (c.user_is_loggedin or not g.read_only_mode)
                and not user_banned):
            if (not isinstance(c.site, FakeVault)
                    and c.site.type in ("archived",
                                        "restricted",
                                        "gold_restricted")
                    and not (c.user_is_loggedin
                             and c.site.can_submit(c.user))):
                if c.site.type == "archived":
                    subtitle = _('this vault is archived '
                                 'and no longer accepting submissions.')
                    ps.append(SideBox(title=_('Submissions disabled'),
                                      css_class="submit",
                                      disabled=True,
                                      subtitles=[subtitle],
                                      show_icon=False))
                else:
                    if c.site.type == 'restricted':
                        subtitle = _('Only approved users may post in this '
                                     'community.')
                    elif c.site.type == 'gold_restricted':
                        subtitle = _('Anyone can view or comment, but only '
                                     'Tippr Gold members can post in this '
                                     'community.')
                    ps.append(SideBox(title=_('Submissions restricted'),
                                      css_class="submit",
                                      disabled=True,
                                      subtitles=[subtitle],
                                      show_icon=False))
            else:
                fake_sub = isinstance(c.site, FakeVault)
                is_multi = isinstance(c.site, MultiVault)
                mod_link_override = mod_self_override = False

                if isinstance(c.site, FakeVault):
                    submit_buttons = {"link", "self"}
                else:
                    # we want to show submit buttons for logged-out users too
                    # so we can't just use can_submit_link/text
                    submit_buttons = c.site.allowed_types

                    if c.user_is_loggedin:
                        if ("link" not in submit_buttons and
                                c.site.can_submit_link(c.user)):
                            submit_buttons.add("link")
                            mod_link_override = True
                        if ("self" not in submit_buttons and
                                c.site.can_submit_text(c.user)):
                            submit_buttons.add("self")
                            mod_self_override = True

                if "link" in submit_buttons:
                    css_class = "submit submit-link"
                    if mod_link_override:
                        css_class += " mod-override"
                    data_attrs = {
                        'type': 'vault',
                        'event-action': 'submit',
                        'event-detail': 'link',
                    }
                    ps.append(SideBox(title=c.site.submit_link_label or
                                            strings.submit_link_label,
                                      css_class=css_class,
                                      link="/submit",
                                      vault_path=not fake_sub or is_multi,
                                      data_attrs=data_attrs,
                                      show_cover=True))
                if "self" in submit_buttons:
                    css_class = "submit submit-text"
                    if mod_self_override:
                        css_class += " mod-override"
                    data_attrs = {
                        'type': 'vault',
                        'event-action': 'submit',
                        'event-detail': 'self',
                    }
                    ps.append(SideBox(title=c.site.submit_text_label or
                                            strings.submit_text_label,
                                      css_class=css_class,
                                      link="/submit?selftext=true",
                                      vault_path=not fake_sub or is_multi,
                                      data_attrs=data_attrs,
                                      show_cover=True))

        no_ads_yet = True
        user_disabled_ads = c.user.gold and c.user.pref_hide_ads
        show_adbox = c.site.allow_ads and not (user_disabled_ads or g.disable_ads)

        # don't show the vault info bar on cnames unless the option is set
        if not isinstance(c.site, FakeVault):
            ps.append(VaultInfoBar())
            moderator = c.user_is_loggedin and (c.user_is_admin or
                                          c.site.is_moderator(c.user))
            wiki_moderator = c.user_is_loggedin and (
                c.user_is_admin
                or c.site.is_moderator_with_perms(c.user, 'wiki'))
            if self.show_wiki_actions:
                menu = self.wiki_actions_menu(moderator=wiki_moderator)
                ps.append(menu)
            if moderator:
                ps.append(self.vault_admin_menu())
            if show_adbox:
                ps.append(Ads())
            no_ads_yet = False
        elif self.show_wiki_actions:
            ps.append(self.wiki_actions_menu())

        if self.create_tippr_box and c.user_is_loggedin:
            if (c.user._age.days >= g.min_membership_create_community and
                    c.user.can_create_Vault):
                subtitles = get_funny_translated_string("create_Vault", 2)
                data_attrs = {'event-action': 'createVault'}
                ps.append(SideBox(_('Create your own vault'),
                           '/vaults/create', 'create',
                           subtitles=subtitles,
                           data_attrs=data_attrs,
                           show_cover = True))

        if c.default_vault:
            hook = hooks.get_hook('home.add_sidebox')
            extra_sidebox = hook.call_until_return()
            if extra_sidebox:
                ps.append(extra_sidebox)

        if not isinstance(c.site, FakeVault):
            moderator_ids = c.site.moderator_ids()
            if moderator_ids:
                sidebar_list_length = 10
                allow_stale = (not c.user_is_loggedin or
                    c.user._id not in moderator_ids)
                moderators = Account._byID(
                    moderator_ids[:sidebar_list_length], data=True,
                    return_dict=False, stale=allow_stale)
                num_not_shown = len(moderator_ids) - sidebar_list_length

                if num_not_shown > 0:
                    more_text = _("...and %d more") % (num_not_shown)
                else:
                    more_text = _("about moderation team")

                is_admin_sr = '/v/%s' % c.site.name == g.admin_message_acct

                if is_admin_sr:
                    label = _('message the admins')
                else:
                    label = _('message the moderators')

                wrapped_moderators = [WrappedUser(mod) for mod in moderators
                    if not mod._deleted]
                helplink = HelpLink(
                    "/message/compose?to=%%2Fv%%2F%s" % c.site.name,
                    label,
                    access_required=not is_admin_sr,
                    data_attrs={
                        'type': 'vault',
                        'fullname': c.site._fullname,
                        'event-action': 'compose',
                    })

                mod_href = c.site.path + 'about/moderators'
                ps.append(SideContentBox(_('moderators'),
                                         wrapped_moderators,
                                         helplink = helplink,
                                         more_href = mod_href,
                                         more_text = more_text))

        if no_ads_yet and show_adbox:
            ps.append(Ads())
            if g.live_config["gold_revenue_goal"]:
                ps.append(Goldvertisement())

        if c.user.pref_clickgadget and c.recent_clicks:
            ps.append(SideContentBox(_("Recently viewed links"),
                                     [ClickGadget(c.recent_clicks)]))

        if c.user_is_loggedin:
            activity_link = AccountActivityBox()
            ps.append(activity_link)

        return ps

    def render(self, *a, **kw):
        """Overrides default Templated.render with two additions
           * support for rendering API requests with proper wrapping
           * support for space compression of the result
        In adition, unlike Templated.render, the result is in the form of a pylons
        Response object with it's content set.
        """
        if c.bare_content:
            res = self.content().render()
        else:
            res = Templated.render(self, *a, **kw)

        return responsive(res, self.space_compress)

    def corner_buttons(self):
        """set up for buttons in upper right corner of main page."""
        buttons = []
        if c.user_is_loggedin:
            if c.user.name in g.admins:
                if c.user_is_admin:
                    buttons += [OffsiteButton(
                        _("turn admin off"),
                        dest="%s/adminoff?dest=%s" %
                            (g.https_endpoint, quote(request.fullpath)),
                        target = "_self",
                    )]
                else:
                    buttons += [OffsiteButton(
                        _("turn admin on"),
                        dest="%s/adminon?dest=%s" %
                            (g.https_endpoint, quote(request.fullpath)),
                        target = "_self",
                    )]
            # what waits for a moderator, for admins, admin mode on or off
            if c.user.name in g.admins:
                from r2.lib import mod_queue
                waiting = mod_queue.waiting_count()
                if waiting:
                    buttons += [OffsiteButton(
                        _("queue (%d)") % waiting, dest="/admin/queue",
                        target="_self")]
            # the support queue, for employees given a part of it (admins
            # reach it from the admin bar)
            from r2.lib import support
            if c.user.name not in g.admins and support.is_staff(c.user):
                buttons += [OffsiteButton(_("support"), dest="/admin/support",
                                          target="_self")]
            buttons += [NamedButton("prefs", False,
                                  css_class = "pref-lang")]
        else:
            lang = c.lang.split('-')[0] if c.lang else ''
            lang_name = g.lang_name.get(lang) or [lang, '']
            lang_name = "".join(lang_name)
            buttons += [JsButton(lang_name,
                                 css_class = "pref-lang",
                                 data={"show-lang": "1"})]
        return NavMenu(buttons, base_path = "/", type = "flatlist")

    def build_toolbars(self):
        """Sets the layout of the navigation topbar on a Tippr.  The result
        is a list of menus which will be rendered in order and
        displayed at the top of the Tippr."""
        if c.site == Friends:
            main_buttons = [NamedButton('new', dest='', aliases=['/hot']),
                            NamedButton('comments'),
                            NamedButton('gilded'),
                            ]
        else:
            # the listing's own address shows its default sort
            # (r2.lib.default_sort); hot then needs an address of its own
            user = c.user if c.user_is_loggedin else None
            if default_sort.for_listing(c.site, user) == default_sort.DEFAULT:
                hot = NamedButton('hot', dest='', aliases=['/hot'])
            else:
                hot = NamedButton('hot')
            main_buttons = [hot,
                            NamedButton('new'),
                            NamedButton('rising'),
                            ]
            # no downvotes, so nothing is controversial
            if not getattr(c.site, "downvotes_disabled", False):
                main_buttons.append(NamedButton('controversial'))
            main_buttons.append(NamedButton('top'))

            if c.site.allow_gilding:
                main_buttons.append(NamedButton('gilded',
                                                aliases=['/comments/gilded']))

            mod = False
            if c.user_is_loggedin:
                mod = bool(c.user_is_admin
                           or c.site.is_moderator_with_perms(c.user, 'wiki'))
            if c.site._should_wiki and (c.site.wikimode != 'disabled' or mod):
                if not g.disable_wiki:
                    main_buttons.append(NavButton('wiki', 'wiki'))

            # the promoted tab, when something is being promoted here (or
            # for sponsors, who manage promotions)
            if (isinstance(c.site, (Vault, DefaultVault, MultiVault)) and
                    c.site.allow_ads and
                    (c.user_is_sponsor or promote.has_live_promotions(c.site))):
                main_buttons.append(NavButton(menu.promoted, 'ads'))

        more_buttons = []

        if c.user_is_loggedin and c.site.allow_ads:
            if c.user_is_sponsor:
                sponsor_button = NavButton(
                    menu.sponsor, dest='/sponsor', vault_path=False)
                more_buttons.append(sponsor_button)
            elif c.user.pref_show_promote:
                more_buttons.append(NavButton(menu.promote, 'promoted', False))

        #if there's only one button in the dropdown, get rid of the dropdown
        if len(more_buttons) == 1:
            main_buttons.append(more_buttons[0])
            more_buttons = []

        toolbar = [NavMenu(main_buttons, type='tabmenu')]
        if more_buttons:
            toolbar.append(NavMenu(more_buttons, title=menu.more, type='tabdrop'))

        if not isinstance(c.site, DefaultVault):
            func = 'vault'
            if isinstance(c.site, DomainVault):
                func = 'domain'
            toolbar.insert(0, PageNameNav(func))

        return toolbar

    def __repr__(self):
        return "<Tippr>"

    @staticmethod
    def content_stack(panes, css_class = None):
        """Helper method for reordering the content stack."""
        return PaneStack([_f for _f in panes if _f], css_class = css_class)

    def content(self):
        """returns a Wrapped (or renderable) item for the main content div."""
        if self.newsletterbar:
            self.welcomebar = None

        return self.content_stack((
            self.welcomebar,
            self.newsletterbar,
            self.infobar,
            self.locationbar,
            self.nav_menu,
            self._content,
        ))

    def build_popup_panes(self):
        panes = []

        panes.append(Popup('archived-popup', ArchivedInterstitial()))

        if self.show_timeout_modal:
            popup_content = InTimeoutInterstitial(
                timeout_days_remaining=self.timeout_days_remaining,
                hide_message=True,
            )
            panes.append(Popup('access-popup', popup_content))

        return HtmlPaneStack(panes)

    def is_gold_page(self):
        return "gold-page-ga-tracking" in self.supplied_page_classes

    def page_classes(self):
        classes = set()

        if c.user_is_loggedin:
            classes.add('loggedin')
            if not isinstance(c.site, FakeVault):
                if c.site.is_subscriber(c.user):
                    classes.add('subscriber')
                if c.site.is_contributor(c.user):
                    classes.add('contributor')
            if c.site.is_moderator(c.user):
                classes.add('moderator')
            if c.user.gold:
                classes.add('gold')
            if c.user.pref_highlight_controversial:
                classes.add('show-controversial')
            if c.user.pref_nightmode:
                classes.add('nightmode')

        if c.user_is_admin:
            if not isinstance(c.site, FakeVault) and c.site._spam:
                classes.add("banned")

        if isinstance(c.site, MultiVault):
            classes.add('multi-page')

        if self.show_chooser:
            classes.add('with-listing-chooser')
            if c.user.pref_collapse_left_bar:
                classes.add('listing-chooser-collapsed')

        if c.user_is_loggedin and c.user.pref_compress:
            classes.add('compressed-display')

        if getattr(c.site, 'type', None) == 'gold_only':
            classes.add('gold-only')

        if getattr(c.site, 'quarantine', False):
            classes.add('quarantine')

        if self.extra_page_classes:
            classes.update(self.extra_page_classes)
        if self.supplied_page_classes:
            classes.update(self.supplied_page_classes)

        return classes


class DebugFooter(Templated):
    def __init__(self):
        cdn_geoinfo = g.cdn_provider.get_client_location(request.environ)
        if cdn_geoinfo:
            c.location_info = "country code: %s" % cdn_geoinfo
        Templated.__init__(self)


class AccountActivityBox(Templated):
    def __init__(self):
        super().__init__()


class TipprFooter(CachedTemplate):
    def cachable_attrs(self):
        return [('path', request.path),
                ('buttons', [[(x.title, x.path) for x in y] for y in self.nav])]

    def __init__(self):
        self.nav = [
            NavMenu([
                    NamedButton("source_code", False, dest="/code"),
                    NamedButton("contact", False),
                ],
                title = _("about"),
                type = "flat_vert",
                separator = ""),

            NavMenu([
                    NamedButton("contentpolicy", False, dest="/help/contentpolicy"),
                    NamedButton("useragreement", False, dest="/help/useragreement"),
                    NamedButton("privacypolicy", False, dest="/help/privacypolicy"),
                ],
                title = _("help"),
                type = "flat_vert",
                separator = ""),

            NavMenu([
                    NamedButton("gold", False, dest="/gold/about", css_class="buygold"),
                    NamedButton("buttons", False),
                ],
                title = _("<3"),
                type = "flat_vert",
                separator = "")
        ]
        CachedTemplate.__init__(self)

class ClickGadget(Templated):
    def __init__(self, links, *a, **kw):
        self.links = links
        self.content = ''
        if c.user_is_loggedin and self.links:
            self.content = self.make_content()
        Templated.__init__(self, *a, **kw)

    def make_content(self):
        #this will disable the hardcoded widget styles
        request.GET["style"] = "off"
        wrapper = default_thing_wrapper(embed_voting_style = 'votable',
                                        style = "htmllite")
        content = wrap_links(self.links, wrapper = wrapper)

        return content.render(style = "htmllite")


class LoginFormWide(CachedTemplate):
    """generates a login form suitable for the 300px rightbox."""
    pass


class VaultInfoBar(CachedTemplate):
    """When not on Default, renders a sidebox which gives info about
    the current tippr, including links to the moderator and
    contributor pages, as well as links to the banning page if the
    current user is a moderator."""

    def __init__(self, site = None):
        site = site or c.site

        # hackity hack. do i need to add all the others props?
        self.vault = list(wrap_links(site))[0]
        self.description_usertext = UserText(self.vault, self.vault.description)
        # its rules by name, under the sidebar text (in the cache key, so
        # an edited rule shows)
        from r2.models.rules import sidebar_rules
        self.sidebar_rules = sidebar_rules(site)

        # we want to cache on the number of subscribers
        self.subscribers = self.vault._ups

        # so the menus cache properly
        self.path = request.path

        self.active_visitors = self.vault.count_activity()

        if c.user_is_loggedin and c.user.pref_show_flair:
            self.flair_prefs = FlairPrefs()
        else:
            self.flair_prefs = None

        self.vault_style_toggle = False
        self.use_Vault_style = True

        self.quarantine = self.vault.quarantine

        has_custom_stylesheet = (self.vault.stylesheet_url or
            self.vault.stylesheet_url_https or self.vault.stylesheet_url_http)
        if (c.user_is_loggedin and
                (has_custom_stylesheet or self.vault.header) and
                feature.is_enabled('stylesheets_everywhere')):
            # defaults to c.user.pref_show_stylesheets if a match doesn't exist
            self.vault_style_toggle = True
            self.use_Vault_style = c.user.use_Vault_style(c.site)

        if c.user_is_admin and hasattr(self.vault, 'ban_info'):
            self.vault_ban_info = self.vault.ban_info

        CachedTemplate.__init__(self)

    @property
    def creator_text(self):
        if self.vault.author:
            if self.vault.is_moderator(self.vault.author) or self.vault.author._deleted:
                return WrappedUser(self.vault.author).render()
            else:
                return self.vault.author.name
        return None


class SponsorshipBox(Templated):
    pass


class HelpLink(Templated):
    def __init__(self, url, label, access_required=False, data_attrs={}):
        Templated.__init__(self, url=url, label=label,
                           access_required=access_required,
                           data_attrs=data_attrs)


class SideContentBox(Templated):
    def __init__(self, title, content, helplink=None, _id=None, extra_class=None,
                 more_href=None, more_text="more", collapsible=False):
        Templated.__init__(self, title=title, helplink = helplink,
                           content=content, _id=_id, extra_class=extra_class,
                           more_href = more_href, more_text = more_text,
                           collapsible=collapsible)

class SideBox(CachedTemplate):
    """
    Generic sidebox used to generate the 'submit' and 'create a tippr' boxes.
    """
    def __init__(self, title, link=None, css_class='', subtitles = [],
                 show_cover = False, vault_path = False,
                 disabled=False, show_icon=True, target='_top', data_attrs={}):
        CachedTemplate.__init__(self, link = link, target = target,
                                title = title, css_class = css_class,
                                vault_path = vault_path, subtitles = subtitles,
                                show_cover = show_cover,
                                disabled=disabled, show_icon=show_icon,
                                data_attrs=data_attrs)


class PrefsPage(Tippr):
    """container for pages accessible via /prefs.  No extension handling."""

    extension_handling = False
    # (their content gets a margin: enhancements.less)
    extra_page_classes = ['prefs-page']

    def __init__(self, show_sidebar = False, title=None, *a, **kw):
        title = title or "{} ({})".format(_("preferences"), c.site.name.strip(' '))
        Tippr.__init__(self, show_sidebar = show_sidebar,
                        title=title,
                        *a, **kw)

    def build_toolbars(self):
        buttons = [NavButton(menu.options, ''),
                   NamedButton('apps')]

        if c.user.pref_private_feeds:
            buttons.append(NamedButton('feeds'))

        buttons.extend([
            NamedButton('friends'),
            NamedButton('blocked'),
            NamedButton('update'),
        ])

        # two-factor sign-in, and linked sign-ins (r2.lib.linked_logins)
        buttons += [NamedButton('security')]

        # privacy: your data export, and deleting your account
        buttons += [NamedButton('privacy')]

        return [PageNameNav('nomenu', title = _("preferences")),
                NavMenu(buttons, base_path = "/prefs", type="tabmenu")]


class TwoFactorConfirm(Templated):
    """"Confirm it's you": the one place a two-factor code (or a passkey)
    is asked for once signed in, then back to dest. purpose says what for:
    "prefs" (a locked preferences page, r2.lib.two_factor.prefs_locked),
    "delete" (deleting the account) or "disable" (turning two-factor off),
    which need it fresh (two_factor.fresh). (Admin mode asks on its own
    page: AdminInterstitial.)"""
    PURPOSES = ("prefs", "delete", "disable")

    def __init__(self, dest, purpose="prefs"):
        from r2.lib import two_factor
        self.dest = dest
        self.purpose = purpose
        self.has_app = two_factor.has_authenticator_app(c.user)
        # (all of preferences, or this page, whose changes always ask)
        self.everything = getattr(c.user, "pref_otp_settings", False)
        self.minutes = (two_factor.FRESH_MINUTES if purpose in ("delete", "disable")
                        else two_factor.RECENT_MINUTES)
        Templated.__init__(self)


class PrefsUnlock(TwoFactorConfirm):
    """A locked preferences page: the two-factor code (or a passkey) first
    (r2.lib.two_factor.prefs_locked), then back to the page."""
    def __init__(self, dest):
        TwoFactorConfirm.__init__(self, dest, purpose="prefs")


def prefs_unlock(page):
    """The unlock page, rendered, if the preferences page `page` is locked
    for this member (r2.lib.two_factor.prefs_locked); else None, and the
    page shows as usual. (Only web pages: the same listings as JSON
    don't change anything.)"""
    from r2.lib import two_factor
    if (not c.user_is_loggedin or c.render_style != "html" or
            not two_factor.prefs_locked(c.user, page)):
        return None
    return PrefsPage(content=PrefsUnlock(dest=request.fullpath)).render()


class PrefOptions(Templated):
    """Preference form for updating language and display options"""
    def __init__(self, done=False, error_style_override=None, generic_error=None):
        themes = []
        use_other_theme = True
        if feature.is_enabled('stylesheets_everywhere'):
            for theme in StylesheetsEverywhere.get_all():
                if theme.is_enabled:
                    themes.append(theme)
                if theme.id == c.user.pref_default_theme_vault:
                    use_other_theme = False
                    theme.checked = True

        feature_autoexpand_media_previews = feature.is_enabled("autoexpand_media_previews")
        Templated.__init__(self, done=done,
                error_style_override=error_style_override,
                feature_autoexpand_media_previews=feature_autoexpand_media_previews,
                generic_error=generic_error, themes=themes, use_other_theme=use_other_theme)


class PrefFeeds(Templated):
    pass

class PrefSecurity(Templated):
    """Two-factor sign-in and linked sign-ins."""
    def __init__(self):
        from r2.lib import linked_logins, two_factor
        from r2.lib.utils import timesince
        # (reading them also moves an older single app into the list)
        def ago(when):
            if not when:
                return None
            if (datetime.datetime.now(g.tz) - when).total_seconds() < 60:
                return _("just now")
            return _("%(time)s ago") % dict(time=timesince(when))
        # passkeys first: the method to prefer
        self.methods = sorted([
            dict(id=m["id"], name=m["name"], kind=m["kind"],
                 kind_name=two_factor.KIND_NAMES[m["kind"]],
                 added=ago(m["created"]), used=ago(m["last_used"]))
            for m in two_factor.methods(c.user)],
            key=lambda m: m["kind"] != "passkey")
        self.two_factor = two_factor.enabled(c.user)
        self.has_passkey = any(m["kind"] == "passkey" for m in self.methods)
        # (without an authenticator app there's no code to type: the page
        # asks for the passkey instead)
        self.has_app = any(m["kind"] == "totp" for m in self.methods)
        # just made one (passkey.js), or just signed in with a recovery
        # code (r2.controllers.linked_logins)
        self.passkey_created = request.GET.get("passkey") == "created"
        self.recovered = bool(request.GET.get("recovered")) and self.two_factor
        # the page opens unlocked (PrefsUnlock), for this long after the
        # last preferences page
        self.minutes = two_factor.RECENT_MINUTES
        self.new_codes = two_factor.take_new_codes(c.user)
        self.codes_left = two_factor.recovery_codes_left(c.user)
        self.device_days = two_factor.DEVICE_DAYS
        self.remembered_here = (self.two_factor and
                                two_factor.remembered_here(c.user))
        self.devices_forgotten = request.GET.get("devices") == "forgotten"
        self.required_for_tools = (two_factor.staff_required() and
                                   two_factor.is_staff_or_moderator(c.user))
        links = {l["provider"]: l for l in linked_logins.links_for(c.user)}
        enabled = linked_logins.enabled_providers()
        self.linked = [
            dict(provider=p, name=_(linked_logins.PROVIDERS[p]["name"]),
                 link=links.get(p), enabled=p in enabled)
            for p in linked_logins.PROVIDER_ORDER if p in enabled or p in links]
        self.just_linked = request.GET.get("linked")
        Templated.__init__(self)


class LinkedLoginLink(Templated):
    """Signed in with an outside account nobody linked: log in with a
    password to link it, or make a new account with it."""
    def __init__(self, token, provider_name, email=None, wrong=False,
                 person_name=None):
        from r2.lib import site_info
        # a username to start from: the outside account's, as far as it
        # fits the rules (3-20 letters, digits, _ or -)
        suggested = re.sub(r"[^A-Za-z0-9_-]", "",
                           (person_name or "").replace(" ", "_"))[:20]
        Templated.__init__(self, token=token, provider_name=provider_name,
                           email=email, wrong=wrong,
                           suggested_name=suggested if len(suggested) >= 3 else "",
                           signups_open=site_info.signups_open())


class LinkedLoginOtp(Templated):
    """The two-factor code at login (after the password, or after signing
    in with a linked account)."""
    def __init__(self, token, wrong=False):
        from r2.lib import linked_logins, two_factor
        # "use a passkey" if the account waiting to sign in has one
        held = linked_logins.pending(token) or {}
        try:
            account = Account._byID(held["account_id"], data=True)
            passkeys = two_factor.has_passkeys(account)
            has_app = two_factor.has_authenticator_app(account)
        except (KeyError, NotFound):
            passkeys, has_app = False, True
        Templated.__init__(self, token=token, wrong=wrong, passkeys=passkeys,
                           has_app=has_app, device_days=two_factor.DEVICE_DAYS)


class AdminLoginSettings(Templated):
    """/admin/logins: the providers for linked sign-ins."""
    def __init__(self):
        from r2.lib import linked_logins
        settings = linked_logins.login_settings()
        self.settings = {k: v for k, v in settings.items()
                         if k not in linked_logins.SECRET_SETTINGS}
        self.secret_is_set = {k: bool(settings[k])
                              for k in linked_logins.SECRET_SETTINGS}
        self.providers = [
            dict(name=p, title=_(linked_logins.PROVIDERS[p]["name"]),
                 callback=linked_logins.callback_url(p),
                 console=linked_logins.PROVIDERS[p]["console"],
                 configured=linked_logins.configured(p, settings))
            for p in linked_logins.PROVIDER_ORDER]
        Templated.__init__(self)


re_promoted = re.compile(r"/promoted.*", re.I)

class PrefUpdate(Templated):
    """Preference form for updating email address and passwords"""
    def __init__(self, email=True, password=True, verify=False, dest=None, subscribe=False):
        is_promoted = dest and re.match(re_promoted, urlparse(dest).path) != None
        self.email = email
        self.password = password
        self.verify = verify
        self.dest = dest
        self.subscribe = subscribe or is_promoted
        # changing either needs the two-factor code (r2.lib.two_factor),
        # unless one was entered a moment ago
        from r2.lib import two_factor
        self.needs_code = two_factor.needs_code(c.user, "password")
        Templated.__init__(self)

class PrefApps(Templated):
    """Preference form for managing authorized third-party applications."""

    def __init__(self, my_apps, developed_apps):
        self.my_apps = my_apps
        self.developed_apps = developed_apps
        super().__init__()

    def render_developed_app(self, app, collapsed):
        base_template = self.template()
        developed_app_fn = base_template.get_def('developed_app')
        res = developed_app_fn.render(app, collapsed=collapsed)
        return spaceCompress(res)

    def render_editable_developer(self, app, dev):
        base_template = self.template()
        editable_developer_fn = base_template.get_def('editable_developer')
        res = editable_developer_fn.render(app, dev)
        return spaceCompress(res)


class MessagePage(Tippr):
    """Defines the content for /message/*"""
    def __init__(self, *a, **kw):
        if 'show_sidebar' not in kw:
            kw['show_sidebar'] = False

        source = kw.pop("source", None)

        Tippr.__init__(self, *a, **kw)

        if is_api():
            self.replybox = None
        else:
            self.replybox = UserText(
                item=None,
                creating=True,
                post_form='comment',
                display=False,
                cloneable=True,
                source=source,
            )

    def content(self):
        return self.content_stack((self.replybox,
                                   self.infobar,
                                   self.nav_menu,
                                   self._content))

    def build_toolbars(self):
        if isinstance(c.site, MultiVault):
            mod_vaults = c.site.vaults_with_perms(c.user, "mail")
            vault_path = bool(mod_vaults)
        elif (not isinstance(c.site, FakeVault) and
                c.site.is_moderator_with_perms(c.user, "mail")):
            vault_path = True
        else:
            vault_path = False

        buttons =  [NamedButton('compose', vault_path=vault_path),
                    NamedButton('inbox', aliases = ["/message/comments",
                                                    "/message/unread",
                                                    "/message/messages",
                                                    "/message/mentions",
                                                    "/message/selfreply"],
                                vault_path = False),
                    NamedButton('sent', vault_path = False)]
        if c.user_is_loggedin and c.user.is_moderator_somewhere:
            buttons.append(ModeratorMailButton(menu.modmail, "moderator",
                                               vault_path = False))
        if not c.default_vault:
            buttons.append(ModeratorMailButton(
                _("%(site)s mail") % {'site': c.site.name}, "moderator",
                aliases = ["/about/message/inbox",
                           "/about/message/unread"]))
        return [PageNameNav('nomenu', title = _("message")),
                NavMenu(buttons, base_path = "/message", type="tabmenu")]

class MessageCompose(Templated):
    """Compose message form."""
    def __init__(self, to='', subject='', message='', captcha=None,
                 admin_check=True, restrict_recipient=False):
        from r2.models.admintools import admintools

        if admin_check:
            self.admins = admintools.admin_list()

        Templated.__init__(self, to=to, subject=subject, message=message,
                           captcha=captcha, admin_check=admin_check,
                           restrict_recipient=restrict_recipient)


class ModeratorMessageCompose(MessageCompose):
    def __init__(self, mod_vaults, only_as_Vault=False, **kw):
        self.mod_vaults = sorted(mod_vaults, key=lambda vault: vault.name.lower())
        self.only_as_Vault = only_as_Vault
        MessageCompose.__init__(self, admin_check=False, **kw)


class BoringPage(Tippr):
    """parent class For rendering all sorts of uninteresting,
    sortless, navless form-centric pages.  The top navmenu is
    populated only with the text provided with pagename and the page
    title is 'tippr.net: pagename'"""

    extension_handling= False

    def __init__(self, pagename, css_class=None, **context):
        self.pagename = pagename
        name = c.site.name or g.default_vault
        if css_class:
            self.css_class = css_class
        if "title" not in context:
            context['title'] = "{}: {}".format(name, pagename)

        Tippr.__init__(self, **context)

    def build_toolbars(self):
        if not isinstance(c.site, DefaultVault):
            return [PageNameNav('vault', title = self.pagename)]
        else:
            return [PageNameNav('nomenu', title = self.pagename)]

class HelpPage(BoringPage):
    def build_toolbars(self):
        return [PageNameNav('help', title = self.pagename)]

class FormPage(BoringPage):
    create_tippr_box  = False
    submit_box         = False
    """intended for rendering forms with no rightbox needed or wanted"""
    def __init__(self, pagename, show_sidebar = False, *a, **kw):
        BoringPage.__init__(self, pagename,  show_sidebar = show_sidebar,
                            *a, **kw)

class LoginPage(BoringPage):
    enable_login_cover = False
    short_title = "log in"

    """a boring page which provides the Login/register form"""
    def __init__(self, **context):
        self.dest = context.get('dest', '')
        context['loginbox'] = False
        context['show_sidebar'] = False
        context['page_classes'] = ['login-page']

        title = _("sign up or log in")

        BoringPage.__init__(self, title, **context)

        if self.dest:
            u = UrlParser(self.dest)
            # Display a preview message for OAuth2 client authorizations
            if u.path in ['/api/v1/authorize', '/api/v1/authorize.compact']:
                client_id = u.query_dict.get("client_id")
                self.client = client_id and OAuth2Client.get_token(client_id)
                if self.client:
                    self.infobar = ClientInfoBar(self.client,
                                                 strings.oauth_login_msg)
                else:
                    self.infobar = None

    def content(self):
        kw = {}
        for x in ('user_login', 'user_reg'):
            kw[x] = getattr(self, x) if hasattr(self, x) else ''
        login_content = self.login_template(dest = self.dest, **kw)
        return self.content_stack((self.infobar, login_content))

    @classmethod
    def login_template(cls, **kw):
        return Login(**kw)

class RegisterPage(LoginPage):
    short_title = "sign up"
    @classmethod
    def login_template(cls, **kw):
        return Register(**kw)


class Login(Templated):
    """The two-unit login and register form."""
    def __init__(self, user_reg = '', user_login = '', dest='', is_popup=False):
        Templated.__init__(self, user_reg = user_reg, user_login = user_login,
                           dest = dest, captcha = Captcha(),
                           is_popup=is_popup,
                           registration_info=RegistrationInfo())

class Register(Login):
    pass


class RegistrationInfo(Templated):
    def __init__(self):
        html = unsafe(self.get_registration_info_html())
        Templated.__init__(self, content_html=html)

    @classmethod
    @memoize('registration_info_html', stale=True, time=10*60)
    def get_registration_info_html(cls):
        try:
            wp = WikiPage.get(Frontpage, g.wiki_page_registration_info)
        except tdb_cassandra.NotFound:
            return ''
        else:
            return wikimarkdown(wp.content, include_toc=False, target='_blank')


class OAuth2AuthorizationPage(BoringPage):
    def __init__(self, client, redirect_uri, scope, state, duration,
                 response_type):
        if duration == "permanent":
            expiration = None
        else:
            expiration = (
                datetime.datetime.now(g.tz)
                + datetime.timedelta(seconds=OAuth2AccessToken._ttl + 1))
        content = OAuth2Authorization(client=client,
                                      redirect_uri=redirect_uri,
                                      scope=scope,
                                      state=state,
                                      duration=duration,
                                      expiration=expiration,
                                      response_type=response_type,
                                      )
        BoringPage.__init__(self, _("request for permission"),
                            show_sidebar=False, content=content,
                            short_title=_("permission"))

class OAuth2Authorization(Templated):
    pass

class SearchPage(BoringPage):
    """Search results page"""
    searchbox = False
    extra_page_classes = ['search-page']

    def __init__(self, pagename, prev_search,
                 search_params={},
                 simple=False, restrict_sr=False, site=None,
                 syntax=None, converted_data=None, facets={}, sort=None,
                 recent=None, vaults=None,
                 *a, **kw):
        if not (feature.is_enabled('legacy_search') or c.user.pref_legacy_search):
            self.extra_page_classes = self.extra_page_classes + ['combined-search-page']
        self.searchbar = SearchBar(prev_search=prev_search,
                                   search_params=search_params,
                                   site=site,
                                   simple=simple, restrict_sr=restrict_sr,
                                   syntax=syntax, converted_data=converted_data)
        self.vaults = vaults

        # generate the over18 redirect url for the current search if needed
        if kw['nav_menus'] and not c.over18 and feature.is_enabled('safe_search'):
            u = UrlParser(add_vault('/search'))
            if prev_search:
                u.update_query(q=prev_search)
            if restrict_sr:
                u.update_query(restrict_sr='on')
            u.update_query(**search_params)
            u.update_query(over18='yes')
            over18_url = u.unparse()
            kw['nav_menus'].append(MenuLink(title=_('enable NSFW results'),
                                            url=over18_url))

        self.vault_facets = VaultFacets(prev_search=prev_search, facets=facets,
                                         sort=sort, recent=recent)
        BoringPage.__init__(self, pagename, robots='noindex', *a, **kw)

    def content(self):
        if feature.is_enabled('legacy_search') or c.user.pref_legacy_search:
            return self.content_stack((self.searchbar, self.vault_facets, self.infobar,
                                   self.nav_menu, self.vaults, self._content))

        return self.content_stack((self.searchbar, self.infobar,
                                   self.vaults, self._content,
                                   self.vault_facets))


class MenuLink(Templated):
    pass


class TakedownPage(BoringPage):
    def __init__(self, link):
        BoringPage.__init__(self, getattr(link, "takedown_title", _("bummer")),
                            content = TakedownPane(link))

    def render(self, *a, **kw):
        response = BoringPage.render(self, *a, **kw)
        return response


class TakedownPane(Templated):
    def __init__(self, link, *a, **kw):
        self.link = link
        self.explanation = getattr(self.link, "explanation",
                                   _("this page is no longer available due to a copyright claim."))
        Templated.__init__(self, *a, **kw)


class CommentVisitsBox(Templated):
    def __init__(self, visits, *a, **kw):
        self.visits = list(reversed(visits))
        Templated.__init__(self, *a, **kw)

class LinkInfoPage(Tippr):
    """Renders the varied /info pages for a link.  The Link object is
    passed via the link argument and the content passed to this class
    will be rendered after a one-element listing consisting of that
    link object.

    In addition, the rendering is reordered so that any nav_menus
    passed to this class will also be rendered underneath the rendered
    Link.
    """

    create_tippr_box = False
    extra_page_classes = ['single-page']
    metadata_image_widths = (320, 216)

    def __init__(self, link = None, comment = None, disable_comments=False,
                 link_title = '', subtitle = None, num_duplicates = None,
                 show_promote_button=False, vault_detail=False,
                 campaign_fullname=promote.NO_CAMPAIGN, click_url=None,
                 *a, **kw):

        c.permalink_page = True
        expand_children = kw.get("expand_children", not bool(comment))

        wrapper = default_thing_wrapper(expand_children=expand_children)


        # link_listing will be the one-element listing at the top
        self.link_listing = wrap_links(link, wrapper=wrapper, vault_detail=vault_detail)
        things = self.link_listing.things
        self.link = things[0]
        # oEmbed discovery: other sites can embed the post or the comment
        # (r2.controllers.oembed)
        self.oembed_url = None
        if (link and link.is_embeddable and
                link.vault_slow.type not in Vault.private_types):
            from r2.lib.template_helpers import embed_scheme
            target = comment or link
            self.oembed_url = "%s://%s/oembed%s" % (
                embed_scheme(), g.domain, query_string(
                    {"url": target.make_permalink_slow(force_domain=True)}))
        # no ads on the page of an NSFW post (r2.lib.ad_settings)
        c.page_nsfw = bool(getattr(self.link, "over_18", False) or
                           getattr(self.link, "nsfw", False))

        # add click tracker
        self.link.campaign = campaign_fullname

        # don't need to track clicks on self posts since they've
        # already been clicked at this point
        if not self.link.is_self:
            promote.add_trackers(
                things,
                c.site,
                adserver_click_urls={campaign_fullname: click_url},
            )

        self.disable_comments = disable_comments

        if promote.is_promo(self.link) and not promote.is_promoted(self.link):
            self.link.votable = False

        link_title = ((self.link.title) if hasattr(self.link, 'title') else '')

        # defaults whether or not there is a comment
        params = {'title':_force_unicode(link_title), 'site' : c.site.name}
        title = strings.link_info_title % params
        short_description = None
        if link and link.selftext and not (link._spam or link._deleted):
            # (as it reads, not its markdown)
            short_description = _truncate(markdown_text(link.selftext), MAX_DESCRIPTION_LENGTH)
        # only modify the title if the comment/author are neither deleted nor spam
        if comment and not comment._deleted and not comment._spam:
            author = Account._byID(comment.author_id, data=True)

            if not author._deleted and not author._spam:
                params = {'author' : author.name, 'title' : _force_unicode(link_title)}
                title = strings.permalink_title % params
                short_description = _truncate(markdown_text(comment.body), MAX_DESCRIPTION_LENGTH) if comment.body else None

        self.subtitle = subtitle

        if hasattr(self.link, "shortlink"):
            self.shortlink = self.link.shortlink

        self.og_data = self._build_og_data(
            _force_unicode(link_title),
            short_description,
        )

        if hasattr(self.link, "dart_keyword"):
            c.custom_dart_keyword = self.link.dart_keyword

        # if we're already looking at the 'duplicates' page, we can
        # avoid doing this lookup twice
        if num_duplicates is None:
            builder = url_links_builder(self.link.url,
                                        exclude=self.link._fullname,
                                        public_srs_only=True)
            self.num_duplicates = len(builder.get_items()[0])
        else:
            self.num_duplicates = num_duplicates

        self.show_promote_button = show_promote_button
        if link._deleted or link._spam:
            robots = "noindex,nofollow"
        elif comment:
            # We don't want crawlers to index the comment permalink pages.
            robots = "noindex"
        elif self._waits_for_people(link):
            # a feed bot's post nobody has commented on (r2.lib.index_rules)
            robots = "noindex"
        else:
            robots = None

        if 'extra_js_config' not in kw:
            kw['extra_js_config'] = {}

        kw['extra_js_config'].update({
            "cur_link": link._fullname,
        })

        if c.can_embed:
            from r2.lib import embeds
            kw['extra_js_config'].update({
                "embed_inject_template": websafe(embeds.get_inject_template()),
            })

        Tippr.__init__(self, title = title, short_description=short_description, robots=robots, *a, **kw)

    def _waits_for_people(self, link):
        from r2.lib import index_rules
        author = getattr(self.link, "author", None)
        if not isinstance(author, Account):
            author = Account._byID(link.author_id, data=True)
        return index_rules.waits_for_people(link, author)

    def _build_og_data(self, link_title, meta_description):
        vault_fragment = "/v/" + c.site.name if not c.default_vault else get_domain()
        data = {
            "site_name": g.site_name,
            "title": "{} • {}".format(link_title, vault_fragment),
            "description": self._build_og_description(meta_description),
            "ttl": "600",  # re-fetch frequently to update vote/comment count
        }
        if not self.link.nsfw:
            image_data = self._build_og_image()
            for key, value in image_data.items():
                # Although the spec[0] and their docs[1] say 'og:image' and
                # 'og:image:url' are equivalent, Facebook doesn't actually take
                # the thumbnail from the latter form.  Even if that gets fixed,
                # it's likely the authors of other scrapers haven't read the
                # spec in-depth, either, so we'll just keep on doing the more
                # well-supported thing.
                #
                # [0]: http://ogp.me/#structured
                # [1]: https://developers.facebook.com/docs/sharing/webmasters#images
                if key == 'url':
                    data['image'] = value
                else:
                    data["image:%s" % key] = value

        return data

    def _build_og_image(self):
        if self.link.media_object:
            media_embed = media.get_media_embed(self.link.media_object)
            if media_embed and media_embed.public_thumbnail_url:
                return {
                    'url': media_embed.public_thumbnail_url,
                    'width': media_embed.width,
                    'height': media_embed.height,
                }

        if self.link.url and url_is_embeddable_image(self.link.url):
            return {'url': self.link.url}

        preview_object = self.link.preview_image
        if preview_object:
            for width in self.metadata_image_widths:
                try:
                    return {
                        'url': g.image_resizing_provider.resize_image(
                                    preview_object, width),
                        'width': width,
                    }
                except image_resizing.NotLargeEnough:
                    pass

        if self.link.has_thumbnail and self.link.thumbnail:
            # This is really not a great thumbnail for facebook right now
            # because it's so small, but it's better than nothing.
            data = {'url': self.link.thumbnail}

            # Some old posts don't have a recorded size for whatever reason, so
            # let's just ignore dimensions for them.
            if hasattr(self.link, 'thumbnail_size'):
                width, height = self.link.thumbnail_size
                data['width'] = width
                data['height'] = height
            return data

        # Default to the share image set on /admin/site, or the tippr icon.
        # Force it to be absolute because not all scrapers handle relative
        # protocols or paths well.
        from r2.lib import site_info
        share_image = site_info.image_url("share_image")
        if share_image:
            return {'url': share_image}
        return {'url': static('icon.png', absolute=True)}

    def _build_og_description(self, meta_description):
        if self.link.selftext:
            return meta_description

        return strings.link_info_og_description % {
            "score": self.link.score,
            "num_comments": self.link.num_comments,
        }

    def build_toolbars(self):
        base_path = "/{}/{}/".format(self.link._id36, title_to_url(self.link.title))
        base_path = _force_utf8(base_path)


        def info_button(name, **fmt_args):
            return NamedButton(name, dest = '/{}{}'.format(name, base_path),
                               aliases = ['/{}/{}'.format(name, self.link._id36)],
                               fmt_args = fmt_args)
        buttons = []
        if not self.disable_comments:
            buttons.append(info_button('comments'))

            if self.num_duplicates > 0:
                buttons.append(info_button('duplicates', num=self.num_duplicates))

        if self.show_promote_button:
            buttons.append(NavButton(menu.promote, 'promoted', vault_path=False))

        toolbar = [NavMenu(buttons, base_path = "", type="tabmenu")]

        if not isinstance(c.site, DefaultVault):
            toolbar.insert(0, PageNameNav('vault'))

        if c.user_is_admin:
            from .admin_pages import AdminLinkMenu
            toolbar.append(AdminLinkMenu(self.link))

        return toolbar

    def content(self):
        if self.disable_comments:
            comment_area = InfoBar(message=_("comments disabled"))
        else:
            panes = [self.nav_menu, self._content]

            comment_area = PaneStack([
                PaneStack(
                    panes
                )],
                title=self.subtitle,
                title_buttons=getattr(self, "subtitle_buttons", []),
                css_class="commentarea",
            )

        return self.content_stack((
            self.infobar,
            self.link_listing,
            comment_area,
            self.popup_panes,
        ))

    def build_popup_panes(self):
        panes = super().build_popup_panes()

        if self.link.locked:
            panes.append(Popup('locked-popup', LockedInterstitial()))

        return panes


    def rightbox(self):
        rb = Tippr.rightbox(self)

        if (c.site and not c.default_vault and c.render_style == 'html' and
                feature.is_enabled('read_next')):
            link = self.link

            def wrapper_fn(thing):
                w = Wrapped(thing)
                w.render_class = ReadNextLink
                return w

            query_obj = c.site.get_links('hot', 'all')
            builder = IDBuilder(query_obj,
                                wrap=wrapper_fn,
                                skip=True, num=10)
            listing = ReadNextListing(builder).listing()
            if len(listing.things):
                rb.append(ReadNext(c.site, listing.render()))

        if not (self.link.promoted and not c.user_is_sponsor):
            if c.user_is_admin:
                from .admin_pages import AdminLinkInfoBar
                rb.insert(1, AdminLinkInfoBar(a=self.link))
            else:
                rb.insert(1, LinkInfoBar(a=self.link))
        return rb

    def page_classes(self):
        classes = Tippr.page_classes(self)

        if self.link.flair_css_class:
            for css_class in self.link.flair_css_class.split():
                classes.add('post-linkflair-' + css_class)

        if c.user_is_loggedin and self.link.author == c.user:
            classes.add("post-submitter")

        time_ago = datetime.datetime.now(g.tz) - self.link._date
        delta = datetime.timedelta
        steps = [
            delta(minutes=10),
            delta(hours=6),
            delta(hours=24),
        ]
        for step in steps:
            if time_ago < step:
                if step < delta(hours=1):
                    step_str = "%dm" % (step.total_seconds() / 60)
                else:
                    step_str = "%dh" % (step.total_seconds() / (60 * 60))
                classes.add("post-under-%s-old" % step_str)

        return classes

class PostEmbed(Templated):
    """A post as a card in a frame on another site (/oembed, r2.lib.embeds):
    title, thumbnail, its vault, points, comments and a start of the text."""
    TEXT_CHARS = 500

    def __init__(self, link, vault):
        from r2.lib import media
        from r2.lib.utils import timeago, timesince
        self.link = link
        self.vault = vault
        self.permalink = link.make_permalink_slow()
        self.deleted = bool(link._deleted)
        self.title = link.title
        self.url = link.url
        self.domain = None if link.is_self else link.link_domain()
        self.thumbnail = ("" if self.deleted or link._spam
                          else media.thumbnail_url(link))
        author = None if self.deleted else link.author_slow
        self.author = (None if not author or author._deleted
                       else author.name)
        # as on the site: a new post's points are hidden for its first hours
        self.score = None if link._date > timeago("2 hours") else link._score
        self.num_comments = link.num_comments
        self.timesince = timesince(link._date)
        text = "" if self.deleted or not link.is_self else link.selftext
        self.text = text or ""
        Templated.__init__(self)


class LinkCommentSep(Templated):
    pass

class CommentPane(Templated):
    def cache_key(self):
        num = self.article.num_comments
        # bit of triage: we don't care about 10% changes in comment
        # trees once they get to a certain length.  The cache is only a few
        # min long anyway.
        if num > 1000:
            num = (num / 100) * 100
        elif num > 100:
            num = (num / 10) * 10

        from r2.models.link import comment_version
        cache_key_args = [
            self.article._fullname,
            self.article.contest_mode,
            self.article.locked,
            num,
            # removing, approving, distinguishing or editing a comment
            comment_version(self.article),
            self.sort,
            self.num,
            c.lang,
            self.can_reply,
            c.render_style,
            c.domain_prefix,
            c.secure,
            c.user.pref_show_flair,
            c.can_embed,
            self.max_depth,
            self.edits_visible,
        ]

        if feature_utils.is_tracking_link_enabled(self.article):
            cache_key_args.append("utm_comment_links")

        _id = make_key_id(*cache_key_args)
        key = "pane:%s" % _id
        return key

    def __init__(self, article, sort, comment, context, num, **kw):
        from r2.controllers.tippr_base import UnloggedUser
        from r2.models import Builder, CommentBuilder, NestedListing

        self.sort = sort
        self.num = num
        self.article = article

        self.max_depth = kw.get('max_depth')
        self.edits_visible = kw.get("edits_visible")

        is_html = c.render_style == "html"

        if is_html:
            timer = g.stats.get_timer("service_time.CommentPaneCache")
        else:
            timer = g.stats.get_timer(
                "service_time.CommentPaneCache.%s" % c.render_style)
        timer.start()

        try_cache = (
            not comment and
            not context and
            is_html and
            not c.user_is_admin and
            not (c.user_is_loggedin and c.user._id == article.author_id)
        )

        if c.user_is_loggedin:
            vault = article.vault_slow
            try_cache &= not bool(vault.can_ban(c.user))

            user_threshold = c.user.pref_min_comment_score
            default_threshold = Account._defaults["pref_min_comment_score"]
            try_cache &= user_threshold == default_threshold

        if c.user_is_loggedin:
            self.can_reply = article.can_comment_slow(c.user)
        else:
            # assume that the common case is for loggedin users to see reply
            # buttons and do the same for loggedout users so they can use the
            # same cached page. reply buttons will be hidden client side for
            # loggedout users
            self.can_reply = not article.archived_slow and not article.locked

        builder = CommentBuilder(
            article, sort, comment=comment, context=context, num=num, **kw)

        if try_cache and c.user_is_loggedin:
            builder._get_comments()
            timer.intermediate("build_comments")
            for comment in builder.comments:
                if comment.author_id == c.user._id:
                    try_cache = False
                    break

        if not try_cache:
            listing = NestedListing(builder, parent_name=article._fullname)
            listing_for_user = listing.listing()
            timer.intermediate("build_listing")
            self.rendered = listing_for_user.render()
            timer.intermediate("render_listing")
        else:
            g.log.debug("using comment page cache")
            key = self.cache_key()
            self.rendered = g.commentpanecache.get(key)

            if self.rendered:
                cache_hit = True

                if c.user_is_loggedin:
                    # don't need the builder to make a listing so stop its timer
                    builder.timer.stop("waiting")

            else:
                cache_hit = False

                # spoof an unlogged in user
                user = c.user
                logged_in = c.user_is_loggedin
                try:
                    c.user = UnloggedUser([c.lang])
                    # Preserve the viewing user's flair preferences.
                    c.user.pref_show_flair = user.pref_show_flair

                    c.user_is_loggedin = False

                    # make the comment listing. if the user is loggedin we
                    # already made the builder retrieve/build the comment tree
                    # and lookup the comments.
                    listing = NestedListing(
                        builder, parent_name=article._fullname)
                    generic_listing = listing.listing()

                    if logged_in:
                        timer.intermediate("build_listing")
                    else:
                        timer.intermediate("build_comments_and_listing")

                    self.rendered = generic_listing.render()
                    timer.intermediate("render_listing")
                finally:
                    # undo the spoofing
                    c.user = user
                    c.user_is_loggedin = logged_in

                try:
                    g.commentpanecache.set(
                        key,
                        self.rendered,
                        time=g.commentpane_cache_time
                    )
                except MemcachedError as e:
                    g.log.warning("Ignored exception (%r) on commentpane "
                                  "write for %r", e, request.path)

            # figure out what needs to be updated on the listing
            if c.user_is_loggedin:
                updates = []

                # wrap the comments so the builder will customize them for
                # the loggedin user
                wrapped_for_user = Builder.wrap_items(builder, builder.comments)
                timer.intermediate("wrap_comments_for_user")

                for t in wrapped_for_user:
                    if not hasattr(t, "likes"):
                        # this is for MoreComments and MoreRecursion
                        continue

                    is_friend = (getattr(t, "friend", False) and
                                 not t.author._deleted)
                    is_enemy = getattr(t, "enemy", False)

                    update = {}
                    if is_friend:
                        update['friend'] = True
                    if is_enemy:
                        update['enemy'] = True
                    if t.likes:
                        update['voted'] = 1
                    if t.likes is False:
                        update['voted'] = -1
                    if t.saved:
                        update['saved'] = True
                    if t.user_gilded:
                        update['gilded'] = (t.gilded_message, t.gildings)

                    if update:
                        update['id'] = t._fullname
                        updates.append(update)

                self.rendered += ThingUpdater(updates=updates).render()
                timer.intermediate("thingupdater")

        if try_cache:
            if cache_hit:
                timer.stop("hit")
            else:
                timer.stop("miss")
        else:
            timer.stop("uncached")

    def listing_iter(self, l):
        for t in l:
            yield t
            yield from self.listing_iter(getattr(t, "child", []))

    def render(self, *a, **kw):
        return self.rendered

class ThingUpdater(Templated):
    pass


class LinkInfoBar(Templated):
    """Right box for providing info about a link."""
    def __init__(self, a = None):
        if a:
            a = Wrapped(a)
        Templated.__init__(self, a = a, datefmt = datefmt)

class editvault(Tippr):
    """Container for the about page for a tippr"""
    extension_handling= False

    def __init__(self, *a, **kw):
        from r2.lib.menus import menu

        try:
            key = kw.pop("location")
            title = menu[key]
        except KeyError:
            is_moderator = c.user_is_loggedin and \
                c.site.is_moderator(c.user) or c.user_is_admin

            title = (_('vault settings') if is_moderator else
                     _('about %(site)s') % dict(site=c.site.name))

        Tippr.__init__(self, title=title, *a, **kw)

    def build_toolbars(self):
        return [PageNameNav('vault', title=self.title)]


class VaultsPage(Tippr):
    """container for rendering a list of vaults.  The corner
    searchbox is hidden and its functionality subsumed by an in page
    SearchBar for searching over vaults.  As a result this class
    takes the same arguments as SearchBar, which it uses to construct
    self.searchbar"""
    searchbox    = False
    submit_box   = False
    def __init__(self, prev_search = '',
                 title = '', loginbox = True, infotext = None, show_interestbar=False,
                 search_params = {}, *a, **kw):
        Tippr.__init__(self, title = title, loginbox = loginbox, infotext = infotext,
                        *a, **kw)
        self.searchbar = SearchBar(
            prev_search = prev_search,
            header=_('search vaults by name'),
            search_params={},
            simple=True,
            Vault_search=True,
            search_path="/vaults/search",
        )
        self.vault_infobar = InfoBar(message = strings.vault_subscribe)
        self.interestbar = InterestBar(True) if show_interestbar else None

    def build_toolbars(self):
        buttons =  [NavButton(menu.popular, ""),
                    NamedButton("new")]
        if c.user_is_admin:
            buttons.append(NamedButton("banned"))
        if c.user.employee:
            buttons.append(NamedButton("employee"))
        if c.user.gold or c.user.gold_charter:
            buttons.append(NamedButton("gold"))
        if c.user_is_admin:
            buttons.append(NamedButton("quarantine"))
        if c.user_is_admin:
            buttons.append(NamedButton("featured"))
        if c.user_is_loggedin:
            #add the aliases to "my vaults" stays highlighted
            buttons.append(NamedButton("mine",
                                       aliases=['/vaults/mine/subscriber',
                                                '/vaults/mine/contributor',
                                                '/vaults/mine/moderator']))

        return [PageNameNav('vaults'),
                NavMenu(buttons, base_path = '/vaults', type="tabmenu")]

    def content(self):
        return self.content_stack((self.interestbar, self.searchbar,
                                   self.nav_menu, self.vault_infobar,
                                   self._content))

    def rightbox(self):
        ps = Tippr.rightbox(self)
        vaults = Vault.user_vaults(c.user, ids=False, limit=None)
        vaults.sort(key=lambda vault: vault.name.lower())
        subscribe_box = SubscriptionBox(vaults,
                                        multi_text=strings.subscribed_multi)
        num_vaults = len(vaults)
        ps.append(SideContentBox(_("your front page vaults (%s)") %
                                 num_vaults, [subscribe_box]))
        return ps

class MyVaultsPage(VaultsPage):
    """Same functionality as VaultsPage, without the search box."""

    def content(self):
        return self.content_stack((self.nav_menu, self.infobar, self._content))


def votes_visible(user):
    """Determines whether to show/hide a user's votes.  They are visible:
     * if the current user is the user in question
     * if the user has a preference showing votes
     * if the current user is an administrator
    """
    return ((c.user_is_loggedin and c.user.name == user.name) or
            user.pref_public_votes or
            c.user_is_admin)


class ProfilePage(Tippr):
    """Container for a user's profile page.  As such, the Account
    object of the user must be passed in as the first argument, along
    with the current sub-page (to determine the title to be rendered
    on the page)"""

    searchbox         = False
    create_tippr_box = False
    submit_box        = False
    extra_page_classes = ['profile-page']

    def __init__(self, user, *a, **kw):
        self.user     = user
        Tippr.__init__(self, *a, **kw)

    def build_toolbars(self):
        path = "/user/%s/" % self.user.name
        main_buttons = [NavButton(menu.overview, '/', aliases = ['/overview']),
                   NamedButton('comments'),
                   NamedButton('submitted'),
                   NamedButton('gilded')]

        if votes_visible(self.user):
            main_buttons += [
                NamedButton('upvoted'),
                NamedButton('downvoted'),
            ]

        if c.user_is_loggedin and (c.user._id == self.user._id or
                                   c.user_is_admin):
            main_buttons += [NamedButton('hidden'), NamedButton('saved')]

        if c.user_is_sponsor:
            main_buttons += [NamedButton('promoted')]

        toolbar = [PageNameNav('nomenu', title = self.user.name),
                   NavMenu(main_buttons, base_path = path, type="tabmenu")]

        if c.user_is_admin:
            from .admin_pages import AdminProfileMenu
            toolbar.append(AdminProfileMenu(path))

        return toolbar

    def page_classes(self):
        classes = Tippr.page_classes(self)

        if c.user_is_admin:
            if self.user.in_timeout:
                if self.user.timeout_expiration:
                    classes.add("user-in-timeout-temp")
                else:
                    classes.add("user-in-timeout-perma")
            if self.user._spam:
                classes.add("user-spam")
            if self.user._banned:
                classes.add("user-banned")
            if self.user._deleted:
                classes.add("user-deleted")

        return classes

    def rightbox(self):
        rb = Tippr.rightbox(self)

        tc = TrophyCase(self.user)
        helplink = HelpLink("/help/trophies", _("what's this?"))
        scb = SideContentBox(title=_("trophy case"),
                 helplink=helplink, content=[tc],
                 extra_class="trophy-area")

        rb.push(scb)

        multis = LabeledMulti.by_owner(self.user, load_Vaults=False)

        public_multis = [m for m in multis if m.is_public()]
        if public_multis:
            scb = SideContentBox(title=_("public multivaults"), content=[
                SidebarMultiList(public_multis)
            ])
            rb.push(scb)

        hidden_multis = [m for m in multis if m.is_hidden()]
        if c.user == self.user and hidden_multis:
            scb = SideContentBox(title=_("hidden multivaults"), content=[
                SidebarMultiList(hidden_multis)
            ])
            rb.push(scb)

        if c.user_is_admin:
            from r2.lib.pages.admin_pages import AdminNotesSidebar

            from .admin_pages import AdminSidebar

            rb.push(AdminSidebar(self.user))
            rb.push(AdminNotesSidebar('user', self.user.name))
        elif c.user_is_sponsor:
            from .admin_pages import SponsorSidebar
            rb.push(SponsorSidebar(self.user))

        mod_sr_ids = Vault.reverse_moderator_ids(self.user)
        all_mod_srs = Vault._byID(mod_sr_ids, data=True,
                                      return_dict=False, stale=True)
        mod_vaults = [vault for vault in all_mod_srs if vault.can_view_in_modlist(c.user)]
        if mod_vaults:
            rb.push(SideContentBox(title=_("moderator of"),
                                   content=[SidebarModList(mod_vaults)]))

        if (c.user == self.user or c.user.employee or
            self.user.pref_public_server_seconds):
            seconds_bar = ServerSecondsBar(self.user)
            if seconds_bar.message or seconds_bar.gift_message:
                rb.push(seconds_bar)

        rb.push(ProfileBar(self.user))

        return rb

class TrophyCase(Templated):
    def __init__(self, user):
        self.user = user
        self.trophies = []
        self.invisible_trophies = []

        for trophy in Trophy.by_account(user):
            if trophy._thing2.awardtype == 'invisible':
                self.invisible_trophies.append(trophy)
            else:
                self.trophies.append(trophy)

        Templated.__init__(self)


class SidebarMultiList(Templated):
    def __init__(self, multis):
        Templated.__init__(self)
        multis.sort(key=lambda multi: multi.name.lower())
        self.multis = multis


class SidebarModList(Templated):
    def __init__(self, vaults):
        Templated.__init__(self)
        # primary sort is desc. subscribers, secondary is name
        self.vaults = sorted(vaults,
                                 key=lambda vault: (-vault._ups, vault.name.lower()))


class ProfileBar(Templated):
    """Draws a right box for info about the user (karma, etc)"""
    def __init__(self, user):
        Templated.__init__(self, user=user)
        if c.user_is_loggedin:
            self.viewing_self = user._id == c.user._id
            self.show_private_info = self.viewing_self or c.user_is_admin
        else:
            self.viewing_self = False
            self.show_private_info = False

        self.show_users_gold_expiration = (self.show_private_info or
            user.pref_show_gold_expiration) and user.gold
        self.show_private_gold_info = (self.show_private_info and
            (user.gold or user.gold_coins > 0 or user.num_gildings > 0))

        # gold an admin gave for good (/admin/users) has no end
        self.gold_permanent = bool(getattr(user, "gold_permanent", False) and
                                   user.gold)
        gold_days_left = None
        if self.show_users_gold_expiration and self.gold_permanent:
            self.gold_remaining = _("permanent")
        elif self.show_users_gold_expiration:
            gold_days_left = (user.gold_expiration -
                              datetime.datetime.now(g.tz)).days

            if gold_days_left < 1:
                self.gold_remaining = _("less than a day")
            else:
                # Round remaining gold to number of days
                precision = 60 * 60 * 24
                self.gold_remaining = timeuntil(user.gold_expiration,
                                                precision)

        if c.user_is_loggedin:
            if user.gold_coins > 0 and self.show_private_info:
                msg = ungettext("Give Gold: %(coins)s month",
                                "Give Gold: %(coins)s months",
                                user.gold_coins)
                msg = msg % dict(coins=user.gold_coins)
                self.gold_coin_message = msg

            if user.num_gildings > 0 and self.show_private_info:
                gildings_msg = ungettext(
                    "%(gildings)s gilding given out",
                    "%(gildings)s gildings given out",
                    user.num_gildings)
                gildings_msg = gildings_msg % dict(gildings=user.num_gildings)
                self.num_gildings_message = gildings_msg

            if not self.viewing_self:
                self.goldlink = "/gold?goldtype=gift&recipient=" + user.name
                self.giftmsg = _("give tippr gold to %(user)s to show "
                                 "your appreciation") % {'user': user.name}
            elif not user.gold:
                self.goldlink = "/gold/about"
                self.giftmsg = _("get extra features and help support tippr "
                                 "with a tippr gold subscription")
            elif (gold_days_left is not None and gold_days_left < 7 and
                  not user.gold_will_autorenew):
                self.goldlink = "/gold/about"
                self.giftmsg = _("renew your tippr gold")

            if not self.viewing_self:
                self.is_friend = user._id in c.user.friends

            if self.show_private_info:
                self.all_karmas = user.all_karmas()


class ServerSecondsBar(Templated):
    my_message = _("you have helped pay for *%(time)s* of tippr server time.")
    their_message = _("/u/%(user)s has helped pay for *%%(time)s* of tippr server "
                      "time.")

    my_gift_message = _("gifts on your behalf have helped pay for *%(time)s* of "
                        "tippr server time.")
    their_gift_message = _("gifts on behalf of /u/%(user)s have helped pay for "
                           "*%%(time)s* of tippr server time.")

    def make_message(self, seconds, my_message, their_message):
        if not seconds:
            return ''

        delta = datetime.timedelta(seconds=seconds)
        server_time = precise_format_timedelta(delta, threshold=5,
                                                locale=c.locale)
        if c.user == self.user:
            message = my_message
        else:
            message = their_message % {'user': self.user.name}
        return message % {'time': server_time}

    def __init__(self, user):
        Templated.__init__(self)

        self.is_public = user.pref_public_server_seconds
        self.is_user = c.user == user
        self.user = user

        seconds = 0.
        gold_payments = gold_payments_by_user(user)

        for payment in gold_payments:
            seconds += calculate_server_seconds(payment.pennies, payment.date)

        try:
            q = (Bid.query().filter(Bid.account_id == user._id)
                    .filter(Bid.status == Bid.STATUS.CHARGE)
                    .filter(Bid.transaction > 0))
            selfserve_payments = list(q)
        except NotFound:
            selfserve_payments = []

        for payment in selfserve_payments:
            pennies = payment.charge_amount * 100
            seconds += calculate_server_seconds(pennies, payment.date)
        self.message = self.make_message(seconds, self.my_message,
                                         self.their_message)

        seconds = 0.
        gold_gifts = gold_received_by_user(user)

        for payment in gold_gifts:
            pennies = days_to_pennies(payment.days)
            seconds += calculate_server_seconds(pennies, payment.date)
        self.gift_message = self.make_message(seconds, self.my_gift_message,
                                              self.their_gift_message)


class MenuArea(Templated):
    """Draws the gray box at the top of a page for sort menus"""
    def __init__(self, menus = []):
        Templated.__init__(self, menus = menus)


class InfoBar(Templated):
    """Draws the yellow box at the top of a page for info"""
    def __init__(self, message='', extra_class=''):
        Templated.__init__(self, message=message, extra_class=extra_class)


class TipprInfoBar(InfoBar):
    def __init__(self, message='', extra_class='', show_icon=False):
        self.show_icon = show_icon
        super().__init__(
            message=message,
            extra_class=extra_class,
        )


class WelcomeBar(InfoBar):
    def __init__(self):
        messages = g.live_config.get("welcomebar_messages")
        if messages:
            # "heading / smaller line", or just a heading
            message = [part.strip() for part in
                       random.choice(messages).split(" / ", 1)]
            if len(message) == 1:
                message.append("")
        else:
            message = (_("tippr is a platform for internet communities"),
                       _("where your votes shape what the world is talking about."))
        InfoBar.__init__(self, message=message)

class NewsletterBar(InfoBar):
    pass

class ClientInfoBar(InfoBar):
    """Draws the message the top of a login page before OAuth2 authorization"""
    def __init__(self, client, *args, **kwargs):
        kwargs.setdefault("extra_class", "client-info")
        InfoBar.__init__(self, *args, **kwargs)
        self.client = client


class LocationBar(Templated): pass

class SidebarMessage(Templated):
    """An info message box on the sidebar."""
    def __init__(self, message, extra_class=None):
        Templated.__init__(self, message=message, extra_class=extra_class)

class TipprError(BoringPage):
    show_infobar = False
    site_tracking = False

    def __init__(self, title, message, image=None, vault_description=None,
            include_message_mods_link=False, explanation=None):
        content = ErrorPage(
            title=title,
            message=message,
            image=image,
            vault_description=vault_description,
            include_message_mods_link=include_message_mods_link,
            explanation=explanation,
        )
        BoringPage.__init__(self, title, loginbox=False,
                            show_sidebar = False,
                            content=content)

class ErrorPage(Templated):
    """Wrapper for an error message"""
    def __init__(self, title, message, image=None, explanation=None, **kwargs):
        if not image:
            letter = random.choice(['a', 'b', 'c', 'd', 'e'])
            image = 'tippr404' + letter + '.png'
        # Normalize explanation strings.
        if explanation:
            explanation = explanation.lower().rstrip('.') + '.'
        Templated.__init__(self,
                           title=title,
                           message=message,
                           image_url=image,
                           explanation=explanation,
                           **kwargs)


class InterstitialPage(BoringPage):
    show_infobar = False

    def __init__(self, title, content=None):
        BoringPage.__init__(
            self,
            title,
            loginbox=False,
            show_sidebar=False,
            show_welcomebar=False,
            robots='noindex,nofollow',
            content=content,
        )

    def page_classes(self):
        classes = super(BoringPage, self).page_classes()
        if 'quarantine' in classes:
            classes.remove('quarantine')
        return classes


class Interstitial(Templated):
    """Generic template for rendering an interstitial page's content."""

    def __init__(self, image=None, title=None, message=None, vault_name=None,
                 vault_description=None, **kwargs):
        Templated.__init__(
            self,
            image=image,
            title=title,
            message=message,
            vault_name=vault_name,
            vault_description=vault_description,
            **kwargs
        )


class AdminInterstitial(Interstitial):
    """The admin password verification form."""
    pass


class BannedInterstitial(Interstitial):
    """The banned vault message."""
    pass


class BannedUserInterstitial(BannedInterstitial):
    """The message shown when viewing a banned user profile."""
    pass


class UserBlockedInterstitial(BannedInterstitial):
    """The message shown when viewing a blocked user profile."""
    pass


class InTimeoutInterstitial(BannedInterstitial):
    """The message shown to a user in timeout."""
    def __init__(self, timeout_days_remaining=0, hide_message=False):
        self.timeout_days_remaining = timeout_days_remaining
        self.hide_message = hide_message
        super().__init__()


class PrivateInterstitial(Interstitial):
    """The interstitial shown on private vaults."""
    pass


class GoldOnlyInterstitial(Interstitial):
    """Interstitial for gold-only vaults."""
    pass


class QuarantineInterstitial(Interstitial):
    """The opt in page for viewing quarantined content."""

    def __init__(self, vault_name, logged_in, email_verified):
        can_opt_in = logged_in and email_verified
        Interstitial.__init__(
            self,
            vault_name=vault_name,
            logged_in=logged_in,
            can_opt_in=can_opt_in,
        )


class Over18Interstitial(Interstitial):
    """The no-longer-creepy 'over 18' check page for nsfw content."""
    pass


class LockedInterstitial(Interstitial):
    """The error message shown when attempting to comment on a locked post."""
    pass


class ArchivedInterstitial(Interstitial):
    """The error message shown when attempting to comment on an archived post."""
    def __init__(self):
        days = g.ARCHIVE_AGE.days
        months = days // 30
        super().__init__(
            archive_age_months=months,
        )


class DeletedUserInterstitial(Interstitial):
    """The deleted user message."""
    pass


class Popup(Templated):
    """Generic template for rendering a modal."""
    def __init__(self, popup_id=None, content=None, **kwargs):
        Templated.__init__(
            self,
            popup_id=popup_id,
            content=content,
            **kwargs
        )


class VaultTopBar(CachedTemplate):

    """The horizontal strip at the top of most pages for navigating
    user-created vaults."""
    def __init__(self):
        self._my_vaults = None
        self._pop_vaults = None
        name = '' if not c.user_is_loggedin else c.user.name
        # poor man's expiration, with random initial time
        t = int(time.time()) / 3600
        if c.user_is_loggedin:
            t += c.user._id

        # HACK: depends on something in the page's content calling
        # Vault.default_vaults so that c.location is set prior to this
        # template being added to the header. set c.location as an attribute so
        # it is added to the render cache key.
        self.location = c.location or "no_location"
        self.my_vaults_dropdown = self.my_vaults_dropdown()
        CachedTemplate.__init__(self, name=name, t=t, over18=c.over18)

    @property
    def my_vaults(self):
        if self._my_vaults is None:
            self._my_vaults = Vault.user_vaults(c.user, ids=False)
        return self._my_vaults

    @property
    def pop_vaults(self):
        if self._pop_vaults is None:
            defaults = Vault.default_vaults(ids=False)
            # sort the default vaults by "popularity" descending
            defaults = sorted(defaults, key=lambda vault: vault._downs, reverse=True)
            self._pop_vaults = defaults
        return self._pop_vaults

    def my_vaults_dropdown(self):
        drop_down_buttons = []
        for vault in sorted(self.my_vaults, key = lambda vault: vault.name.lower()):
            drop_down_buttons.append(VaultButton(vault))
        drop_down_buttons.append(NavButton(menu.edit_subscriptions,
                                           vault_path = False,
                                           css_class = 'bottom-option',
                                           dest = '/vaults/'))
        return VaultMenu(drop_down_buttons,
                             title = _('my vaults'),
                             type = 'vaultdrop')

    def subscribed_vaults(self):
        vaults = [VaultButton(vault) for vault in
                  sorted(self.my_vaults,
                      key = lambda vault: vault._downs,
                      reverse=True)
                  ]
        return NavMenu(vaults,
                       type='flatlist', separator = '-',
                       css_class = 'vault-bar')

    def popular_vaults(self, exclude_mine=False):
        exclude = self.my_vaults if exclude_mine else []
        buttons = [VaultButton(vault) for vault in self.pop_vaults
                                       if vault not in exclude]

        return NavMenu(buttons,
                       type='flatlist', separator = '-',
                       css_class = 'vault-bar', _id = 'vault-bar')

    def special_vaults(self):
        css_classes = {Random: "random",
                       RandomSubscription: "gold"}
        vaults = [Frontpage, All, Random]
        if getattr(c.site, "over_18", False):
            vaults.append(RandomNSFW)
        if c.user_is_loggedin:
            if c.user.gold:
                vaults.append(RandomSubscription)
            if c.user.friends:
                vaults.append(Friends)
            if c.user.is_moderator_somewhere:
                vaults.append(Mod)
        return NavMenu([VaultButton(vault, css_class=css_classes.get(vault))
                        for vault in vaults],
                       type = 'flatlist', separator = '-',
                       css_class = 'vault-bar')

    def vault_bar (self):
        sep = '<span class="separator">&nbsp;|&nbsp;</span>'
        menus = []
        menus.append(self.special_vaults())
        menus.append(RawString(sep))

        if not c.user_is_loggedin:
            menus.append(self.popular_vaults())
        else:
            menus.append(self.subscribed_vaults())

            # if the user has more than ~10 subscriptions the top bar will be
            # completely full and anything we add to it won't be seen
            if len(self.my_vaults) < 10:
                menus.append(RawString(sep))
                menus.append(self.popular_vaults(exclude_mine=True))

        return menus


class MultiInfoBar(Templated):
    def __init__(self, multi, vaults, user):
        Templated.__init__(self)
        self.multi = wrap_things(multi)[0]
        self.can_edit = multi.can_edit(user)
        self.can_copy = c.user_is_loggedin
        self.can_rename = c.user_is_loggedin and multi.owner == c.user
        vaults.sort(key=lambda vault: vault.name.lower())
        self.description_md = multi.description_md
        self.vaults = vaults
        self.Vault_selector = VaultSelector(
                placeholder=_("add vault"),
                class_name="vault-name",
                include_user_subscriptions=False,
                show_add=True,
            )

        self.color_options = Vault.KEY_COLORS

        self.icon_options = g.multi_icons

        explore_vault = g.live_config["listing_chooser_explore_vault"]
        if explore_vault:
            self.share_url = "/v/{vault}/submit?url={url}".format(
                vault=explore_vault,
                url=g.origin + self.multi.path,
            )
        else:
            self.share_url = None


class SubscriptionBox(Templated):
    """The list of vaults a user is currently subscribed to to go in
    the right pane."""
    def __init__(self, vaults, multi_text=None):
        self._vaults = vaults
        self.goldlink = None
        self.goldmsg = None
        self.prelink = None
        self.multi_path = None
        self.multi_text = multi_text

        # Construct MultiVault path
        if multi_text:
            self.multi_path = '/v/' + '+'.join([vault.name for vault in vaults])

        if len(vaults) > Vault.vault_limit and c.user_is_loggedin:
            if not c.user.gold:
                self.goldlink = "/gold"
                self.goldmsg = _("raise it to %s") % Vault.gold_limit
                self.prelink = ["/wiki/faq#wiki_how_many_Vaults_can_i_subscribe_to.3F",
                                _("%s visible") % Vault.vault_limit]
            else:
                self.goldlink = "/gold/about"
                extra = min(len(vaults) - Vault.vault_limit,
                            Vault.gold_limit - Vault.vault_limit)
                visible = min(len(vaults), Vault.gold_limit)
                bonus = {"bonus": extra}
                self.goldmsg = _("%(bonus)s bonus vaults") % bonus
                self.prelink = ["/wiki/faq#wiki_how_many_Vaults_can_i_subscribe_to.3F",
                                _("%s visible") % visible]

        Templated.__init__(self, goldlink=self.goldlink,
                           goldmsg=self.goldmsg)

    @property
    def vaults(self):
        return wrap_links(self._vaults)


class ModSRInfoBar(Templated):
    pass


class FilteredInfoBar(Templated):
    def __init__(self):
        self.css_class = None
        if c.site.filtername == "all":
            self.css_class = "gold-accent"
        Templated.__init__(self)


class AllInfoBar(Templated):
    def __init__(self, site, user):
        self.vault = site
        self.allminus_url = None
        self.css_class = None
        if isinstance(site, AllMinus) and c.user.gold:
            self.description = (strings.r_all_minus_description + "\n\n" +
                " ".join("/v/" + vault.name for vault in site.exclude_vaults))
            self.css_class = "gold-accent"
        else:
            self.description = strings.r_all_description
            # members only: logged out, it's the default vaults, and a
            # search engine following it found the same /all again under
            # an address in a new order each time
            if c.user_is_loggedin:
                vault_ids = Vault.user_vaults(user)
                vaults = Vault._byID(
                    vault_ids, data=True, return_dict=False, stale=True)
                if vaults:
                    self.allminus_url = AllMinus(vaults).path

        self.gilding_listing = False
        if request.path.startswith("/comments/gilded"):
            self.gilding_listing = True

        Templated.__init__(self)


class CreateVault(Templated):
    """tippr creation form."""
    def __init__(self, site = None, name = '', captcha=None):
        allow_image_upload = site and not site.quarantine
        feature_autoexpand_media_previews = feature.is_enabled("autoexpand_media_previews")
        Templated.__init__(self,
                           site=site,
                           name=name,
                           captcha=captcha,
                           comment_sorts=CommentSortMenu.visible_options(),
                           allow_image_upload=allow_image_upload,
                           feature_autoexpand_media_previews=feature_autoexpand_media_previews,
                           )
        self.color_options = Vault.KEY_COLORS
        self.Vault_selector = VaultSelector(
                placeholder=_("add vault"),
                class_name="vault-name",
                include_user_subscriptions=False,
                show_add=True,
            )


class VaultStylesheetBase(Templated):
    """Base vault stylesheet page."""
    def __init__(self, stylesheet_contents, **kwargs):
        raw_images = ImagesByWikiPage.get_images(c.site, "config/stylesheet")
        images = {name: make_url_protocol_relative(url)
                  for name, url in raw_images.items()}
        super().__init__(
            images=images,
            stylesheet_contents=stylesheet_contents,
            **kwargs
        )


class VaultStylesheet(VaultStylesheetBase):
    """form for editing or creating vault stylesheets"""
    def __init__(self, site=None, stylesheet_contents=''):
        allow_image_upload = site and not site.quarantine
        super().__init__(
            stylesheet_contents=stylesheet_contents,
            site=site,
            allow_image_upload=allow_image_upload,
        )

    @staticmethod
    def find_preview_comments(vault):
        comments = queries.get_sr_comments(vault)
        comments = list(comments)
        if not comments:
            comments = queries.get_all_comments()
            comments = list(comments)

        return Thing._by_fullname(comments[:25], data=True, return_dict=False)

    @staticmethod
    def find_preview_links(vault):
        # try to find a link to use, otherwise give up and return
        links = normalized_hot([vault._id])
        if not links:
            links = normalized_hot(Vault.default_vaults())

        if links:
            links = links[:25]
            links = Link._by_fullname(links, data=True, return_dict=False)

        return links

    @staticmethod
    def rendered_link(links, media, compress, stickied=False):
        with c.user.safe_set_attr:
            c.user.pref_compress = compress
            c.user.pref_media = media
        links = wrap_links(links, show_nums=True, num=1)
        for wrapped in links:
            wrapped.stickied = stickied
        delattr(c.user, "pref_compress")
        delattr(c.user, "pref_media")
        return links.render(style="html")

    @staticmethod
    def rendered_comment(comments, gilded=False):
        wrapped = wrap_links(comments, num=1)
        if gilded:
            for w in wrapped:
                w.gilded_message = "this comment was fake-gilded"
        return wrapped.render(style="html")


class VaultStylesheetSource(VaultStylesheetBase):
    """A view of the unminified source of a vault's stylesheet."""
    pass


class AutoModeratorConfig(Templated):
    """A view of a vault's AutoModerator configuration."""
    def __init__(self, automoderator_config):
        Templated.__init__(self, automoderator_config=automoderator_config)


class RawCode(Templated):
    """A "raw code" view of a wiki page - not rendered as markdown."""
    def __init__(self, code):
        Templated.__init__(self, code=code)


class CssError(Templated):
    """Rendered error returned to the stylesheet editing page via ajax"""
    def __init__(self, error):
        # error is an instance of cssfilter.py:ValidationError
        Templated.__init__(self, error = error)

    @property
    def message(self):
        return _(self.error.message_key) % self.error.message_params

class UploadedImage(Templated):
    "The page rendered in the iframe during an upload of a header image"
    def __init__(self,status,img_src, name="", errors = {}, form_id = ""):
        self.errors = list(errors.items())
        Templated.__init__(self, status=status, img_src=img_src, name = name,
                           form_id = form_id)

    def render(self, *a, **kw):
        return responsive(Templated.render(self, *a, **kw))

class Thanks(Templated):
    """The page to claim tippr gold trophies"""
    def __init__(self, secret=None):
        if secret and secret.startswith("cr_"):
            status = "coins"
        elif c.user.gold:
            status = "gold"
        else:
            status = "mundane"

        Templated.__init__(self, status=status, secret=secret)

class GoldThanks(Templated):
    """An actual 'Thanks for buying gold!' landing page"""
    pass


class PaymentStatus(Templated):
    """Where a payment stands, after the buyer comes back from paying (or
    when it couldn't start): r2.controllers.payments."""
    def __init__(self, message, link=None, link_text=None, refresh=False):
        Templated.__init__(self, message=message, link=link,
                           link_text=link_text, refresh=refresh)


class Gold(Templated):
    def __init__(self, goldtype, period, months, signed,
                 email, recipient, giftmessage, edit=False):

        if c.user.employee:
            user_coins = 50
        else:
            user_coins = c.user.gold_coins

        Templated.__init__(self, goldtype = goldtype, period = period,
                           months = months, signed = signed,
                           email=email,
                           recipient=recipient,
                           giftmessage=giftmessage,
                           user_coins = user_coins,
                           edit=edit)


class coins(Templated):
    pass


class GoldPayment(Templated):
    def __init__(self, goldtype, period, months, signed,
                 recipient, giftmessage, passthrough, thing,
                 clone_template=False, thing_type=None):
        desc = None

        if period == "monthly" or 1 <= months < 12:
            unit_price = g.gold_month_price
            if period == 'monthly':
                price = unit_price
            else:
                price = unit_price * months
        else:
            unit_price = g.gold_year_price
            if period == 'yearly':
                price = unit_price
            else:
                years = months // 12
                price = unit_price * years

        if c.user.employee:
            user_coins = 50
        else:
            user_coins = c.user.gold_coins

        if (goldtype in ("gift", "code", "onetime") and
                months <= user_coins):
            can_use_coins = True
        else:
            can_use_coins = False

        if goldtype == "onetime":
            if months >= 12:
                # whole years
                months = (months // 12) * 12

            summary = strings.gold_summary_onetime % dict(
                amount=Score.somethings(months, "month"),
                user=c.user.name,
                price=price,
            )

        else:
            if months >= 12:
                # whole years
                months = (months // 12) * 12

            if goldtype == "coins":
                summary = strings.gold_summary_coins % dict(
                    amount=Score.somethings(months, "month of gold"),
                    price=price,
                )
            elif goldtype == "gift":
                if clone_template:
                    if thing_type == "comment":
                        format = strings.gold_summary_gilding_comment
                    elif thing_type == "link":
                        format = strings.gold_summary_gilding_link
                elif thing:
                    if isinstance(thing, Comment):
                        format = strings.gold_summary_gilding_page_comment
                        desc = thing.body
                    else:
                        format = strings.gold_summary_gilding_page_link
                        desc = thing.markdown_link_slow()
                elif signed:
                    format = strings.gold_summary_signed_gift
                else:
                    format = strings.gold_summary_anonymous_gift

                if not clone_template:
                    summary = format % dict(
                        amount=Score.somethings(months, "month"),
                        recipient=recipient and
                                  recipient.name.replace('_', '&#95;'),
                        price=price,
                    )
                else:
                    # leave the replacements to javascript
                    summary = format
            elif goldtype == "code":
                summary = strings.gold_summary_gift_code % dict(
                    amount=Score.somethings(months, "month"),
                    price=price,
                )
            else:
                raise ValueError("wtf is %r" % goldtype)

        # the providers set up on /admin/payments (r2.lib.payments)
        from r2.lib import payments
        checkout_providers = [(p, _(payments.PROVIDERS[p][1]))
                              for p in payments.enabled_providers("gold")]

        Templated.__init__(self, goldtype=goldtype, period=period,
                           checkout_providers=checkout_providers,
                           months=months,
                           unit_price=unit_price, price=price,
                           summary=summary, giftmessage=giftmessage,
                           can_use_coins=can_use_coins,
                           passthrough=passthrough,
                           thing=thing, clone_template=clone_template,
                           description=desc, thing_type=thing_type,
                           user_coins=user_coins,
                           )


class GoldGiftCodeEmail(Templated):
    """Email sent to a logged-out person that purchases a tippr
    gold gift code."""
    pass


class GoldAbout(Templated):
    """/gold/about: what gold gives you."""
    def __init__(self):
        Templated.__init__(self, month_price=g.gold_month_price,
                           year_price=g.gold_year_price,
                           gold_limit=Vault.gold_limit,
                           vault_limit=Vault.vault_limit,
                           lounge=g.lounge_vault or None)


class Gilding(Templated):
    pass


class ReportForm(CachedTemplate):
    def __init__(self, thing=None, **kw):
        self.rules = []
        self.system_rules = []
        self.thing_fullname = thing._fullname
        self.kind = None
        vault = None

        if isinstance(thing, (Comment, Link)):
            vault = thing.vault_slow
            self.kind = thing.__class__.__name__.lower()

        if (vault and
                feature.is_enabled("Vault_rules", vault=vault.name)):
            for rule in VaultRules.get_rules(vault, self.kind):
                self.rules.append((rule["short_name"], rule["short_name"]))
            if self.rules:
                # the vault's own first, the site's in a menu
                self.system_rules = sitewide_rules()
                self.rules_page_link = "/v/%s/about/rules" % vault.name
        if not self.rules:
            self.rules = sitewide_rules()
            self.rules_page_link = "/help/contentpolicy"
        from r2.lib import site_info
        self.site_name = site_info.policy_values()["SITE_NAME"]

        Templated.__init__(self)


class VaultReportForm(CachedTemplate):
    def __init__(self, thing=None, filter_by_kind=True, **kw):
        self.rules = []
        self.system_rules = sitewide_rules()
        self.thing_fullname = thing._fullname
        self.kind = None
        vault = None

        if isinstance(thing, (Comment, Link)):
            vault = thing.vault_slow
            self.vault_name = vault.name
            if filter_by_kind:
                self.kind = thing.__class__.__name__.lower()
        else:
            self.vault_name = None

        if (vault and
                feature.is_enabled("Vault_rules", vault=vault.name)):
            self.rules = VaultRules.get_rules(vault, self.kind)

        Templated.__init__(self)


class ReportFormTemplates(Templated):
    def __init__(self):
        super().__init__(
            system_rules=sitewide_rules(),
            rules_page_link="/help/contentpolicy",
        )


class FraudForm(Templated):
    pass


class Password(Templated):
    """Form encountered when 'recover password' is clicked in the LoginFormWide."""
    def __init__(self, success=False):
        Templated.__init__(self, success = success)

class PasswordReset(Templated):
    """Template for generating an email to the user who wishes to
    reset their password (step 2 of password recovery, after they have
    entered their user name in Password.)"""
    pass

class MessageNotificationEmail(Templated):
    """Notification e-mail that a user has received a new message."""
    pass

class MessageNotificationEmailsUnsubscribe(Templated):
    """The page we show users when they unsubscribe from notification
    emails."""
    pass

class PasswordChangeEmail(Templated):
    """Notification e-mail that a user's password has changed."""
    pass

class EmailChangeEmail(Templated):
    """Notification e-mail that a user's e-mail has changed."""
    pass

class VerifyEmail(Templated):
    pass

class Promo_Email(Templated):
    def __init__(self, *args, **kwargs):
        # if total_budget_dollars is passed,
        # format into printable_total_budget
        if 'total_budget_dollars' in kwargs:
            locale = c.locale or g.locale
            self.printable_total_budget = format_currency(
                kwargs['total_budget_dollars'], 'USD', locale=locale)
        super().__init__(*args, **kwargs)

class SuspiciousPaymentEmail(Templated):
    def __init__(self, user, link):
        Templated.__init__(self, user=user, link=link)


class ResetPassword(Templated):
    """Form for actually resetting a lost password, after the user has
    clicked on the link provided to them in the Password_Reset email
    (step 3 of password recovery.)"""
    pass


class Captcha(Templated):
    """Container for rendering robot detection device."""
    def __init__(self, error=None):
        self.error = _('try entering those letters again') if error else ""
        self.iden = get_captcha()
        Templated.__init__(self)

class PermalinkMessage(Templated):
    """renders the box on comment pages that state 'you are viewing a
    single comment's thread'"""
    def __init__(self, comments_url):
        Templated.__init__(self, comments_url = comments_url)

class PaneStack(Templated):
    """Utility class for storing and rendering a list of block elements."""

    def __init__(self, panes=[], div_id = None, css_class=None, div=False,
                 title="", title_buttons = []):
        div = div or div_id or css_class or False
        self.div_id    = div_id
        self.css_class = css_class
        self.div       = div
        self.stack     = list(panes)
        self.title = title
        self.title_buttons = title_buttons
        Templated.__init__(self)

    def append(self, item):
        """Appends an element to the end of the current stack"""
        self.stack.append(item)

    def push(self, item):
        """Prepends an element to the top of the current stack"""
        self.stack.insert(0, item)

    def insert(self, *a):
        """inerface to list.insert on the current stack"""
        return self.stack.insert(*a)


class HtmlPaneStack(PaneStack):
    """Same as panestack, but won't show up in json responses."""
    pass


class SearchForm(Templated):
    """The simple search form in the header of the page.  prev_search
    is the previous search."""
    def __init__(self, prev_search='', search_params={}, site=None,
                 simple=True, restrict_sr=False, Vault_search=False,
                 syntax=None, search_path="/search"):
        Templated.__init__(self, prev_search=prev_search,
                           search_params=search_params, site=site,
                           simple=simple, restrict_sr=restrict_sr,
                           Vault_search=Vault_search, syntax=syntax,
                           search_path=search_path)

        # generate the over18 redirect url for the current search if needed
        if not c.over18 and feature.is_enabled('safe_search'):
            u = UrlParser(add_vault(search_path))
            if prev_search:
                u.update_query(q=prev_search)
            if restrict_sr:
                u.update_query(restrict_sr='on')
            u.update_query(**search_params)
            u.update_query(over18='yes')
            self.over18_url = u.unparse()
        else:
            self.over18_url = None


class SearchBar(Templated):
    """More detailed search box for /search and /vaults pages.

    Displays the previous search as well

    """
    def __init__(self, header=None, prev_search='', search_params={},
                 simple=False, restrict_sr=False, site=None, syntax=None,
                 Vault_search=False, converted_data=None,
                 search_path="/search"):
        if header is None:
            header = _("search")
        self.header = header
        self.prev_search  = prev_search
        self.converted_data = converted_data

        self.search_form = SearchForm(
            prev_search=prev_search,
            search_params=search_params,
            site=site,
            Vault_search=Vault_search,
            simple=simple,
            restrict_sr=restrict_sr,
            syntax=syntax,
            search_path=search_path,
        )
        Templated.__init__(self)


class VaultFacets(Templated):
    def __init__(self, prev_search='', facets={}, sort=None, recent=None):
        self.prev_search = prev_search

        Templated.__init__(self, facets=facets, sort=sort, recent=recent)


class NewLink(Templated):
    """Render the link submission form"""
    def __init__(self, captcha=None, url='', title='', text='', selftext='',
                 resubmit=False, default_vault=None,
                 extra_Vaults=None, show_link=True, show_self=True):

        self.show_link = show_link
        self.show_self = show_self

        tabs = []
        if show_link:
            tabs.append(('link', ('link-desc', 'url-field')))
        if show_self:
            tabs.append(('text', ('text-desc', 'text-field')))

        if self.show_self and self.show_link:
            all_fields = set(chain(*(parts for (tab, parts) in tabs)))
            buttons = []

            if selftext == 'true' or text != '':
                self.default_tab = tabs[1][0]
            else:
                self.default_tab = tabs[0][0]

            for tab_name, parts in tabs:
                to_show = ','.join('#' + p for p in parts)
                to_hide = ','.join('#' + p for p in all_fields if p not in parts)
                if tab_name == self.default_tab:
                    self.default_show = to_show
                    self.default_hide = to_hide

                buttons.append(JsButton(
                    tab_name, click=("select_form_tab", to_show, to_hide),
                    css_class=tab_name + "-button"))

            self.formtabs_menu = JsNavMenu(buttons, type = 'formtab')

        self.resubmit = resubmit
        self.default_vault = default_vault
        # its rules, under its submit text (ui.js VaultSubmitText keeps
        # both up to date when another vault is chosen)
        from r2.models.rules import submit_rules
        self.default_vault_rules = (submit_rules(default_vault)
                                    if default_vault else [])
        self.extra_Vaults = extra_Vaults
        # posting asks for the two-factor code, if the member chose that
        from r2.lib import two_factor
        self.ask_code = (two_factor.enabled(c.user) and
                         getattr(c.user, "pref_otp_post", False))
        self.code_optional = (self.ask_code and
                              not two_factor.needs_code(c.user, "post"))

        Templated.__init__(self, captcha = captcha, url = url,
                         title = title, text = text)


class Share(Templated):
    pass

class Mail_Opt(Templated):
    pass

class OptOut(Templated):
    pass

class OptIn(Templated):
    pass


class Button(Wrapped):
    cachable = True
    extension_handling = False
    def __init__(self, link, **kw):
        Wrapped.__init__(self, link, **kw)
        if link is None:
            self.title = ""
            self.add_props(c.user, [self])


    @classmethod
    def add_props(cls, user, wrapped):
        # unlike most wrappers we can guarantee that there is a link
        # that this wrapper is wrapping.
        Link.add_props(user, [w for w in wrapped if hasattr(w, "_fullname")])
        for w in wrapped:
            # caching: store the user name since each button has a modhash
            w.user_name = c.user.name if c.user_is_loggedin else ""
            if not hasattr(w, '_fullname'):
                w._fullname = None

    def render(self, *a, **kw):
        res = Wrapped.render(self, *a, **kw)
        return responsive(res, True)

class ButtonLite(Button):
    def render(self, *a, **kw):
        return Wrapped.render(self, *a, **kw)

class ButtonDemoPanel(Templated):
    """The page for showing the different styles of embedable voting buttons"""
    pass

class ContactUs(Templated):
    pass


class WidgetDemoPanel(Templated):
    """Demo page for the .embed widget."""
    pass


class UserAwards(Templated):
    """For drawing the regular-user awards page."""
    def __init__(self):
        from r2.models import Award, Trophy
        Templated.__init__(self)

        self.regular_winners = []
        self.manuals = []
        self.invisibles = []

        for award in Award._all_awards():
            if award.awardtype == 'regular':
                trophies = Trophy.by_award(award)
                # Don't show awards that nobody's ever won
                # (e.g., "9-Year Club")
                if trophies:
                    winner = trophies[0]._thing1.name
                    self.regular_winners.append( (award, winner, trophies[0]) )
            elif award.awardtype == 'manual':
                self.manuals.append(award)
            elif award.awardtype == 'invisible':
                self.invisibles.append(award)
            else:
                raise NotImplementedError


class AdminAwards(Templated):
    """The admin page for editing awards"""
    def __init__(self):
        from r2.models import Award
        Templated.__init__(self)
        self.awards = Award._all_awards()

class AdminAwardGive(Templated):
    """The interface for giving an award"""
    def __init__(self, award, recipient='', desc='', url='', hours=''):
        now = datetime.datetime.now(g.display_tz)
        if desc:
            self.description = desc
        elif award.awardtype == 'regular':
            self.description = "??? -- " + now.strftime("%Y-%m-%d")
        else:
            self.description = ""
        self.url = url
        self.recipient = recipient
        self.hours = hours

        Templated.__init__(self, award = award)

class AdminAwardWinners(Templated):
    """The list of winners of an award"""
    def __init__(self, award):
        trophies = Trophy.by_award(award)
        Templated.__init__(self, award = award, trophies = trophies)


class AdminCoins(Templated):
    """The admin interface for giving a user Give Gold (prepaid months
    of gold they can gift: Account.gold_coins)."""
    def __init__(self, recipient):
        self.recipient = recipient
        Templated.__init__(self)


class AdminEmailSettings(Templated):
    """The admin interface for configuring outgoing email."""
    def __init__(self):
        from r2.lib import mail_transport
        settings = mail_transport.email_settings()
        # never send saved secrets back to the browser, only whether they're set
        self.settings = {name: value for name, value in settings.items()
                         if name not in mail_transport.SECRET_SETTINGS}
        self.secret_is_set = {name: bool(settings[name])
                              for name in mail_transport.SECRET_SETTINGS}
        self.transports = mail_transport.TRANSPORTS
        self.smtp_security_options = mail_transport.SMTP_SECURITY
        self.test_address = getattr(c.user, "email", "") or ""
        Templated.__init__(self)


class AdminAdSettings(Templated):
    """The admin interface for configuring Google AdSense."""
    def __init__(self):
        from r2.lib import ad_settings
        self.settings = ad_settings.ad_settings()
        self.modes = ad_settings.MODES
        Templated.__init__(self)


class AdminPaymentSettings(Templated):
    """The admin interface for the payment providers (r2.lib.payments)
    and the latest payments."""
    def __init__(self):
        from r2.lib import payments
        settings = payments.payment_settings()
        # never send saved secrets back to the browser, only whether they're set
        self.settings = {name: value for name, value in settings.items()
                         if name not in payments.SECRET_SETTINGS}
        self.secret_is_set = {name: bool(settings[name])
                              for name in payments.SECRET_SETTINGS}
        self.providers = [
            dict(name=p, title=_(payments.PROVIDERS[p][0]),
                 configured=payments.configured(p, settings),
                 webhook_url=payments.webhook_url(p),
                 modes=payments.MODES.get(p, ()),
                 can_check=payments.can_check(p))
            for p in payments.PROVIDER_ORDER]
        self.enabled = payments.enabled_providers(settings=settings)
        self.payments = payments.recent(50)
        buyer_ids = {p["account_id"] for p in self.payments if p["account_id"]}
        buyers = Account._byID(list(buyer_ids), data=True, ignore_missing=True,
                               return_dict=True) if buyer_ids else {}
        self.buyer_names = {i: a.name for i, a in buyers.items()}
        self.provider_names = {p: _(names[0]) for p, names
                               in payments.PROVIDERS.items()}
        self.status_names = {s: _(n) for s, n
                             in payments.STATUS_NAMES.items()}
        self.can_refund = {p: payments.can_refund(p)
                           for p in payments.PROVIDER_ORDER}
        self.month_price = g.gold_month_price
        self.year_price = g.gold_year_price
        Templated.__init__(self)


class AdminBackups(Templated):
    """The admin interface for exporting, importing and restoring the
    site (r2.lib.backups; the work is done by tippr-backup.service)."""
    def __init__(self):
        from r2.lib import backups
        self.installed = backups.service_installed()
        self.backup_dir = backups.backup_dir()
        self.backups = backups.list_backups()
        self.job = backups.job_status()
        self.pending = backups.pending_requests()
        self.busy = bool(self.pending) or bool(
            self.job and self.job.get("state") == "running")
        self.transfer_key = backups.transfer_key_info()
        # a frontend: the backups are on its backend (docs/SERVERS.md)
        self.remote = backups.remote()
        self.domain = g.domain
        Templated.__init__(self)


class AdminPrivacy(Templated):
    """Members' data export requests (r2.models.privacy): the ones waiting,
    processing or failed, which an admin can send again or cancel, and a
    form to start an export for someone."""
    STATUSES = ("pending", "processing", "failed")

    def __init__(self):
        from r2.models.privacy import PrivacyRequest
        requests = []
        for status in self.STATUSES:
            requests.extend(PrivacyRequest.by_status(status, limit=100))
        requests.sort(key=lambda req: req.created_date, reverse=True)
        accounts = Account._byID36(
            sorted({req.account_id36 for req in requests if req.account_id36}),
            data=True, return_dict=True, ignore_missing=True)
        self.requests = [
            dict(request=req, account=accounts.get(req.account_id36),
                 created=(req.created_date or "")[:16].replace("T", " "),
                 stuck=req.stuck())
            for req in requests]
        Templated.__init__(self)


class AdminErrors(Templated):
    """Recent unhandled errors (r2.lib.error_log), and what browsers report
    the Content Security Policy would block (r2.lib.csp)."""
    def __init__(self):
        from r2.lib import csp, error_log
        self.errors = error_log.recent()
        self.csp_mode = csp.mode()
        self.csp_reports = csp.recent()
        Templated.__init__(self)


class AdminUsers(Templated):
    """Account search, or with no search every account, newest first, a page
    at a time (r2.lib.user_admin)."""
    def __init__(self, query, before=None, after=None, status=None):
        from r2.lib import user_admin
        self.query = (query or "").strip()
        self.status = (status or "").strip()
        self.newer = self.older = None
        self.total = None
        self.statuses = user_admin.statuses_in_use()
        if self.status:
            self.query = ""
            self.kind = "status"
            accounts = user_admin.by_internal_status(self.status)
        elif self.query:
            self.kind, accounts = user_admin.search(self.query)
        else:
            self.kind = None
            accounts, self.newer, self.older = user_admin.listing(
                before=before, after=after)
            self.total = user_admin.count_accounts()
        self.results = [dict(account=a, status=user_admin.status(a),
                             internal=user_admin.internal_status(a))
                        for a in accounts]
        Templated.__init__(self)


class AdminUser(Templated):
    """One account, as admins see it (r2.lib.user_admin)."""
    def __init__(self, account):
        from r2.lib import admin_help, llm, support, user_admin
        self.account = account
        self.llm_help_on = llm.enabled(admin_help.TASK)
        self.status = user_admin.status(account)
        self.internal_status, self.internal_note = \
            user_admin.internal_status(account)
        from r2.lib import live_config_admin
        self.staff_level = user_admin.staff_level(account)
        self.staff_levels = user_admin.STAFF_LEVELS
        self.staff_editable = live_config_admin.editable()
        self.site_account = user_admin.site_account(account)
        self.statuses = user_admin.statuses_in_use()
        self.status_max_length = user_admin.STATUS_MAX_LENGTH
        self.note_max_length = user_admin.NOTE_MAX_LENGTH
        self.ips = user_admin.ip_history(account)
        self.related = user_admin.related_accounts(account, self.ips)
        self.vaults = user_admin.moderated_vaults(account)
        self.tickets = user_admin.support_tickets(account)
        self.actions = user_admin.action_log(account)
        self.action_names = user_admin.ACTION_NAMES
        self.protected = account.name in g.admins or account._id == c.user._id
        self.timeout_until = (account.timeout_expiration
                              if getattr(account, "in_timeout", False) else None)
        self.registration_ip = getattr(account, "registration_ip", None)
        # "permanent", the date it runs out, or None
        self.gold = user_admin.gold_state(account)
        self.max_gold_months = user_admin.MAX_GOLD_MONTHS
        # updated at most daily (Account.update_last_visit)
        from r2.models.last_modified import LastModified
        try:
            self.last_visit = LastModified.get(account._fullname, "Visit")
        except Exception:
            self.last_visit = None
        self.max_content = user_admin.MAX_CONTENT
        actor_ids = {a["admin_id"] for a in self.actions if a["admin_id"]}
        self.actors = (Account._byID(actor_ids, data=True, return_dict=True,
                                     ignore_missing=True) if actor_ids else {})
        self.status_names = support.STATUSES
        self.category_names = {cat: name for cat, (name, _tag)
                               in support.CATEGORIES.items()}
        Templated.__init__(self)


class AdminVaults(Templated):
    """Vault search, and the newest and banned vaults
    (r2.lib.vault_admin)."""
    def __init__(self, query, show):
        from r2.lib import vault_admin
        self.query = (query or "").strip()
        self.show = "banned" if show == "banned" else "new"
        if self.query:
            vaults = vault_admin.search(self.query)
        elif self.show == "banned":
            vaults = vault_admin.banned()
        else:
            vaults = vault_admin.newest()
        defaults = vault_admin.default_ids()
        featured = vault_admin.featured_ids()
        self.results = [dict(vault=v, status=vault_admin.status(
            v, defaults, featured)) for v in vaults]
        self.defaults = vault_admin._vaults(vault_admin.listed_ids("default"))
        self.can_create = c.user.can_create_Vault
        # this view's vaults as a CSV, when it's something narrower than
        # the newest; and the import form as it was sent, with what it did
        # or would do (POST_vaults, r2.lib.vault_list)
        self.filtered = bool(self.query) or self.show == "banned"
        self.export_link = "/admin/vaults_export?" + urlencode(
            dict(view="1", q=self.query, show=self.show))
        self.bulk = {}
        Templated.__init__(self)


class AdminVault(Templated):
    """One vault, as admins see it (r2.lib.vault_admin)."""
    def __init__(self, vault):
        from r2.lib import admin_help, llm, vault_admin
        self.vault = vault
        self.llm_help_on = llm.enabled(admin_help.TASK)
        self.status = vault_admin.status(vault)
        self.is_default = "default" in self.status
        self.is_featured = "featured" in self.status
        self.creator = vault.author_id and Account._byID(
            vault.author_id, data=True, ignore_missing=True)
        mods = vault.moderators_with_perms()
        accounts = Account._byID(list(mods), data=True, return_dict=True,
                                 ignore_missing=True) if mods else {}
        self.moderators = [accounts[i] for i in mods if i in accounts]
        self.ban_info = getattr(vault, "ban_info", {}) or {}
        self.actions = vault_admin.action_log(vault)
        self.action_names = vault_admin.ACTION_NAMES
        actor_ids = {a["admin_id"] for a in self.actions if a["admin_id"]}
        self.actors = (Account._byID(actor_ids, data=True, return_dict=True,
                                     ignore_missing=True) if actor_ids else {})
        Templated.__init__(self)


class AdminDomains(Templated):
    """Banned domains (r2.lib.domain_bans)."""
    def __init__(self):
        from r2.lib import domain_bans
        self.bans = sorted(domain_bans.all_bans().values(),
                           key=lambda b: b.created, reverse=True)
        Templated.__init__(self)


class AdminDomain(Templated):
    """One domain: whether it's banned, and its recent links."""
    def __init__(self, domain):
        from collections import Counter
        from r2.lib import domain_bans
        self.domain = domain
        self.ban = domain_bans.all_bans().get(domain)
        # a ban on a parent domain covers this one
        covering = domain_bans.ban_for(domain)
        self.parent_ban = covering if covering and covering.domain != domain else None
        self.links = domain_bans.recent_links(domain)
        authors = Counter(l.author_id for l in self.links)
        accounts = (Account._byID(list(authors), data=True, return_dict=True,
                                  ignore_missing=True) if authors else {})
        self.authors = [(accounts[a], n) for a, n in authors.most_common(20)
                        if a in accounts]
        vault_ids = {l.vault_id for l in self.links}
        self.vaults = (Vault._byID(vault_ids, data=True, return_dict=True,
                                   ignore_missing=True) if vault_ids else {})
        self.accounts = accounts
        self.removed = sum(1 for l in self.links if l._spam)
        Templated.__init__(self)


class AdminFeeds(Templated, FeedView):
    """Feeds posted to vaults by bot accounts (r2.lib.feeds), searched,
    filtered and sorted by the page's query (r2.lib.feed_view)."""
    def __init__(self, q="", vault="", bot="", status="all", sort=None,
                 order=None, edit=None):
        # a feed to show with its edit form open (/admin/feeds?edit=id)
        self.edit = edit
        from r2.lib import feeds
        everything = feeds.all_feeds()
        vault_ids = {f["vault_id"] for f in everything}
        account_ids = {f["account_id"] for f in everything}
        self.vaults = (Vault._byID(vault_ids, data=True, return_dict=True,
                                   ignore_missing=True) if vault_ids else {})
        self.accounts = (Account._byID(account_ids, data=True,
                                       return_dict=True, ignore_missing=True)
                         if account_ids else {})
        reports = feeds.report_counts()
        votes = feeds.stats()
        self.stats_updated = max((s["updated"] for s in votes.values()),
                                 default=None)
        for f in everything:
            v = self.vaults.get(f["vault_id"])
            a = self.accounts.get(f["account_id"])
            f["vault_name"] = v.name if v else ""
            f["bot_name"] = a.name if a else ""
            # reports on its posts: [(reason, count), ...]
            f["report_reasons"] = reports.get(f["id"], [])
            f["reports"] = sum(n for _, n in f["report_reasons"])
            # votes and comments on its posts (feeds.recount_stats), or
            # None before tippr-job-feed_stats has run
            f["stats"] = votes.get(f["id"])
        FeedView.__init__(self, everything, q, vault, bot, status, sort,
                          order)
        self.everything = everything
        # the import form as it was sent, and what it did or would do
        # (POST_feeds, r2.lib.feed_list)
        self.bulk = {}
        self.min_interval = feeds.MIN_INTERVAL_MINUTES
        self.default_interval = feeds.DEFAULT_INTERVAL_MINUTES
        self.first_fetch = feeds.FIRST_FETCH_POSTS
        self.per_fetch = feeds.MAX_POSTS_PER_FETCH
        from r2.lib import feed_list
        self.csv_columns = feed_list.CSV_COLUMNS
        self.info_columns = feed_list.INFO_COLUMNS
        from r2.lib import feed_review, llm
        self.sorting_on = llm.enabled("feed_vaults")
        self.review_on = llm.enabled(feed_review.TASK)
        # each feed's latest review: {feed id: its log entry}
        self.reviews = feed_review.latest()
        Templated.__init__(self)


class AdminPostCleanup(Templated):
    """/admin/cleanup (r2.lib.post_cleanup): the daily cleanup's rules and
    recent runs, and a search for the posts that qualify now (kind given),
    to clean up the ones picked."""
    def __init__(self, kind=None, days=None, vault_name="", bot_name=""):
        from r2.lib import post_cleanup
        from r2.lib.db.thing import NotFound
        self.settings = post_cleanup.settings()
        self.runs = post_cleanup.recent_runs()
        self.max_selected = post_cleanup.MAX_SELECTED
        self.kind = kind if kind in post_cleanup.KINDS else None
        self.days = days or self.settings[(self.kind or "feeds") + "_days"]
        self.vault_name = (vault_name or "").strip().lstrip("/").removeprefix("v/")
        self.bot_name = (bot_name or "").strip()
        self.found, self.checked, self.more, self.error = [], 0, False, None
        self.vaults, self.authors = {}, {}
        if self.kind:
            vault = bot = None
            try:
                if self.vault_name:
                    vault = Vault._by_name(self.vault_name)
                if self.bot_name and self.kind == "feeds":
                    bot = Account._by_name(self.bot_name)
            except NotFound:
                self.error = _("no such vault or bot")
            if not self.error:
                self.found, self.checked, self.more = post_cleanup.find(
                    self.kind, self.days, vault, bot)
            if self.found:
                self.vaults = Vault._byID({l.vault_id for l in self.found},
                                          data=True, return_dict=True,
                                          ignore_missing=True)
                self.authors = Account._byID({l.author_id for l in self.found},
                                             data=True, return_dict=True,
                                             ignore_missing=True)
        Templated.__init__(self)



class AdminApps(Templated):
    """Registered API apps (OAuth2Client), for approving, suspending or
    deleting them."""
    FILTERS = ("pending", "active", "suspended", "deleted", "all")

    def __init__(self, show):
        from r2.models.token import OAuth2Client
        self.show = show
        clients = OAuth2Client.all_clients()
        self.counts = {f: 0 for f in self.FILTERS}
        for client in clients:
            self.counts[client.status] = self.counts.get(client.status, 0) + 1
            self.counts["all"] += 1
        if show != "all":
            clients = [cl for cl in clients if cl.status == show]
        def created(cl):
            date = getattr(cl, "date", None)
            return date.timestamp() if date else 0
        clients.sort(key=created, reverse=True)
        self.apps = [dict(client=cl, developers=cl._developers,
                          first_party=cl.is_first_party())
                     for cl in clients]
        self.requirements = dict(
            approval=bool(g.live_config.get("apps_require_approval")),
            age=g.live_config.get("app_create_min_account_age_days") or 0,
            karma=g.live_config.get("app_create_min_karma") or 0,
            email=bool(g.live_config.get("app_create_require_verified_email")),
        )
        Templated.__init__(self)


def _support_accounts(ids):
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return Account._byID(ids, data=True, return_dict=True, ignore_missing=True)


class AdminSupport(Templated):
    """The support queue (r2.lib.support)."""
    def __init__(self, view, category):
        from r2.lib import support
        self.enabled = support.enabled()
        self.vault = support.get_vault()
        self.view = view
        self.category = category
        self.views = [(name, support.VIEWS[name][0]) for name in support.VIEW_ORDER]
        self.categories = [(cat, support.CATEGORIES[cat][0])
                           for cat in support.visible_categories(c.user)]
        self.category_names = {cat: name for cat, (name, _tag)
                               in support.CATEGORIES.items()}
        self.status_names = support.STATUSES
        self.counts = support.counts(c.user) if self.vault else {}
        self.manage_staff = c.user_is_admin
        self.tickets = (support.list_tickets(c.user, view, category)
                        if self.vault else [])
        self.accounts = _support_accounts(
            [t["account_id"] for t in self.tickets] +
            [t["assignee_id"] for t in self.tickets] +
            [t["last_staff_id"] for t in self.tickets])
        Templated.__init__(self)


class AdminSupportActivity(Templated):
    """What the support staff have done lately (r2.lib.support)."""
    def __init__(self, by):
        from r2.lib import support
        from r2.lib.db.thing import NotFound
        self.by = None
        if by:
            try:
                self.by = Account._by_name(by)
            except NotFound:
                pass
        self.events = support.recent_activity(
            c.user, actor_id=self.by._id if self.by else None)
        self.week = support.staff_summary(c.user, 7)
        self.month = support.staff_summary(c.user, 30)
        staff_ids = set(self.week) | set(self.month)
        self.accounts = _support_accounts(
            [e["actor_id"] for e in self.events] +
            [e["account_id"] for e in self.events] + list(staff_ids))
        # the busiest first
        self.staff_ids = sorted(
            staff_ids, key=lambda i: -sum(self.month.get(i, {}).values()))
        self.category_names = {cat: name for cat, (name, _tag)
                               in support.CATEGORIES.items()}
        self.describe = support.describe
        Templated.__init__(self)


class AdminSupportStaff(Templated):
    """Who besides the admins may use the support queue (r2.lib.support)."""
    def __init__(self):
        from r2.lib import support
        self.categories = [(cat, support.CATEGORIES[cat][0])
                           for cat in support.CATEGORY_ORDER]
        self.levels = support.LEVELS
        self.staff = [dict(account=a, two_factor=support.has_two_factor(a),
                           perms=support.permissions_of(a))
                      for a in support.employees()]
        Templated.__init__(self)


class AdminSupportTicket(Templated):
    """One support ticket: the conversation, its status and a reply form."""
    def __init__(self, ticket):
        from r2.lib import support
        self.ticket = ticket
        self.category_name = support.CATEGORIES[ticket["category"]][0] \
            if ticket["category"] in support.CATEGORIES else ticket["category"]
        self.status_names = support.STATUSES
        self.can_reply = support.can_reply(c.user, ticket["category"])
        self.messages = support.thread(ticket)
        self.events = support.ticket_events(ticket["id"])
        self.accounts = _support_accounts(
            [m.author_id for m in self.messages] +
            [e["actor_id"] for e in self.events] +
            [ticket["account_id"], ticket["assignee_id"]])
        self.member = self.accounts.get(ticket["account_id"])
        self.timeline = support.timeline(self.messages, self.events)
        self.describe = support.describe
        self.other_tickets = support.member_tickets(
            c.user, ticket["account_id"], exclude=ticket["id"])
        self.category_names = {cat: name for cat, (name, _tag)
                               in support.CATEGORIES.items()}
        self.assignable = [a for a in support.assignable_staff(ticket["category"])
                           if a._id != c.user._id]
        from r2.lib import llm, support_help
        # "ask the model" (r2.lib.support_help): never for privacy or legal
        self.can_suggest = (self.can_reply and support_help.allowed(ticket)
                            and llm.enabled(support_help.TASK))
        Templated.__init__(self)


class AdminLiveConfig(Templated):
    """The admin interface for the live config (r2.lib.live_config_admin)."""
    def __init__(self):
        from r2.lib import live_config_admin
        self.editable = live_config_admin.editable()
        self.settings = [
            dict(key=key, description=description, ini=ini, override=override,
                 type=live_config_admin.type_name(key),
                 current=g.live_config.get(key))
            for key, description, ini, override in live_config_admin.settings()
        ]
        self.common = [s for s in self.settings if s["description"]]
        self.other = [s for s in self.settings if not s["description"]]
        self.log = live_config_admin.log_entries()[:50]
        # how the caches are doing (r2.lib.cache_status)
        from r2.lib import cache_status
        self.memcached = cache_status.memcached()
        self.nginx = cache_status.nginx()
        self.page_cache_seconds = g.live_config.get(
            "logged_out_page_cache_seconds") or 0
        Templated.__init__(self)


class AdminServerStatus(Templated):
    """/admin/servers: each server's last report (r2.lib.server_status),
    with what to look at flagged, and the site's queues."""
    DISK_WARN = 85      # percent full
    MEMORY_WARN = 90    # percent used
    LOAD_WARN = 1.5     # 5-minute load per CPU
    # a server's part when the site is split over several (one that does
    # everything shows none; docs/SERVERS.md)
    ROLE_NAMES = {"backend": N_("backend"), "frontend": N_("frontend")}

    def __init__(self):
        from r2.lib import server_status
        servers = server_status.read_all(g.zookeeper)
        versions = {(s.get("version"), s.get("commit")) for s in servers
                    if not s["stale"]}
        names = [s.get("name") for s in servers]
        for s in servers:
            warnings = []
            if s["stale"]:
                warnings.append(_("not heard from for %(time)s") % dict(
                    time=self._duration(s["age"])))
            mem = s.get("memory") or {}
            s["memory_percent"] = (round(100.0 * mem["used"] / mem["total"])
                                   if mem.get("total") else None)
            if (s["memory_percent"] or 0) >= self.MEMORY_WARN:
                warnings.append(_("memory %(p)s%% used") % dict(p=s["memory_percent"]))
            load5 = (s.get("load") or [0, 0, 0])[1]
            s["load_per_cpu"] = round(load5 / (s.get("cpus") or 1), 2)
            if s["load_per_cpu"] >= self.LOAD_WARN:
                warnings.append(_("busy: load %(l)s on %(n)s CPUs") % dict(
                    l=load5, n=s.get("cpus")))
            for d in s.get("disks") or []:
                d["percent"] = (round(100.0 * d["used"] / d["total"])
                                if d.get("total") else 0)
                if d["percent"] >= self.DISK_WARN:
                    warnings.append(_("disk %(path)s %(p)s%% full") % dict(
                        path=d["path"], p=d["percent"]))
            for svc in s.get("services") or []:
                if svc["state"] != "active":
                    warnings.append(_("%(service)s is %(state)s") % dict(
                        service=svc["label"], state=svc["state"]))
            if len(versions) > 1 and not s["stale"]:
                warnings.append(_("a different version from the others"))
            if names.count(s.get("name")) > 1:
                warnings.append(_("another server has the same name: set "
                                  "TIPPR_SERVER_NAME on one of them"))
            s["warnings"] = warnings
            s["uptime_text"] = (self._duration(s["uptime"])
                                if s.get("uptime") else "")
        self.servers = servers
        self.queues = self._queues()
        self._releases()
        Templated.__init__(self)

    def _releases(self):
        """The newest release on GitHub (r2.lib.releases), and which
        servers run an older one."""
        from r2.lib import releases
        self.release_repo = releases.repo()
        self.release_error = releases.releases()["error"]
        self.latest_release = releases.latest()
        prerelease = releases.latest(prerelease=True)
        self.latest_prerelease = (
            prerelease if prerelease and self.latest_release is not prerelease
            and (not self.latest_release or releases.newer(
                prerelease["version"], self.latest_release["version"]))
            else None)
        for s in self.servers:
            s["update_available"] = bool(
                self.latest_release and releases.newer(
                    self.latest_release["version"], s.get("version")))
        self.outdated = [s for s in self.servers
                         if s["update_available"] and not s["stale"]]
        self.all_releases = releases.releases()["releases"][:15]

        # updating from here (r2.lib.server_update)
        from r2.lib import server_update
        self.web_updates = str(g.config.get("web_updates", "")).lower() == "true"
        self.update_request = server_update.request(g.zookeeper)
        statuses = server_update.statuses(g.zookeeper)
        self.update_states = server_update.STATES
        self.update_active_states = server_update.ACTIVE_STATES
        self.update_active = False
        now = time.time()
        for s in self.servers:
            status = statuses.get(s["id"])
            if (status and self.update_request and
                    status.get("request_id") != self.update_request.get("id")):
                status = dict(status, old=True)
            if status and status.get("step_started"):
                status["step_age"] = self._duration(now - status["step_started"])
            s["update_status"] = status
            if (status and not status.get("old") and
                    status.get("state") in server_update.ACTIVE_STATES):
                self.update_active = True
        if self.update_request:
            self.update_request["age"] = self._duration(
                now - self.update_request.get("requested", 0))

        def unfinished(s):
            status = s["update_status"]
            if status and not status.get("old"):
                return status.get("state") not in server_update.FINISHED_STATES
            # not started yet (a server that's stopped reporting won't)
            return not s["stale"]

        # the page keeps itself up to date (admin-servers.js) until every
        # server has finished the update asked for (for a few hours at most)
        self.update_watch = bool(
            self.update_request and
            now - self.update_request.get("requested", 0) < 6 * 3600 and
            any(unfinished(s) for s in self.servers))

    @staticmethod
    def _duration(seconds):
        seconds = int(seconds or 0)
        if seconds < 120:
            return _("%(n)s seconds") % dict(n=seconds)
        if seconds < 7200:
            return _("%(n)s minutes") % dict(n=seconds // 60)
        if seconds < 2 * 86400:
            return _("%(n)s hours") % dict(n=seconds // 3600)
        return _("%(n)s days") % dict(n=seconds // 86400)

    @staticmethod
    def _queues():
        """[(name, messages waiting, consumers)] for the site's queues, or
        None if RabbitMQ can't be asked."""
        from r2.lib import amqp
        try:
            chan = amqp.connection_manager.get_channel()
            result = []
            for queue in g.queues:
                ok = chan.queue_declare(queue=queue.name, passive=True)
                consumers = ok[2]
                # processors that poll (amqp.handle_items) aren't counted
                # by RabbitMQ; they leave a heartbeat instead
                if not consumers and amqp.has_consumer(queue.name):
                    consumers = _("polling")
                result.append((queue.name, ok[1], consumers))
            return sorted(result, key=lambda q: -q[1])
        except Exception as e:
            g.log.info("server status: couldn't ask RabbitMQ: %s", e)
            return None


class AdminSiteSettings(Templated):
    """The admin interface for the site settings (r2.lib.site_info)."""
    def __init__(self, image_errors=None, logo_error=None):
        from r2.lib import site_info
        self.saved = site_info.saved()
        self.current = site_info.current()
        self.ini = site_info.ini_values()
        self.image_urls = {name: site_info.image_url(name)
                           for name in site_info.IMAGES}
        self.image_formats = site_info.IMAGE_FORMAT_NAMES
        self.logo_url = self.image_urls["site_logo"]
        self.image_errors = dict(image_errors or {})
        if logo_error:
            self.image_errors["site_logo"] = logo_error
        self.signups_open = site_info.signups_open()
        from r2.lib.sitemaps import complete
        self.sitemaps_complete = site_info.sitemaps_complete()
        self.analytics_consent_mode = site_info.analytics_consent_mode()
        self.sitemap_status = complete.status()
        Templated.__init__(self)


class AdminImages(Templated):
    """The admin interface for replacing the site's images
    (r2.lib.site_images)."""
    # which images to list: those in use (in a stylesheet, or named in the
    # code), the replaced ones, the ones no use was found for, or all
    SHOW = ("used", "replaced", "unused", "all")

    @staticmethod
    def anchor(path):
        return re.sub(r"[^\w-]+", "-", path)

    def __init__(self, show=None, errors=None):
        from r2.lib import site_images
        from r2.lib.template_helpers import static
        self.show = show if show in self.SHOW else "used"
        self.errors = errors or {}
        saved = site_images.replacements()
        in_css = site_images.in_stylesheets()
        mentioned = site_images.mentioned()
        self.counts = dict.fromkeys(self.SHOW, 0)
        self.images = []
        for path, image in sorted(site_images.catalogue().items()):
            entry = saved.get(path)
            used = path in in_css or image.name in mentioned
            self.counts["all"] += 1
            self.counts["replaced"] += bool(entry)
            self.counts["used" if used else "unused"] += 1
            if not (self.show == "all" or
                    (self.show == "replaced" and entry) or
                    (self.show == "used" and used) or
                    (self.show == "unused" and not used)):
                continue
            self.images.append(dict(
                path=path,
                anchor=self.anchor(path),
                folder=image.folder,
                original=static(path, replaced=False),
                size=image.size,
                in_stylesheet=path in in_css,
                replacement=entry and site_images.replacement_url(path),
                replacement_size=entry and entry.get("size"),
                error=self.errors.get(path),
            ))
        Templated.__init__(self)


class AdminAntispam(Templated):
    """The admin interface for the captcha and CleanTalk
    (r2.lib.antispam)."""
    def __init__(self):
        from r2.lib import antispam
        settings = antispam.settings()
        # secrets go back to the browser only as whether they're set
        self.settings = {k: v for k, v in settings.items()
                         if k not in antispam.SECRET_SETTINGS}
        self.secret_is_set = {k: bool(settings[k])
                              for k in antispam.SECRET_SETTINGS}
        self.providers = [(key, value[0])
                          for key, value in antispam.PROVIDERS.items()]
        self.provider_in_use = antispam.captcha_provider()
        from r2.lib import cleantalk_scan, cleantalk_stats
        self.scan_checked, self.scan_total, _flagged = cleantalk_scan.progress()
        self.ct_stats = cleantalk_stats.summary()
        self.ct_account = cleantalk_stats.account_status(
            settings.get("cleantalk_auth_key"))
        self.flagged = cleantalk_scan.flagged_accounts()
        Templated.__init__(self)


class AdminQueue(Templated):
    """/admin/queue (r2.lib.mod_queue): what waits for a moderator in every
    vault; the listing itself is beside it (GET_queue)."""
    def __init__(self, view, own, counts, shown):
        from r2.lib import mod_queue
        self.view = view
        self.own = own
        self.views = [(name, mod_queue.VIEWS[name], counts[name])
                      for name in mod_queue.VIEW_ORDER]
        self.empty = not shown
        self.alerts = mod_queue.ALERTS
        self.alert = mod_queue.alert_setting()
        Templated.__init__(self)

    def link(self, view=None, own=None):
        own = self.own if own is None else own
        return "/admin/queue?view=%s%s" % (view or self.view,
                                           "&own=no" if own else "")


class AdminLLM(Templated):
    """/admin/llm (r2.lib.llm): model servers, which task uses which, and
    the recent calls, narrowed by task, ref (e.g. "feed:12") and outcome,
    PAGE_SIZE at a time (before: older than that call id)."""
    PAGE_SIZE = 50

    def __init__(self, task=None, ref=None, outcome=None, before=None):
        from r2.lib import llm
        self.task = task if task in llm.TASKS else ""
        self.ref = (ref or "").strip()[:100]
        self.outcome = (outcome or "").strip()[:40]
        servers = llm.servers()
        # keys go back to the browser only as whether they're set
        self.servers = [dict(s, key="", key_set=bool(s["key"]))
                        for s in servers]
        self.server_names = {s["id"]: s["name"] or s["model"]
                             for s in servers}
        self.tasks = [(name, llm.TASKS[name], llm.task_settings(name))
                      for name in llm.TASK_ORDER]
        self.task_names = llm.TASKS
        self.task_modes = llm.TASK_MODES
        self.think_choices = llm.THINK_CHOICES
        self.default_timeout = llm.DEFAULT_TIMEOUT
        self.max_timeout = llm.MAX_TIMEOUT
        self.keep_days = llm.KEEP_DAYS
        self.summary_days = 7
        self.summary = llm.summary(self.summary_days, self.task or None,
                                   self.ref or None)
        self.before = before or None
        calls = llm.recent(self.task or None, self.ref or None,
                           self.outcome or None, limit=self.PAGE_SIZE + 1,
                           before=self.before)
        self.calls = calls[:self.PAGE_SIZE]
        # the next page starts after the last call shown
        self.older = (self.calls[-1]["id"]
                      if len(calls) > self.PAGE_SIZE else None)
        # what the calls were about: {link id or ref: its address}
        self.permalinks = llm.permalinks(self.calls)
        # the feeds the calls (and ref) are about: {"feed:12": its row}
        self.feeds = self._feeds([r["ref"] for r in self.calls]
                                 + [self.ref])
        self.outcome_names = llm.OUTCOMES
        Templated.__init__(self)

    def link(self, **changes):
        from urllib.parse import urlencode
        # (a filter starts again from the newest: before only if given)
        params = dict(task=self.task, ref=self.ref, outcome=self.outcome,
                      before="")
        params.update(changes)
        query = urlencode({k: v for k, v in params.items() if v})
        return "/admin/llm" + ("?" + query if query else "")

    @staticmethod
    def _feeds(refs):
        """{"feed:id": the feed, with name (its title or address), vault
        and edit (its row on /admin/feeds, edit form open)}."""
        from r2.lib import feeds
        ids = {int(ref[5:]) for ref in refs
               if ref and ref.startswith("feed:") and ref[5:].isdigit()}
        if not ids:
            return {}
        rows = [f for f in feeds.all_feeds() if f["id"] in ids]
        vaults = Vault._byID(list({f["vault_id"] for f in rows}), data=True,
                             return_dict=True, ignore_missing=True)
        found = {}
        for f in rows:
            vault = vaults.get(f["vault_id"])
            found["feed:%d" % f["id"]] = dict(
                f, name=f["feed_title"] or f["url"],
                vault=vault.name if vault else "",
                edit="/admin/feeds?edit=%d#feed-%d" % (f["id"], f["id"]))
        return found

    def export_link(self):
        """The calls in this view as a CSV (GET_llm_export)."""
        return self.link().replace("/admin/llm", "/admin/llm/export", 1)


class Ads(Templated):
    """The sidebar ad box (templates/ads.html; r2.lib.ad_settings)."""
    def __init__(self):
        Templated.__init__(self)


class ReadNext(Templated):
    def __init__(self, vault, links):
        Templated.__init__(self)
        self.vault = vault
        self.links = links


class Embed(Templated):
    """wrapper for embedding /help into tippr as if it were not on a separate wiki."""
    def __init__(self,content = ''):
        Templated.__init__(self, content = content)


def wrapped_flair(user, vault, force_show_flair):
    if isinstance(vault, FakeVault):
        # FakeVaults don't show user flair
        return False, 'right', '', ''
    elif not (force_show_flair or vault.flair_enabled):
        return False, 'right', '', ''

    enabled = user.flair_enabled_in_vault(vault._id)
    position = vault.flair_position
    text = user.flair_text(vault._id)
    css_class = user.flair_css_class(vault._id)

    return enabled, position, text, css_class

class WrappedUser(CachedTemplate):
    cachable = False
    FLAIR_CSS_PREFIX = 'flair-'

    def __init__(self, user, attribs = [], context_thing = None, gray = False,
                 vault = None, force_show_flair = None,
                 flair_template = None, flair_text_editable = False,
                 include_flair_selector = False):
        if not vault:
            vault = c.site

        attribs.sort()
        author_cls = 'author'

        author_title = ''
        if gray:
            author_cls += ' gray'
        for tup in attribs:
            author_cls += " " + tup[2]
            # Hack: '(' should be in tup[3] iff this friend has a note
            if tup[1] == 'F' and '(' in tup[3]:
                author_title = tup[3]

        flair = wrapped_flair(user, vault or c.site, force_show_flair)
        flair_enabled, flair_position, flair_text, flair_css_class = flair
        has_flair = bool(
            c.user.pref_show_flair and (flair_text or flair_css_class))

        if flair_template:
            flair_template_id = flair_template._id
            flair_text = flair_template.text
            flair_css_class = flair_template.css_class
            has_flair = True
        else:
            flair_template_id = None

        if flair_css_class:
            # This is actually a list of CSS class *suffixes*. E.g., "a b c"
            # should expand to "flair-a flair-b flair-c".
            flair_css_class = ' '.join(self.FLAIR_CSS_PREFIX + c
                                       for c in flair_css_class.split())

        if include_flair_selector:
            if (not getattr(c.site, 'flair_self_assign_enabled', True)
                and not (c.user_is_admin
                         or c.site.is_moderator_with_perms(c.user, 'flair'))):
                include_flair_selector = False

        target = None
        ip_span = None
        context_deleted = None
        if context_thing:
            target = getattr(context_thing, 'target', None)
            ip_span = getattr(context_thing, 'ip_span', None)
            context_deleted = context_thing.deleted

        karma = ''
        context_thing_fullname = ''
        show_details_link = False

        if c.user_is_admin:
            karma = ' (%d)' % user.link_karma

            if user.in_timeout:
                if user.timeout_expiration:
                    author_cls += " user-in-timeout-temp"
                else:
                    author_cls += " user-in-timeout-perma"

            if context_thing:
                context_thing_fullname = context_thing._fullname

                if isinstance(context_thing, Wrapped):
                    unwrapped_thing = context_thing.lookups[0]
                else:
                    unwrapped_thing = context_thing
                if isinstance(unwrapped_thing, (Link, Comment)):
                    show_details_link = True

            if user._spam:
                author_cls += " user-spam"
            if user._banned:
                author_cls += " user-banned"

        CachedTemplate.__init__(self,
                                name = user.name,
                                force_show_flair = force_show_flair,
                                has_flair = has_flair,
                                flair_enabled = flair_enabled,
                                flair_position = flair_position,
                                flair_text = flair_text,
                                flair_text_editable = flair_text_editable,
                                flair_css_class = flair_css_class,
                                flair_template_id = flair_template_id,
                                include_flair_selector = include_flair_selector,
                                author_cls = author_cls,
                                author_title = author_title,
                                attribs = attribs,
                                context_thing_fullname = context_thing_fullname,
                                show_details_link = show_details_link,
                                karma = karma,
                                ip_span = ip_span,
                                context_deleted = context_deleted,
                                fullname = user._fullname,
                                user_deleted = user._deleted)

class UserTableItem(Templated):
    type = ''
    remove_action = 'unfriend'
    cells = ('user', 'age', 'sendmessage', 'remove')

    @property
    def executed_message(self):
        return _("added")

    def __init__(self, user, editable=True, **kw):
        self.user = user
        self.editable = editable
        self.author_cls = ''

        if c.user_is_admin and user._spam:
            self.author_cls = 'banned-user'

        Templated.__init__(self, **kw)

    def __repr__(self):
        return '<UserTableItem "%s">' % self.user.name

class RelTableItem(UserTableItem):
    def __init__(self, rel, **kw):
        self._id = rel._id
        self.rel = rel
        UserTableItem.__init__(self, rel._thing2, **kw)

    @property
    def _fullname(self):
        # needed for paging (see Listing.listing())
        return self.rel._fullname

    @property
    def container_name(self):
        return c.site._fullname

class FriendTableItem(RelTableItem):
    remove_access_required = False
    type = 'friend'

    @property
    def cells(self):
        if c.user.gold:
            return ('user', 'sendmessage', 'note', 'age', 'remove')
        return ('user', 'sendmessage', 'remove')

    @property
    def container_name(self):
        return c.user._fullname

class EnemyTableItem(RelTableItem):
    remove_access_required = False
    type = 'enemy'
    cells = ('user', 'age', 'remove')

    @property
    def container_name(self):
        return c.user._fullname

class BannedTableItem(RelTableItem):
    type = 'banned'
    cells = ('user', 'age', 'sendmessage', 'remove', 'note', 'temp')

    @property
    def executed_message(self):
        return _("banned")


class MutedTableItem(RelTableItem):
    type = 'muted'
    cells = ('user', 'age', 'remove', 'note', 'mutetime')

    @property
    def executed_message(self):
        return _("muted")


class WikiBannedTableItem(BannedTableItem):
    type = 'wikibanned'

class ContributorTableItem(RelTableItem):
    type = 'contributor'

class WikiMayContributeTableItem(RelTableItem):
    type = 'wikicontributor'

class InvitedModTableItem(RelTableItem):
    type = 'moderator_invite'
    cells = ('user', 'age', 'permissions', 'permissionsctl')

    @property
    def executed_message(self):
        return _("invited")

    def is_editable(self, user):
        if not c.user_is_loggedin:
            return False
        elif c.user_is_admin:
            return True
        return c.site.is_unlimited_moderator(c.user)

    def __init__(self, rel, editable=True, **kw):
        if editable:
            self.cells += ('remove',)
        editable = self.is_editable(rel._thing2)
        self.permissions = ModeratorPermissions(rel._thing2, self.type,
                                                rel.get_permissions(),
                                                editable=editable)
        RelTableItem.__init__(self, rel, editable=editable, **kw)

class ModTableItem(InvitedModTableItem):
    type = 'moderator'

    @property
    def executed_message(self):
        return _("added")

    def is_editable(self, user):
        if not c.user_is_loggedin:
            return False
        elif c.user_is_admin:
            return True
        return c.user != user and c.site.can_demod(c.user, user)


class ModToolsPage(Tippr):
    """A mod tool page."""

    def __init__(self, **kwargs):
        super().__init__(
            page_classes=['modtools-page'],
            **kwargs
        )


class Rules(Templated):
    """Show vault rules for everyone and add edit controls for mods."""
    def __init__(self, title, kind_labels):
        self.title = title
        self.can_edit = c.user_is_loggedin and (c.user_is_admin or
            c.site.is_moderator_with_perms(c.user, 'config'))
        self.rules = VaultRules.get_rules(c.site)
        self.site_rules = [value for value, label in sitewide_rules()]
        self.kind_labels = kind_labels
        Templated.__init__(self)


class FlairPane(Templated):
    def __init__(self, num, after, reverse, name, user):
        # Make sure c.site isn't stale before rendering.
        c.site = Vault._byID(c.site._id, data=True, stale=False)

        tabs = [
            ('grant', _('grant flair'), FlairList(num, after, reverse, name,
                                                  user)),
            ('templates', _('user flair templates'),
             FlairTemplateList(USER_FLAIR)),
            ('link_templates', _('link flair templates'),
             FlairTemplateList(LINK_FLAIR)),
        ]

        Templated.__init__(
            self,
            tabs=TabbedPane(tabs, linkable=True),
            flair_enabled=c.site.flair_enabled,
            flair_position=c.site.flair_position,
            link_flair_position=c.site.link_flair_position,
            flair_self_assign_enabled=c.site.flair_self_assign_enabled,
            link_flair_self_assign_enabled=
                c.site.link_flair_self_assign_enabled)

class FlairList(Templated):
    """List of users who are tagged with flair within a vault."""

    def __init__(self, num, after, reverse, name, user):
        Templated.__init__(self, num=num, after=after, reverse=reverse,
                           name=name, user=user)

    @property
    def flair(self):
        if self.user:
            return [FlairListRow(self.user)]

        if self.name:
            # user lookup was requested, but no user was found, so abort
            return []

        query = Flair._query(
            Flair.c._thing1_id == c.site._id,
            Flair.c._name == 'flair',
            sort=asc('_thing2_id'),
            eager_load=True,
            thing_data=True,
        )

        # To maintain API compatibility we can't use the `before` or `after`s
        # returned by Builder.get_items(), since we use different logic to
        # determine them. We also need to fetch an extra item to be *sure*
        # there's a next page.
        builder = FlairListBuilder(query, wrap=FlairListRow.from_rel,
                                   after=self.after, reverse=self.reverse,
                                   num=self.num + 1)

        items = builder.get_items()[0]

        if not items:
            return []

        have_more = False
        if self.num and len(items) > self.num:
            if self.reverse:
                have_more = items.pop(0)
            else:
                have_more = items.pop()

        # FlairLists are unusual in that afters that aren't in the queryset
        # work correctly due to the filter just doing a gt (or lt) on
        # the after's `_id`. They also use _thing2's fullname instead
        # of the fullname of the rel for pagination.
        before = items[0].user._fullname
        after = items[-1].user._fullname

        links = []
        show_next = have_more or self.reverse
        if (not self.reverse and self.after) or (self.reverse and have_more):
            links.append(FlairNextLink(before, previous=True,
                                       needs_border=show_next))
        if show_next:
            links.append(FlairNextLink(after, previous=False))

        return items + links


class FlairListRow(Templated):
    def __init__(self, user):
        self.user = user
        Templated.__init__(self,
                           flair_text=user.flair_text(c.site._id),
                           flair_css_class=user.flair_css_class(c.site._id))

    @classmethod
    def from_rel(cls, rel):
        instance = cls(rel._thing2)
        # Needed by the builder to do wrapped -> unwrapped lookups
        instance._id = rel._id
        return instance


class FlairNextLink(Templated):
    def __init__(self, after, previous=False, needs_border=False):
        Templated.__init__(self, after=after, previous=previous,
                           needs_border=needs_border)

class FlairCsv(Templated):
    class LineResult:
        def __init__(self):
            self.errors = {}
            self.warnings = {}
            self.status = 'skipped'
            self.ok = False

        def error(self, field, desc):
            self.errors[field] = desc

        def warn(self, field, desc):
            self.warnings[field] = desc

    def __init__(self):
        Templated.__init__(self, results_by_line=[])

    def add_line(self):
        self.results_by_line.append(self.LineResult())
        return self.results_by_line[-1]

class FlairTemplateList(Templated):
    def __init__(self, flair_type):
        Templated.__init__(self, flair_type=flair_type)

    @property
    def templates(self):
        ids = FlairTemplateByVaultIndex.get_template_ids(
                c.site._id, flair_type=self.flair_type)
        fts = FlairTemplate._byID(ids)
        return [FlairTemplateEditor(fts[i], self.flair_type) for i in ids]

class FlairTemplateEditor(Templated):
    def __init__(self, flair_template, flair_type):
        Templated.__init__(self,
                           id=flair_template._id,
                           text=flair_template.text,
                           css_class=flair_template.css_class,
                           text_editable=flair_template.text_editable,
                           sample=FlairTemplateSample(flair_template,
                                                      flair_type),
                           position=getattr(c.site, 'flair_position', 'right'),
                           flair_type=flair_type)

    def render(self, *a, **kw):
        res = Templated.render(self, *a, **kw)
        if not g.template_debug:
            res = spaceCompress(res)
        return res

class FlairTemplateSample(Templated):
    """Like a read-only version of FlairTemplateEditor."""
    def __init__(self, flair_template, flair_type):
        if flair_type == USER_FLAIR:
            wrapped_user = WrappedUser(c.user, vault=c.site,
                                       force_show_flair=True,
                                       flair_template=flair_template)
        else:
            wrapped_user = None
        Templated.__init__(self,
                           flair_template=flair_template,
                           wrapped_user=wrapped_user, flair_type=flair_type)

class FlairPrefs(CachedTemplate):
    def __init__(self):
        vault_flair_enabled = getattr(c.site, 'flair_enabled', False)
        user_flair_enabled = getattr(c.user, 'flair_%s_enabled' % c.site._id,
                                     True)
        vault_flair_self_assign_enabled = getattr(
            c.site, 'flair_self_assign_enabled', True)
        wrapped_user = WrappedUser(c.user, vault=c.site,
                                   force_show_flair=True,
                                   include_flair_selector=True)
        CachedTemplate.__init__(
            self,
            vault_flair_enabled=vault_flair_enabled,
            vault_flair_self_assign_enabled=vault_flair_self_assign_enabled,
            user_flair_enabled=user_flair_enabled,
            wrapped_user=wrapped_user)

class FlairSelectorLinkSample(CachedTemplate):
    def __init__(self, link, site, flair_template):
        flair_position = getattr(site, 'link_flair_position', 'right')
        admin = bool(c.user_is_admin
                     or site.is_moderator_with_perms(c.user, 'flair'))
        CachedTemplate.__init__(
            self,
            title=link.title,
            flair_position=flair_position,
            flair_template_id=flair_template._id,
            flair_text=flair_template.text,
            flair_css_class=flair_template.css_class,
            flair_text_editable=admin or flair_template.text_editable,
            )

class FlairSelector(CachedTemplate):
    """Provide user with flair options according to vault settings."""
    def __init__(self, user, site, link=None):
        admin = bool(
            c.user_is_admin or site.is_moderator_with_perms(c.user, 'flair'))

        if link:
            flair_type = LINK_FLAIR
            target = link
            target_name = link._fullname
            attr_pattern = 'flair_%s'
            position = getattr(site, 'link_flair_position', 'right')
            target_wrapper = (
                lambda flair_template: FlairSelectorLinkSample(
                    link, site, flair_template))
            self_assign_enabled = (
                c.user._id == link.author_id
                and site.link_flair_self_assign_enabled)
        else:
            flair_type = USER_FLAIR
            target = user
            target_name = user.name
            position = getattr(site, 'flair_position', 'right')
            attr_pattern = 'flair_%s_%%s' % c.site._id
            target_wrapper = (
                lambda flair_template: WrappedUser(
                    user, vault=site, force_show_flair=True,
                    flair_template=flair_template,
                    flair_text_editable=admin or flair_template.text_editable))
            self_assign_enabled = site.flair_self_assign_enabled

        text = getattr(target, attr_pattern % 'text', '')
        css_class = getattr(target, attr_pattern % 'css_class', '')
        templates, matching_template = self._get_templates(
                site, flair_type, text, css_class)

        if self_assign_enabled or admin:
            choices = [target_wrapper(template) for template in templates]
        else:
            choices = []

        # If one of the templates is already selected, modify its text to match
        # the user's current flair.
        if matching_template:
            for choice in choices:
                if choice.flair_template_id == matching_template:
                    if choice.flair_text_editable:
                        choice.flair_text = text
                    break

        Templated.__init__(self, text=text, css_class=css_class,
                           position=position, choices=choices,
                           matching_template=matching_template,
                           target_name=target_name)

    def render(self, *a, **kw):
        return responsive(CachedTemplate.render(self, *a, **kw), True)

    def _get_templates(self, site, flair_type, text, css_class):
        ids = FlairTemplateByVaultIndex.get_template_ids(
            site._id, flair_type)
        template_dict = FlairTemplate._byID(ids)
        templates = [template_dict[i] for i in ids]
        for template in templates:
            if template.covers((text, css_class)):
                matching_template = template._id
                break
        else:
             matching_template = None
        return templates, matching_template


class DetailsPage(LinkInfoPage):
    extension_handling= False

    def __init__(self, thing, *args, **kwargs):
        from .admin_pages import Details
        after = kwargs.pop('after', None)
        reverse = kwargs.pop('reverse', False)
        count = kwargs.pop('count', None)
        self.details = None

        if isinstance(thing, (Link, Comment)):
            self.details = Details(thing, after=after, reverse=reverse,
                                   count=count)

        if isinstance(thing, Link):
            link = thing
            comment = None
            content = self.details
        elif isinstance(thing, Comment):
            comment = thing
            link = Link._byID(comment.link_id, data=True)
            content = PaneStack()
            content.append(PermalinkMessage(link.make_permalink_slow()))
            content.append(LinkCommentSep())
            content.append(CommentPane(link, CommentSortMenu.operator('new'),
                                   comment, None, 1))
            content.append(self.details)

        kwargs['content'] = content
        LinkInfoPage.__init__(self, link, comment, *args, **kwargs)

    def rightbox(self):
        rb = LinkInfoPage.rightbox(self)

        if c.user_is_admin:
            from .admin_pages import AdminDetailsBar
            rb.append(AdminDetailsBar(from_page='details'))

        return rb


class PromotePage(Tippr):
    create_tippr_box  = False
    submit_box         = False
    extension_handling = False
    searchbox          = False

    @classmethod
    def get_menu(cls):
        if c.user_is_sponsor:
            buttons = [
                NavButton(menu['new_promo'], dest='/promoted/new_promo'),
                NavButton(menu['current_promos'], dest='/sponsor/promoted',
                          aliases=['/sponsor']),
                NavButton('inventory', '/sponsor/inventory'),
                NavButton('report', '/sponsor/report'),
                NavButton('underdelivered', '/sponsor/promoted/underdelivered'),
                NavButton('house ads', '/sponsor/promoted/house'),
                NavButton('reported links', '/sponsor/promoted/reported'),
                NavButton('fraud', '/sponsor/promoted/fraud'),
                NavButton('lookup user', '/sponsor/lookup_user'),
            ]
            return NavMenu(buttons, type='flatlist')
        else:
            buttons = [
                NamedButton('new_promo'),
                NamedButton('my_current_promos', dest=''),
            ]
            return NavMenu(buttons, base_path='/promoted', type='flatlist')

    def __init__(self, nav_menus=None, *a, **kw):
        menu = self.get_menu()

        if nav_menus:
            nav_menus.insert(0, menu)
        else:
            nav_menus = [menu]

        kw['show_sidebar'] = False
        # (reddit's 2016 "ad auctions are launching" notice, gone)
        auction_announcement = False
        Tippr.__init__(self, nav_menus=nav_menus,
            auction_announcement=auction_announcement, *a, **kw)


class PromoteLinkBase(Templated):
    min_start = None
    max_start = None
    max_end = None

    def __init__(self, **kw):
        self.mobile_targeting_enabled = feature.is_enabled("mobile_targeting")
        Templated.__init__(self, **kw)

    def get_locations(self):
        # geotargeting
        def location_sort(location_tuple):
            # "none" first, then the US, then by name (Python 3 can't
            # compare the numbers and names reddit mixed here)
            code, name, default = location_tuple
            if code == '':
                return (0, '')
            elif code == 'US':
                return (1, '')
            else:
                return (2, name)

        countries = [(code, country['name'], False) for code, country
                                                    in g.locations.items()]
        countries.append(('', _('none'), True))

        countries = sorted(countries, key=location_sort)
        regions = {}
        metros = {}
        for code, country in g.locations.items():
            if 'regions' in country and country['regions']:
                regions[code] = [('', _('all'), True)]

                for region_code, region in country['regions'].items():
                    if region['metros']:
                        region_tuple = (region_code, region['name'], False)
                        regions[code].append(region_tuple)
                        if c.user_is_sponsor:
                            metros[region_code] = []
                        else:
                            metros[region_code] = [('', _('all'), True)]

                        for metro_code, metro in region['metros'].items():
                            metro_tuple = (metro_code, metro['name'], False)
                            metros[region_code].append(metro_tuple)
                        metros[region_code].sort(key=location_sort)
                regions[code].sort(key=location_sort)

        self.countries = countries
        self.regions = regions
        self.metros = metros

        ads_auction_enabled = feature.is_enabled('ads_auction')
        self.force_auction = (ads_auction_enabled and not c.user_is_sponsor)
        self.auction_optional = (ads_auction_enabled and c.user_is_sponsor)

        self.cpc_pricing = feature.is_enabled('cpc_pricing')

    def get_collections(self):
        self.collections = [cl.__dict__ for cl in Collection.get_all()]

    def get_mobile_versions(self):
        self.ios_versions = g.ios_versions
        self.android_versions = g.android_versions


class PromoteLinkNew(PromoteLinkBase):
    def __init__(self, images=None, *a, **kw):
        images = images or {}
        self.images = images
        PromoteLinkBase.__init__(self, **kw)


class PromoteLinkEdit(PromoteLinkBase):
    def __init__(self, link, listing, *a, **kw):
        self.setup(link, listing)
        PromoteLinkBase.__init__(self, **kw)

    def setup(self, link, listing):
        self.bids = []
        self.author = Account._byID(link.author_id, data=True)

        if c.user_is_sponsor:
            try:
                bids = Bid.lookup(thing_id=link._id)
            except NotFound:
                pass
            else:
                bids.sort(key=lambda x: x.date, reverse=True)
                bidders = Account._byID({bid.account_id for bid in bids},
                                        data=True, return_dict=True)
                for bid in bids:
                    status = Bid.STATUS.name[bid.status].lower()
                    bidder = bidders[bid.account_id]
                    row = Storage(
                        status=status,
                        bidder=bidder.name,
                        date=bid.date,
                        transaction=bid.transaction,
                        campaign=bid.campaign,
                        pay_id=bid.pay_id,
                        amount_str=format_currency(bid.bid, 'USD',
                                                   locale=c.locale),
                        charge_str=format_currency(bid.charge or bid.bid, 'USD',
                                                   locale=c.locale),
                    )
                    self.bids.append(row)

        min_start, max_start, max_end = promote.get_date_limits(
            link, c.user_is_sponsor)

        default_end = min_start + datetime.timedelta(days=7)
        default_start = min_start

        self.min_start = min_start.strftime("%m/%d/%Y")
        self.max_start = max_start.strftime("%m/%d/%Y")
        self.max_end = max_end.strftime("%m/%d/%Y")
        self.default_start = default_start.strftime("%m/%d/%Y")
        self.default_end = default_end.strftime("%m/%d/%Y")

        self.link = link
        self.listing = listing
        campaigns = list(PromoCampaign._by_link(link._id))
        self.campaigns = RenderableCampaign.from_campaigns(link, campaigns)
        self.promotion_log = PromotionLog.get(link)

        if c.user_is_sponsor:
            self.min_budget_dollars = 0
            self.max_budget_dollars = 0
        else:
            self.min_budget_dollars = g.min_total_budget_pennies / 100.
            self.max_budget_dollars = g.max_total_budget_pennies / 100.

        self.default_budget_dollars = g.default_total_budget_pennies / 100.

        if c.user_is_sponsor:
            self.min_bid_dollars = 0.
            self.max_bid_dollars = 0.
        else:
            self.min_bid_dollars = g.min_bid_pennies / 100.
            self.max_bid_dollars = g.max_bid_pennies / 100.

        self.priorities = [
            (p.name, p.text, p.description, p.default,
            p.inventory_override, p == PROMOTE_PRIORITIES['auction'])
            for p in list(PROMOTE_PRIORITIES.values())
        ]

        self.get_locations()
        self.get_collections()
        self.get_mobile_versions()

        user_srs = [vault for vault in Vault.user_vaults(c.user, ids=False)
                    if vault.can_submit(c.user, promotion=True) and vault.allow_ads]
        top_srs = sorted(user_srs, key=lambda vault: vault._ups, reverse=True)[:20]
        extra_Vaults = [(_("suggestions:"), top_srs)]
        self.Vault_selector = VaultSelector(
            extra_Vaults=extra_Vaults, include_user_subscriptions=False)
        self.inventory = {}
        message = _("Create your ad on this page. Have questions? "
                    "Check out the [Help Center](%(help_center)s) "
                    "or [/v/selfserve](%(selfserve)s).")
        message %= {
            'help_center': '/help/advertising',
            'selfserve': '/v/selfserve'
        }
        self.infobar = TipprInfoBar(message=message)
        self.price_dict = PromotionPrices.get_price_dict(self.author)

        self.frequency_cap_min = g.frequency_cap_min

        self.ads_auction_enabled = feature.is_enabled('ads_auction')


class RenderableCampaign(Templated):
    def __init__(self, link, campaign, transaction, is_pending, is_live,
                 is_complete, is_edited_live, full_details=True,
                 hide_after_seen=False):
        self.link = link
        self.campaign = campaign

        self.ads_auction_enabled = feature.is_enabled('ads_auction')
        if self.ads_auction_enabled:
            self.is_auction = campaign.is_auction
        else:
            self.is_auction = False

        # Permission to edit is always granted when:
        # 1) Advertiser is sponsor
        # 2) Campaign is auction
        # 3) Auction is not enabled and campaign is not live
        if (c.user_is_sponsor or campaign.is_auction or
                (not self.ads_auction_enabled and not is_live)):
            self.editable = True
        else:
            self.editable = False

        # Convert total_budget_pennies to dollars for UI
        self.total_budget_dollars = campaign.total_budget_pennies / 100.

        if full_details:
            if not self.campaign.is_house and not self.campaign.is_auction:
                self.spent = promote.get_spent_amount(campaign)
            else:
                self.spent = campaign.adserver_spent_pennies / 100.
        else:
            self.spent = 0.

        self.paid = bool(transaction and not transaction.is_void())
        self.free = campaign.is_freebie()
        self.is_pending = is_pending
        self.is_live = is_live
        self.is_complete = is_complete
        self.is_edited_live = is_edited_live
        # a live campaign edited so it needs approving again (POST_edit_campaign)
        self.needs_approval = not getattr(campaign, "is_approved", True)
        self.needs_refund = (is_complete and c.user_is_sponsor and
                             (transaction and not transaction.is_refund()) and
                             self.spent < campaign.total_budget_dollars)
        self.pay_url = promote.pay_url(link, campaign)
        vault_name = random.choice(campaign.target.Vault_names)
        self.view_live_url = promote.view_live_url(link, campaign, vault_name)
        self.refund_url = promote.refund_url(link, campaign)

        if campaign.location:
            self.country = campaign.location.country or ''
            self.region = campaign.location.region or ''
            self.metro = campaign.location.metro or ''
        else:
            self.country, self.region, self.metro = '', '', ''
        self.location_str = campaign.location_str
        if campaign.target.is_collection:
            self.targeting_data = campaign.target.collection.name
        else:
            vault_name = campaign.target.Vault_name
            # LEGACY: sponsored.js uses blank to indicate no targeting, meaning
            # targeted to the frontpage
            self.targeting_data = '' if vault_name == Frontpage.name else vault_name

        self.platform = campaign.platform
        self.mobile_os = campaign.mobile_os
        self.ios_devices = campaign.ios_devices
        self.ios_versions = campaign.ios_version_range
        self.android_devices = campaign.android_devices
        self.android_versions = campaign.android_version_range

        self.pause_ads_enabled = feature.is_enabled('pause_ads')

        # If ads_auction not enabled, default cost_basis to fixed_cpm
        if not feature.is_enabled('ads_auction'):
            self.cost_basis = PROMOTE_COST_BASIS.name[PROMOTE_COST_BASIS.fixed_cpm]
        elif campaign.cost_basis != PROMOTE_COST_BASIS.fixed_cpm:
            self.cost_basis = PROMOTE_COST_BASIS.name[campaign.cost_basis]
        else:
            self.cost_basis = PROMOTE_COST_BASIS.name[PROMOTE_COST_BASIS.cpm]
        self.bid_pennies = campaign.bid_pennies

        self.printable_bid = format_currency(campaign.bid_dollars, 'USD',
            locale=c.locale)

        Templated.__init__(self)

    @classmethod
    def from_campaigns(cls, link, campaigns,
                       full_details=True, hide_after_seen=False):
        campaigns, is_single = tup(campaigns, ret_is_single=True)

        if full_details:
            transactions = promote.get_transactions(link, campaigns)
            live_campaigns = promote.live_campaigns_by_link(link)
        else:
            transactions = {}
            live_campaigns = []

        ret = []
        now = promote.promo_datetime_now()
        for camp in campaigns:
            transaction = transactions.get(camp._id)
            is_pending = promote.is_pending(camp)
            is_live = camp in live_campaigns
            is_charged_or_refunded = (transaction and
                (transaction.is_charged() or transaction.is_refund()))
            is_expired_house = camp.is_house and camp.end_date < now
            is_live_or_pending = is_live or is_pending
            is_edited_live = promote.is_edited_live(link)
            is_complete = (not is_edited_live and
                (is_charged_or_refunded and
                not is_live_or_pending) or
                is_expired_house)
            rc = cls(link, camp, transaction, is_pending, is_live, is_complete,
                     is_edited_live, full_details, hide_after_seen)
            ret.append(rc)
        if is_single:
            return ret[0]
        else:
            return ret

    def render_html(self):
        return spaceCompress(self.render(style='html'))


class RefundPage(Tippr):
    def __init__(self, link, campaign):
        self.link = link
        self.campaign = campaign
        self.listing = wrap_links(link, skip=False)
        billable_impressions = promote.get_billable_impressions(campaign)
        billable_amount = promote.get_billable_amount(campaign,
                                                      billable_impressions)
        refund_amount = promote.get_refund_amount(campaign, billable_amount)
        self.billable_impressions = billable_impressions
        self.billable_amount = billable_amount
        self.refund_amount = refund_amount
        self.printable_total_budget = format_currency(
            campaign.total_budget_dollars, 'USD', locale=c.locale)
        self.printable_bid = format_currency(campaign.bid_dollars, 'USD',
            locale=c.locale)
        self.traffic_url = '/traffic/{}/{}'.format(link._id36, campaign._id36)
        Tippr.__init__(self, title="refund", show_sidebar=False)

class PromotePost(PromoteLinkBase):
    def __init__(self):
        PromoteLinkBase.__init__(self)


class SponsorLookupUser(PromoteLinkBase):
    def __init__(self, id_user=None, email=None, email_users=None):
        PromoteLinkBase.__init__(
            self, id_user=id_user, email=email, email_users=email_users or [])


class SponsorLookupUser(PromoteLinkBase):
    def __init__(self, id_user=None, email=None, email_users=None):
        PromoteLinkBase.__init__(
            self, id_user=id_user, email=email, email_users=email_users or [])


class TabbedPane(Templated):
    def __init__(self, tabs, linkable=False):
        """Renders as tabbed area where you can choose which tab to
        render. Tabs is a list of tuples (tab_name, tab_pane)."""
        buttons = []
        for tab_name, title, pane in tabs:
            buttons.append(JsButton(title, tab_name=tab_name,
                                    click=("select_tab_menu", tab_name)))

        self.tabmenu = JsNavMenu(buttons, type = 'tabmenu')
        self.tabs = tabs

        Templated.__init__(self, linkable=linkable)

class LinkChild:
    def __init__(self, link, load=False, expand=False, nofollow=False,
                 position_inline=False):
        self.link = link
        self.expand = expand
        self.load = load or expand
        self.nofollow = nofollow
        self.position_inline = position_inline

    def content(self):
        return ''

def make_link_child(item, show_media_preview=False):
    link_child = None
    editable = False
    expandable = getattr(item, 'expand_children', False)

    # if the item has a media_object, try to make a MediaEmbed for rendering
    if not c.secure:
        media_object = item.media_object
    else:
        media_object = item.secure_media_object

    if media_object:
        media_embed = None
        expand = False
        position_inline = False

        if isinstance(media_object, str):
            media_embed = media_object
        else:
            is_autoexpand_type = media_object.get('type') in g.autoexpand_media_types
            expand = expandable and (show_media_preview or is_autoexpand_type)
            position_inline = expandable and is_autoexpand_type

            try:
                media_embed = media.get_media_embed(media_object)
            except TypeError:
                g.log.warning("link %s has a bad media object" % item)
                media_embed = None

            if media_embed:
                if media_embed.sandbox:
                    should_authenticate = (item.vault.type in Vault.private_types or
                        item.vault.quarantine)
                    media_embed = MediaEmbed(
                        media_domain=g.media_domain,
                        height=media_embed.height + 10,
                        width=media_embed.width + 10,
                        scrolling=media_embed.scrolling,
                        id36=item._id36,
                        authenticated=should_authenticate,
                    )
                else:
                    media_embed = media_embed.content
            else:
                g.log.debug("media_object without media_embed %s" % item)

        if media_embed:
            link_child = MediaChild(item,
                                    media_embed,
                                    load=True,
                                    expand=expand,
                                    position_inline=position_inline)

    # if the item is_self, add a selftext child
    elif item.is_self:
        if not item.selftext: item.selftext = ''

        expand = expandable
        position_inline = expandable
        editable = (expand and
                    item.author == c.user and
                    not item._deleted)
        link_child = SelfTextChild(item,
                                   expand=expand,
                                   nofollow=item.nofollow,
                                   position_inline=position_inline)
    # if the item has a preview image and is on the whitelist, show it
    elif (feature.is_enabled('media_previews') and
            item.preview_object and
            media.allowed_media_preview_url(item.url)):
        media_object = media.get_preview_image(
            item.preview_object,
            include_censored=item.nsfw,
        )
        expand = show_media_preview and expandable

        if media_object:
            media_preview = MediaPreview(
                media_object=media_object,
                id36=item._id36,
                url=item.url,
            )
            link_child = MediaChild(
                item,
                media_preview,
                load=True,
                expand=expand,
                position_inline=False,
            )

    return link_child, editable


class MediaChild(LinkChild):
    """renders when the user hits the expando button to expand media
       objects, like embedded videos"""
    css_style = "video"
    def __init__(self, link, content, **kw):
        self._content = content
        LinkChild.__init__(self, link, **kw)

    def content(self):
        if isinstance(self._content, str):
            return self._content
        return self._content.render()

class MediaEmbed(Templated):
    """The actual rendered iframe for a media child"""

    def __init__(self, *args, **kwargs):
        authenticated = kwargs.pop("authenticated", False)
        if authenticated:
            mac = hmac.new(g.secrets["media_embed"], kwargs["id36"],
                           hashlib.sha1)
            self.credentials = "/" + mac.hexdigest()
        else:
            self.credentials = ""
        Templated.__init__(self, *args, **kwargs)


class MediaPreview(Templated):
    """Rendered html container for a media child"""

    def __init__(self, media_object, id36, url, **kwargs):
        self.media_content = media_object["content"]
        self.width = media_object["width"]
        self.id36 = id36
        self.url = url
        super().__init__(**kwargs)


class SelfTextChild(LinkChild):
    css_style = "selftext"

    def content(self):
        u = UserText(self.link, self.link.selftext,
                     editable = c.user == self.link.author,
                     nofollow = self.nofollow,
                     expunged=self.link.expunged)
        return u.render()

class UserText(CachedTemplate):
    cachable = False

    def __init__(self,
                 item,
                 text = '',
                 have_form = True,
                 editable = False,
                 creating = False,
                 nofollow = False,
                 target = None,
                 display = True,
                 post_form = 'editusertext',
                 cloneable = False,
                 extra_css = '',
                 textarea_class = '',
                 name = "text",
                 expunged=False,
                 include_errors=True,
                 show_embed_help=False,
                 admin_takedown=False,
                 data_attrs={},
                 source=None,
                 label=None,
                ):

        css_class = "usertext"
        # the textarea's name for screen readers; in a form field, its title
        if label is None:
            if post_form == 'comment' or isinstance(item, Comment):
                label = _("comment")
            elif isinstance(item, Link):
                label = _("text")
        if cloneable:
            css_class += " cloneable"
        if extra_css:
            css_class += " " + extra_css

        if text is None:
            text = ''

        # set the attribute for admin takedowns
        if getattr(item, 'admin_takedown', False):
            admin_takedown = True

        fullname = ''
        # Do not pass fullname on deleted things, unless we're admin
        if hasattr(item, '_fullname'):
            if not getattr(item, 'deleted', False) or c.user_is_admin:
                fullname = item._fullname

        CachedTemplate.__init__(self,
                                fullname = fullname,
                                text = text,
                                have_form = have_form,
                                editable = editable,
                                creating = creating,
                                nofollow = nofollow,
                                target = target,
                                display = display,
                                post_form = post_form,
                                cloneable = cloneable,
                                css_class = css_class,
                                textarea_class = textarea_class,
                                name = name,
                                expunged=expunged,
                                include_errors=include_errors,
                                show_embed_help=show_embed_help,
                                admin_takedown=admin_takedown,
                                data_attrs=data_attrs,
                                source=source,
                                label=label,
                               )

class MediaEmbedBody(CachedTemplate):
    """What's rendered inside the iframe that contains media objects"""
    def render(self, *a, **kw):
        res = CachedTemplate.render(self, *a, **kw)
        return responsive(res, True)


class PromotePayment(Templated):
    """Paying for an ad's campaign with the providers on /admin/payments
    (r2.lib.payments.ads): the whole budget, when it's submitted."""
    def __init__(self, link, campaign):
        from r2.lib import payments
        from r2.lib.payments import ads
        self.link = link
        self.campaign_id36 = campaign._id36
        self.duration = strings.time_label % {
            'num': campaign.ndays,
            'time': ungettext("day", "days", campaign.ndays)}
        self.start_date = campaign.start_date.strftime("%m/%d/%Y")
        self.end_date = campaign.end_date.strftime("%m/%d/%Y")
        self.budget = format_currency(campaign.total_budget_dollars, 'USD',
                                      locale=c.locale)
        bid = ads.campaign_bid(link, campaign)
        self.paid = bool(bid and not bid.is_void() and bid.is_charged())
        self.providers = [(p, _(payments.PROVIDERS[p][1]))
                          for p in payments.enabled_providers("ad")]
        self.edit_url = promote.promo_edit_url(link)
        Templated.__init__(self)


class Bookings:
    def __init__(self):
        self.vault = 0
        self.collection = 0

    def __add__(self, other):
        if isinstance(other, int) and other == 0:
            return self

        added = Bookings()
        added.vault = self.vault + other.vault
        added.collection = self.collection + other.collection

        return added

    def __radd__(self, other):
        return self.__add__(other)

    def __repr__(self):
        if self.vault and not self.collection:
            return format_number(self.vault)
        elif self.collection and not self.vault:
            return "%s*" % format_number(self.collection)
        elif not self.vault and not self.collection:
            return format_number(0)
        else:
            nums = tuple(map(format_number, (self.vault, self.collection)))
            return "%s (%s*)" % nums


class PromoteInventory(PromoteLinkBase):
    def __init__(self, start, end, target):
        Templated.__init__(self)
        self.start = start
        self.end = end
        self.default_start = start.strftime('%m/%d/%Y')
        self.default_end = end.strftime('%m/%d/%Y')
        self.target = target
        self.display_name = target.pretty_name
        p = request.GET.copy()
        self.csv_url = '{}.csv?{}'.format(request.path, urlencode(p))
        if target.is_collection:
            self.vault_input = None
            self.collection_input = target.collection.name
            self.targeting_type = "collection"
        else:
            self.vault_input = target.Vault_name
            self.collection_input = None
            self.targeting_type = "collection" if target.Vault_name == Frontpage.name else "one"
        self.setup()

    def as_csv(self):
        out = io.StringIO()
        writer = csv.writer(out)

        writer.writerow(tuple(self.header))

        for row in self.rows:
            if not row.is_total:
                outrow = [row.info['author']]
            else:
                outrow = [row.info['title']]
            outrow.extend(row.columns)
            writer.writerow(outrow)

        return out.getvalue()

    def setup(self):
        vaults = self.target.Vaults_slow
        campaigns_by_date = inventory.get_campaigns_by_date(
            vaults, self.start, self.end)
        link_ids = {camp.link_id for camp
                    in chain.from_iterable(iter(campaigns_by_date.values()))}
        links_by_id = Link._byID(link_ids, data=True)
        dates = inventory.get_date_range(self.start, self.end)
        total_by_date = {date: Bookings() for date in dates}
        imps_by_link = defaultdict(lambda: {date: Bookings() for date in dates})
        for date, campaigns in campaigns_by_date.items():
            for camp in campaigns:
                link = links_by_id[camp.link_id]
                daily_impressions = camp.impressions / camp.ndays
                if camp.target.is_collection:
                    total_by_date[date].collection += daily_impressions
                    imps_by_link[link._id][date].collection += daily_impressions
                else:
                    total_by_date[date].vault += daily_impressions
                    imps_by_link[link._id][date].vault += daily_impressions

        account_ids = {link.author_id for link in links_by_id.values()}
        accounts_by_id = Account._byID(account_ids, data=True)

        self.header = ['link'] + [date.strftime("%m/%d/%Y") for date in dates] + ['total']
        rows = []
        for link_id, imps_by_date in imps_by_link.items():
            link = links_by_id[link_id]
            author = accounts_by_id[link.author_id]
            info = {
                'author': author.name,
                'edit_url': promote.promo_edit_url(link),
            }
            row = Storage(info=info, is_total=False)
            row.columns = ([str(imps_by_date[date]) for date in dates] +
                [str(sum(imps_by_date.values()))])
            rows.append(row)
        rows.sort(key=lambda row: row.info['author'].lower())

        total_row = Storage(
            info={'title': 'total'},
            is_total=True,
            columns=([str(total_by_date[date]) for date in dates] +
                [str(sum(total_by_date.values()))]),
        )
        rows.append(total_row)

        predicted_pageviews_by_sr = inventory.get_predicted_pageviews(vaults)
        predicted_pageviews = sum(pageviews for pageviews
                                  in predicted_pageviews_by_sr.values())
        predicted_row = Storage(
            info={'title': 'predicted'},
            is_total=True,
            columns=([format_number(predicted_pageviews) for date in dates] +
                [format_number(sum([predicted_pageviews for date in dates]))]),
        )
        rows.append(predicted_row)

        available_pageviews = inventory.get_available_pageviews(
            self.target, self.start, self.end)
        remaining_row = Storage(
            info={'title': 'remaining'},
            is_total=True,
            columns=([format_number(available_pageviews[date]) for date in dates] +
                [format_number(sum(available_pageviews.values()))]),
        )
        rows.append(remaining_row)

        self.rows = rows

        default_vault = None
        if not self.target.is_collection and self.vault_input:
            default_vault = Vault._by_name(self.vault_input)
        self.Vault_selector = VaultSelector(
                default_vault=default_vault,
                include_user_subscriptions=False)

        self.get_locations()
        self.get_collections()


ReportKey = namedtuple("ReportKey", ["date", "link", "campaign"])
ReportItem = namedtuple("ReportItem",
    ["bid", "fp_imps", "vault_imps", "fp_clicks", "vault_clicks"])


class PromoteReport(PromoteLinkBase):
    def __init__(self, links, link_text, owner_name, bad_links, start, end,
                 group_by_date=False):
        self.links = links
        self.start = start
        self.end = end
        self.default_start = start.strftime('%m/%d/%Y')
        self.default_end = end.strftime('%m/%d/%Y')
        self.group_by_date = group_by_date

        if links:
            self.make_report()
            p = request.GET.copy()
            self.csv_url = '{}.csv?{}'.format(request.path, urlencode(p))
        else:
            self.link_report = []
            self.campaign_report = []
            self.csv_url = None

        Templated.__init__(self, link_text=link_text, owner_name=owner_name,
                           bad_links=bad_links)

    def as_csv(self):
        out = io.StringIO()
        writer = csv.writer(out)

        writer.writerow((_("start date"), self.start.strftime('%m/%d/%Y')))
        writer.writerow((_("end date"), self.end.strftime('%m/%d/%Y')))
        writer.writerow([])
        writer.writerow((_("links"),))
        if self.group_by_date:
            outrow = [_("date")]
        else:
            outrow = []
        outrow.extend([_("id"), _("owner"), _("url"), _("comments"),
            _("upvotes"), _("downvotes"), _("clicks"), _("impressions")])
        writer.writerow(outrow)
        for row in self.link_report:
            if self.group_by_date:
                outrow = [row['date']]
            else:
                outrow = []
            outrow.extend([row['id36'], row['owner'], row['url'],
                row['comments'], row['upvotes'], row['downvotes'],
                row['clicks'], row['impressions']])
            writer.writerow(outrow)

        writer.writerow([])
        writer.writerow((_("campaigns"),))
        if self.group_by_date:
            outrow = [_("date")]
        else:
            outrow = []
        outrow.extend([_("link id"), _("owner"), _("campaign id"), _("target"),
            _("bid"), _("frontpage clicks"), _("frontpage impressions"),
            _("vault clicks"), _("vault impressions"),
            _("total clicks"), _("total impressions")])
        writer.writerow(outrow)
        for row in self.campaign_report:
            if self.group_by_date:
                outrow = [row['date']]
            else:
                outrow = []
            outrow.extend([row['link'], row['owner'], row['campaign'],
                row['target'], row['bid'], row['fp_clicks'],
                row['fp_impressions'], row['vault_clicks'], row['vault_impressions'],
                row['total_clicks'], row['total_impressions']])
            writer.writerow(outrow)
        return out.getvalue()

    @classmethod
    def get_traffic(self, campaigns, start, end):
        campaigns_by_name = {camp._fullname: camp for camp in campaigns}
        codenames = list(campaigns_by_name.keys())

        start_date = start.date()
        ndays = (end - start).days
        dates = {start_date + datetime.timedelta(days=i) for i in range(ndays)}

        # traffic database uses datetimes with no timezone, also need to shift
        # start, end to account for campaigns launching at 12:00 EST
        start = (start - promote.timezone_offset).replace(tzinfo=None)
        end = (end - promote.timezone_offset).replace(tzinfo=None)

        # start and end are dates so we need to subtract an hour from end to
        # only include 24 hours per day
        end -= datetime.timedelta(hours=1)

        fp_imps_by_date = {d: defaultdict(int) for d in dates}
        vault_imps_by_date = {d: defaultdict(int) for d in dates}
        fp_clicks_by_date = {d: defaultdict(int) for d in dates}
        vault_clicks_by_date = {d: defaultdict(int) for d in dates}

        imps = traffic.TargetedImpressionsByCodename.campaign_history(
            codenames, start, end)
        clicks = traffic.TargetedClickthroughsByCodename.campaign_history(
            codenames, start, end)

        for date, codename, vault, (uniques, pageviews) in imps:
            # convert from utc hour to campaign date
            traffic_date = (date + promote.timezone_offset).date()

            if vault == '':
                # LEGACY: traffic uses '' to indicate Frontpage
                fp_imps_by_date[traffic_date][codename] += pageviews
            else:
                vault_imps_by_date[traffic_date][codename] += pageviews

        for date, codename, vault, (uniques, pageviews) in clicks:
            traffic_date = (date + promote.timezone_offset).date()

            if vault == '':
                # NOTE: clicks use hourly uniques
                fp_clicks_by_date[traffic_date][codename] += uniques
            else:
                vault_clicks_by_date[traffic_date][codename] += uniques

        traffic_by_key = {}
        for camp in campaigns:
            fullname = camp._fullname
            bid = camp.total_budget_pennies / max(camp.ndays, 1)
            camp_ndays = max(1, (camp.end_date - camp.start_date).days)
            camp_start = camp.start_date.date()
            days = range(camp_ndays)
            camp_dates = {camp_start + datetime.timedelta(days=i) for i in days}

            for date in camp_dates.intersection(dates):
                fp_imps = fp_imps_by_date[date][fullname]
                vault_imps = vault_imps_by_date[date][fullname]
                fp_clicks = fp_clicks_by_date[date][fullname]
                vault_clicks = vault_clicks_by_date[date][fullname]
                key = ReportKey(date, camp.link_id, camp._fullname)
                item = ReportItem(bid, fp_imps, vault_imps, fp_clicks, vault_clicks)
                traffic_by_key[key] = item
        return traffic_by_key

    def make_report(self):
        campaigns = PromoCampaign._by_link([link._id for link in self.links])
        campaigns = list(filter(promote.charged_or_not_needed, campaigns))
        traffic_by_key = self.get_traffic(campaigns, self.start, self.end)

        def group_and_combine(items_by_key, group_on=None):
            # combine all items whose keys have the same value for the
            # attributes in group_on, and create new keys with None values for
            # the attributes we aren't grouping on.
            by_group = defaultdict(list)
            for item_key, item in items_by_key.items():
                attrs = [getattr(item_key, a) if a in group_on else None
                    for a in ReportKey._fields]
                group_key = ReportKey(*attrs)
                by_group[group_key].append(item)

            new_items_by_key = {}
            for group_key, items in by_group.items():
                bid = fp_imps = vault_imps = fp_clicks = vault_clicks = 0
                for item in items:
                    bid += item.bid
                    fp_imps += item.fp_imps
                    vault_imps += item.vault_imps
                    fp_clicks += item.fp_clicks
                    vault_clicks += item.vault_clicks
                item = ReportItem(bid, fp_imps, vault_imps, fp_clicks, vault_clicks)
                new_items_by_key[group_key] = item
            return new_items_by_key

        # make the campaign report
        if not self.group_by_date:
            traffic_by_key = group_and_combine(
                traffic_by_key, group_on=["link", "campaign"])

        owners = Account._byID([link.author_id for link in self.links],
                               data=True)
        links_by_id = {link._id: link for link in self.links}
        camps_by_name = {camp._fullname: camp for camp in campaigns}

        self.campaign_report_totals = {
            'fp_clicks': 0,
            'fp_imps': 0,
            'vault_clicks': 0,
            'vault_imps': 0,
            'total_clicks': 0,
            'total_imps': 0,
            'bid': 0,
        }
        self.campaign_report = []
        for rk in sorted(traffic_by_key):
            item = traffic_by_key[rk]
            link = links_by_id[rk.link]
            camp = camps_by_name[rk.campaign]

            self.campaign_report_totals['fp_clicks'] += item.fp_clicks
            self.campaign_report_totals['fp_imps'] += item.fp_imps
            self.campaign_report_totals['vault_clicks'] += item.vault_clicks
            self.campaign_report_totals['vault_imps'] += item.vault_imps
            self.campaign_report_totals['bid'] += item.bid

            self.campaign_report.append({
                'date': rk.date,
                'link': link._id36,
                'owner': owners[link.author_id].name,
                'campaign': camp._id36,
                'target': camp.target.pretty_name,
                'bid': format_currency(item.bid, 'USD', locale=c.locale),
                'fp_impressions': item.fp_imps,
                'vault_impressions': item.vault_imps,
                'fp_clicks': item.fp_clicks,
                'vault_clicks': item.vault_clicks,
                'total_impressions': item.fp_imps + item.vault_imps,
                'total_clicks': item.fp_clicks + item.vault_clicks,
            })
        crt = self.campaign_report_totals
        crt['total_clicks'] = crt['vault_clicks'] + crt['fp_clicks']
        crt['total_imps'] = crt['vault_imps'] + crt['fp_imps']
        crt['bid'] = format_currency(crt['bid'], 'USD', locale=c.locale)
        # make the link report
        traffic_by_key = group_and_combine(
                traffic_by_key, group_on=["link", "date"])

        self.link_report = []
        for rk in sorted(traffic_by_key):
            item = traffic_by_key[rk]
            link = links_by_id[rk.link]
            self.link_report.append({
                'date': rk.date,
                'owner': owners[link.author_id].name,
                'id36': link._id36,
                'comments': link.num_comments,
                'upvotes': link._ups,
                'downvotes': link._downs,
                'clicks': item.fp_clicks + item.vault_clicks,
                'impressions': item.fp_imps + item.vault_imps,
                'url': link.url,
            })


class RawString(Templated):
   def __init__(self, s):
       self.s = s

   def render(self, *a, **kw):
       return unsafe(self.s)


class AccountActivityPage(BoringPage):
    def __init__(self):
        super().__init__(_("account activity"))

    def content(self):
        return UserIPHistory()

class UserIPHistory(Templated):
    def __init__(self):
        self.my_apps = OAuth2Client._by_user_grouped(c.user)
        self.ips = ips_by_account_id(c.user._id)
        # a private network address, which isn't recorded (set_account_ip)
        try:
            self.private_here = ip_address(request.ip).is_private
        except ValueError:
            self.private_here = False

        if not c.user_is_admin:
            self.ips = [
                ip
                for ip in self.ips
                if not ip_address(ip[0]).is_private
            ]
        super().__init__()

class ApiHelp(Templated):
    def __init__(self, api_docs, *a, **kw):
        self.api_docs = api_docs
        super().__init__(*a, **kw)


class AwardReceived(Templated):
    pass

class ConfirmAwardClaim(Templated):
    pass

class TimeSeriesChart(Templated):
    def __init__(self, id, title, interval, columns, rows,
                 latest_available_data=None, classes=[],
                 make_period_link=None):
        self.id = id
        self.title = title
        self.interval = interval
        self.columns = columns
        self.rows = rows
        self.latest_available_data = (latest_available_data or
                                      datetime.datetime.utcnow())
        self.classes = " ".join(classes)
        self.make_period_link = make_period_link

        Templated.__init__(self)

class InterestBar(Templated):
    def __init__(self, has_subscribed):
        self.has_subscribed = has_subscribed
        Templated.__init__(self)

class Goldvertisement(Templated):
    def __init__(self):
        now = datetime.datetime.now(GOLD_TIMEZONE)
        today = now.date()
        tomorrow = now + datetime.timedelta(days=1)
        end_time = tomorrow.replace(hour=0, minute=0, second=0, microsecond=0)
        revenue_today = gold_revenue_volatile(today)
        yesterday = today - datetime.timedelta(days=1)
        revenue_yesterday = gold_revenue_steady(yesterday)
        revenue_goal = gold_goal_on(today)
        revenue_goal_yesterday = gold_goal_on(yesterday)

        if revenue_goal:
            self.percent_filled = int((revenue_today / revenue_goal) * 100)
        else:
            self.percent_filled = 0

        if revenue_goal_yesterday:
            self.percent_filled_yesterday = int((revenue_yesterday /
                                                 revenue_goal_yesterday) * 100)
        else:
            self.percent_filled_yesterday = 0

        seconds = get_current_value_of_month()
        delta = datetime.timedelta(seconds=seconds)
        self.hours_paid = precise_format_timedelta(
            delta, threshold=5, locale=c.locale)

        self.time_left_today = timeuntil(end_time, precision=60)
        if c.user.employee:
            self.goal_today = revenue_goal / 100.0
            self.goal_yesterday = revenue_goal_yesterday / 100.0

        if c.user_is_loggedin:
            self.default_type = "onetime"
        else:
            self.default_type = "code"

        Templated.__init__(self)

class LinkCommentsSettings(Templated):
    def __init__(self, link, sort, suggested_sort):
        Templated.__init__(self)
        self.vault = link.vault_slow
        self.link = link
        self.is_author = c.user_is_loggedin and c.user._id == link.author_id
        self.contest_mode = link.contest_mode
        self.stickied = link.is_stickied(self.vault)
        self.stickies_full = self.vault.has_max_stickies
        self.sendreplies = link.sendreplies
        self.can_edit = (
            c.user_is_loggedin and
            (c.user_is_admin or
                self.vault.is_moderator_with_perms(c.user, "posts"))
        )
        self.can_sticky = False
        if self.can_edit:
            if self.stickied:
                # always allow un-stickying things
                self.can_sticky = True
            # non deleted/spam self-posts by mods are eligible for stickying
            else:
                self.can_sticky = link.is_stickyable()
        self.sort = sort
        self.suggested_sort = suggested_sort

class ModeratorPermissions(Templated):
    def __init__(self, user, permissions_type, permissions,
                 editable=False, embedded=False):
        self.user = user
        self.permissions = permissions
        Templated.__init__(self, permissions_type=permissions_type,
                           editable=editable, embedded=embedded)

    def items(self):
        return iter(self.permissions.items())

class ListingChooser(Templated):
    def __init__(self):
        Templated.__init__(self)
        self.sections = defaultdict(list)
        self.add_item("global", _("subscribed"), site=Frontpage,
                      description=_("your front page"))
        self.add_item("global", _("explore"), path="/explore")
        if c.user_is_loggedin and c.user.gold:
            self.add_item("other", _("everything"),
                          path="/me/f/all",
                          extra_class="gold-perks",
                          description=_("from all vaults"))
        else:
            self.add_item("other", _("everything"), site=All,
                          description=_("from all vaults"))
        if c.user_is_loggedin and c.user.is_moderator_somewhere:
            self.add_item("other", _("moderating"), site=Mod,
                          description=_("vaults you mod"))

        self.add_item("other", _("saved"), path='/user/%s/saved' % c.user.name)

        gold_multi = g.live_config["listing_chooser_gold_multi"]
        if c.user_is_loggedin and c.user.gold and gold_multi:
            self.add_item("other", name=_("gold perks"), path=gold_multi,
                          extra_class="gold-perks")

        self.show_samples = False
        # the multivaults section, unless hidden with the show_multis pref
        self.show_multis = getattr(c.user, "pref_show_multis", True)
        if c.user_is_loggedin and self.show_multis:
            multis = LabeledMulti.by_owner(c.user, load_Vaults=False)
            multis.sort(key=lambda multi: multi.name.lower())
            for multi in multis:
                if not multi.is_hidden():
                    self.add_item("multi", multi.name, site=multi)

            explore_vault = g.live_config["listing_chooser_explore_vault"]
            if explore_vault:
                vault = Vault._by_name(explore_vault, stale=True)
                self.add_item("multi", name=_("explore multis"), site=vault)

            self.show_samples = not multis

        if self.show_samples:
            self.add_samples()
            # no sample worth showing: no "for starters, try one of these"
            self.show_samples = bool(self.sections["sample"])

        self.selected_item = self.find_selected()
        if self.selected_item:
            self.selected_item["selected"] = True

    def add_item(self, section, name, path=None, site=None, description=None,
                 extra_class=None):
        self.sections[section].append({
            "name": name,
            "description": description,
            "path": path or site.user_path,
            "site": site,
            "selected": False,
            "extra_class": extra_class,
        })

    def add_samples(self):
        """The sample multis (listing_chooser_sample_multis) that exist and
        are public: the setting's defaults point at multis no new site has,
        which led to "page not found"."""
        paths = [path.rstrip('/') for path in
                 g.live_config["listing_chooser_sample_multis"] if path]
        if not paths:
            return
        try:
            multis = LabeledMulti._byID(paths, return_dict=True,
                                        load_Vaults=False)
        except Exception:
            g.log.exception("listing chooser: couldn't load the sample multis")
            return
        for path in paths:
            multi = multis.get(path)
            if multi is None or not multi.is_public():
                continue
            self.add_item(
                section="sample",
                name=path.rpartition('/')[2],
                path=path,
            )

    def find_selected(self):
        path = request.path
        matching = []
        for item in chain(*list(self.sections.values())):
            if item["site"]:
                if item["site"] == c.site:
                    matching.append(item)
            elif path.startswith(item["path"]):
                matching.append(item)

        matching.sort(key=lambda item: len(item["path"]), reverse=True)
        return matching[0] if matching else None

class PolicyView(Templated):
    pass


class HelpIndex(Templated):
    """/help: the help pages and the policies (PoliciesController)."""
    pass


class PolicyPage(BoringPage):
    css_class = 'policy-page'
    show_infobar = False

    def __init__(self, pagename=None, content=None, help_page=False, **kw):
        # help pages (/help, /help/faq …) get help tabs, not policy tabs
        self.help_page = help_page
        BoringPage.__init__(self, pagename=pagename, show_sidebar=False,
            content=content, **kw)
        self.welcomebar = None

    def build_toolbars(self):
        toolbars = BoringPage.build_toolbars(self)
        if self.help_page:
            policies_buttons = [
                NavButton(_('help'), '/', aliases=['/help']),
                NavButton(_('faq'), '/faq'),
                NavButton(_('formatting'), '/formatting'),
                NavButton(_('search'), '/search'),
                NavButton(_('API'), '/api'),
            ]
            toolbars.append(NavMenu(policies_buttons, type='tabmenu',
                                    base_path='/help'))
            return toolbars
        policies_buttons = [
            NavButton(_('privacy policy'), '/privacypolicy'),
            NavButton(_('user agreement'), '/useragreement'),
            NavButton(_('content policy'), '/contentpolicy'),
        ]
        policies_menu = NavMenu(policies_buttons, type='tabmenu',
                                base_path='/help')
        toolbars.append(policies_menu)
        return toolbars


class GoogleTagManagerJail(Templated):
    pass


class GoogleTagManager(Templated):
    pass


class Newsletter(BoringPage):
    extra_page_classes = ['newsletter']

    def __init__(self, pagename=None, content=None, **kw):
        BoringPage.__init__(self, pagename=pagename, show_sidebar=False,
                            content=content, **kw)


class SubscribeButton(Templated):
    def __init__(self, vault, bubble_class=None):
        Templated.__init__(self)
        self.vault = vault
        self.data_attrs = {"vault_name": vault.name}
        if bubble_class:
            self.data_attrs["bubble_class"] = bubble_class


class QuarantineOptoutButton(Templated):
    def __init__(self, vault, bubble_class=None):
        Templated.__init__(self)
        self.vault = vault
        self.data_attrs = {"vault_name": vault.name}
        if bubble_class:
            self.data_attrs["bubble_class"] = bubble_class


class VaultSelector(Templated):
    def __init__(self, default_vault=None, extra_Vaults=None, required=False,
                 include_searches=True, include_user_subscriptions=True, class_name=None,
                 placeholder=None, show_add=False):
        Templated.__init__(self)

        self.placeholder = placeholder
        self.class_name = class_name
        self.show_add = show_add

        if extra_Vaults:
            self.vaults = extra_Vaults
        else:
            self.vaults = []

        if include_user_subscriptions:
            self.vaults.append((
                _('your subscribed vaults'),
                Vault.user_vaults(c.user, ids=False)
            ))

        self.default_vault = default_vault
        self.required = required
        if include_searches:
            self.vault_searches = popular_searches(include_over_18=c.over18)
        else:
            self.vault_searches = {}
        self.include_searches = include_searches

    @property
    def Vault_names(self):
        groups = []
        for title, vaults in self.vaults:
            names = [vault.name for vault in vaults if vault.can_submit(c.user)]
            names.sort(key=str.lower)
            groups.append((title, names))
        return groups


class ListingSuggestions(Templated):
    def __init__(self):
        Templated.__init__(self)

        self.suggestion_type = None
        if c.default_vault:
            if c.user_is_loggedin and random.randint(0, 1) == 1:
                self.suggestion_type = "explore"
                return

            if c.user_is_loggedin:
                multis = LabeledMulti.by_owner(c.user, load_Vaults=False)
            else:
                multis = []

            if multis and c.site in multis:
                multis.remove(c.site)

            if multis:
                self.suggestion_type = "multis"
                if len(multis) <= 3:
                    self.suggestions = multis
                else:
                    self.suggestions = random.sample(multis, 3)
            else:
                self.suggestion_type = "random"


class UnreadMessagesSuggestions(Templated):
    """Let a user mark all as read if they have > 1 page of unread messages."""
    pass


class ExploreItem(Templated):
    """For managing recommended content."""

    def __init__(self, item_type, rec_src, vault, link, comment=None):
        """Constructor.

        item_type - string that helps templates know how to render this item.
        rec_src - code that lets us track where the rec originally came from,
            useful for comparing performance of data sources or algorithms
        vault and link are required
        comment is optional

        See r2.lib.recommender for valid values of item_type and rec_src.

        """
        self.vault = vault
        self.link = link
        self.comment = comment
        self.type = item_type
        self.src = rec_src
        Templated.__init__(self)

    def is_over18(self):
        return self.vault.over_18 or self.link.is_nsfw


class ExploreItemListing(Templated):
    def __init__(self, recs, settings):
        self.things = []
        self.settings = settings
        if recs:
            links, vaults = list(zip(*[(rec.link, rec.vault) for rec in recs]))
            wrapped_links = {l._id: l for l in wrap_links(links).things}
            wrapped_srs = {vault._id: vault for vault in wrap_things(*vaults)}
            for rec in recs:
                if rec.link._id in wrapped_links:
                    rec.link = wrapped_links[rec.link._id]
                    rec.vault = wrapped_srs[rec.vault._id]
                    self.things.append(rec)
        Templated.__init__(self)


class TrendingVaultsBar(Templated):
    def __init__(self, Vault_names, comment_url, comment_count):
        Templated.__init__(self)
        self.Vault_names = Vault_names
        self.comment_url = comment_url
        self.comment_count = comment_count
        self.comment_label, self.comment_label_cls = \
            comment_label(comment_count)


class GeotargetNotice(Templated):
    def __init__(self, city_target=False):
        self.targeting_level = "city" if city_target else "country"
        if city_target:
            text = _("this promoted link uses city level targeting and may "
                     "have been shown to you because of your location. "
                     "([learn more](%(link)s))")
        else:
            text = _("this promoted link uses country level targeting and may "
                     "have been shown to you because of your location. "
                     "([learn more](%(link)s))")
        more_link = "/help/advertising"
        self.text = text % {"link": more_link}
        Templated.__init__(self)

