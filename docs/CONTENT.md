# Content: default vaults, feeds, scales, reports and AI labels

## Starter vaults

The installer runs `scripts/create_default_vaults.py`, which creates a
starter set of vaults owned and moderated by the admin account, and makes
some of them the front page defaults (what logged-out and new users see).

- Only vaults with starter feeds are defaults, so a newcomer's front page
  has no empty vaults: technology, programming, linux, selfhosted,
  cybersecurity, privacy, electronics, mechanicalkeyboards, science, space,
  gaming, cozygaming, retrogaming, anime, diy, fiberarts, thrift,
  3dprinting, food, art, music, photography, writing, aesthetics, pics,
  aww, books, comics, memes, popculture, movies, til, skincare and lgbtq.
- lgbtq is a default on purpose: tippr is meant to be a welcoming site for
  LGBTQ+ people, and the content policy bans hate based on sexual
  orientation and gender identity. dragrace exists too, but isn't a
  default.
- The rest exist without being defaults: the site's own community vaults,
  which have no feeds (tippr, asktippr), heavy news (news, worldnews,
  politics, business), and more specialised ones
  (devops, ainews, gis, marketing, sports, podcasts, videos, blogs,
  curated, design). aiart and aimusic are for AI-generated work, so art
  and music can stay human-made.

The script is safe to re-run (the installer runs it on every install and
upgrade): existing vaults are left as their moderators set them, the default
list is set when the site has none yet, and after that only defaults new to
the list are added, so a default an admin took off stays off
(`TIPPR_RESET_DEFAULTS=1` replaces the defaults with the list). Edit
the `VAULTS` list in the script to change what a new install gets. Admins
can add or remove defaults on /admin/vaults; `scripts/prune_default_vaults.py`
takes every default without a feed off the list (`PRUNE_DRY_RUN=1` to
preview).

## Feeds

Vaults can fill themselves from RSS and Atom feeds (/admin/feeds): every
5 minutes `tippr-job-feeds` checks the feeds that are due and posts their
new items into each feed's vault, from a bot account, with an optional
title prefix such as `[NASA]`. "Check soon" on a feed has the next run
check it whatever its interval; it isn't checked in the page's request,
where a sorting feed's model calls would tie up a web worker. A feed can also mark every post it makes
NSFW and give them an AI label (human-made, AI-assisted or AI-generated,
one the vault accepts); in a list for `import_feeds.py`, put `nsfw` or
`ai:generated` (etc.) on the feed's line. `scripts/starter_feeds.txt` lists public
feeds for the starter vaults. The installer adds them on a new site
(`TIPPR_STARTER_FEEDS`: `auto`, the default, adds them on a new site and
keeps the site's choice after that; `1` turns them on, `0` off), and on
upgrades adds the feeds new to the list since the last run. Feeds an admin
removed from /admin/feeds aren't added back. To add from a list yourself,

```bash
FEEDS_ADD=1 tippr-run $TIPPR_HOME/src/tippr/scripts/import_feeds.py
```

adds them (without `FEEDS_ADD=1` it only lists what it would add). It's
safe to re-run: feeds already on a vault are skipped. Feed posts get
thumbnails like any link post.

A feed is due when its interval has passed, plus 0 to 15 minutes picked
afresh after each check (the same for that wait: worked out from the feed
and when it was last checked), so feeds with the same interval, or added
together, don't all go on the same run.

Each feed posts an item once (by its id, or failing that its address). An
item's address loses its tracking tags (`utm_source`, `fbclid` and the like)
before it's posted, and the item isn't posted if that address, with or
without them, is already in the vault, from any feed or member, or a feed
posted the same title there in the last 2 days (`DUPLICATE_TITLE_DAYS`;
titles compared without case or punctuation, members' posts not included,
and feed posts from before this check don't count). A feed that sorts its
items checks its vault and every vault it sorts into, before the model is
asked, so a duplicate costs no call.

The same story told in other words ("iPhone Air 2 could get a battery
boost" and "iPhone Air 2 rumored to get a bigger battery") is caught too,
when the "same story" task on /admin/llm has a server: an item whose title
shares at least 3 words, and half of the shorter title's, with one of
those recent feed titles is shown to the model with the closest 3, and
isn't posted if it says one is the same story (`r2/lib/same_story.py`).
Titles that share little are never sent, a run asks at most 20 times, and a
failed call posts the item.

A feed whose source is paywalled can say so ("paywall" on its edit form, the
CSV's `paywall` column, `paywall` on a line): its posts get a "(paywall)" tag
after the title. So does any post whose page says it's paywalled, which the
scraper reads when it makes the thumbnail (schema.org's
`"isAccessibleForFree": false`, or `article:content_tier` "locked";
`r2/lib/media.py`). When a feed that isn't paywalled brings the same story,
by the same title from another page or in other words, as a paywalled feed
post: that post is deleted, as the post cleanup would, if nobody has voted,
commented or reported, and the free copy is posted instead; otherwise the
free copy's link is left as the feed bot's comment on it
(`feeds._free_copy`).

On /admin/feeds, feeds are listed newest first; search them, filter them
by vault, bot or status (active, paused, with errors, never checked), sort
by any column, and edit one in place. Changing a feed's vault sends its new
items there; posts it already made stay where they are.

The reports column counts the reports made on each feed's posts, by reason
(the rule reported, or "other" for a reporter's own words), so a feed that
keeps getting reported for the same thing stands out; sort by it to see the
most reported first. Counts include reports a moderator later dismissed. To
count reports made before the column existed:
`tippr-run -c 'from r2.lib import feeds; print(feeds.recount_reports())'`
(which counts every reason as written, "other" ones too).

Deleting a feed asks what happens to its posts: kept (the default), the
ones nobody voted on or commented on deleted too, or all of them. They
go as the post cleanup deletes posts: as their author would, with the
images no other post uses, and listed under recent cleanups on
/admin/cleanup. Up to 200 go at once; until the rest have (tippr-job-feeds
deletes 200 more every 5 minutes), the feed stays on the page, paused
and marked as being deleted, and then it goes.

The votes column adds up the votes and comments on each feed's posts that
are still up: upvotes besides the bot's own, downvotes, comments, and the
share of its posts that got a vote or a comment at all. Sort by comments
or interest from its heading; interest goes least first, so the feeds
nobody reads (and whose posts the post cleanup would take) come to the
top. `tippr-job-feed_stats` adds them up each hour from the posts
themselves, so a vote changed or taken back counts as it stands. To count
now: `tippr-run -c 'from r2.lib import feeds; print(feeds.recount_stats())'`.

Members can leave the feed bots' posts out altogether: "hide posts by the
site's feed bots" under content options on /prefs (`pref_hide_feed_bots`,
off by default). Like the AI preference, it applies to listings and search,
not to a post opened directly. The bots are the accounts on /admin/feeds,
looked up again every five minutes. On a site where feeds post most of what
there is, it can leave listings nearly empty.

Each run posts its new items one vault at a time in turn (and within a
vault, one feed at a time), so a run doesn't post a block of one vault's
items. The front page and multis mix vaults anyway; /v/all ranks every post together, so its hot list also
keeps two posts from one vault apart while another vault's post is close
behind.

### Sorting a feed's items with a language model

A feed whose items aren't all one topic can have a language model pick
each new item's vault (`r2/lib/feed_sorting.py`). Give the feed other
vaults under "sorting" and give the "check feed items" task a
model server on /admin/llm. For each new item the model gets the vaults'
names, titles and descriptions, and the item's title, categories, summary
and site, and answers with one of the vaults or "none". The feed can:

- **only advise** (the default): items go to the feed's vault as always,
  and /admin/llm lists what the model would have done ("its picks" on the
  feed's row), to judge it by first;
- **post where the model says**: an item goes to the vault it picked, and
  one no vault fits goes to the feed's vault, or isn't posted at all if
  the feed says so.

A vault that doesn't accept the feed's AI label is never picked (the item
stays in the feed's vault). If the server doesn't answer, or answers with
something tippr can't read, the item waits for the feed's next check and is
asked about again ("asked again at the next check" on /admin/llm); after 3
tries (`SORT_TRIES`) it goes to the feed's vault, as if there were no model.
A server that doesn't answer at all isn't asked again for the rest of the
run, so that run's other items wait too. Good vault
descriptions make the difference: they're what the model sorts by, and a
description can claim items across topics ("a deal on a gadget or a pan goes
here, not in that topic's vault"), which the model follows over the feed's
own vault.

A feed can also carry a **note to the model** (its edit form, or the CSV's
`ai_note` column, up to 500 characters): guidance about that feed's items
beyond the vaults' descriptions, such as "recipes with meat never go to
plantbased" or "sponsored posts never fit". It goes with each item the feed
sorts or checks for NSFW, and with its review, and the model is told to
follow it.

In the CSV (Import or export a list), the columns `sort_vaults`
(`retrocomputing, maps`), `sort_mode` (`advise` or `act`) and `sort_none`
(`post` or `skip`) set these. To change the feeds you have, export them,
edit the cells, and import the file with "Change feeds already on that
vault to match their rows" ticked; a file with only `vault`, `url` and the
columns to change leaves everything else as it is. (The older list of
lines takes `sort:retrocomputing+maps`, `sort-mode:act` and
`sort-none:skip`, and there a line without them turns the checks off.)

### NSFW per post

A feed that is only sometimes NSFW (a travel blog with the odd nude beach)
needn't mark every post: choose "a model says which items look NSFW" to
see its calls on /admin/llm first, then "a model marks the items it thinks
are NSFW". It goes in the same call as sorting. The model reads the title
and summary, not the pictures, and news about a subject (a law, a health
study) isn't NSFW. In the CSV: the `nsfw_check` column, `advise` or `act`
(in a list of lines, `nsfw-check:advise` or `nsfw-check:act`).

### Reviewing a feed

With the "review a feed" task given a server on /admin/llm, each feed's row
has a **review** button: the model reads the feed's newest 20 items and
says which of its vaults (its own and the ones it sorts into) each fits, if
any, with a sentence on what the feed mostly posts. The row keeps the
latest result ("reviewed 2 days ago: 70% fit"; open it for the items that
don't fit). To review every feed at once
(`r2/lib/feed_review.py`):

```bash
tippr-run -c 'from r2.lib import feed_review; feed_review.review_all()'
```

## Scales and reports

**Scales** describe what kind of post it is, not how good it is (votes say
that). Each is two ends of one difference, and a member tips it toward a
side, changes their mind or takes the tip back:

| Scale | Sides |
|---|---|
| made | human-made, AI-generated |
| depth | quick overview, deep dive |
| nature | practical, thought piece |
| evidence | data-driven, personal experience |
| tone | matter-of-fact, passionate |
| scope | niche, broad |

A scale's tally shows once the member has tipped it, so the first tips
don't steer everyone else; "see the results" shows them all, at the price
of tipping that post. The poster, the vault's moderators and admins (in
admin mode) see every tally. Fewer than three tips are listed rather than
drawn as a bar. Scales don't rank posts or go to moderators. Tips are kept
in PostgreSQL (`scale_tips`) and are in members' data exports
(`r2/lib/scales.py`).

**Reports** go to the vault's moderators. The reasons follow the
[content policy](policies/CONTENT_POLICY.md): spam or vote manipulation,
harassment or threats, hateful content, someone's personal information,
sexual content involving minors, other illegal content, impersonation,
malware, phishing or scams, breaking the site's rules, and "other" with a
short note. A vault's own rules come first. A report keeps its reason in
English, and moderators see it in their own language
(`r2/models/rules.py`).

## AI content labels

Every new post says how much AI went into it, chosen on the submit form:

| Label | Meaning |
|---|---|
| human-made | made by people, without AI |
| AI-assisted | made by people with some AI help (editing, fixes, ideas) |
| AI-generated | mostly or entirely made by AI |

AI-assisted and AI-generated posts show a small label next to the title.
Posts from before labels existed are unlabelled and treated as not AI. The
label comes from the poster; nothing tries to detect AI. The author, the
vault's moderators and admins can correct it with the post's "AI label"
button.

**Vault policy** (vault settings, "AI content"):

- any posts (labelled): the default
- no AI-generated posts: human-made and AI-assisted
- AI-assisted and AI-generated posts only

The author is held to the vault's policy when posting or relabelling;
moderators can set any label.

**User preference** (preferences, "content options"):

- show everything (with labels): the default
- hide AI-generated posts
- hide AI-generated and AI-assisted posts

Hidden posts are left out of listings and search. People always see their
own posts, and posts in an AI-only vault are always shown in that vault:
visiting one is a choice to see them.

**API:** `POST /api/submit` takes `ai_content` (`human`, `assisted` or
`generated`) and requires it. `POST /api/set_ai_label` changes it (`id`,
`ai_content`). Post JSON has `ai_content` (null when unlabelled).

**Search:** `ai:human`, `ai:assisted`, `ai:generated`, `ai:yes` (either AI
label) and `ai:no`; see [SEARCH.md](SEARCH.md).
