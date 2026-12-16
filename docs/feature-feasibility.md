# Feature feasibility: popular reddit requests

Research for 13 features members of reddit ask for, checked against tippr
0.39.0 (master at `4cc42220d`, 2026-12-15). No code was changed. Paths are
from the repository root; line numbers are as of that commit. **Inferred**
marks anything not confirmed in code. What has been built since is in
[5. Progress](#5-progress).

## 1. Architecture summary

| | |
|---|---|
| Runtime | Python 3.12 (`pyproject.toml` `requires-python = ">=3.12"`), Cython extensions for sorts and `Wrapped` (`r2/r2/lib/db/_sorts.pyx`, `r2/r2/lib/wrapped.pyx`) |
| Web framework | tippr's own Pylons replacement on WebOb and Routes (`pylons/`, `docs/ARCHITECTURE.md:38-44`), under gunicorn; URLs in `r2/r2/config/routing.py` |
| Templates | Mako (`r2/r2/templates/*.html`); front end is jQuery 2.1.1 and underscore 1.4.4 (`r2/r2/public/static/js/lib/`), LESS stylesheets |
| Markdown | markdown-it-py with tippr's own rules (`r2/r2/lib/markdown.py`), in place of snudown |
| PostgreSQL | Things and Relations. Each type has a thing table (`id`, `ups`, `downs`, `deleted`, `spam`, `date`) and a key/value data table (`thing_id`, `key`, `value`, `kind`) (`r2/r2/lib/db/tdb_sql.py:236-266`); relations get their own tables (`tdb_sql.py:269-280`). New attributes on an Account or Vault (preferences included) need no schema change: they're rows in the data table with a default in the class's `_defaults` (e.g. `r2/r2/models/vault.py:225-278`). |
| Cassandra | Votes, saved/hidden, wiki, mod log, OAuth tokens, listing caches (`docs/ARCHITECTURE.md:69`). Every column family is `key text, columns map<text, blob>` of pickled values (`r2/r2/lib/db/cassandra_compat.py:1-20`), reached through `tdb_cassandra` views; a new view's table is created with `CREATE TABLE IF NOT EXISTS`. |
| memcached | Thing caches, `@memoize` results, rendered fragments, rate limits. Rendered posts and comments are cached by every attribute not in `cache_ignore` (`r2/r2/lib/wrapped.pyx:445`, `r2/r2/models/printable.py:45-59`). |
| ZooKeeper | Live config (including the staff lists), saved site settings, job locks (`docs/ARCHITECTURE.md:70`) |
| OpenSearch | Posts and vaults (`r2/r2/lib/providers/search/opensearch.py`; vault fields at `:130-145`) |
| Queues | RabbitMQ consumers bound in `r2/r2/config/queues.py` (votes, comment trees, scraper `:78,126`, AutoModerator `:88,132`, butler, search, …), run as `tippr-consumer-<queue>@N` units (`systemd/`) |
| Scheduled jobs | systemd timers `tippr-job-*` (hot/rising listings, popular vaults, feeds, LLM tasks, …; `docs/ARCHITECTURE.md:95-104`) |
| Preferences | Defaults on `Account._defaults` (`r2/r2/models/account.py:81-160`), validators in `PREFS_VALIDATORS` (`r2/r2/lib/validator/preferences.py:65`), form in `r2/r2/templates/prefoptions.html`, browser-side options in `r2/r2/public/static/js/enhancements.js` (config from `r2/r2/lib/template_helpers.py:300-330`) |
| Listings and sorts | `r2/r2/controllers/listingcontroller.py`; what a member may see is decided per item in `Link.keep_item` (`r2/r2/models/link.py:353-410`) and `Comment.keep_item` (`link.py:1553-1573`) |
| Moderation | Vault settings `POST_site_admin` (`r2/r2/controllers/api.py:3168`), user lists `POST_friend` (`api.py:1274-1527`), mod log `r2/r2/models/modaction.py`, AutoModerator `r2/r2/lib/automoderator.py` |
| API | OAuth2 with scopes (`r2/r2/models/token.py:109`, `r2/r2/controllers/oauth2.py:664-671`); JSON listings through `r2/r2/lib/jsontemplates.py`; `/api/v1/me/prefs` reads and writes every preference in `PREFS_VALIDATORS` automatically (`r2/r2/controllers/apiv1/user.py:54,79,132`). Every new setting below is exposed there without extra work, and every UI-only restriction must also be enforced in the API handler. |

**Replaced or removed from upstream r2** (`docs/ROADMAP.md:9-79`): Pylons
and Paste (own shim), snudown (markdown-it-py), pycassa
(`cassandra_compat`), Solr and CloudSearch (OpenSearch), reddit's payment
and gold-subscription code (own providers), reddit's private ad services
(AdSense and self-sold posts), upstart (systemd), the separate mobile
interface. "subreddit" is "vault" (`/v/`).

## 2. Summary

| # | Feature | Already exists? | Effort | Risk | Schema/data migration? | Recommendation |
|---|---|---|---|---|---|---|
| 1 | Username changes | No | XL (L for the small version) | High | Yes: a former-names store, search reindex, name-keyed data | **Not planned** (decision); instead, key everything by account id (M) |
| 2 | Per-vault "no downvotes" | Partly: an unused `contest_mode_upvotes_only` flag | M | Med | No | **Done** ("off" only, as decided) |
| 3 | Content filtering | Mostly, for posts | M | Low | No | Do now (comments and mute) |
| 4 | Private profile history | No (only votes can be private) | M | Med | No | Do now (simple version) |
| 5 | Random vault | Yes, fully | none | Low | No | Done already |
| 6 | Default sorts | For comments yes; for post listings no | M | Low | No | **Done** |
| 7 | Comment threading UX | Mostly | S | Low | No | Do now (gaps only) |
| 8 | Link previews in comments | The safe fetcher and title extractor exist | L | High | New Cassandra view (created on first use) | Later |
| 9 | Vault discovery filters | Partly: the vault index has the fields; no topics | M (L with topics) | Low | Topics: new vault attribute and backfill | Later (no-topics version now) |
| 10 | Pre-submit rule check | AutoModerator runs; no dry run; an LLM task already judges posts against rules after posting | M | Med | No | Small version **done**; rest later (the LLM check first) |
| 11 | Moderator improvements | Partly | S | Low | No | **Done** |
| 12 | Ad/sponsored post opt-out | Ads exist; opt-out is gold only | S | Low (revenue question) | No | Per-post hide already worked; a bug that stopped sponsored posts **fixed**; the gold question open |
| 13 | Profile links | No | S-M | Med | No | Do now |

## 3. The features

### 1. Username changes

**Decision (2026-12-15): members can't rename themselves.** What's worth
doing instead, while the site has few members, is moving everything that
keys on a username to the account's id, sized for a site the size of
reddit. That plan is under [Keying by account id](#keying-by-account-id)
below. Later, an admin-only rename may be added for the odd exception or
request: the small version under **Approach**, with the old name
redirecting and never reused. It comes after the id work, which removes
most of what a rename would have to rewrite. The rest of this section is
the original research.

**Current state.** There is no rename path: no function or endpoint
changes `Account.name`. The name is the account's identity in several
places, not only its display:

- **Lookup by name.** `Account._by_name_cache` is memoized on the
  lowercased name (`r2/r2/models/account.py:468-483`); `_by_name` and
  `_names_to_ids` use it (`:485-503`). `register` refreshes it for a new
  name (`:1028-1050`).
- **Names are never reused.** Sign-up refuses a deleted account's name
  (`r2/r2/lib/validator/validator.py:1791-1795`), so names are already
  permanent identifiers.
- **Staff permissions by name.** Admins, sponsors and employees are
  username lists in live config (`r2/example.ini:840`,
  `r2/r2/lib/app_globals.py:765-770`), and 33 places check
  `name in g.admins` and the like. A renamed admin loses admin; anyone who
  got the old name would gain it.
- **AutoModerator's account** is found by name (`g.automoderator_account`,
  `r2/r2/lib/automoderator.py:86-99`), as are the feed bots excluded from
  search (`opensearch.py:488`).
- **Data keyed by name:** a member's user tags (`r2/r2/lib/user_tags.py:50-60`,
  lowercased username keys), the "users" listing filter
  (`r2/r2/lib/listing_filters.py:121,146-149`, compared with
  `author.name`), and admin notes about an account (`AdminNotesBySystem`
  row key `user:<name>`, `r2/r2/models/admin_notes.py:71-72`, written by
  account deletion at `account.py:1186-1194` and by /admin/users through
  `api.py:7245-7259`).
- **Search.** Post documents carry `author` as a keyword
  (`opensearch.py:95`), searched with `author:` (`:233`).
- **URLs.** `/user/:username/...` (`r2/r2/config/routing.py:195-217`);
  `/u/name` mentions in markdown are text (`r2/r2/lib/markdown.py:49-54`),
  so old posts and comments keep linking to the old name.
- **Rendered HTML (inferred).** `author` is left out of the render cache
  key (`r2/r2/models/printable.py:45`) while `author_id` is in it. If the
  tagline's name is baked into cached HTML, renamed authors would show the
  old name until those fragments expire. Needs checking in
  `wrapped.pyx` and the tagline templates.

By id, and so unaffected: moderators, contributors, bans and mutes
(Relations), messages, mention notifications
(`r2/r2/lib/butler.py:36-62`), votes, mod log targets, OAuth tokens.

**Approach.** A self-serve rename touches everything above. The smaller
version that captures most of the value is an admin-only rename on
/admin/users, with the old name reserved forever and redirected:

1. Refuse to rename staff (or update the live config lists in the same
   step) and system accounts (`system_account`, AutoModerator).
2. Set the new name under the `account_register` lock `register` uses
   (`account.py:1031`), check it with `VUname`, and refresh the memoized
   lookup for both names.
3. Keep the old name: a Cassandra view `AccountsByFormerName` (lowercased
   old name → account id). `VUname` refuses names in it;
   `/user/<old>` redirects to the new name.
4. Rewrite the name-keyed data: the member's own admin notes row; other
   members' user tags and filters (see below); queue a reindex of the
   member's posts (`search_q`).
5. Log it in the account's admin log.

Self-serve renames later need a rate limit (one per N days, kept on the
account), a confirmation through two-factor (`/two_factor/confirm`), and
a decision on whether the old name ever frees up (recommended: never).

**Migration and backfill.** The new view needs no backfill. Name-keyed
data in other members' preferences can't be rewritten cheaply: there is
no index of who filtered or tagged whom. Two options: store ids instead of
names for user filters and tags (a migration of every account that has
any, done lazily on read), or resolve `AccountsByFormerName` when matching.
The id migration also closes the filter evasion below, and should come
first.

**Caching.** The memoized lookups for both names; account thing cache;
possibly render cache fragments (inferred above). Profile pages for
logged-out visitors are cached for 30 seconds
(`logged_out_page_cache_seconds`, `r2/example.ini`).

**Performance.** Reindexing a prolific author's posts is a queue job, not
a request. Redirect lookups are one Cassandra read on a 404 path.

**Security and abuse.** Staff names in live config are the serious one: a
name freed by a rename and registered by someone else becomes staff.
Keeping old names reserved forever removes that. Others: impersonation
(rename to look like a moderator or a well-known member), evading user
filters and tags (they match the name), dodging reputation, and squatting
on desirable names if old names are ever released.

**API.** `/api/v1/me` and every JSON listing report the current name;
clients caching names will show the old one until refreshed. A rename
endpoint should be admin-only at first.

**Open questions.** Self-serve at all, or admin-only? Do old names ever
free up? Should `/u/old` mentions notify the renamed member?

#### Keying by account id

**The id is already big enough.** Every thing's id, accounts' included,
is a 64-bit `BIGINT` primary key (`thing_id`, `r2/r2/lib/db/tdb_sql.py:236-238`;
data and relation tables `:259-275`), up to 9.2 × 10^18, far beyond
reddit's account count (inferred: reddit's own account ids are 8–9
base-36 characters, under 36^9 ≈ 10^14). Its text form is the id36
(`account._id36`) or the fullname (`t2_` + id36, up to 15 characters).
Keep ids as those strings everywhere outside Python and SQL: a 64-bit
number doesn't fit a JavaScript number exactly past 2^53.

**What keys on a name today, to move:**

| Where | Now | Move to |
|---|---|---|
| Staff lists (admins, sponsors, employees) | `employees = name:permission` in live config (`r2/example.ini:840`), matched by lowercased name (`PermissionFilteredEmployeeList`, `r2/r2/lib/app_globals.py:145-161`) | Accept `t2_…:permission` too; /admin/config writes fullnames; a renamed or freed name then can't carry staff rights |
| The members' "users" listing filter | `pref_filter_users`, lowercased names (`listing_filters.py:121,146-149`) | Account ids; read old entries by name and rewrite them as ids the next time the preference is saved (lazy, no batch job) |
| User tags | keyed by lowercased name (`user_tags.py:50-60`) | Keyed by id, the same lazy way; the page still gets names to match (`for_page`) |
| Admin notes about an account | row `user:<name>` (`admin_notes.py:71-72`, `account.py:1186-1194`) | `user:<fullname>`; read both while old rows remain |
| Scheduled unbans and unmutes | Cassandra columns named by user name (`VaultTempBan.cancel_colkey`, `vault.py:2961-2962`; `MutedAccountsByVault.cancel_colkey`, `:3083-3084`) | By id36; pending schedules (at most 999 days of bans, 28 of mutes) keep their old column, so read both until they've run out |
| Search filters on authors | the feed bots by `author` (`opensearch.py:488`) | `author_fullname`, already indexed (`:96`, used at `:538`) |
| AutoModerator's account | found by name (`automoderator.py:86-99`) | Fine as is: a system account the installer makes; names are never reused (`validator.py:1791-1795`) |

Names stay what people type and see (`/u/name`, `/user/name`, mentions);
only stored references move. Since names are never reused, nothing is
broken today; this removes the "a name in a list means that account"
assumption before it can bite, and while the data to convert is small.

**Other limits to check at reddit's size.** The short link route
`/<id36>` only accepts 1–6 characters (`r2/r2/config/routing.py:576-577`),
which stops working past 36^6 ≈ 2.2 billion posts; reddit is past that
(its post ids are 7 characters). Widen it to 13. A search for other
fixed-width id assumptions (regexes, 32-bit packing) found nothing else;
`fullname_regex` takes any length (`validator.py:992-1001`).

**Effort.** M: each row above is small, but staff lists and schedules
need the read-both period. No schema change.

### 2. Per-vault option to disable or hide downvotes

**Current state.** Votes are taken by `POST_vote`
(`r2/r2/controllers/api.py:2708-2760`), which checks votability, promotion,
archiving and timeouts, but nothing per vault. Arrows are drawn by
`arrow()` and `midcol()` (`r2/r2/templates/printable.html:220-260`). The
vault default `contest_mode_upvotes_only` (`r2/r2/models/vault.py:266`)
only changes the displayed score of comments in contest mode
(`r2/r2/models/link.py:1935-1943`), and nothing in the UI or
`POST_site_admin` sets it.

Downvotes already show little: JSON listings report `downs` as 0
(`r2/r2/lib/jsontemplates.py:817,953`), but posts show an upvote
percentage (`r2/r2/templates/linkinfobar.html:53`, JSON `upvote_ratio`,
`jsontemplates.py:856`), and members can show their downvoted list
(`votes_visible`, `r2/r2/lib/pages/pages.py:2446-2454`).

**Sorting.** All sorts are computed from up and down counts
(`r2/r2/lib/db/_sorts.pyx`): score `ups - downs` (`:45`), hot (`:48-62`),
controversy (`:64-72`), confidence/"best" (`:74-103`), Q&A (`:105-140`).
With no downvotes:

- hot and top become upvote counts: they still work;
- confidence ranks by ups alone, which still orders comments sensibly but
  loses its "ratio" meaning (inferred from the Wilson formula);
- controversial is 0 for everything: hide that sort in such vaults;
- /v/all ranks every vault's posts together, so a vault without downvotes
  gets a systematic lift there. The front page and multis normalize hot
  per vault (`r2/r2/lib/normalized_hot.py`), which limits it.

**Approach.** A vault setting `downvotes` with three values: `on`
(default), `hidden` (no down arrow or upvote percentage; votes still
count), `off` (no down arrow, and `POST_vote` refuses `dir=-1` in the
vault with 403). `off` is the version that keeps sorts honest; `hidden`
alone lets members who use the API or old pages keep downvoting.
Add it to `Vault._defaults`, `POST_site_admin`'s validators
(`api.py:3138-3165`), the vault settings form
(`r2/r2/templates/createvault.html`), the `arrow()` template, the
linkinfobar percentage, and the sort menus (no "controversial" when off).
Log the change as `editsettings`.

**Migration.** None. Existing downvotes stay; turning `off` on should
either keep them (simplest) or queue a recount that ignores them (L
effort, not recommended).

**Caching.** Arrows are part of rendered posts and comments, which are
cached by their own attributes; put the vault's setting on the wrapped
item (as `contest_mode` is) so it's in the key.

**Abuse.** Vaults that ban downvotes are easier to brigade with upvotes;
reports and moderation are the remaining check. Make it a moderator
choice, logged.

**API.** `POST_vote` must enforce `off`; the vault's `about.json` should
report the setting so clients hide the arrow.

**Open questions.** Should `hidden` exist at all, or only `off`? Should
the site (/admin/config) be able to cap it, e.g. forbid `off` in default
vaults?

**Done**, as `off` only (decided: with `hidden`, scores would read wrong
and API clients could keep downvoting). See [5. Progress](#5-progress).

### 3. User-level content filtering

**Current state.** Most of this exists for posts:

- **Listing filters** (`r2/r2/lib/listing_filters.py`): title keywords and
  users for everyone; domains and vaults for gold members and admins
  (`:44-47,78-83`); 200 entries of 100 characters each (`:34-35`).
  Applied in `Link.keep_item` (`r2/r2/models/link.py:403-406`); added from
  the hide button's menu ("posts by …", `api.py:323`,
  `enhancements.js` `hideMenu`). Preferences form
  `r2/r2/templates/prefoptions.html:424-436` and `:63-80`.
- **Hide** (per post, Cassandra; `link.py:369`), score thresholds and
  hide-upvoted/downvoted (`:371-386`), AI labels (`:388-396`), feed bots
  (`:398-401`).
- **Block** (`enemy` relation, `account.py:1062-1063`): drops the
  member's posts (`link.py:365`), comments outside comment pages
  (`link.py:1570-1571`), collapses their comments in threads with "blocked
  user" (`link.py:1889-1893`), and stops their messages and replies
  (`link.py:1485-1486,2542-2545,2930-2931`).
- **/v/all filter** (`/me/f/all`, `r2/r2/lib/pages/pages.py:6500`,
  `r2/r2/models/vault.py:1851`).

Gaps: keyword and user filters don't apply to comments
(`Comment.keep_item` only checks blocks); "mute" (hide without blocking
messages) is missing between "filter posts" and "block"; there are no
topics; vault filtering is gold-only.

**Approach.**

- **Comment filtering.** Apply the keyword list to comment bodies and the
  user list to comment authors, collapsing rather than removing (as
  blocking does at `link.py:1889-1893`), so threads keep their shape and
  the member can open one.
- **Mute.** The existing user filter already is a mute for posts; make it
  cover comments too (collapse, "muted user"), and say on the form that
  block is the stronger option. No new relation needed.
- **Higher cap on muted vaults.** Raising `MAX_ENTRIES` is a one-line
  change; the open question is whether vault filtering stays a gold perk.
- **Topics** need vault topics first (see #9).

**Where filtering belongs.** At render time per member, as now:
`keep_item` runs on wrapped items after the shared, cached listings are
read, so filters don't fragment the listing caches. Doing it at query
time would mean per-member listings (expensive); at cache time it would
leak one member's filters into another's page.

**Migration.** None for comments or mute. Converting the users list to
account ids (recommended before #1) is a lazy migration on read.

**Caching.** The collapse state must be outside the comment render cache
key, or part of it per member. Blocked users' collapse is computed in
`add_props` each request (`link.py:1889`), so following that pattern
works.

**Performance.** One compiled regex per request (`listing_filters.py:114-130`)
run over each comment body: fine for a 500-comment page; worth a check on
the largest threads.

**Abuse.** Filters are evadable by spelling (keywords) and, today, by
renaming (users). Ids fix the second.

**API.** Comment listings in JSON should mark filtered comments the same
way as collapsed ones, so clients don't show them expanded.

**Open questions.** Should comment filtering be on by default for
existing filter lists, or a separate checkbox? Keep vault filters
gold-only?

### 4. Hide comment and post history on the profile

**Current state.** Overview, comments and submitted are public
(`UserController.query`, `r2/r2/controllers/listingcontroller.py:902-955`).
Only votes can be private (`votes_visible`, `pages.py:2446-2454`, checked
at `listingcontroller.py:935,1071`); saved and hidden are owner-only
(`:1073-1076`). `pref_hide_from_robots` exists (`account.py:90`).

**Approach (simple version).** A preference `pref_private_history`: when
on, other members see an empty overview, comments and submitted list with
"this member keeps their history private", and logged-out visitors the
same. The owner, admins, and moderators of a vault (only for that vault's
items) still see it. Also leave the member's posts out of `author:`
search for others (`opensearch.py:233`, an extra filter on that term), and
out of user RSS (same controller).

**"Only in vaults the viewer shares"** is a bigger change: filter the
profile listing by the viewer's subscriptions in `keep_fn`. The profile
listings are precomputed per author, so heavy filtering means paging
through many items to fill a page (`IDBuilder` skips them). Workable for
small subscription lists; ship the simple version first.

**What can't be hidden.** Each post and comment is still public where it
was made, with the author's name. The preference hides the index, not the
content; the form should say so.

**Migration.** None.

**Caching.** Logged-out profile pages are cached for 30 seconds; the
preference changes what they show, so turning it on takes up to that long.

**Abuse.** Spammers and harassers hide their history from the people
judging them. Moderators and admins must keep seeing it (above), and the
report and modmail views should link the history.

**API.** `/user/<name>/overview.json` and friends follow the same check;
`about.json` can carry `history_private`.

**Open questions.** Should moderators see history in all vaults or only
their own? Gold-only?

### 5. Random community button

**Current state: done.** `/v/random`, `/v/randnsfw` and `/v/myrandom`
(gold) are handled in `tippr_base.py:1454-1471`, drawing from the popular
vault lists that `Vault.update_popular_vaults` keeps
(`r2/r2/models/vault.py:1167-1186,1212-1241`) and leaving out the site's
working vaults (`:1188-1210`) and the member's own subscriptions. The
header bar shows "random", "randnsfw" inside an 18+ vault, and "myrandom"
for gold (`pages.py:3017-3030`). `/random` (front controller) is a random
post (`r2/r2/controllers/front.py:169-195`).

**Possible tweak (S).** `randnsfw` only appears inside an 18+ vault
(`pages.py:3021-3022`); show it to over-18 members everywhere if wanted.
`/v/randnsfw` for someone not over 18 leads to the over-18 question, as
any 18+ vault does (inferred from `front.py:313-318`; not traced for
vault listings).

### 6. Default sort control

**Current state.**

- **Comments:** explicit `?sort=` first; then the post's or vault's
  suggested sort unless the member ticked "ignore suggested sorts"
  (`front.py:456-468`, `Link.sort_if_suggested` `link.py:1092-1106`,
  `pref_ignore_suggested_sort` `account.py:156`); then the member's
  `pref_default_comment_sort` (`front.py:290-295`, default `confidence`,
  `account.py:98`). The vault setting is `suggested_comment_sort`
  (`vault.py:236`, `createvault.html:427-431`).
- **Post listings:** `/` is always hot (`routing.py:210,333`), in vaults
  too (the vault prefix is stripped by `VaultMiddleware`,
  `r2/r2/config/middleware.py:267-279`). There's no "best" for posts.

**Approach.** Mirror the comment design for listings: a vault setting
`default_link_sort` (hot, new, top, rising), a site default on
/admin/config, and a member preference with an "ignore vault defaults"
box. Route `/` to a small controller that picks the sort and renders that
listing (not a redirect, so URLs stay clean).

**Caching.** Logged-out pages are cached by path; the default must be
resolved before that cache is read or keyed into it. Per-member defaults
only affect logged-in pages, which aren't page-cached.

**Performance.** None: each sort already has its cached listing.

**API.** `/hot.json` etc. are explicit; `/.json` should follow the same
choice. Vault `about.json` gets `default_link_sort`.

**Open questions.** Is "best" for posts wanted? It would be a new sort
(confidence on posts), a new precomputed listing and job: L effort.

**Done**, with one change from the approach above: anything but hot is a
redirect from the bare address to that sort's own (`/v/name/` →
`/v/name/new/`), not a listing rendered in place. Rendered in place, the
hot tab would stay highlighted and pagination links would mix sorts. See
[5. Progress](#5-progress).

### 7. Improved comment threading UX

**Current state: mostly there,** as preferences under the reading
features (`r2/r2/public/static/js/enhancements.js`):

- comment navigator (top-level, submitter's, yours, new, with links;
  `:988-1070`);
- parent comment on hover (`:835-876`) and the "parent" link
  (`r2/r2/templates/printablebuttons.html:548`);
- hide child comments (`:373-431`), keyboard navigation (`:165-371`);
- new-comment counts per post (`:878-986`) and highlighting new comments
  since a chosen visit (`r2/r2/public/static/js/ui.js:285-300`,
  `front.py:346-354,450-451`), which is gold-only, or in vaults the member
  moderates (`prefoptions.html:580-620`);
- collapse below a score (`pref_min_comment_score`, `link.py:1886-1888`),
  deleted-comment collapse per vault (`collapse_deleted_comments`).

**Gaps and quick wins (S each).**

- Make "highlight new comments" free; it's the single most-asked part of
  this request, and everything is built (decision, not code).
- "Collapse replies below depth N" as a preference (client-side, like
  hide child comments).
- A "next/previous top-level comment" pair of buttons for phones, where
  keyboard navigation doesn't help.

**Caching and API.** All client-side; nothing changes in rendered HTML.

### 8. Link previews in comments

**Current state.** The pieces exist for posts:

- `r2/r2/lib/safe_fetch.py` connects only to public addresses, checked
  after DNS resolution and on every redirect, http and https only
  (`:1-120`). The scraper (`r2/r2/lib/media.py:219-247`) and "suggest
  title" (`r2/r2/lib/utils/utils.py:256-288`, reading at most 11 KB) use
  it.
- `POST_fetch_title` is rate limited per IP and user
  (`api.py:880-895`).
- Media for post URLs is cached in `MediaByURL` (`media.py:335-410`).

Nothing fetches URLs in comments.

**Approach.** Fetch server-side, never from the reader's browser:

1. When a comment is saved, queue its first few URLs (e.g. 3) on a new
   queue, or on `scraper_q`'s pattern (`queues.py:78,126`).
2. A consumer fetches each URL through `safe_fetch` (title, description,
   site name; an image only if thumbnails are wanted, re-encoded and
   stored like post thumbnails), and stores the result in a Cassandra view
   keyed by a hash of the normalized URL, with an expiry.
3. Show previews client-side: the comment HTML stays as it is (so the
   render cache is untouched), and a script asks one endpoint for the
   previews of the links on the page, returning only what's cached.

**Security.** SSRF is handled by `safe_fetch`; also cap the response
size and time as `get_title` does, refuse non-HTML, and never fetch at
render time. Privacy: server-side fetching means readers' addresses never
reach the linked site; serve preview images from the site's own media, not
hot-linked. Abuse: previews are a way to dress up spam and phishing links
(a trusted-looking title for a bad URL), so skip previews for new or
low-karma accounts and for banned domains, and let moderators turn them
off per vault. The fetcher can be pointed at a site to load it; rate limit
per domain.

**Performance.** One fetch per distinct URL per expiry period, off the
request path.

**API.** A `previews` field on comments in JSON, or a separate endpoint.

**Open questions.** Titles only, or images too? Opt-in per vault, or on by
default?

### 9. Community discovery filters

**Current state.** `/vaults/{popular,new,gold,default,featured}`
(`listingcontroller.py:1555-1700`; popular sorts by `_downs`, which the
vault-pops job sets to activity, `r2/r2/lib/vault_pops.py:29-38`),
`/vaults/search` (OpenSearch), and Explore recommendations
(`front.py:235-245`). The vault search index already holds `type`,
`language`, `link_type`, `over18`, `activity` and `subscribers`
(`opensearch.py:130-145`). Vaults have no topic or category attribute.

**Approach.**

- **Now (M):** filter and sort controls on `/vaults/search` and the
  directory: size (subscriber buckets), activity, content type
  (`link_type`), language, 18+. These are OpenSearch filters on fields
  already indexed.
- **Topics (L):** a `topics` vault attribute (a fixed list the site
  defines on /admin/config), set by moderators in vault settings, indexed
  as a keyword. Existing vaults need a backfill: by admins, or suggested
  by the site's language model (/admin/vaults already has "draft a
  description and sidebar", `CHANGELOG.md:24`) and confirmed by a person.

**Caching.** Directory pages are query-cached for 5–60 minutes
(`listingcontroller.py:1585-1650`); filtered searches go to OpenSearch.

**Abuse.** Moderators picking popular but wrong topics to get seen; admins
need to be able to override.

**API.** `/vaults/search.json` gains the filter parameters.

**Open questions.** Who owns the topic list? Can a vault have several?

### 10. Pre-submit rule check ("Post Check")

**Current state.** AutoModerator is in this fork and on by default: the
installer runs its consumer unless `TIPPR_AUTOMODERATOR_NAME=off`
(`install/tippr.sh:2057-2066`). It reads each vault's
`config/automoderator` wiki page (`automoderator.py:1525-1586`) and acts
on new posts and comments from `automoderator_q`
(`r2/r2/config/queues.py:132`). Checking and acting are separate:
`Rule.check_item` (`automoderator.py:1428-1440`) returns whether a rule
matches, `perform_actions` (`:1442`) does the rest; `Ruleset.apply_to_item`
(`:339-379`) calls both. The submit page shows the vault's `submit_text`
(`r2/r2/templates/newlink.html:131-135`) but not its rules
(`r2/r2/models/rules.py`, up to 10 per vault).

Found while building the small version: vault rules as a whole were off
on every site. /about/rules, the moderators' rules page and a vault's own
report reasons are behind the feature flag `feature_Vault_rules`
(`r2/r2/controllers/front.py:1025`, `r2/r2/lib/pages/pages.py:563,3477,3510`),
which nothing in the installer or `example.ini` set, so it read as off.
The sidebar had no rules of its own (only the moderators' sidebar text),
and on phones the sidebar is in the drawer
(`r2/r2/public/static/css/responsive.less:345-351`), so the submit form
was the one place a poster would reliably see them; the sidebar now lists
them too (see [5. Progress](#5-progress)).

**Approach.**

- **Small version first (S):** show the vault's rules on the submit page
  under the vault picker. **Done**, with vault rules turned on by default
  (see [5. Progress](#5-progress)).
- **Dry run (M):** a `POST /api/check_post` that builds an unsaved Link
  from the form, runs each rule's `check_item` only, and returns which
  rules would act. Things to work around: `PerformedRulesByThing` and
  other lookups need a real fullname; rules that need media data
  (`needs_media_data`, `:803,1337`) would need a fetch, so skip them.
  Account checks (karma, age) work as they are.
- **Checked by the site's language model (M):** a new /admin/llm task,
  "post check", off until an admin gives it a server (`llm.enabled`,
  `r2/r2/lib/llm.py:309-310`). A "check my post" button on the submit
  form sends the draft's title, text or link and the vault's title,
  description and rules to `llm.ask` (`llm.py:419`), and shows which rule
  the model thinks it may break, and why. The `vault_fit` task already
  asks this question after posting, with the same inputs
  (`r2/r2/lib/vault_fit.py:77-107`, its prompt and schema at `:124-141`);
  the "reports" task has a "breaks a rule" answer (`llm.py:93`). Advice
  only: it never blocks posting, and a failed or slow call shows nothing.
  It reads the rules written for people, not AutoModerator's config, so
  it reveals nothing moderators kept private, which avoids the problem
  below. It also catches what keyword rules can't ("this is a question;
  this vault is for news"). Costs: one call per click, seconds of wait on
  the submit form, a rate limit per member, and the model can be wrong
  either way, so the wording must say "may". A draft's text is sent to
  the site's own model server, which /admin/llm already does for posts
  after they're made. A vault setting could turn it off, for moderators
  who don't want it.

**Security.** A dry run tells a spammer exactly which words or domains
get removed, then lets them rewrite until it passes. So only report rules
a moderator marked for it (a new rule key, e.g. `pre_check: "message to
show"`), never the rest, and rate limit the endpoint like
`POST_fetch_title`.

**Caching and performance.** The consumer keeps parsed rulesets per vault
in memory (`rules_by_Vault`); a web request would parse the wiki page each
time unless that's cached (memcached, keyed on the page's last edit).

**API.** The endpoint is usable by clients as is.

**Open questions.** Opt-in marking per rule, or a vault-wide "explain
removals before posting"? LLM check: on the button only, or also
automatically when the member presses submit (one more wait)? For every
vault, or only those whose moderators opt in?

### 11. Moderator improvements

**Current state.**

- **Adding an approved user** sends a fixed message from the vault
  (`notify_user_added`, `r2/r2/lib/system_messages.py:118-160`, called at
  `api.py:1525-1526`); bans already take a custom message (`ban_message`,
  `api.py:1270-1271,1517-1521`).
- **Muting** from modmail or the muted list is always 72 hours
  (`MutedAccountsByVault.mute`, `vault.py:3016-3060`, `NUM_HOURS = 72` at
  `:3019`), scheduled through `TryLaterBySubject` with a `timedelta`.
- **Mod log**: every action in `ModAction.actions`
  (`r2/r2/models/modaction.py:59-69`) is written somewhere. Gap found: a
  moderator or admin changing a post's AI label writes only to the server
  log (`api.py:1907-1913`), not the mod log.

**Approach (S each).**

- An optional message field when adding an approved user, passed to
  `notify_user_added` (as `ban_message` is), length-checked like it.
- A mute duration (e.g. 3, 7, 28 days, or until unmuted) on the mute
  forms and `POST_mute_message_author`; pass it to `TryLaterBySubject`;
  "until unmuted" is a mute without a scheduled unmute. Mention the
  duration in the message (`vault.py:3040-3050`) and the mod log details.
- A mod log action for AI label changes (`setailabel`), and any other
  vault-scoped changes found in a sweep of `api.py` handlers that check
  `is_moderator` without a `ModAction.create`.

**Migration.** None.

**API.** New optional parameters on `/api/friend` and the mute endpoint.

**Done**, all three (see [5. Progress](#5-progress)). The sweep for other
unlogged moderator changes is still to do.

### 12. Ad and sponsored post controls

**Current state.** Ads are used in two forms:

- **AdSense** (`r2/r2/lib/ad_settings.py`): never on admin pages, 18+
  vaults or posts, quarantined vaults or vaults that turned ads off
  (`vault.py:276`), nor for gold members with "hide ads" on
  (`ad_settings.py:125-138`).
- **Sold sponsored posts** in listings (`ListingWithPromos`,
  `listingcontroller.py:440-490`), with the same gold opt-out.

`pref_hide_ads` defaults on (`account.py:126`), but only gold members can
change it, and it only counts with gold
(`r2/r2/lib/validator/preferences.py:187-189`).

**Approach.**

- **Hide one sponsored post (S): already works.** Logged-in members get
  the plain "hide" button on sponsored posts too
  (`r2/r2/templates/printablebuttons.html:379-421`; only the "posts by …"
  filter menu is left out for them, `r2/r2/lib/pages/things.py:152-165`),
  and a hidden sponsored post isn't served again: `POST_request_promo`
  (`api.py:7179-7205`) builds with `promote.promo_keep_fn`
  (`r2/r2/lib/promote.py:104-107`), which skips hidden ones.
- **Found while checking: no sponsored post had been served in listings
  since January.** The srname → vaultname rename (`4e7b3d40a`) renamed
  `POST_request_promo`'s parameter to `vaultnames` but not the `srnames`
  that `r2/r2/public/static/js/spotlight.js:169` sends, so every request
  had no vaults and got nothing. **Fixed** (see [5. Progress](#5-progress)).
- **Full opt-out for everyone** is a revenue decision, not a technical
  one: `pref_hide_ads` already does it, so it's removing the gold check.
- A middle ground: "no sponsored posts in comment pages" or a cap per
  page.

**Shared with #3:** hiding a sponsored post uses the same `keep_item`
path as the other filters.

**Open questions.** Is ad-free a gold perk to keep?

### 13. Profile links

**Current state.** None: the profile sidebar (`ProfileBar`,
`pages.py:2605-2660`, `r2/r2/templates/profilebar.html`) shows karma,
gold and trophies; no bio or links. No mention of Bluesky or Mastodon
anywhere in r2.

**Approach.** An account attribute `profile_links`: up to 5 entries of
(kind, value), where kind is one of a fixed list (website, Bluesky,
Mastodon, GitHub, YouTube, …) and value is validated per kind (a Bluesky
handle or DID, a Mastodon `@user@server`, an https URL). Edited on the
profile preferences page; shown in `ProfileBar` with `rel="nofollow ugc
noopener"`.

**Migration.** None (account data attribute).

**Security and abuse.** Spam accounts will use it for link building and
phishing: nofollow, hide links for new or low-karma accounts, run the
links through banned domains (`/admin/domains`), let admins clear them on
/admin/users, and keep them out of logged-out pages' cached HTML for
suspended accounts. Optional verification (the linked profile links back
to the tippr profile) could use `safe_fetch`.

**API.** `about.json` for users gains `profile_links`; setting them goes
through a profile endpoint, not prefs (they're public, not preferences).

**Open questions.** Which kinds? Verification wanted?

## 4. Suggested order of work

**Quick wins (S, independent):**

1. ~~#11 moderator improvements: approved-user message, mute durations, AI
   label in the mod log.~~ Done.
2. #7 gaps: decide on free "highlight new comments"; collapse-by-depth.
3. ~~#10 small version: the vault's rules on the submit page.~~ Done.
4. ~~#12 hide a single sponsored post~~ (already worked; the sponsored
   post bug is fixed); decide the gold question.
5. #5 is done; the randnsfw link elsewhere is optional.

**Medium:**

6. ~~#2 downvotes per vault (`off` mode).~~ Done.
7. ~~#6 default listing sort (vault, site, member).~~ Done.
8. #3 comment filtering and mute, and **store filtered users by account
   id**, which #1 needs.
9. #13 profile links.
10. #4 private history (simple version).
11. #9 discovery filters on existing fields.

**Large, later:**

12. #9 topics, which also unlock topic filtering in #3.
13. #10 Post Check: the language model version first (it needs no
    AutoModerator changes and reveals nothing private), then the dry run
    of opt-in AutoModerator rules.
14. #8 link previews in comments.
15. ~~#1 username changes~~ (not planned). Instead, key stored
    references by account id (#1's table), together with step 8, and
    widen the short link route.

**Dependencies.** #1 depends on #3's id migration (and touches user
tags the same way). #3 and #12 share `Link.keep_item`. #3's topic
filtering depends on #9's topics. #10 builds on AutoModerator and, for its model version, on /admin/llm;
#8 and
#13's verification build on `safe_fetch`. #2 and #6 both add vault
settings to `POST_site_admin` and the vault form, so they can share one
round of settings-page work.

## 5. Progress

Everything below, and this report, is on one branch for one pull request,
`mod-and-submit-tweaks` from master, one commit each:

| Item | Commit | What |
|---|---|---|
| #11 | `209478298` | **Mute length.** The mute form (/about/muted) and modmail's "mute user" ask for 3, 7 or 28 days, or until unmuted (`MutedAccountsByVault.DURATIONS`). A permanent mute schedules no unmute. The member's message, the mod log details and a new "time left" column on the muted list say which. `mute_duration` on `/api/friend` and `/api/mute_message_author`, 3 days when not given (the old behaviour). `docs/help/muting.md` updated. |
| #11 | `67e78fcd5` | **Note when approving a submitter.** An optional note on the approved submitters form, quoted under the approval message as a ban note is (`add_message` on `/api/friend`). |
| #11 | `b251a8247` | **AI label in the mod log.** A moderator or admin changing a post's AI label is a `setailabel` mod action ("set AI label"), with the new label. |
| #10 | `f6e80a082` | **Rules on the submit page.** The vault's rules for posts under its submit text, updated when another vault is chosen; `/api/submit_text` returns them as `rules` (`r2.models.rules.submit_rules`). |
| #10 | `bc08c1274` | **Vault rules on by default.** `feature_Vault_rules = on` in `example.ini`'s live config, so /about/rules, the moderators' rules page, a vault's own report reasons and the submit page's rules work on every install. A site using `liveconfig_source = zookeeper` sets it there instead. |
| #10 | `6566f4719` | **Rules in the sidebar.** The vault's rules by name under its sidebar text, with a link to /about/rules; on phones that's the side menu. Part of `VaultInfoBar`'s cache key, so edits show (`r2.models.rules.sidebar_rules`). |
| #12 | `c940d3e56` | **Sponsored posts served again.** spotlight.js sends `vaultnames`, the parameter `POST_request_promo` reads. |
| #11 | `58a2ac9ef` | **Muting again changes the length.** Muting someone already muted, with a length, cancels the old scheduled unmute and sets the new one ("changed to …" in the mod log, "mute changed" on the form); it did nothing before. |
| #11 | `67460f5f8` | **A changed mute gets a short message**: "Your mute from v/x has changed", with the new end date or that it no longer ends on its own, instead of the whole first-mute message again. |
| — | `7456c9fed` | **Explore's feedback recorded again.** The same rename left `recommender.js` sending `srnames` to /api/recommend/feedback (which reads `vaultnames`), so "dismiss" and clicks on /explore were dropped. A search of the JS and templates found no other old `sr*` request fields. |

**Tested:** the unit tests at each commit (917 before, 928 now; new
tests in `r2/r2/tests/unit/models/mute_test.py` and `rules_test.py`); the
changed templates and `tippr.less` compile. **Not tested:** any of it in
a browser or on a running site. Before merging, on a test instance:

- the mute dropdown on /about/muted and in modmail, and muting again to
  change the length;
- the rules on the submit page changing with the chosen vault, and the
  sidebar list;
- a sponsored post showing in a listing (needs a live test campaign; none
  has been served since January, so this matters most);
- dismissing a vault on /explore.

Also on the `feature-feasibility` branch: #10's language model version
(above), added at the maintainer's suggestion.

**Still open from these items:** the sweep for other unlogged moderator
changes (#11), the gold question for ads (#12), and the dry run and model
versions of Post Check (#10).

### #2 and #6 (first built on `vault-downvotes-and-sort`, now on the same branch)

| Item | Commit | What |
|---|---|---|
| #2 | `fb11a87e8` | **Downvotes off per vault.** A "no downvotes" setting (`downvotes_disabled`): the down arrows are hidden (`.midcol.no-downvotes`, with voting.js dropping the click, keyboard navigation's too), and /api/vote refuses `dir=-1` there with 403. A downvote cast before still shows and can be taken back. The upvote percentage and the controversial sort (tab and comment sort) are left out there. Logged as `editsettings`; in about.json. |
| #6 | `6a6fc92c0`, `08ecee7fe` | **Default sort for posts.** Hot, new or top (rising left out: it's often empty in a small vault) for a listing's own address (`r2/r2/lib/default_sort.py`): the vault's choice first unless the member ignores suggested sorts, then the member's ("sort posts by" in preferences), then the site's (`default_listing_sort`, /admin/config), then hot. A 302 to that sort's address for pages only; `/.json` and `/.rss` stay hot. The hot tab links to `/hot` when hot isn't the default. Logged-out visitors get the vault's or site's choice, so the page cache is unaffected. |

**Tested:** unit tests (937 on the combined branch; new in
`default_sort_test.py` and `menus_test.py`); the changed templates and `tippr.less` compile. **Not
tested** in a browser. To try on a test instance: turn "no downvotes" on
for a vault and check posts, comments, the comment sort menu, keyboard
`z` and an API downvote (403); choose a default sort as a vault, as a
member and on /admin/config, and check the front page, a vault, a multi
and the hot tab.
