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

import random
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
from functools import partial

from pylons import app_globals as g
from pylons.i18n import _

from r2.config.extensions import is_api
from r2.lib import default_sort, hooks, index_rules, organic, trending
from r2.lib.csrf import csrf_exempt
from r2.lib.db import queries
from r2.lib.db.thing import Query
from r2.lib.filters import _force_unicode
from r2.lib.jsontemplates import get_usertrophies
from r2.lib.menus import (
    CommentsTimeMenu,
    ControversyTimeMenu,
    ProfileOverviewTimeMenu,
    ProfileSortMenu,
    QueryButton,
    TimeMenu,
    menu,
)
from r2.lib.strings import plurals
from r2.lib.normalized_hot import all_hot, normalized_hot
from r2.lib.pages import *
from r2.lib.pages.things import wrap_links
from r2.lib.rising import get_rising, normalized_rising
from r2.lib.template_helpers import add_vault
from r2.lib.utils import (
    extract_user_mentions,
    iters,
    precise_format_timedelta,
    query_string,
    timeago,
    to36,
    trunc_string,
)
from r2.lib.validator import *
from r2.lib.wrapped import Wrapped
from r2.models import *
from r2.models.query_cache import CachedQuery, MergedCachedQuery

from .api_docs import api_doc, api_section
from .oauth2 import require_oauth2_scope
from .tippr_base import TipprController, base_listing, paginated_listing


class ListingController(TipprController):
    """Generalized controller for pages with lists of links."""


    # toggle skipping of links based on the users' save/hide/vote preferences
    skip = True

    # allow stylesheets on listings
    allow_stylesheets = True

    # toggle sending origin-only referrer headers on cross-domain navigation
    private_referrer = True

    # toggles showing numbers
    show_nums = True

    # any text that should be shown on the top of the page
    infotext = None
    infotext_class = None

    # builder class to use to generate the listing. if none, we'll try
    # to figure it out based on the query type
    builder_cls = None

    # page title
    title_text = ''

    # login box, vault box, submit box, etc, visible
    show_sidebar = True
    show_chooser = False
    suppress_reply_buttons = False

    # class (probably a subclass of Tippr) to use to render the page.
    render_cls = Tippr

    # class for suggestions next to "next/prev" buttons
    next_suggestions_cls = None

    #extra parameters to send to the render_cls constructor
    render_params = {}
    extra_page_classes = ['listing-page']

    @property
    def menus(self):
        """list of menus underneat the header (e.g., sort, time, kind,
        etc) to be displayed on this listing page"""
        return []

    def can_send_referrer(self):
        """Return whether links within this listing may have full referrers"""
        if not self.private_referrer:
            return c.site.allows_referrers
        return False

    def build_listing(self, num, after, reverse, count, vault_detail=None, **kwargs):
        """uses the query() method to define the contents of the
        listing and renders the page self.render_cls(..).render() with
        the listing as contents"""
        self.num = num
        self.count = count
        self.after = after
        self.reverse = reverse
        self.vault_detail = vault_detail

        if c.site.login_required and not c.user_is_loggedin:
            raise UserRequiredException

        self.query_obj = self.query()
        self.builder_obj = self.builder()

        # Don't leak info about things the user can't view
        if after and not self.builder_obj.valid_after(after):
            listing_name = self.__class__.__name__
            g.stats.event_count("listing.invalid_after", listing_name)
            self.abort403()

        self.listing_obj = self.listing()

        content = self.content()
        return self.render_cls(content=content,
                               page_classes=self.extra_page_classes,
                               show_sidebar=self.show_sidebar,
                               show_chooser=self.show_chooser,
                               show_newsletterbar=True,
                               nav_menus=self.menus,
                               title=self.title(),
                               infotext=self.infotext,
                               infotext_class=self.infotext_class,
                               robots=getattr(self, "robots", None),
                               **self.render_params).render()

    def content(self):
        """Renderable object which will end up as content of the render_cls"""
        return self.listing_obj

    def query(self):
        """Query to execute to generate the listing"""
        raise NotImplementedError

    def builder(self):
        #store the query itself so it can be used elsewhere
        if self.builder_cls:
            builder_cls = self.builder_cls
        elif isinstance(self.query_obj, Query):
            builder_cls = QueryBuilder
        elif isinstance(self.query_obj, g.search.SearchQuery):
            builder_cls = SearchBuilder
        elif isinstance(self.query_obj, iters):
            builder_cls = IDBuilder
        elif isinstance(self.query_obj, (queries.CachedResults, queries.MergedCachedResults)):
            builder_cls = IDBuilder
        elif isinstance(self.query_obj, (CachedQuery, MergedCachedQuery)):
            builder_cls = IDBuilder

        builder = builder_cls(
            self.query_obj,
            num=self.num,
            skip=self.skip,
            after=self.after,
            count=self.count,
            reverse=self.reverse,
            keep_fn=self.keep_fn(),
            vault_detail=self.vault_detail,
            wrap=self.builder_wrapper,
            prewrap_fn=self.prewrap_fn(),
        )
        return builder

    def keep_fn(self):
        def keep(item):
            wouldkeep = item.keep_item(item)

            if isinstance(c.site, AllSR):
                if not item.vault.discoverable:
                    return False
            elif isinstance(c.site, FriendsSR):
                if item.author._deleted or item.author._spam:
                    return False

            if getattr(item, "promoted", None) is not None:
                return False

            if item._deleted and not c.user_is_admin:
                return False

            return wouldkeep

        return keep

    def prewrap_fn(self):
        return

    def listing(self):
        """Listing to generate from the builder"""
        if (getattr(c.site, "_id", -1) == Vault.get_promote_vault_id() and
            not c.user_is_sponsor):
            abort(403, 'forbidden')

        model = LinkListing(self.builder_obj, show_nums=self.show_nums)

        suggestions = None
        if c.render_style == "html" and self.next_suggestions_cls:
            suggestions = self.next_suggestions_cls()

        pane = model.listing(next_suggestions=suggestions)

        # Indicate that the comment tree wasn't built for comments
        for i in pane:
            if hasattr(i, 'full_comment_path'):
                i.child = None
            i.suppress_reply_buttons = self.suppress_reply_buttons

        return pane

    def title(self):
        """Page <title>"""
        return _(self.title_text) + " : " + c.site.name

    def rightbox(self):
        """Contents of the right box when rendering"""
        pass

    builder_wrapper = staticmethod(default_thing_wrapper())

    @require_oauth2_scope("read")
    @base_listing
    def GET_listing(self, **env):
        if isinstance(c.site, ModSR):
            VNotInTimeout().run(action_name="pageview",
                details_text="mod_Vault")
        if self.can_send_referrer():
            c.referrer_policy = "always"
        # If validators didn't populate `vuser`, try to resolve it from the
        # routing dict so user profile routes still work.
        try:
            if env.get('vuser') is None:
                routes = request.environ.get('pylons.routes_dict') or {}
                username = routes.get('username') or env.get('username')
                if username:
                    try:
                        uname = username.strip()
                        acct = Account._by_name(uname)
                        env['vuser'] = acct
                        g.log.info("ListingController: resolved vuser=%r from username=%r", getattr(acct, 'name', None), username)
                    except Exception:
                        g.log.info("ListingController: could not resolve username %r", username)
        except Exception:
            g.log.exception('ListingController fallback vuser resolution failed')

        return self.build_listing(**env)

listing_api_doc = partial(
    api_doc,
    section=api_section.listings,
    extends=ListingController.GET_listing,
    notes=[paginated_listing.doc_note],
    supports_rss=True,
)


class VaultListingController(ListingController):
    private_referrer = False

    def build_listing(self, *a, **kw):
        # the front page and /v/all leave NSFW posts out unless the member
        # chose to see them there (and is over 18), so those pages can
        # carry ads; an NSFW vault still shows its own (r2.models.builder)
        c.leave_out_nsfw = (isinstance(c.site, (DefaultVault, AllSR)) and
                            not (c.user_is_loggedin and
                                 c.user.pref_nsfw_in_listings))
        return ListingController.build_listing(self, *a, **kw)

    def _build_og_title(self, max_length=256):
        vault_fragment = "/v/" + c.site.name
        title = c.site.title.strip()
        if not title:
            return trunc_string(vault_fragment, max_length)

        if vault_fragment in title:
            return _force_unicode(trunc_string(title, max_length))

        # We'd like to always show the whole vault name, so let's
        # truncate the title while still ensuring the entire thing is under
        # the limit.
        # This doesn't handle `max_length`s shorter than `vault_fragment`.
        # Unknown what the behavior should be, but realistically it shouldn't
        # happen, since this is scoped pretty small.
        max_title_length = max_length - len(" • %s" % vault_fragment)
        title = trunc_string(title, max_title_length)

        return "{} • {}".format(_force_unicode(title), vault_fragment)

    def canonical_link(self):
        """Return the canonical link of the vault.

        Ordinarily canonical links are created using request.url.
        In the case of vaults, we perform a bit of magic to strip the
        vault path from the url. This means that a path like:

        https:///www.tippr.net/v/hiphopheads/

        will instead show:

        https://www.tippr.net/

        See VaultMiddleware for more information.

        This method constructs our url from scratch given other information.
        """
        return add_vault('/', force_https=True)

    def _build_og_description(self):
        description = c.site.public_description.strip()
        if not description:
            description = _(g.short_description)
        return _force_unicode(trunc_string(description, MAX_DESCRIPTION_LENGTH))

    @property
    def render_params(self):
        render_params = {}

        if isinstance(c.site, DefaultVault):
            render_params.update({'show_locationbar': True})
        else:
            # the page's description (search results) is the vault's, as
            # its link previews' is, not the site's
            render_params["short_description"] = self._build_og_description()
            if not c.user_is_loggedin:
                # This data is only for scrapers, which shouldn't be logged in.
                
                from r2.lib import site_info
                render_params.update({
                    "og_data": {
                        "site_name": g.site_name,
                        "title": self._build_og_title(),
                        "image": (site_info.image_url("share_image") or
                                  static('icon.png', absolute=True)),
                        "description": self._build_og_description(),
                    },
                })

        # event target for screenviews
        event_target = {
            'target_type': 'listing',
        }
        if not isinstance(c.site, FakeVault):
            event_target['target_fullname'] = c.site._fullname
            event_target['target_id'] = c.site._id
        if hasattr(self, 'sort'):
            event_target['target_sort'] = self.sort
        elif hasattr(self, 'where'):
            event_target['target_sort'] = self.where
        if hasattr(self, 'time'):
            event_target['target_filter_time'] = self.time
        if self.after:
            event_target['target_count'] = self.count
            if self.reverse:
                event_target['target_before'] = self.after._fullname
            else:
                event_target['target_after'] = self.after._fullname
        render_params['extra_js_config'] = {'event_target': event_target}

        render_params['canonical_link'] = self.canonical_link()

        return render_params


class ListingWithPromos(VaultListingController):
    show_organic = False

    def make_requested_ad(self, requested_ad):
        try:
            link = Link._by_fullname(requested_ad, data=True)
        except NotFound:
            self.abort404()

        is_link_creator = c.user_is_loggedin and (c.user._id == link.author_id)
        if (not (is_link_creator or c.user_is_sponsor) and
                not promote.is_live_on_sr(link, c.site)):
            self.abort403()

        res = wrap_links([link._fullname], wrapper=self.builder_wrapper,
                         skip=False)
        res.parent_name = "promoted"
        if res.things:
            return res

    def make_single_ad(self):
        keywords = promote.keywords_from_context(c.user, c.site)
        if keywords:
            return SpotlightListing(show_promo=c.site.allow_ads, keywords=keywords,
                                    navigable=False).listing()

    def make_spotlight(self):
        """Build the Spotlight.

        The frontpage gets a Spotlight box that contains promoted and organic
        links from the user's subscribed vaults and promoted links targeted
        to the frontpage. If the user has disabled ads promoted links will not
        be shown. Promoted links are requested from the adserver client-side.

        """

        organic_fullnames = organic.organic_links(c.user)
        promoted_links = []

        show_promo = False
        keywords = []
        # not to gold members who chose to hide ads, nor where the vault's
        # moderators turned ads off
        can_show_promo = (c.site.allow_ads and
                          not (c.user.gold and c.user.pref_hide_ads))
        try_show_promo = ((c.user_is_loggedin and random.random() > 0.5) or
                          not c.user_is_loggedin)

        if can_show_promo and try_show_promo:
            keywords = promote.keywords_from_context(c.user, c.site)
            if keywords:
                show_promo = True

        def organic_keep_fn(item):
            base_keep_fn = super(ListingWithPromos, self).keep_fn()
            would_keep = base_keep_fn(item)
            return would_keep and item.fresh

        random.shuffle(organic_fullnames)
        organic_fullnames = organic_fullnames[:10]
        b = IDBuilder(organic_fullnames,
                      wrap=self.builder_wrapper,
                      keep_fn=organic_keep_fn,
                      skip=True)
        organic_links = b.get_items()[0]

        has_subscribed = c.user.has_subscribed
        interestbar_prob = g.live_config['spotlight_interest_sub_p'
                                         if has_subscribed else
                                         'spotlight_interest_nosub_p']
        interestbar = InterestBar(has_subscribed)

        s = SpotlightListing(organic_links=organic_links,
                             interestbar=interestbar,
                             interestbar_prob=interestbar_prob,
                             show_promo=show_promo,
                             keywords=keywords,
                             max_num = self.listing_obj.max_num,
                             max_score = self.listing_obj.max_score).listing()
        return s

    def content(self):
        # only send a spotlight listing for HTML rendering
        if c.render_style == "html":
            spotlight = None
            show_sponsors = not c.user.pref_hide_ads or not c.user.gold
            show_organic = self.show_organic and c.user.pref_organic
            on_frontpage = isinstance(c.site, DefaultVault)
            requested_ad = request.GET.get('ad')

            if on_frontpage:
                self.extra_page_classes = \
                    self.extra_page_classes + ['front-page']

            if requested_ad:
                spotlight = self.make_requested_ad(requested_ad)
            elif on_frontpage and show_organic:
                spotlight = self.make_spotlight()
            elif show_sponsors:
                spotlight = self.make_single_ad()

            self.spotlight = spotlight

            if spotlight:
                return PaneStack([spotlight, self.listing_obj],
                                 css_class='spacer')
        return self.listing_obj


class HotController(ListingWithPromos):
    where = 'hot'
    extra_page_classes = ListingController.extra_page_classes + ['hot-page']
    show_chooser = True
    next_suggestions_cls = ListingSuggestions
    show_organic = True

    def query(self):

        if isinstance(c.site, DefaultVault):
            vault_ids = Vault.user_vaults(c.user)
            return normalized_hot(vault_ids)
        elif isinstance(c.site, MultiVault):
            return normalized_hot(c.site.kept_vault_ids, obey_age_limit=False,
                                  ageweight=c.site.ageweight)
        elif isinstance(c.site, AllSR):
            # one ranking for every vault, with runs of one vault spread out
            return all_hot(c.site)
        else:
            sticky_fullnames = c.site.sticky_fullnames
            if sticky_fullnames:
                # make a copy of the list so we're not inadvertently modifying
                # the vault's list of sticky fullnames
                link_list = sticky_fullnames[:]
                
                wrapped = wrap_links(link_list,
                                     wrapper=self.builder_wrapper,
                                     keep_fn=self.keep_fn(),
                                     skip=True)
                # add all other items and decrement count if sticky is visible
                if wrapped.things:
                    link_list += [l for l in c.site.get_links('hot', 'all')
                                    if l not in sticky_fullnames]
                    if not self.after:
                        self.count -= len(sticky_fullnames)
                        self.num += len(sticky_fullnames)
                    return link_list
            
            # no sticky or sticky hidden
            return c.site.get_links('hot', 'all')

    @classmethod
    def trending_info(cls):
        if not c.user.pref_show_trending:
            return None

        trending_data = trending.get_trending_vaults()

        if not trending_data:
            return None

        link = Link._byID(trending_data['link_id'], data=True, stale=True)
        return {
            'Vault_names': trending_data['Vault_names'],
            'comment_url': trending_data['permalink'],
            'comment_count': link.num_comments,
        }

    def content(self):
        content = super().content()

        if c.render_style == "html":
            stack = None

            hot_hook = hooks.get_hook("hot.get_content")
            hot_pane = hot_hook.call_until_return(controller=self)

            if hot_pane:
                stack = [
                    self.spotlight,
                    hot_pane,
                    self.listing_obj
                ]
            elif isinstance(c.site, DefaultVault) and not self.listing_obj.prev:
                trending_info = self.trending_info()
                if trending_info:
                    stack = [
                        self.spotlight,
                        TrendingVaultsBar(**trending_info),
                        self.listing_obj,
                    ]

            if stack:
                return PaneStack([_f for _f in stack if _f], css_class='spacer')

        return content

    def title(self):
        return c.site.title

    def default_sort_redirect(self):
        """Where the listing's own address goes when its default sort
        isn't hot (r2.lib.default_sort); None to show hot here."""
        if c.render_style != "html" or c.extension:
            return None
        # /hot itself stays hot (but a multi can be named "hot")
        path = request.path.rstrip("/")
        if (path.endswith("/hot") and
                path != getattr(c.site, "path", "").rstrip("/")):
            return None
        user = c.user if c.user_is_loggedin else None
        sort = default_sort.for_listing(c.site, user)
        if sort == default_sort.DEFAULT:
            return None
        return default_sort.redirect_path(request.fullpath, sort)

    @require_oauth2_scope("read")
    @listing_api_doc(uri='/hot', uses_site=True)
    def GET_listing(self, **env):
        where = self.default_sort_redirect()
        if where:
            return self.redirect(where)
        self.infotext = request.GET.get('deactivated') and strings.user_deactivated
        return ListingController.GET_listing(self, **env)

class NewController(ListingWithPromos):
    where = 'new'
    title_text = _('newest submissions')
    extra_page_classes = ListingController.extra_page_classes + ['new-page']
    show_chooser = True
    next_suggestions_cls = ListingSuggestions

    def keep_fn(self):
        def keep(item):
            if item.promoted is not None:
                return False
            else:
                return item.keep_item(item)
        return keep

    def query(self):
        return c.site.get_links('new', 'all')

    @csrf_exempt
    def POST_listing(self, **env):
        # Redirect to GET mode in case of any legacy requests
        return self.redirect(request.fullpath)

    @require_oauth2_scope("read")
    @listing_api_doc(uri='/new', uses_site=True)
    def GET_listing(self, **env):
        return ListingController.GET_listing(self, **env)

class RisingController(NewController):
    where = 'rising'
    title_text = _('rising submissions')
    extra_page_classes = ListingController.extra_page_classes + ['rising-page']

    def query(self):
        if isinstance(c.site, DefaultVault):
            vault_ids = Vault.user_vaults(c.user)
            return normalized_rising(vault_ids)
        elif isinstance(c.site, MultiVault):
            return normalized_rising(c.site.kept_vault_ids)

        return get_rising(c.site)

class BrowseController(ListingWithPromos):
    where = 'browse'
    show_chooser = True
    next_suggestions_cls = ListingSuggestions

    def keep_fn(self):
        """For merged time-listings, don't show items that are too old
           (this can happen when mr_top hasn't run in a while)"""
        if self.time != 'all' and c.default_vault:
            oldest = timeago('1 {}'.format(str(self.time)))
            def keep(item):
                if isinstance(c.site, AllSR):
                    if not item.vault.discoverable:
                        return False
                return item._date > oldest and item.keep_item(item)
            return keep
        else:
            return ListingController.keep_fn(self)

    @property
    def menus(self):
        return [ControversyTimeMenu(default = self.time)]

    def query(self):
        return c.site.get_links(self.sort, self.time)

    @csrf_exempt
    @validate(t = VMenu('sort', ControversyTimeMenu))
    def POST_listing(self, sort, t, **env):
        # VMenu validator will save the value of time before we reach this
        # point. Now just redirect to GET mode.
        return self.redirect(
            request.fullpath + query_string(dict(sort=sort, t=t)))

    @require_oauth2_scope("read")
    @validate(t = VMenu('sort', ControversyTimeMenu))
    @listing_api_doc(uri='/{sort}', uri_variants=['/top', '/controversial'],
                     uses_site=True)
    def GET_listing(self, sort, t, **env):
        self.sort = sort
        if sort == 'top':
            self.title_text = _('top scoring links')
            self.extra_page_classes = \
                self.extra_page_classes + ['top-page']
        elif sort == 'controversial':
            self.title_text = _('most controversial links')
            self.extra_page_classes = \
                self.extra_page_classes + ['controversial-page']
        else:
            # 'sort' is forced to top/controversial by routing.py,
            # but in case something has gone wrong...
            abort(404)
        self.time = t
        return ListingController.GET_listing(self, **env)


class AdsController(VaultListingController):
    where = 'ads'
    builder_cls = CampaignBuilder
    title_text = _('promoted links')

    @property
    def infotext(self):
        infotext = _("want to advertise? [click here!](%(link)s)")
        if c.user.pref_show_promote or c.user_is_sponsor:
            return infotext % {'link': '/promoted'}
        else:
            return infotext % {'link': '/help/advertising'}

    def keep_fn(self):
        def keep(item):
            if item._fullname in self.promos:
                return False
            if item.promoted and not item._deleted:
                self.promos.add(item._fullname)
                return True
            return False
        return keep

    def query(self):
        try:
            return c.site.get_live_promos()
        except NotImplementedError:
            self.abort404()

    def listing(self):
        listing = ListingController.listing(self)
        return listing

    def GET_listing(self, *a, **kw):
        self.promos = set()
        if not c.site.allow_ads:
            self.abort404()
        return VaultListingController.GET_listing(self, *a, **kw)


class RandomrisingController(ListingWithPromos):
    where = 'randomrising'
    title_text = _('you\'re really bored now, eh?')
    next_suggestions_cls = ListingSuggestions

    def query(self):
        links = get_rising(c.site)

        if not links:
            # just pull from the new page if the rising page isn't
            # populated for some reason
            links = c.site.get_links('new', 'all')
            if isinstance(links, Query):
                links._limit = 200
                links = [x._fullname for x in links]

        links = list(links)
        random.shuffle(links)

        return links

class ByIDController(ListingController):
    title_text = _('API')
    skip = False

    def query(self):
        return self.names

    @require_oauth2_scope("read")
    @validate(links=VByName("names", thing_cls=Link,
                            ignore_missing=True, multiple=True))
    @api_doc(api_section.listings, uri='/by_id/{names}')
    def GET_listing(self, links, **env):
        """Get a listing of links by fullname.

        `names` is a list of fullnames for links separated by commas or spaces.

        """
        if not links:
            return self.abort404()
        self.names = [l._fullname for l in links]
        return ListingController.GET_listing(self, **env)


class UserController(ListingController):
    render_cls = ProfilePage
    show_nums = False
    skip = True

    @property
    def menus(self):
        res = []
        if (self.where in ('overview', 'submitted', 'comments')):
            res.append(ProfileSortMenu(default = self.sort))
            if self.sort not in ("hot", "new"):
                if self.where == "comments":
                    res.append(CommentsTimeMenu(default = self.time))
                elif self.where == "overview":
                    res.append(ProfileOverviewTimeMenu(default = self.time))
                else:
                    res.append(TimeMenu(default = self.time))
        if self.where == 'saved' and c.user.gold:
            vaultnames = LinkSavesByVault.get_saved_Vaults(self.vuser)
            vaultnames += CommentSavesByVault.get_saved_Vaults(self.vuser)
            vaults = Vault._by_name(set(vaultnames), stale=True)
            vaultnames = [name for name, vault in vaults.items()
                            if vault.can_view(c.user)]
            vaultnames = sorted(set(vaultnames), key=lambda name: name.lower())
            if len(vaultnames) > 1:
                vault_buttons = [QueryButton(_('all'), None, query_param='vault',
                                        css_class='primary')]
                for vaultname in vaultnames:
                    vault_buttons.append(QueryButton(vaultname, vaultname, query_param='vault'))
                base_path = '/user/%s/saved' % self.vuser.name
                if self.savedcategory:
                    base_path += '/%s' % urllib.parse.quote(self.savedcategory)
                vault_menu = NavMenu(vault_buttons, base_path=base_path,
                                  title=_('filter by vault'),
                                  type='lightdrop')
                res.append(vault_menu)
            categories = LinkSavesByCategory.get_saved_categories(self.vuser)
            categories += CommentSavesByCategory.get_saved_categories(self.vuser)
            categories = sorted(set(categories))
            if len(categories) >= 1:
                cat_buttons = [NavButton(_('all'), '/', css_class='primary')]
                for cat in categories:
                    cat_buttons.append(NavButton(cat,
                                                 urllib.parse.quote(cat),
                                                 use_params=True))
                base_path = '/user/%s/saved/' % self.vuser.name
                cat_menu = NavMenu(cat_buttons, base_path=base_path,
                                   title=_('filter by category'),
                                   type='lightdrop')
                res.append(cat_menu)
        elif (self.where == 'gilded' and
                (c.user == self.vuser or c.user_is_admin)):
            path = '/user/%s/gilded/' % self.vuser.name
            buttons = [NavButton(_("gildings received"), dest='/'),
                       NavButton(_("gildings given"), dest='/given')]
            res.append(NavMenu(buttons, base_path=path, type='flatlist'))

        return res

    def title(self):
        titles = {'overview': _("overview for %(user)s"),
                  'comments': _("comments by %(user)s"),
                  'submitted': _("submitted by %(user)s"),
                  'gilded': _("gilded by %(user)s"),
                  'upvoted': _("upvoted by %(user)s"),
                  'downvoted': _("downvoted by %(user)s"),
                  'saved': _("saved by %(user)s"),
                  'hidden': _("hidden by %(user)s"),
                  'promoted': _("promoted by %(user)s")}
        if self.where == 'gilded' and self.show == 'given':
            return _("gildings given by %(user)s") % {'user': self.vuser.name}

        title = titles.get(self.where, _('profile for %(user)s')) \
            % dict(user = self.vuser.name, site = c.site.name)
        return title

    def keep_fn(self):
        def keep(item):
            if self.where == 'promoted':
                return bool(getattr(item, "promoted", None))

            if item._deleted and not c.user_is_admin:
                return False

            if c.user == self.vuser:
                if not item.likes and self.where == 'upvoted':
                    g.stats.simple_event("vote.missing_votes_by_account")
                    return False
                if item.likes is not False and self.where == 'downvoted':
                    g.stats.simple_event("vote.missing_votes_by_account")
                    return False
                if self.where == 'saved' and not item.saved:
                    return False

            if (self.time != 'all' and
                item._date <= utils.timeago('1 %s' % str(self.time))):
                return False

            if self.where == 'gilded' and item.gildings <= 0:
                return False

            if self.where == 'deleted' and not item._deleted:
                return False

            is_promoted = getattr(item, "promoted", None) is not None
            if self.where != 'saved' and is_promoted:
                return False

            return True
        return keep

    def query(self):
        q = None
        if self.where == 'overview':
            q = queries.get_overview(self.vuser, self.sort, self.time)

        elif self.where == 'comments':
            q = queries.get_comments(self.vuser, self.sort, self.time)

        elif self.where == 'submitted':
            q = queries.get_submitted(self.vuser, self.sort, self.time)

        elif self.where == 'gilded':
            if self.show == 'given':
                q = queries.get_user_gildings(self.vuser)
            else:
                q = queries.get_gilded_user(self.vuser)

        elif self.where in ('upvoted', 'downvoted'):
            if self.where == 'upvoted':
                q = queries.get_liked(self.vuser)
            else:
                q = queries.get_disliked(self.vuser)

        elif self.where == 'hidden':
            q = queries.get_hidden(self.vuser)

        elif self.where == 'saved':
            if not self.savedcategory and c.user.gold:
                self.builder_cls = SavedBuilder
            vault_id = self.savedsr._id if self.savedsr else None
            q = queries.get_saved(self.vuser, vault_id,
                                  category=self.savedcategory)
        elif self.where == 'actions':
            if not votes_visible(self.vuser):
                q = queries.get_overview(self.vuser, self.sort, self.time)
            else:
                q = queries.get_user_actions(self.vuser, 'new', 'all')
                self.builder_cls = ActionBuilder

        elif c.user_is_sponsor and self.where == 'promoted':
            q = queries.get_promoted_links(self.vuser._id)

        if q is None:
            return self.abort404()

        return q

    @require_oauth2_scope("history")
    @validate(vuser = VExistingUname('username', allow_deleted=True),
              sort = VMenu('sort', ProfileSortMenu, remember = False),
              time = VMenu('t', TimeMenu, remember = False),
              show=VOneOf('show', ('given',)))
    @listing_api_doc(section=api_section.users, uri='/user/{username}/{where}',
                     uri_variants=['/user/{username}/' + where for where in [
                                       'overview', 'submitted', 'comments',
                                       'upvoted', 'downvoted', 'hidden',
                                       'saved', 'gilded']])
    def GET_listing(self, where, vuser, sort, time, show, **env):
        # the validator will ensure that vuser is a valid account
        from pylons import app_globals as g
        try:
            g.log.info("User listing request: where=%s, username_param=%r, vuser=%r", where, env.get('username'), vuser and getattr(vuser, 'name', None))
            # Extra diagnostics: log request path and routing dicts so we can
            # see how Routes forwarded parameters into the controller.
            try:
                g.log.info("Request path: %s", request.path)
            except Exception:
                pass
            try:
                g.log.info("wsgiorg.routing_args: %r", request.environ.get('wsgiorg.routing_args'))
            except Exception:
                pass
            try:
                g.log.info("pylons.routes_dict: %r", request.environ.get('pylons.routes_dict'))
            except Exception:
                pass
        except Exception:
            pass
        if not vuser:
            # Validator didn't resolve vuser. Try to recover by looking up
            # the username from the routing dicts in request.environ.
            try:
                routes_dict = request.environ.get('pylons.routes_dict') or {}
            except Exception:
                routes_dict = {}

            username = env.get('username') if env and env.get('username') else routes_dict.get('username')
            if username:
                try:
                    from r2.lib.validator.validator import chkuser
                    uname = chkuser(username)
                    if uname:
                        try:
                            acct = Account._by_name(uname)
                            vuser = acct
                            g.log.info("User listing: fallback resolved vuser=%r from username=%r", getattr(vuser, 'name', None), username)
                        except Exception:
                            g.log.info("User listing: fallback failed to find account for username=%r", username)
                    else:
                        g.log.info("User listing: fallback username %r failed chkuser normalization", username)
                except Exception:
                    g.log.exception("User listing: exception while attempting fallback vuser resolution")

            if not vuser:
                g.log.info("User listing: vuser resolved to None, aborting 404 for where=%s username=%r", where, env.get('username'))
                return self.abort404()

        if (vuser.in_timeout and
                vuser != c.user and
                not c.user_is_admin and
                not vuser.timeout_expiration):
            errpage = InterstitialPage(
                _("suspended"),
                content=BannedUserInterstitial(),
            )
            request.environ['usable_error_content'] = errpage.render()
            return self.abort403()

        if (c.user_is_loggedin and
                not c.user_is_admin and
                vuser._id in c.user.enemies):
            errpage = InterstitialPage(
                _("blocked"),
                content=UserBlockedInterstitial(),
            )
            request.environ['usable_error_content'] = errpage.render()
            return self.abort403()

        # continue supporting /liked and /disliked paths for API clients
        # but 301 redirect non-API users to the new location
        changed_wheres = {"liked": "upvoted", "disliked": "downvoted"}
        new_where = changed_wheres.get(where)
        if new_where:
            where = new_where
            if not is_api():
                path = "/".join(("/user", vuser.name, where))
                query_string = request.environ.get('QUERY_STRING')
                if query_string:
                    path += "?" + query_string
                return self.redirect(path, code=301)
        
        self.where = where
        self.sort = sort
        self.time = time
        self.show = show

        # only allow admins to view deleted users
        if vuser._deleted and not c.user_is_admin:
            errpage = InterstitialPage(
                _("deleted"),
                content=DeletedUserInterstitial(),
            )
            request.environ['usable_error_content'] = errpage.render()
            return self.abort404()

        if c.user_is_admin:
            c.referrer_policy = "always"

        if self.sort in ('hot', 'new'):
            self.time = 'all'

        # hide spammers profile pages
        if vuser._spam and not vuser.banned_profile_visible:
            if (not c.user_is_loggedin or
                    not (c.user._id == vuser._id or
                         c.user_is_admin or
                         c.user_is_sponsor and where == "promoted")):
                return self.abort404()

        if where in ('upvoted', 'downvoted') and not votes_visible(vuser):
            return self.abort403()

        if ((where in ('saved', 'hidden') or
                (where == 'gilded' and show == 'given')) and
                not (c.user_is_loggedin and c.user._id == vuser._id) and
                not c.user_is_admin):
            return self.abort403()

        if where == 'saved':
            self.show_chooser = True
            category = VSavedCategory('category').run(env.get('category'))
            vaultname = request.GET.get('vault')
            if vaultname and c.user.gold:
                try:
                    vault = Vault._by_name(vaultname)
                except NotFound:
                    vault = None
            else:
                vault = None
            if category and not c.user.gold:
                category = None
            self.savedsr = vault
            self.savedcategory = category

        self.vuser = vuser
        # Ensure the outer ListingController receives the resolved vuser
        try:
            if env is not None and isinstance(env, dict):
                env['vuser'] = vuser
        except Exception:
            pass

        c.profilepage = True
        self.suppress_reply_buttons = True

        if vuser.pref_hide_from_robots:
            self.robots = 'noindex,nofollow'
        elif index_rules.is_feed_bot(vuser):
            # a feed bot's profile is its feeds' posts, which aren't
            # indexed until someone comments (r2.lib.index_rules)
            self.robots = 'noindex'

        return ListingController.GET_listing(self, **env)

    def canonical_link(self):
        """The profile page without its sort and time (?sort=top&t=week):
        each of those is the same page to a search engine."""
        path = "/user/%s/" % self.vuser.name
        if self.where != "overview":
            path += "%s/" % self.where
        return add_vault(path, vault_path=False, force_https=True)

    @property
    def render_params(self):
        render_params = {'user': self.vuser}

        # event target for screenviews
        event_target = {
            'target_type': 'account',
            'target_fullname': self.vuser._fullname,
            'target_id': self.vuser._id,
            'target_name': self.vuser.name,
            'target_sort': self.sort,
            'target_filter_time': self.time,
        }
        if self.after:
            event_target['target_count'] = self.count
            if self.reverse:
                event_target['target_before'] = self.after._fullname
            else:
                event_target['target_after'] = self.after._fullname
        render_params['extra_js_config'] = {'event_target': event_target}
        render_params['canonical_link'] = self.canonical_link()

        return render_params

    @require_oauth2_scope("read")
    @validate(vuser = VExistingUname('username'))
    @api_doc(section=api_section.users, uri='/user/{username}/about')
    def GET_about(self, vuser):
        """Return information about the user, including karma and gold status."""
        if (not is_api() or
                not vuser or
                (vuser._spam and vuser != c.user)):
            return self.abort404()
        return Tippr(content = Wrapped(vuser)).render()

    def GET_saved_redirect(self):
        if not c.user_is_loggedin:
            abort(404)

        dest = "/".join(("/user", c.user.name, "saved"))
        extension = request.environ.get('extension')
        if extension:
            dest = ".".join((dest, extension))
        query_string = request.environ.get('QUERY_STRING')
        if query_string:
            dest += "?" + query_string
        return self.redirect(dest)

    @validate(VUser())
    def GET_rel_user_redirect(self, rest=""):
        url = "/user/{}/{}".format(c.user.name, rest)
        if request.query_string:
            url += "?" + request.query_string
        return self.redirect(url, code=302)

    @validate(
        user=VAccountByName('username'),
    )
    def GET_trophies(self, user):
        """Return a list of trophies for the a given user."""
        if not is_api():
            return self.abort404()
        return self.api_wrapper(get_usertrophies(user))


class MessageController(ListingController):
    show_nums = False
    render_cls = MessagePage
    allow_stylesheets = False
    # note: this intentionally replaces the listing-page class which doesn't
    # conceptually fit for styling these pages.
    extra_page_classes = ['messages-page']

    @property
    def show_sidebar(self):
        if c.default_vault and not isinstance(c.site, (ModSR, MultiVault)):
            return False

        return self.where in ("moderator", "multi")

    @property
    def menus(self):
        if c.default_vault and self.where in ('inbox', 'messages', 'comments',
                          'selfreply', 'unread', 'mentions'):
            buttons = [NavButton(_("all"), "inbox"),
                       NavButton(_("unread"), "unread"),
                       NavButton(plurals.messages, "messages"),
                       NavButton(_("comment replies"), 'comments'),
                       NavButton(_("post replies"), 'selfreply'),
                       NavButton(_("username mentions"), "mentions"),
            ]

            return [NavMenu(buttons, base_path = '/message/',
                            default = 'inbox', type = "flatlist")]
        elif not c.default_vault or self.where in ('moderator', 'multi'):
            buttons = (NavButton(_("all"), "inbox"),
                       NavButton(_("unread"), "unread"))
            return [NavMenu(buttons, base_path = '/message/moderator/',
                            default = 'inbox', type = "flatlist")]
        return []


    def title(self):
        return _('messages') + ': ' + _(self.where)

    def keep_fn(self):
        def keep(item):
            wouldkeep = True
            # TODO: Consider a flag to disable this (and see above plus builder.py)
            if item._deleted and not c.user_is_admin:
                return False
            if (item._spam and
                    item.author_id != c.user._id and
                    not c.user_is_admin):
                return False

            if self.where == 'unread' or self.subwhere == 'unread':
                # don't show user their own unread stuff
                if item.author_id == c.user._id:
                    wouldkeep = False
                else:
                    wouldkeep = item.new
            elif item.is_mention:
                wouldkeep = (
                    c.user.name.lower() in extract_user_mentions(item.body)
                )

            if c.user_is_admin:
                return wouldkeep

            if (hasattr(item, "vault") and
                    item.vault.is_moderator(c.user)):
                return wouldkeep

            if item.author_id in c.user.enemies:
                return False

            # do not show messages which were deleted on recipient
            if (isinstance(item, Message) and
                    item.to_id == c.user._id and item.del_on_recipient):
                return False

            if item.author_id == c.user._id:
                return wouldkeep

            return wouldkeep and item.keep_item(item)
        return keep

    @staticmethod
    def builder_wrapper(thing):
        if isinstance(thing, Comment):
            f = thing._fullname
            w = Wrapped(thing)
            w.render_class = Message
            w.to_id = c.user._id
            w.was_comment = True
            w._fullname = f
        else:
            w = ListingController.builder_wrapper(thing)

        return w

    def builder(self):
        if (self.where == 'messages' or
            (self.where in ("moderator", "multi") and self.subwhere != "unread")):
            root = c.user
            message_cls = UserMessageBuilder

            if self.where == "multi":
                root = c.site
                message_cls = MultivaultMessageBuilder
            elif not c.default_vault:
                root = c.site
                message_cls = VaultMessageBuilder
            elif self.where == 'moderator' and self.subwhere != 'unread':
                message_cls = ModeratorMessageBuilder
            elif self.message and self.message.vault_id:
                vault = self.message.vault_slow
                if vault.is_moderator_with_perms(c.user, 'mail'):
                    # this is a moderator message and the user is a moderator.
                    # use the ModeratorMessageBuilder because not all messages
                    # will be in the user's mailbox
                    message_cls = ModeratorMessageBuilder

            parent = None
            skip = False
            if self.message:
                if self.message.first_message:
                    parent = Message._byID(self.message.first_message,
                                           data=True)
                else:
                    parent = self.message
            elif c.user.pref_threaded_messages:
                skip = (c.render_style == "html")

            if (message_cls is UserMessageBuilder and parent and parent.vault_id
                and not parent.from_vault):
                # Make sure we use the vault message builder for modmail,
                # because the per-user cache will be wrong if more than two
                # parties are involved in the thread.
                root = Vault._byID(parent.vault_id)
                message_cls = VaultMessageBuilder

            enable_threaded = (
                (self.where == "moderator" or
                    parent and parent.vault_id) and
                c.user.pref_threaded_modmail and
                c.render_style == "html"
            )

            return message_cls(
                root,
                wrap=self.builder_wrapper,
                parent=parent,
                skip=skip,
                num=self.num,
                after=self.after,
                keep_fn=self.keep_fn(),
                reverse=self.reverse,
                threaded=enable_threaded,
            )
        return ListingController.builder(self)

    def _verify_inbox_count(self, kept_msgs):
        """If a user has experienced drift in their inbox counts, correct it.

        A small percentage (~0.2%) of users are seeing drift in their inbox
        counts (presumably because _incr is experiencing rare failures). If the
        user has no unread messages in their inbox currently, this will repair
        that drift and log it. Yes, this is a hack.
        """
        if g.disallow_db_writes:
            return

        if not len(kept_msgs) and c.user.inbox_count != 0:
            g.log.info(
                "Fixing inbox drift for %r. Kept msgs: %d. Inbox_count: %d.",
                c.user,
                len(kept_msgs),
                c.user.inbox_count,
            )
            g.stats.simple_event("inbox_counts.drift_fix")
            c.user._incr('inbox_count', -c.user.inbox_count)

    def listing(self):
        if not c.default_vault:
            target = c.site if not isinstance(c.site, FakeVault) else None
            VNotInTimeout().run(action_name="pageview",
                details_text="modmail", target=target)
        if (self.where == 'messages' and
            (c.user.pref_threaded_messages or self.message)):
            return Listing(self.builder_obj).listing()
        pane = ListingController.listing(self)

        # Indicate that the comment tree wasn't built for comments
        for i in pane.things:
            if i.was_comment:
                i.child = None

        if self.where == 'unread':
            self._verify_inbox_count(pane.things)

        return pane

    def query(self):
        if self.where == 'messages':
            q = queries.get_inbox_messages(c.user)
        elif self.where == 'comments':
            q = queries.get_inbox_comments(c.user)
        elif self.where == 'selfreply':
            q = queries.get_inbox_selfreply(c.user)
        elif self.where == 'mentions':
            q = queries.get_inbox_comment_mentions(c.user)
        elif self.where == 'inbox':
            q = queries.get_inbox(c.user)
        elif self.where == 'unread':
            q = queries.get_unread_inbox(c.user)
        elif self.where == 'sent':
            q = queries.get_sent(c.user)
        elif self.where == 'multi' and self.subwhere == 'unread':
            q = queries.get_unread_Vault_messages_multi(c.site.kept_vault_ids)
        elif self.where == 'moderator' and self.subwhere == 'unread':
            if c.default_vault:
                vault_ids = Vault.reverse_moderator_ids(c.user)
                vaults = [vault for vault in Vault._byID(vault_ids, data=False,
                                                    return_dict=False)
                       if vault.is_moderator_with_perms(c.user, 'mail')]
                q = queries.get_unread_Vault_messages_multi(vaults)
            else:
                q = queries.get_unread_Vault_messages(c.site)
        elif self.where in ('moderator', 'multi'):
            if c.have_mod_messages and self.mark != 'false':
                c.have_mod_messages = False
                c.user.modmsgtime = False
                c.user._commit()
            # the query is handled by the builder on the moderator page
            return
        else:
            return self.abort404()
        if self.where != 'sent':
            #reset the inbox
            if c.have_messages and c.user.pref_mark_messages_read and self.mark != 'false':
                c.have_messages = False

        return q

    @property
    def render_params(self):
        render_params = {'source': self.source}

        # event target for screenviews
        event_target = {}
        if self.message:
            event_target['target_type'] = 'message'
            event_target['target_fullname'] = self.message._fullname
            event_target['target_id'] = self.message._id
        if self.after:
            event_target['target_count'] = self.count
            if self.reverse:
                event_target['target_before'] = self.after._fullname
            else:
                event_target['target_after'] = self.after._fullname
        render_params['extra_js_config'] = {'event_target': event_target}

        return render_params

    @require_oauth2_scope("privatemessages")
    @validate(VUser(),
              message = VMessageID('mid'),
              mark = VOneOf('mark',('true','false')))
    @listing_api_doc(section=api_section.messages,
                     uri='/message/{where}',
                     uri_variants=['/message/inbox', '/message/unread', '/message/sent'])
    def GET_listing(self, where, mark, message, subwhere = None, **env):
        if not (c.default_vault
                or c.site.is_moderator_with_perms(c.user, 'mail')
                or c.user_is_admin):
            abort(403, "forbidden")
        if isinstance(c.site, MultiVault):
            if not (c.user_is_admin or c.site.is_moderator(c.user)):
                self.abort403()
            self.where = "multi"
        elif isinstance(c.site, ModSR) or not c.default_vault:
            self.where = "moderator"
        else:
            self.where = where

        # don't allow access to modmail when user is in timeout
        if self.where == "moderator":
            VNotInTimeout().run(action_name="pageview", details_text="modmail",
                target=message)

        self.subwhere = subwhere
        self.message = message
        if mark is not None:
            self.mark = mark
        elif self.message:
            self.mark = "false"
        elif is_api():
            self.mark = 'false'
        elif c.render_style and c.render_style == "xml":
            self.mark = 'false'
        else:
            self.mark = 'true'
        if c.user_is_admin:
            c.referrer_policy = "always"
        if self.where == 'unread':
            self.next_suggestions_cls = UnreadMessagesSuggestions

        if self.message:
            self.source = "permalink"
        elif self.where in {"moderator", "multi"}:
            self.source = "modmail"
        else:
            self.source = "usermail"

        return ListingController.GET_listing(self, **env)

    @validate(
        VUser(),
        to=nop('to'),
        subject=nop('subject'),
        message=nop('message'),
    )
    def GET_compose(self, to, subject, message):
        mod_vaults = []
        Vault_message = False
        only_as_Vault = False
        self.where = "compose"

        if isinstance(c.site, MultiVault):
            mod_vaults = c.site.vaults_with_perms(c.user, "mail")
            if not mod_vaults:
                abort(403)
            Vault_message = True
        elif not isinstance(c.site, FakeVault):
            if not c.site.is_moderator_with_perms(c.user, "mail"):
                abort(403)
            mod_vaults = [c.site]
            Vault_message = True
            only_as_Vault = True
        elif c.user.is_moderator_somewhere:
            mod_vaults = Mod.vaults_with_perms(c.user, "mail")
            Vault_message = bool(mod_vaults)

        captcha = Captcha() if c.user.needs_captcha() else None

        if Vault_message:
            content = ModeratorMessageCompose(
                mod_vaults,
                only_as_Vault=only_as_Vault,
                to=to,
                subject=subject,
                captcha=captcha,
                message=message,
                restrict_recipient=c.user.in_timeout)
        else:
            content = MessageCompose(
                to=to,
                subject=subject,
                captcha=captcha,
                message=message,
                restrict_recipient=c.user.in_timeout)

        return MessagePage(
            content=content,
            title=self.title(),
            page_classes=self.extra_page_classes + ['compose-page'],
        ).render()


class VaultsController(ListingController):
    render_cls = VaultsPage
    extra_page_classes = ListingController.extra_page_classes + ['vaults-page']

    def title(self):
        return _('vaults')

    def keep_fn(self):
        base_keep_fn = ListingController.keep_fn(self)
        # the site's working vaults (the front page's own, promotions,
        # beta, the admins' ...) aren't communities to browse
        hidden = set(Vault.not_random_vault_ids())
        promo_id = Vault.get_promote_vault_id()
        if promo_id:
            hidden.add(promo_id)
        def keep(item):
            if item._id in hidden and self.where != 'banned':
                return False
            if self.where == 'featured':
                if item.type not in ('public', 'restricted'):
                    return False
                if not item.discoverable:
                    return False
            return base_keep_fn(item) and (c.over18 or not item.over_18)
        return keep

    def query(self):
        if self.where == 'banned' and c.user_is_admin:
            vaults = Vault._query(Vault.c._spam == True,
                                       sort = desc('_date'),
                                       write_cache = True,
                                       read_cache = True,
                                       cache_time = 5 * 60,
                                       stale = True)
        else:
            vaults = None
            if self.where == 'new':
                vaults = Vault._query( write_cache = True,
                                            read_cache = True,
                                            cache_time = 5 * 60,
                                            stale = True)
                vaults._sort = desc('_date')
            elif self.where == 'employee':
                if c.user_is_loggedin and c.user.employee:
                    vaults = Vault._query(
                        Vault.c.type=='employees_only',
                        write_cache=True,
                        read_cache=True,
                        cache_time=5 * 60,
                        stale=True,
                    )
                    vaults._sort = desc('_downs')
                else:
                    abort(404)
            elif self.where == 'quarantine':
                if c.user_is_admin:
                    vaults = Vault._query(
                        Vault.c.quarantine==True,
                        write_cache=True,
                        read_cache=True,
                        cache_time=5 * 60,
                        stale=True,
                    )
                    vaults._sort = desc('_downs')
                else:
                    abort(404)
            elif self.where == 'gold':
                vaults = Vault._query(
                    Vault.c.type=='gold_only',
                    write_cache=True,
                    read_cache=True,
                    cache_time=5 * 60,
                    stale=True,
                )
                vaults._sort = desc('_downs')
            elif self.where == 'default':
                return [
                    vault._fullname
                    for vault in Vault.default_vaults(ids=False)
                ]
            elif self.where == 'featured':
                return [
                    vault._fullname
                    for vault in Vault.featured_vaults()
                ]
            else:
                vaults = Vault._query( write_cache = True,
                                            read_cache = True,
                                            cache_time = 60 * 60,
                                            stale = True)
                vaults._sort = desc('_downs')

        # /v/promos and the other working vaults are left out in keep_fn
        return vaults

    @property
    def render_params(self):
        render_params = {}

        if self.where == 'popular':
            render_params['show_interestbar'] = True

        # event target for screenviews (/vaults)
        event_target = {
            'target_sort': self.where,
        }
        if self.after:
            event_target['target_count'] = self.count
            if self.reverse:
                event_target['target_before'] = self.after._fullname
            else:
                event_target['target_after'] = self.after._fullname
        render_params['extra_js_config'] = {'event_target': event_target}

        return render_params

    @require_oauth2_scope("read")
    @listing_api_doc(section=api_section.vaults,
                     uri='/vaults/{where}',
                     uri_variants=[
                         '/vaults/popular',
                         '/vaults/new',
                         '/vaults/gold',
                         '/vaults/default',
                     ])
    def GET_listing(self, where='popular', **env):
        """Get all vaults.

        The `where` parameter chooses the order in which the vaults are
        displayed.  `popular` sorts on the activity of the vault and the
        position of the vaults can shift around. `new` sorts the vaults
        based on their creation date, newest first.

        """
        self.where = where
        return ListingController.GET_listing(self, **env)

class MyvaultsController(ListingController):
    render_cls = MyVaultsPage
    extra_page_classes = ListingController.extra_page_classes + ['vaults-page']

    @property
    def menus(self):
        buttons = (NavButton(plurals.subscriber,  'subscriber'),
                    NavButton(getattr(plurals, "approved submitter"), 'contributor'),
                    NavButton(plurals.moderator,   'moderator'))

        return [NavMenu(buttons, base_path = '/vaults/mine/',
                        default = 'subscriber', type = "flatlist")]

    def title(self):
        return _('vaults: ') + self.where

    def builder_wrapper(self, thing):
        w = ListingController.builder_wrapper(thing)
        if self.where == 'moderator':
            is_moderator = thing.is_moderator(c.user)
            if is_moderator:
                w.mod_permissions = is_moderator.get_permissions()
        return w

    def query(self):
        if self.where == 'moderator' and not c.user.is_moderator_somewhere:
            return []

        if self.where == "subscriber":
            if not c.user.has_subscribed:
                # never chosen any: their front page is the defaults, so
                # that's what they're subscribed to (the first subscribe or
                # unsubscribe stores them as real subscriptions)
                vault_ids = Vault.default_vaults()
            else:
                vault_ids = Vault.subscribed_ids_by_user(c.user)
        else:
            q = VaultMember._simple_query(
                ["_thing1_id"],
                VaultMember.c._name == self.where,
                VaultMember.c._thing2_id == c.user._id,
                #hack to prevent the query from
                #adding it's own date
                sort=(desc('_t1_ups'), desc('_t1_date')),
            )
            vault_ids = [row._thing1_id for row in q]

        vault_fullnames = [
            Vault._fullname_from_id36(to36(vault_id)) for vault_id in vault_ids]
        return vault_fullnames

    def content(self):
        user = c.user if c.user_is_loggedin else None
        num_subscriptions = len(Vault.subscribed_ids_by_user(user))
        if (self.where == 'subscriber' and user and
                not user.has_subscribed):
            message = strings.vault_messages['defaults']
        elif self.where == 'subscriber' and num_subscriptions == 0:
            message = strings.vault_messages['empty']
        else:
            message = strings.vault_messages.get(self.where)

        stack = PaneStack()

        if message:
            stack.append(InfoBar(message=message))

        stack.append(self.listing_obj)

        return stack

    def build_listing(self, after=None, **kwargs):
        if after and not isinstance(after, Vault):
            abort(400, 'gimme a vault')

        return ListingController.build_listing(self, after=after, **kwargs)

    @property
    def render_params(self):
        render_params = {}

        # event target for screenviews (/vaults/mine)
        event_target = {
            'target_sort': self.where,
        }
        if self.after:
            event_target['target_count'] = self.count
            if self.reverse:
                event_target['target_before'] = self.after._fullname
            else:
                event_target['target_after'] = self.after._fullname
        render_params['extra_js_config'] = {'event_target': event_target}

        return render_params

    @require_oauth2_scope("myVaults")
    @validate(VUser())
    @listing_api_doc(section=api_section.vaults,
                     uri='/vaults/mine/{where}',
                     uri_variants=['/vaults/mine/subscriber', '/vaults/mine/contributor', '/vaults/mine/moderator'])
    def GET_listing(self, where='subscriber', **env):
        """Get vaults the user has a relationship with.

        The `where` parameter chooses which vaults are returned as follows:

        * `subscriber` - vaults the user is subscribed to
        * `contributor` - vaults the user is an approved submitter in
        * `moderator` - vaults the user is a moderator of

        See also: [/api/subscribe](#POST_api_subscribe),
        [/api/friend](#POST_api_friend), and
        [/api/accept_moderator_invite](#POST_api_accept_moderator_invite).

        """
        self.where = where
        return ListingController.GET_listing(self, **env)


class CommentsController(VaultListingController):
    title_text = _('comments')

    def keep_fn(self):
        def keep(item):
            if c.user_is_admin:
                return True

            if item._deleted:
                return False

            if isinstance(c.site, FriendsSR):
                if item.author._deleted or item.author._spam:
                    return False

            if c.user_is_loggedin:
                if item.vault.is_moderator(c.user):
                    return True

                if item.author_id == c.user._id:
                    return True

            if item._spam:
                return False
            return item.keep_item(item)
        return keep

    def query(self):
        return c.site.get_all_comments()

    @require_oauth2_scope("read")
    def GET_listing(self, **env):
        c.profilepage = True
        self.suppress_reply_buttons = True
        return ListingController.GET_listing(self, **env)


class UserListListingController(ListingController):
    builder_cls = UserListBuilder
    allow_stylesheets = False
    skip = False
    friends_compat = True

    @property
    def infotext(self):
        if self.where == 'friends':
            return strings.friends % Friends.path
        elif self.where == 'blocked':
            return _("To block a user click 'block user'  below a message"
                     " from a user you wish to block from messaging you.")

    @property
    def render_params(self):
        params = {}
        is_wiki_action = self.where in ["wikibanned", "wikicontributors"]
        params["show_wiki_actions"] = is_wiki_action
        return params

    @property
    def render_cls(self):
        if self.where in ["friends", "blocked"]:
            return PrefsPage
        return Tippr

    def moderator_wrap(self, rel, invited=False):
        rel._permission_class = ModeratorPermissionSet
        cls = ModTableItem if not invited else InvitedModTableItem
        return cls(rel, editable=self.editable)

    @property
    def builder_wrapper(self):
        if self.where == 'banned':
            cls = BannedTableItem
        elif self.where == 'muted':
            cls = MutedTableItem
        elif self.where == 'moderators':
            return self.moderator_wrap
        elif self.where == 'wikibanned':
            cls = WikiBannedTableItem
        elif self.where == 'contributors':
            cls = ContributorTableItem
        elif self.where == 'wikicontributors':
            cls = WikiMayContributeTableItem
        elif self.where == 'friends':
            cls = FriendTableItem
        elif self.where == 'blocked':
            cls = EnemyTableItem
        return lambda rel : cls(rel, editable=self.editable)

    def title(self):
        section_title = menu[self.where]

        # We'll probably want to slowly start opting more and more things into
        # having this suffix, to make similar tabs on different vaults
        # distinct.
        if self.where == 'moderators':
            return '{section} - /v/{vault}'.format(
                section=section_title,
                vault=c.site.name,
            )

        return section_title

    def rel(self):
        if self.where in ['friends', 'blocked']:
            return Friend
        return VaultMember

    def name(self):
        return self._names.get(self.where)

    _names = {
              'friends': 'friend',
              'blocked': 'enemy',
              'moderators': 'moderator',
              'contributors': 'contributor',
              'banned': 'banned',
              'muted': 'muted',
              'wikibanned': 'wikibanned',
              'wikicontributors': 'wikicontributor',
             }

    def query(self):
        rel = self.rel()
        if self.where in ["friends", "blocked"]:
            thing1_id = c.user._id
        else:
            thing1_id = c.site._id
        reversed_types = ["friends", "moderators", "blocked"]
        sort = desc if self.where not in reversed_types else asc
        q = rel._query(rel.c._thing1_id == thing1_id,
                       rel.c._name == self.name(),
                       sort=sort('_date'),
                       data=True)
        if self.jump_to_val:
            thing2_id = self.user._id if self.user else None
            q._filter(rel.c._thing2_id == thing2_id)
        return q

    def listing(self):
        listing = self.listing_cls(self.builder_obj,
                                   addable=self.editable,
                                   show_jump_to=self.show_jump_to,
                                   jump_to_value=self.jump_to_val,
                                   show_not_found=self.show_not_found,
                                   nextprev=self.paginated,
                                   has_add_form=self.editable)
        return listing.listing()

    def invited_mod_listing(self):
        query = VaultMember._query(VaultMember.c._name == 'moderator_invite',
                                VaultMember.c._thing1_id == c.site._id,
                                sort=asc('_date'), data=True)
        wrapper = lambda rel: self.moderator_wrap(rel, invited=True)
        b = self.builder_cls(query,
                             keep_fn=self.keep_fn(),
                             wrap=wrapper,
                             skip=False,
                             num=0)
        return InvitedModListing(b, nextprev=False).listing()

    def content(self):
        is_api = c.render_style in extensions.API_TYPES
        if self.where == 'moderators' and self.editable and not is_api:
            # Do not stack the invited mod list in api mode
            # to allow for api compatibility with older api users.
            content = PaneStack()
            content.append(self.listing_obj)
            content.append(self.invited_mod_listing())
        elif self.where == 'friends' and is_api and self.friends_compat:
            content = PaneStack()
            content.append(self.listing_obj)
            empty_builder = IDBuilder([])
            # Append an empty UserList on the api for backwards
            # compatibility with the old blocked list.
            content.append(UserListing(empty_builder, nextprev=False).listing())
        else:
            content = self.listing_obj
        return content

    @require_oauth2_scope("read")
    @validate(VUser())
    @base_listing
    @listing_api_doc(section=api_section.account,
                     uri='/prefs/{where}',
                     uri_variants=['/prefs/friends', '/prefs/blocked',
                         '/api/v1/me/friends', '/api/v1/me/blocked'])
    def GET_user_prefs(self, where, **kw):
        if request.path.startswith("/prefs/"):
            locked = prefs_unlock(where)
            if locked:
                return locked
        self.where = where

        self.listing_cls = None
        self.editable = True
        self.paginated = False
        self.jump_to_val = None
        self.show_not_found = False
        self.show_jump_to = False
        # The /prefs/friends version of this endpoint used to contain
        # two lists of users: friends AND blocked users. For backwards
        # compatibility with the old JSON structure, an empty list
        # of "blocked" users is sent.
        # The /api/v1/me/friends version of the friends list does not
        # have this requirement, so it will send just the "friends"
        # data structure.
        self.friends_compat = not request.path.startswith('/api/v1/me/')

        if where == 'friends':
            self.listing_cls = FriendListing
        elif where == 'blocked':
            self.listing_cls = EnemyListing
            self.show_not_found = True
        else:
            abort(404)

        kw['num'] = 0
        return self.build_listing(**kw)


    @require_oauth2_scope("read")
    @validate(user=VAccountByName('user'))
    @base_listing
    @listing_api_doc(section=api_section.vaults,
                     uses_site=True,
                     uri='/about/{where}',
                     uri_variants=['/about/' + where for where in [
                        'banned', 'muted', 'wikibanned', 'contributors',
                        'wikicontributors', 'moderators']])
    def GET_listing(self, where, user=None, **kw):
        if isinstance(c.site, FakeVault):
            return self.abort404()

        self.where = where

        has_mod_access = ((c.user_is_loggedin and
                           c.site.is_moderator_with_perms(c.user, 'access'))
                          or c.user_is_admin)

        if not c.user_is_loggedin and where not in ['contributors', 'moderators']:
            abort(403)

        self.listing_cls = None
        self.editable = not (c.user_is_loggedin and c.user.in_timeout)
        self.paginated = True
        self.jump_to_val = request.GET.get('user')
        self.show_not_found = bool(self.jump_to_val)

        if where == 'contributors':
            # On public reddits, only moderators may see the whitelist.
            if c.site.type == 'public' and not has_mod_access:
                abort(403)
            # Used for vaults like /v/lounge
            if c.site.hide_subscribers:
                abort(403)
            # used for vaults that don't allow access to approved submitters
            if c.site.hide_contributors:
                abort(403)
            self.listing_cls = ContributorListing
            self.editable = self.editable and has_mod_access 

        elif where == 'banned':
            if not has_mod_access:
                abort(403)
            VNotInTimeout().run(action_name="pageview",
                details_text="banned", target=c.site)
            self.listing_cls = BannedListing

        elif where == 'muted':
            if not (c.user_is_admin or (has_mod_access and
                    c.site.is_moderator_with_perms(c.user, 'mail'))):
                abort(403)
            VNotInTimeout().run(action_name="pageview",
                details_text="muted", target=c.site)
            self.listing_cls = MutedListing

        elif where == 'wikibanned':
            if not (c.site.is_moderator_with_perms(c.user, 'wiki') or
                    c.user_is_admin):
                abort(403)
            VNotInTimeout().run(action_name="pageview",
                details_text="wikibanned", target=c.site)
            self.listing_cls = WikiBannedListing

        elif where == 'wikicontributors':
            if not (c.site.is_moderator_with_perms(c.user, 'wiki') or
                    c.user_is_admin):
                abort(403)
            VNotInTimeout().run(action_name="pageview",
                details_text="wikicontributors", target=c.site)
            self.listing_cls = WikiMayContributeListing

        elif where == 'moderators':
            self.editable = ((self.editable and
                              c.user_is_loggedin and
                              c.site.is_unlimited_moderator(c.user)) or
                             c.user_is_admin)
            self.listing_cls = ModListing
            self.paginated = False

        if not self.listing_cls:
            abort(404)

        self.user = user
        self.show_jump_to = self.paginated

        if not self.paginated:
            kw['num'] = 0

        return self.build_listing(**kw)


class GildedController(VaultListingController):
    where = 'gilded'
    title_text = _("gilded")
    # the listing chooser on the left, like the other front page tabs
    show_chooser = True

    @property
    def infotext(self):
        if isinstance(c.site, FakeVault):
            return ''

        seconds = c.site.gilding_server_seconds
        if not seconds:
            return ''

        delta = timedelta(seconds=seconds)
        server_time = precise_format_timedelta(
            delta, threshold=5, locale=c.locale)
        message = _("gildings in this vault have paid for %(time)s of "
                    "server time")
        return message % {'time': server_time}

    @property
    def infotext_class(self):
        return "rounded gold-accent"

    def keep_fn(self):
        def keep(item):
            return item.gildings > 0 and not item._deleted and not item._spam
        return keep

    def query(self):
        try:
            return c.site.get_gilded()
        except NotImplementedError:
            abort(404)

    @require_oauth2_scope("read")
    def GET_listing(self, **env):
        c.profilepage = True
        self.suppress_reply_buttons = True
        if not c.site.allow_gilding:
            self.abort404()
        return ListingController.GET_listing(self, **env)
