# Security model

Who and what a tippr site trusts, where the boundaries are, and what's
known to be missing. To report a vulnerability, see
[SECURITY.md](../SECURITY.md).

## Who can do what

| Who | Trusted with |
|---|---|
| **The server's root** | everything: `/etc/tippr/secrets.env` (root only), the ini, the data stores, backups |
| **Admins** (`employees = name:admin` in the live config) | in admin mode, everything the admin pages do: site settings, payment, sign-in and email keys, model servers, feeds, backups (the whole site's data), server updates, any account or vault |
| **Staff** (`employees`) | `/traffic`, and the support categories granted on `/admin/support/staff` |
| **Moderators** | their own vaults |
| **Members** | nothing: what they post is shown through the markdown sanitizer, and the links they give are fetched only from public addresses |
| **OAuth apps** | the scopes a member granted them; they're never asked for two-factor |
| **Feeds** | nothing: their items are content like a member's. A feed's address is an admin's, and is fetched as given |
| **Model servers** | nothing: what a model answers is checked (below) |

### Admin mode

An admin acts as an ordinary member until they turn on admin mode
(`/adminon`). In production that needs two-factor: a code or a passkey
each time, unless the browser was marked "remember this computer" (7
days, `OTP_COOKIE_TTL`), or the password where two-factor is turned off
(`disable_require_admin_otp`, development only). The admin cookie is
HttpOnly, lasts the browser session, at most 9 hours
(`ADMIN_COOKIE_TTL`), and ends after 15 minutes idle
(`ADMIN_COOKIE_MAX_IDLE`). `require_two_factor_staff` on `/admin/config`
makes moderators and staff turn two-factor on before their tools work.

## Signing in

- Passwords are stored as bcrypt hashes. Failed logins are throttled per
  account and address.
- Two-factor: authenticator apps, passkeys and recovery codes; 10 codes
  checked per account per 10 minutes. Passkeys belong to the site's
  https address, so a new domain means adding them again.
- "Confirm it's you" (`/two_factor/confirm`) asks for a code before the
  security page, the password and email page and admin mode, and within
  the last 5 minutes for turning two-factor off or deleting the account.
- A linked Google, Facebook, GitHub, Discord or Apple sign-in only ever
  signs in to an account that linked it.

## Requests

- nginx does TLS and takes the client's address from `X-Forwarded-For`
  only when it comes from a trusted proxy (Cloudflare's addresses, or
  `TIPPR_EXTERNAL_PROXY`). gunicorn listens on 127.0.0.1 only.
- Every form or API call that changes something carries a CSRF token. A
  handler has to say how it handles CSRF or the app won't start
  (`r2/lib/csrf.py`); the exempt ones are logins, webhooks and read-only
  calls.
- Cookies are Secure on an https site, SameSite=Lax, and the session and
  admin cookies HttpOnly. Pages are sent with `X-Frame-Options:
  SAMEORIGIN` and `X-Content-Type-Options: nosniff`. nginx adds HSTS when
  it does TLS; behind an external proxy, that's the proxy's job.
- `/health` tells anyone outside the server and its private network only
  that the site is up; the versions, `/health/caches` and `/health/ads`
  are for inside callers.

## What the server fetches

| Fetch | Guard |
|---|---|
| A member's link: previews, thumbnails, "suggest title", its text for the second look | public addresses only, redirects included (`r2/lib/safe_fetch.py`): no 127.0.0.1, LAN or cloud metadata address |
| Feeds, model servers, payment providers, email, GitHub releases | none: an admin set the address |

## Language models

The model servers an admin adds on `/admin/llm` are sent feed items,
untrusted accounts' new posts and comments, the pages linked by those
CleanTalk held, reported posts and comments,
and support tickets, and every prompt and answer is kept 30 days on
`/admin/llm`. Use servers you run, as the page says.

Anything a model reads may try to steer it, so its answers are only
allowed to do little:

- Sorting a feed item can only pick one of the vaults the admin listed,
  or none; the NSFW check can only mark an item NSFW.
- The spam check only puts a post or comment in the spam queue, where
  moderators see it, or advises.
- The second look at what CleanTalk held reads the page a stranger linked
  to. Text the page hides is left out, the rest is marked off in the prompt
  as something to judge, and the most a page that fools it gains is its post
  let out: only in "act" mode, at most 2 per account ever, and still listed
  on `/admin/queue` until a moderator decides. A page can still show the
  site's fetcher something else than its visitors.
- Report advice is shown to moderators; support help is a note and a
  draft reply for staff, never sent. Both are escaped when shown.
- A call that fails is treated as no model.

## Payments

A provider's webhook isn't believed: it's only a cue to ask the provider
about the payment with the site's own key (`payments.sync`), so a forged
one does nothing.

## Updates and backups

- `/admin/servers` updates a server to a GitHub release of `release_repo`
  (the ini), checked against the release's `SHA256SUMS` and unpacked with
  tar's data filter.
- Backups hold the database, members' email addresses, password hashes,
  the signing secrets and the keys saved on admin pages. They're the
  tippr user's, mode 0600/0700; an S3 bucket for them must be private and
  have a key of its own ([BACKUP.md](BACKUP.md)).
- Another server fetches a backup with a transfer key: shown once, stored
  hashed, expiring after 7 days, and only good for the backup's own files.

## A site split over servers

A backend takes its frontends' connections on ports 5432, 9042, 5672,
2181, 9200, 11211 and 9002 ([SERVERS.md](SERVERS.md)). PostgreSQL takes
only `TIPPR_FRONTEND_ALLOW`, with a password; RabbitMQ and ZooKeeper have
generated passwords. Cassandra, OpenSearch, memcached and the activity
service have none: anyone who reaches them can read and change the site.
Let only the frontends reach the backend (`TIPPR_FIREWALL=1`, or the
Proxmox firewall).

## Secrets

- `/etc/tippr/secrets.env` (root only) holds the generated passwords and
  signing secrets; `make ini` copies them into the ini.
- Keys saved on admin pages (payments, sign-in providers, email, model
  servers, AdSense) are kept in ZooKeeper, and are never shown again on
  their page.

## Known gaps

- No Content-Security-Policy.
- Releases aren't signed: the checksum comes from the same GitHub release,
  so it catches a damaged download, not a release made by someone who got
  into the GitHub account.
- "Remember this computer" lets admin mode go on without a code for 7
  days.
- Backups aren't encrypted by tippr; they rely on where they're kept.
- Cassandra, OpenSearch, memcached and the activity service rely on the
  network (above).
