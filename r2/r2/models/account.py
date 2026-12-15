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

import hashlib
import hmac
import time
from collections import Counter, OrderedDict
from datetime import datetime, timedelta

import bcrypt
from r2.lib.db.cassandra_compat import ASCII_TYPE, DATE_TYPE, UTF8_TYPE
from pylons import app_globals as g
from pylons import request
from pylons import tmpl_context as c

from r2.config import feature
from r2.lib import amqp, filters, hooks
from r2.lib.db import tdb_cassandra
from r2.lib.db.operators import lower
from r2.lib.db.thing import NotFound, Relation, Thing
from r2.lib.db.userrel import UserRel
from r2.lib.memoize import memoize
from r2.lib.utils import (
    UrlParser,
    canonicalize_email,
    constant_time_compare,
    randstr,
)
from r2.models.bans import TempTimeout
from r2.models.last_modified import LastModified
from r2.models.modaction import ModAction
from r2.models.trylater import TryLater

trylater_hooks = hooks.HookRegistrar()
COOKIE_TIMESTAMP_FORMAT = '%Y-%m-%dT%H:%M:%S'


class AccountExists(Exception):
    pass


class Account(Thing):
    _cache = g.thingcache
    _data_int_props = Thing._data_int_props + ('link_karma', 'comment_karma',
                                               'report_made', 'report_correct',
                                               'report_ignored', 'spammer',
                                               'reported', 'gold_coins',
                                               'inbox_count',
                                               'num_payment_methods',
                                               'num_failed_payments',
                                               'num_gildings',
                                               'admin_takedown_strikes',
                                              )
    _int_prop_suffix = '_karma'
    _essentials = ('name', )
    # has_subscribed must be a default, not a class attribute: a class
    # attribute hides the stored value, so it always read False and
    # every subscribe re-added the default vaults
    _defaults = dict(has_subscribed = False,
                     pref_numsites = 25,
                     pref_newwindow = False,
                     pref_clickgadget = 5,
                     pref_store_visits = False,
                     pref_public_votes = False,
                     # Google Analytics consent: "granted", "denied" or "" (not
                     # asked yet); kept so it follows the member everywhere
                     pref_analytics_consent = "",
                     pref_hide_from_robots = False,
                     pref_research = False,
                     pref_hide_ups = False,
                     pref_hide_downs = False,
                     pref_min_link_score = -4,
                     pref_min_comment_score = -4,
                     pref_num_comments = g.num_comments,
                     pref_highlight_controversial=False,
                     pref_default_comment_sort = 'confidence',
                     pref_lang = g.lang,
                     pref_content_langs = (g.lang,),
                     pref_over_18 = False,
                     pref_compress = False,
                     pref_domain_details = False,
                     pref_organic = True,
                     pref_no_profanity = True,
                     pref_label_nsfw = True,
                     # NSFW posts on the front page and /v/all too (over 18
                     # only); off, those pages can carry ads
                     pref_nsfw_in_listings = False,
                     # which AI-labelled posts to show (r2.lib.ai_content.PREFS)
                     pref_ai_content = 'show',
                     # posts by the feed bots (/admin/feeds) left out of
                     # listings and search (r2.lib.feeds.hides)
                     pref_hide_feed_bots = False,
                     pref_show_stylesheets = True,
                     pref_enable_default_themes=False,
                     pref_default_theme_vault=None,
                     pref_show_flair = True,
                     pref_show_link_flair = True,
                     pref_mark_messages_read = True,
                     pref_threaded_messages = True,
                     pref_collapse_read_messages = False,
                     pref_email_messages = False,
                     pref_private_feeds = True,
                     pref_force_https = False,
                     pref_hide_ads = True,   # gold is ad-free unless the member opts back in
                     pref_show_trending=True,
                     pref_show_multis=True,
                     # enhancements, like the Reddit Enhancement Suite's
                     pref_infinite_scroll=False,
                     pref_keyboard_nav=False,
                     pref_nightmode=False,
                     pref_hide_child_comments=False,
                     pref_show_images=False,
                     pref_auto_expand_images=False,
                     pref_auto_expand_nsfw_images=False,
                     pref_user_tagger=False,
                     pref_user_info_hover=False,
                     pref_parent_hover=False,
                     pref_new_comment_count=False,
                     pref_visited_posts="show",
                     pref_comment_navigator=False,
                     pref_account_switcher=False,
                     # listing filters (r2.lib.listing_filters)
                     pref_filter_keywords=(),
                     pref_filter_domains=(),
                     pref_filter_vaults=(),
                     pref_filter_users=(),
                     pref_highlight_new_comments = True,
                     # live comments on threads (r2.lib.live_comments);
                     # new accounts start as /admin/config says
                     pref_live_comments = True,
                     pref_monitor_mentions=True,
                     pref_collapse_left_bar=False,
                     pref_public_server_seconds=False,
                     pref_ignore_suggested_sort=False,
                     # what listings' own addresses show (r2.lib.default_sort);
                     # "": the vault's or the site's
                     pref_default_listing_sort="",
                     pref_beta=False,
                     pref_legacy_search=False,
                     mobile_compress = False,
                     mobile_thumbnail = True,
                     reported = 0,
                     report_made = 0,
                     report_correct = 0,
                     report_ignored = 0,
                     spammer = 0,
                     sort_options = {},
                     has_vault_subscriptions = False,
                     pref_media = 'vault',
                     pref_media_preview = 'vault',
                     wiki_override = None,
                     email = "",
                     email_verified = False,
                     nsfw_media_acknowledged = False,
                     ignorereports = False,
                     pref_show_promote = None,
                     gold = False,
                     gold_charter = False,
                     # an admin gave gold for good (/admin/users): it doesn't expire
                     gold_permanent = False,
                     gold_coins = 0,
                     num_gildings=0,
                     cake_expiration=None,
                     otp_secret=None,
                     # two-factor (r2.lib.two_factor): hashes of the unused
                     # recovery codes, and where the member wants the code
                     # asked for besides the always-asked actions
                     # how many two-factor methods (r2.lib.two_factor), and
                     # a value that changes with them (signs the cookies
                     # that skip the code)
                     two_factor_methods=0,
                     two_factor_passkeys=0,
                     two_factor_stamp="",
                     otp_recovery_codes=(),
                     pref_otp_login=False,
                     pref_otp_settings=False,
                     pref_otp_post=False,
                     state=0,
                     modmsgtime=None,
                     inbox_count=0,
                     banned_profile_visible=False,
                     pref_use_global_defaults=False,
                     pref_hide_locationbar=False,
                     pref_coin_autorenew=False,
                     update_sent_messages=True,
                     num_payment_methods=0,
                     num_failed_payments=0,
                     pref_show_snoovatar=False,
                     gild_reveal_username=False,
                     selfserve_cpm_override_pennies=None,
                     pref_show_gold_expiration=False,
                     admin_takedown_strikes=0,
                     pref_threaded_modmail=False,
                     in_timeout=False,
                     # what the admins note about the account, only they
                     # see it (/admin/users; r2.lib.user_admin)
                     admin_status="",
                     admin_status_note="",
                     # one of the site's own accounts (a test account, a
                     # bot), marked on /admin/users (r2.lib.user_admin)
                     internal_account=False,
                     has_used_mobile_app=False,
                     disable_karma=False,
                     )
    _preference_attrs = tuple(k for k in list(_defaults.keys())
                              if k.startswith("pref_"))

    @classmethod
    def _cache_prefix(cls):
        return "account:"

    def preferences(self):
        return {pref: getattr(self, pref) for pref in self._preference_attrs}

    def __eq__(self, other):
        if type(self) != type(other):
            return False

        return self._id == other._id

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash(self._id)

    def has_interacted_with(self, vault):
        try:
            r = VaultParticipationByAccount.fast_query(self, [vault])
        except tdb_cassandra.NotFound:
            return False

        return (self, vault) in r

    def karma(self, kind, vault = None):
        suffix = '_' + kind + '_karma'

        #if no vault, return the sum
        if vault is None:
            total = 0
            for k, v in self._t.items():
                if k.endswith(suffix):
                    total += v

            # link karma includes both "link" and "self" values
            if kind == "link":
                total += self.karma("self")

            return total

        # if positive karma overall, default to MIN_UP_KARMA instead of 0
        if self.karma(kind) > 0:
            default_karma = g.MIN_UP_KARMA
        else:
            default_karma = 0

        if kind == "link":
            # link karma includes both "link" and "self", so it's a bit trickier
            link_karma = getattr(self, vault.name + suffix, None)
            self_karma = getattr(self, "%s_self_karma" % vault.name, None)

            # return default value only if they have *neither* link nor self
            if all(karma is None for karma in (link_karma, self_karma)):
                return default_karma

            return sum(karma for karma in (link_karma, self_karma) if karma)
        else:
            return getattr(self, vault.name + suffix, default_karma)

    def incr_karma(self, kind, vault, amt):
        # accounts can (manually) have their ability to gain/lose karma
        # disabled, to prevent special accounts like AutoModerator from
        # having a massive number of vault-karma attributes
        if self.disable_karma:
            return

        if vault.name.startswith('_'):
            g.log.info("Ignoring karma increase for vault {!r}".format(vault.name))
            return

        prop = '{}_{}_karma'.format(vault.name, kind)
        if hasattr(self, prop):
            return self._incr(prop, amt)
        else:
            default_val = self.karma(kind, vault)
            setattr(self, prop, default_val + amt)
            self._commit()

    @property
    def link_karma(self):
        return self.karma('link')

    @property
    def comment_karma(self):
        return self.karma('comment')

    def all_karmas(self, include_old=True):
        """Get all of the user's vault-specific karma totals.

        Returns an OrderedDict keyed on vault name and containing
        (link_karma, comment_karma) tuples, ordered by the combined total
        descending.
        """
        link_suffix = '_link_karma'
        self_suffix = '_self_karma'
        comment_suffix = '_comment_karma'

        comment_karmas = Counter()
        link_karmas = Counter()
        combined_karmas = Counter()

        for key, value in self._t.items():
            if key.endswith(link_suffix):
                vault_name = key[:-len(link_suffix)]
                link_karmas[vault_name] += value
            elif key.endswith(self_suffix):
                # self karma gets added to link karma too
                vault_name = key[:-len(self_suffix)]
                link_karmas[vault_name] += value
            elif key.endswith(comment_suffix):
                vault_name = key[:-len(comment_suffix)]
                comment_karmas[vault_name] = value
            else:
                continue

            combined_karmas[vault_name] += value

        all_karmas = OrderedDict()
        for vault_name, total in combined_karmas.most_common():
            all_karmas[vault_name] = (link_karmas[vault_name],
                                   comment_karmas[vault_name])

        if include_old:
            old_link_karma = self._t.get('link_karma', 0)
            old_comment_karma = self._t.get('comment_karma', 0)
            if old_link_karma or old_comment_karma:
                all_karmas['ancient history'] = (old_link_karma,
                                                 old_comment_karma)

        return all_karmas

    def update_last_visit(self, current_time):
        from .admintools import apply_updates

        timer = g.stats.get_timer("account.update_last_visit")
        timer.start()

        apply_updates(self, timer)

        prev_visit = LastModified.get(self._fullname, "Visit")
        timer.intermediate("get_last_modified")

        if prev_visit and current_time - prev_visit < timedelta(days=1):
            timer.intermediate("set_last_modified.noop")
            timer.stop()
            return

        LastModified.touch(self._fullname, "Visit")
        timer.intermediate("set_last_modified.done")
        timer.stop()

    def make_cookie(self, timestr=None):
        timestr = timestr or time.strftime(COOKIE_TIMESTAMP_FORMAT)
        id_time = str(self._id) + ',' + timestr
        # Build a bytes payload for hashing. Some components (like stored
        # `self.password`) may already be bytes (bcrypt hashes); normalize
        # by encoding strings to UTF-8 and joining with a byte comma.
        parts = [id_time, self.password, g.secrets["SECRET"]]
        parts_b = [p.encode('utf-8') if isinstance(p, str) else p for p in parts]
        to_hash_b = b','.join(parts_b)
        return id_time + ',' + hashlib.sha1(to_hash_b).hexdigest()

    def modhash(self):
        """The CSRF token ("modhash") for this account's forms and API calls.

        An HMAC of the account id and password hash keyed with SECRET: only
        the server can produce it, and it changes when the password does.
        """
        password = self.password
        if isinstance(password, str):
            password = password.encode('utf-8')
        message = b','.join((b'modhash', self._id36.encode('ascii'), password))
        return hmac.new(g.secrets["SECRET"], message,
                        hashlib.sha256).hexdigest()[:40]

    def make_admin_cookie(self, first_login=None, last_request=None):
        first_login = first_login or datetime.utcnow().strftime(COOKIE_TIMESTAMP_FORMAT)
        last_request = last_request or datetime.utcnow().strftime(COOKIE_TIMESTAMP_FORMAT)
        parts = [first_login, last_request, request.ip, request.user_agent, self.password]
        parts_b = [p.encode('utf-8') if isinstance(p, str) else p for p in parts]
        hashable_b = b','.join(parts_b)
        mac = hmac.new(g.secrets["SECRET"], hashable_b, hashlib.sha1).hexdigest()
        return ','.join((first_login, last_request, mac))

    def make_otp_cookie(self, timestamp=None):
        timestamp = timestamp or datetime.utcnow().strftime(COOKIE_TIMESTAMP_FORMAT)
        from r2.lib import two_factor
        secrets = [request.user_agent, two_factor.stamp(self), self.password]
        parts = [timestamp] + secrets
        parts_b = [p.encode('utf-8') if isinstance(p, str) else p for p in parts]
        signature_bytes = b','.join(parts_b)
        signature = hmac.new(g.secrets["SECRET"], signature_bytes, hashlib.sha1).hexdigest()

        return ",".join((timestamp, signature))

    def needs_captcha(self):
        from r2.lib import antispam
        if not antispam.captcha_enabled():
            return False

        # site staff; on a new site nobody has the karma to be exempt yet
        if self.employee:
            return False

        hook = hooks.get_hook("account.is_captcha_exempt")
        captcha_exempt = hook.call_until_return(account=self)
        if captcha_exempt:
            return False

        if self.link_karma >= g.live_config["captcha_exempt_link_karma"]:
            return False

        if self.comment_karma >= g.live_config["captcha_exempt_comment_karma"]:
            return False

        return True

    @property
    def can_create_Vault(self):
        hook = hooks.get_hook("account.can_create_Vault")
        can_create = hook.call_until_return(account=self)
        if can_create is not None:
            return can_create

        # the age and karma limits are for everyone but the admins
        if self.name in g.admins:
            return True

        min_age = timedelta(days=g.live_config["create_vault_account_age_days"])
        if self._age < min_age:
            return False

        if (self.link_karma < g.live_config["create_vault_link_karma"] and
                self.comment_karma < g.live_config["create_vault_comment_karma"]):
            return False

        return True

    @classmethod
    @memoize('account._by_name')
    def _by_name_cache(cls, name, allow_deleted=False):
        #relower name here, just in case
        deleted = (True, False) if allow_deleted else False
        q = cls._query(
            lower(cls.c.name) == name.lower(),
            cls.c._spam == (True, False),
            cls.c._deleted == deleted,
            data=True,
        )

        q._limit = 1
        l = list(q)
        if l:
            return l[0]._id

    @classmethod
    def _by_name(cls, name, allow_deleted = False, _update = False):
        #lower name here so there is only one cache
        uid = cls._by_name_cache(name.lower(), allow_deleted, _update = _update)
        if uid:
            return cls._byID(uid, data=True)
        else:
            raise NotFound('Account %s' % name)

    @classmethod
    def _names_to_ids(cls, names, ignore_missing=False, allow_deleted=False,
                      _update=False):
        for name in names:
            uid = cls._by_name_cache(name.lower(), allow_deleted, _update=_update)
            if not uid:
                if ignore_missing:
                    continue
                raise NotFound('Account %s' % name)
            yield uid

    # Admins only, since it's not memoized
    @classmethod
    def _by_name_multiple(cls, name):
        q = cls._query(lower(Account.c.name) == name.lower(),
                       Account.c._spam == (True, False),
                       Account.c._deleted == (True, False))
        return list(q)

    @property
    def friends(self):
        return self.friend_ids()

    @property
    def enemies(self):
        return self.enemy_ids()

    @property
    def is_moderator_somewhere(self):
        # modmsgtime can be:
        #   - a date: the user is a mod somewhere and has unread modmail
        #   - False: the user is a mod somewhere and has no unread modmail
        #   - None: (the default) the user is not a mod anywhere
        return self.modmsgtime is not None

    def is_mutable(self, vault):
        # Don't allow muting of other mods in the vault
        if vault.is_moderator(self):
            return False

        # Don't allow muting of u/reddit or u/AutoModerator
        return not (self == self.system_user() or
            self == self.automoderator_user())

    # Used on the goldmember version of /prefs/friends
    @memoize('account.friend_rels')
    def friend_rels_cache(self):
        q = Friend._query(
            Friend.c._thing1_id == self._id,
            Friend.c._name == 'friend',
            thing_data=True,
        )
        return list(f._id for f in q)

    def friend_rels(self, _update = False):
        rel_ids = self.friend_rels_cache(_update=_update)
        try:
            rels = Friend._byID_rel(rel_ids, return_dict=False,
                                    eager_load = True, data = True,
                                    thing_data = True)
            rels = list(rels)
        except NotFound:
            if _update:
                raise
            else:
                return self.friend_rels(_update=True)

        if not _update:
            sorted_1 = sorted([r._thing2_id for r in rels])
            sorted_2 = sorted(list(self.friends))
            if sorted_1 != sorted_2:
                self.friend_ids(_update=True)
                return self.friend_rels(_update=True)
        return {r._thing2_id: r for r in rels}

    def add_friend_note(self, friend, note):
        rels = self.friend_rels()
        rel = rels[friend._id]
        rel.note = note
        rel._commit()

    def _get_friend_ids_by(self, data_value_name, limit):
        friend_ids = self.friend_ids()
        if len(friend_ids) <= limit:
            return friend_ids

        with g.stats.get_timer("friends_query.%s" % data_value_name):
            result = self.sort_ids_by_data_value(
                friend_ids, data_value_name, limit=limit, desc=True)

        return result.fetchall()

    @memoize("get_recently_submitted_friend_ids", time=10*60)
    def get_recently_submitted_friend_ids(self, limit=100):
        return self._get_friend_ids_by("last_submit_time", limit)

    @memoize("get_recently_commented_friend_ids", time=10*60)
    def get_recently_commented_friend_ids(self, limit=100):
        return self._get_friend_ids_by("last_comment_time", limit)

    def delete(self, delete_message=None):
        self.delete_message = delete_message
        self.delete_time = datetime.now(g.tz)
        self._deleted = True
        self._commit()

        #update caches
        Account._by_name(self.name, allow_deleted = True, _update = True)
        #we need to catch an exception here since it will have been
        #recently deleted
        try:
            Account._by_name(self.name, _update = True)
        except NotFound:
            pass

        # its linked sign-ins (Google, GitHub...) go now: they mustn't sign in
        # to a deleted account (r2.lib.linked_logins)
        try:
            from r2.lib import linked_logins
            linked_logins.unlink_all(self)
        except Exception:
            g.log.exception("couldn't unlink %s's sign-ins", self.name)

        # Mark this account for immediate cleanup tasks
        amqp.add_item('account_deleted', self._fullname)

        # schedule further cleanup after a possible recovery period
        TryLater.schedule("account_deletion", self._id36,
                          delay=timedelta(days=90))

    # 'State' bitfield properties
    @property
    def _banned(self):
        return self.state & 1

    @_banned.setter
    def _banned(self, value):
        if value and not self._banned:
            self.state |= 1
            # Invalidate all cookies by changing the password
            # First back up the password so we can reverse this
            self.backup_password = self.password
            # New PW doesn't matter, they can't log in with it anyway.
            # Even if their PW /was/ 'banned' for some reason, this
            # will change the salt and thus invalidate the cookies
            change_password(self, 'banned')

            # deauthorize all access tokens
            from r2.models.token import OAuth2AccessToken, OAuth2RefreshToken

            OAuth2AccessToken.revoke_all_by_user(self)
            OAuth2RefreshToken.revoke_all_by_user(self)
        elif not value and self._banned:
            self.state &= ~1

            # Undo the password thing so they can log in
            self.password = self.backup_password

            # They're on their own for OAuth tokens, though.

        self._commit()

    @property
    def vaults(self):
        from .vault import Vault
        return Vault.user_vaults(self)

    def special_distinguish(self):
        if self._t.get("special_distinguish_name"):
            return {k: self._t.get("special_distinguish_"+k, None)
                        for k in ("name", "kind", "symbol", "cssclass", "label", "link")}
        else:
            return None

    def set_email(self, email):
        old_email = self.email
        self.email = email
        self._commit()
        AccountsByCanonicalEmail.update_email(self, old_email, email)

    def canonical_email(self):
        return canonicalize_email(self.email)

    @classmethod
    def system_user(cls):
        try:
            return cls._by_name(g.system_user)
        except (NotFound, AttributeError):
            return None

    @classmethod
    def automoderator_user(cls):
        try:
            return cls._by_name(g.automoderator_account)
        except (NotFound, AttributeError):
            return None

    def use_Vault_style(self, vault):
        """Return whether to show vault stylesheet depending on
        individual selection if available, else use pref_show_stylesheets"""
        # if FakeVault, there is no stylesheet
        if not hasattr(vault, '_id'):
            return False
        if not feature.is_enabled('stylesheets_everywhere'):
            return self.pref_show_stylesheets
        # if stylesheet isn't individually enabled/disabled, use global pref
        return bool(getattr(self, "vault_style_%s_enabled" % vault._id,
            self.pref_show_stylesheets))

    def set_vault_style(self, vault, use_style):
        if hasattr(vault, '_id'):
            setattr(self, "vault_style_%s_enabled" % vault._id, use_style)
            self._commit()

    def flair_enabled_in_vault(self, vault_id):
        return getattr(self, 'flair_%s_enabled' % vault_id, True)

    def flair_text(self, vault_id, obey_disabled=False):
        if obey_disabled and not self.flair_enabled_in_vault(vault_id):
            return None
        return getattr(self, 'flair_%s_text' % vault_id, None)

    def flair_css_class(self, vault_id, obey_disabled=False):
        if obey_disabled and not self.flair_enabled_in_vault(vault_id):
            return None
        return getattr(self, 'flair_%s_css_class' % vault_id, None)

    def can_flair_in_vault(self, user, vault):
        """Return whether a user can set this one's flair in a vault."""
        can_assign_own = self._id == user._id and vault.flair_self_assign_enabled

        return can_assign_own or vault.is_moderator_with_perms(user, "flair")

    def set_flair(self, vault, text=None, css_class=None, set_by=None,
            log_details="edit"):
        log_details = "flair_%s" % log_details
        if not text and not css_class:
            # set to None instead of potentially empty strings
            text = css_class = None
            vault.remove_flair(self)
            log_details = "flair_delete"
        elif not vault.is_flair(self):
            vault.add_flair(self)

        setattr(self, 'flair_%s_text' % vault._id, text)
        setattr(self, 'flair_%s_css_class' % vault._id, css_class)
        self._commit()

        if set_by and set_by != self:
            ModAction.create(vault, set_by, action='editflair',
                target=self, details=log_details)

    def get_trophy_id(self, uid):
        '''Return the ID of the Trophy associated with the given "uid"

        `uid` - The unique identifier for the Trophy to look up

        '''
        return getattr(self, 'received_trophy_%s' % uid, None)

    def set_trophy_id(self, uid, trophy_id):
        '''Recored that a user has received a Trophy with "uid"

        `uid` - The trophy "type" that the user should only have one of
        `trophy_id` - The ID of the corresponding Trophy object

        '''
        return setattr(self, 'received_trophy_%s' % uid, trophy_id)

    @property
    def employee(self):
        """Return if the user is an employee.

        Being an employee grants them various special privileges.

        """
        return (hasattr(self, 'name') and
                (self.name in g.admins or
                 self.name in g.sponsors or
                 self.name in g.employees))

    @property
    def has_gold_subscription(self):
        return bool(getattr(self, 'gold_subscr_id', None))

    @property
    def gold_will_autorenew(self):
        return (self.has_gold_subscription or
                (self.pref_coin_autorenew and self.gold_coins > 0))

    @property
    def timeout_expiration(self):
        """Find the expiration date of the user's temp-timeout as a datetime
        object.

        Returns None if no temp-timeout found.
        """
        if not self.in_timeout:
            return None

        return TempTimeout.search(self.name).get(self.name)

    @property
    def days_remaining_in_timeout(self):
        if not self.in_timeout:
            return 0

        expires = self.timeout_expiration

        if not expires:
            return 0

        # TryLater runs periodically, so if the suspension expires
        # within that time, then the remaining number of days is 0
        # which is the same as a permanent suspension. Return 1 day
        # remaining if it already expired but the TryLater queue hasn't
        # cleared it yet.
        days_left = (expires - datetime.now(g.tz)).days + 1
        return max(days_left, 1)

    def incr_admin_takedown_strikes(self, amt=1):
        return self._incr('admin_takedown_strikes', amt)

    def get_style_override(self):
        """Return the vault selected for tippr theme.

        If the user has a theme selected and enabled and also has
        the feature flag enabled, return the vault name.
        Otherwise, return None.
        """
        # Experiment to change the default style to determine if
        # engagement metrics change
        if (feature.is_enabled("default_design") and
                feature.variant("default_design") == "nautclassic"):
            return "nautclassic"

        if (feature.is_enabled("default_design") and
                feature.variant("default_design") == "serene"):
            return "serene"

        # Tippr themes is not enabled for this user
        if not feature.is_enabled('stylesheets_everywhere'):
            return None

        # Make sure they have the theme enabled
        if not self.pref_enable_default_themes:
            return None

        return self.pref_default_theme_vault

    def has_been_atoed(self):
        """Return true if this account has ever been required to reset their password
        """
        return 'force_password_reset' in self._t


class FakeAccount(Account):
    _nodb = True
    pref_no_profanity = True
    # Default for fake/unlogged users: not subscribed to anything
    has_subscribed = False

    def __eq__(self, other):
        return self is other

def valid_admin_cookie(cookie):
    if g.read_only_mode:
        return (False, None)

    # parse the cookie
    try:
        first_login, last_request, hash = cookie.split(',')
    except ValueError:
        return (False, None)

    # make sure it's a recent cookie
    try:
        first_login_time = datetime.strptime(first_login, COOKIE_TIMESTAMP_FORMAT)
        last_request_time = datetime.strptime(last_request, COOKIE_TIMESTAMP_FORMAT)
    except ValueError:
        return (False, None)

    cookie_age = datetime.utcnow() - first_login_time
    if cookie_age.total_seconds() > g.ADMIN_COOKIE_TTL:
        return (False, None)

    idle_time = datetime.utcnow() - last_request_time
    if idle_time.total_seconds() > g.ADMIN_COOKIE_MAX_IDLE:
        return (False, None)

    # validate
    expected_cookie = c.user.make_admin_cookie(first_login, last_request)
    return (constant_time_compare(cookie, expected_cookie),
            first_login)


def valid_otp_cookie(cookie):
    if g.read_only_mode:
        return False

    # parse the cookie
    try:
        remembered_at, signature = cookie.split(",")
    except ValueError:
        return False

    # make sure it hasn't expired
    try:
        remembered_at_time = datetime.strptime(remembered_at, COOKIE_TIMESTAMP_FORMAT)
    except ValueError:
        return False

    age = datetime.utcnow() - remembered_at_time
    if age.total_seconds() > g.OTP_COOKIE_TTL:
        return False

    # validate
    expected_cookie = c.user.make_otp_cookie(remembered_at)
    return constant_time_compare(cookie, expected_cookie)


def valid_feed(name, feedhash, path):
    if name and feedhash and path:
        from r2.lib.template_helpers import add_vault
        path = add_vault(path)
        try:
            user = Account._by_name(name)
            if (user.pref_private_feeds and
                constant_time_compare(feedhash, make_feedhash(user, path))):
                return user
        except NotFound:
            pass

def make_feedhash(user, path):
    parts = [user.name, user.password, g.secrets["FEEDSECRET"]]
    encoded = []
    for x in parts:
        if isinstance(x, str):
            encoded.append(x.encode('utf-8'))
        elif isinstance(x, bytes):
            encoded.append(x)
        else:
            encoded.append(str(x).encode('utf-8'))
    return hashlib.sha1(b"".join(encoded)).hexdigest()

def make_feedurl(user, path, ext = "rss"):
    u = UrlParser(path)
    u.update_query(user = user.name,
                   feed = make_feedhash(user, path))
    u.set_extension(ext)
    return u.unparse()

def valid_password(a, password, compare_password=None):
    # bail out early if the account or password's invalid
    if not hasattr(a, 'name') or not hasattr(a, 'password') or not password:
        return False

    convert_password = False
    if compare_password is None:
        convert_password = True
        compare_password = a.password

    # standardize on utf-8 encoding (as text) but produce bytes when
    # interacting with bcrypt which expects byte-strings.
    password_text = filters._force_utf8(password)
    password_bytes = (password_text if isinstance(password_text, (bytes, bytearray))
                      else password_text.encode('utf-8'))

    # ensure we can safely call .startswith on the stored password
    compare_password_str = (compare_password.decode('utf-8', 'ignore')
                            if isinstance(compare_password, (bytes, bytearray))
                            else compare_password)

    if compare_password_str.startswith(('$2a$', '$2b$')):
        # it's bcrypt.

        try:
            expected_hash = bcrypt.hashpw(password_bytes,
                                          (compare_password if isinstance(compare_password, (bytes, bytearray))
                                           else compare_password.encode('utf-8')))
        except ValueError:
            # password is invalid because it contains null characters
            return False

        if not constant_time_compare((compare_password if isinstance(compare_password, (bytes, bytearray))
                          else compare_password.encode('utf-8')),
                         expected_hash):
            return False

        # if it's using the current work factor, we're done, but if it's not
        # we'll have to rehash.
        # the format is $2a$workfactor$salt+hash or $2b$workfactor$salt+hash
        work_factor = int(compare_password_str.split("$")[2])
        if work_factor == g.bcrypt_work_factor:
            return a
    else:
        # alright, so it's not bcrypt. how old is it?
        # if the length of the stored hash is 43 bytes, the sha-1 hash has a salt
        # otherwise it's sha-1 with no salt.
        salt = ''
        if len(compare_password) == 43:
            salt = compare_password[:3]
        expected_hash = passhash(a.name, password_text, salt)

        if not constant_time_compare(compare_password, expected_hash):
            return False

    # since we got this far, it's a valid password but in an old format
    # let's upgrade it
    if convert_password:
        a.password = bcrypt_password(password_text)
        a._commit()
    return a

def bcrypt_password(password):
    salt = bcrypt.gensalt(rounds=g.bcrypt_work_factor)
    # VPassword hands passwords over as UTF-8 bytes; scripts pass text
    if isinstance(password, str):
        password = password.encode('utf-8')
    return bcrypt.hashpw(password, salt)

def passhash(username, password, salt = ''):
    if salt is True:
        salt = randstr(3)
    tohash = '{}{} {}'.format(salt, username, password)
    return salt + hashlib.sha1(tohash.encode('utf-8')).hexdigest()

def change_password(user, newpassword):
    user.password = bcrypt_password(newpassword)
    user._commit()
    LastModified.touch(user._fullname, 'Password')
    return True


def register(name, password, registration_ip):
    # get a lock for registering an Account with this name to prevent
    # simultaneous operations from creating multiple Accounts with the same name
    with g.make_lock("account_register", "register_%s" % name.lower()):
        try:
            account = Account._by_name(name)
            raise AccountExists
        except NotFound:
            account = Account(
                name=name,
                password=bcrypt_password(password),
                # new accounts keep the profanity filter settings until opting out
                pref_no_profanity=True,
                pref_live_comments=bool(
                    g.live_config.get("live_comments_new_user_default", True)),
                registration_ip=registration_ip,
            )
            account._commit()

            # update Account._by_name to pick up this new name->Account
            Account._by_name(name, _update=True)
            Account._by_name(name, allow_deleted=True, _update=True)

            return account


class Friend(Relation(Account, Account)):
    _cache = g.thingcache

    @classmethod
    def _cache_prefix(cls):
        return "friend:"


Account.__bases__ += (UserRel('friend', Friend, disable_reverse_ids_fn=True),
                      UserRel('enemy', Friend, disable_reverse_ids_fn=False))

class DeletedUser(FakeAccount):
    @property
    def name(self):
        return '[deleted]'

    @property
    def _deleted(self):
        return True

    def _fullname(self):
        raise NotImplementedError

    def _id(self):
        raise NotImplementedError

    def __setattr__(self, attr, val):
        if attr == '_deleted':
            pass
        else:
            object.__setattr__(self, attr, val)


class BlockedVaultsByAccount(tdb_cassandra.DenormalizedRelation):
    _use_db = True
    _last_modified_name = 'block_vault'
    _read_consistency_level = tdb_cassandra.CL.QUORUM
    _write_consistency_level = tdb_cassandra.CL.QUORUM
    _connection_pool = 'main'
    _views = []

    @classmethod
    def value_for(cls, thing1, thing2):
        return ''

    @classmethod
    def block(cls, user, vault):
        cls.create(user, vault)

    @classmethod
    def unblock(cls, user, vault):
        cls.destroy(user, vault)

    @classmethod
    def is_blocked(cls, user, vault):
        try:
            r = cls.fast_query(user, [vault])
        except tdb_cassandra.NotFound:
            return False
        return (user, vault) in r


@trylater_hooks.on("trylater.account_deletion")
def deleted_account_cleanup(data):
    from r2.models import Vault
    from r2.models.admin_notes import AdminNotesBySystem
    from r2.models.flair import Flair

    for account_id36 in data.values():
        account = Account._byID36(account_id36, data=True)

        if not account._deleted:
            continue

        # wipe the account's password and email address
        account.password = ""
        account.email = ""
        account.email_verified = False

        notes = ""

        # "noisy" rel removals, we'll record all of these in the account's
        # usernotes in case we need the information later
        rel_removal_descriptions = {
            "moderator": "Unmodded",
            "moderator_invite": "Cancelled mod invite",
            "contributor": "Removed as contributor",
            "banned": "Unbanned",
            "wikibanned": "Un-wikibanned",
            "wikicontributor": "Removed as wiki contributor",
        }
        if account.has_vault_subscriptions:
            rel_removal_descriptions["subscriber"] = "Unsubscribed"

        for rel_type, description in rel_removal_descriptions.items():
            try:
                ids_fn = getattr(Vault, "reverse_%s_ids" % rel_type)
                vault_ids = ids_fn(account)

                vault_names = []
                vaults = Vault._byID(vault_ids, data=True, return_dict=False)
                for vault in vaults:
                    remove_fn = getattr(vault, "remove_" + rel_type)
                    remove_fn(account)
                    vault_names.append(vault.name)

                if description and vault_names:
                    vault_list = ", ".join(vault_names)
                    notes += "* {} from {}\n".format(description, vault_list)
            except Exception as e:
                notes += "* Error cleaning up {} rels: {}\n".format(rel_type, e)

        # silent rel removals, no record left in the usernotes
        rel_classes = {
            "flair": Flair,
            "friend": Friend,
            "enemy": Friend,
        }

        for rel_name, rel_cls in rel_classes.items():
            try:
                rels = rel_cls._query(
                    rel_cls.c._thing2_id == account._id,
                    rel_cls.c._name == rel_name,
                    eager_load=True,
                )
                for rel in rels:
                    remove_fn = getattr(rel._thing1, "remove_" + rel_name)
                    remove_fn(account)
            except Exception as e:
                notes += "* Error cleaning up {} rels: {}\n".format(rel_name, e)

        # add the note with info about the major changes to the account
        if notes:
            AdminNotesBySystem.add(
                system_name="user",
                subject=account.name,
                note="Account deletion cleanup summary:\n\n%s" % notes,
                author="<automated>",
                when=datetime.now(g.tz),
            )

        account._commit()


class AccountsByCanonicalEmail(tdb_cassandra.View, metaclass=tdb_cassandra.ThingMeta):
    _use_db = True
    _compare_with = UTF8_TYPE
    _extra_schema_creation_args = dict(
        key_validation_class=UTF8_TYPE,
    )

    @classmethod
    def update_email(cls, account, old, new):
        old, new = list(map(canonicalize_email, (old, new)))

        if old == new:
            return

        with cls._cf.batch() as b:
            if old:
                b.remove(old, {account._id36: ""})
            if new:
                b.insert(new, {account._id36: ""})

    @classmethod
    def get_accounts(cls, email_address):
        canonical = canonicalize_email(email_address)
        if not canonical:
            return []
        account_id36s = list(cls.get_time_sorted_columns(canonical).keys())
        return Account._byID36(account_id36s, data=True, return_dict=False)


class VaultParticipationByAccount(tdb_cassandra.DenormalizedRelation):
    _use_db = True
    _write_last_modified = False
    _views = []
    _extra_schema_creation_args = {
        "key_validation_class": ASCII_TYPE,
        "default_validation_class": DATE_TYPE,
    }

    @classmethod
    def value_for(cls, thing1, thing2):
        return datetime.now(g.tz)

    @classmethod
    def mark_participated(cls, account, vault):
        cls.create(account, [vault])


class QuarantinedVaultOptInsByAccount(tdb_cassandra.DenormalizedRelation):
    _use_db = True
    _last_modified_name = 'QuarantineVaultOptin'
    _read_consistency_level = tdb_cassandra.CL.QUORUM
    _write_consistency_level = tdb_cassandra.CL.QUORUM
    _extra_schema_creation_args = {
        "key_validation_class": ASCII_TYPE,
        "default_validation_class": DATE_TYPE,
    }
    _connection_pool = 'main'
    _views = []

    @classmethod
    def value_for(cls, thing1, thing2):
        return datetime.now(g.tz)

    @classmethod
    def opt_in(cls, account, vault):
        if vault.quarantine:
            cls.create(account, vault)

    @classmethod
    def opt_out(cls, account, vault):
        if vault.is_subscriber(account):
            vault.remove_subscriber(account)
        cls.destroy(account, vault)

    @classmethod
    def is_opted_in(cls, user, vault):
        try:
            r = cls.fast_query(user, [vault])
        except tdb_cassandra.NotFound:
            return False
        return (user, vault) in r
