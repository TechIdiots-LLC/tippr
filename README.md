# Tippr

Tippr is a community site built on the classic reddit codebase, updated
for Python 3 and current Linux, and aimed at self-hosting in production.

## About

This project is based on the open-source reddit codebase, originally
released under the Common Public Attribution License (CPAL). The original
code is at https://github.com/reddit-archive/reddit.

What's different:

- **Python 3.12 on Ubuntu 24.04.** The code is ported from Python 2, with
  current dependencies and packaging.
- **One-command install.** It sets up the app and every service it needs,
  with TLS, generated passwords, systemd units, and production or
  development settings.
- **Search** with OpenSearch.
- **AI content labels:** each post is marked human-made, AI-assisted or
  AI-generated. Vaults can restrict them, and users can hide them.
- **A welcoming default community:** starter vaults leaning toward
  technology, science, making things and fun, including LGBTQ+. The
  content policy explicitly bans hate based on sexual orientation and
  gender identity.
- **Feeds:** vaults can fill themselves from RSS and Atom feeds, so a new
  site has posts from day one (starter feeds included).
- **Scales:** members tip a post toward what kind of post it is (human-made
  or AI-generated, quick overview or deep dive, and so on).
- **Two-factor sign-in** for every member: authenticator apps, passkeys
  and recovery codes, required for admin mode, and optionally for
  moderators and staff. Sign in with Google, Facebook, GitHub, Discord or
  Apple, with the site's own apps.
- **Language models you run yourself** (Ollama) for the chores: sorting
  feed items into vaults, spotting NSFW items, a second opinion on spam,
  advice on reported posts, and draft replies to support tickets. They
  advise or make small choices; people decide the rest.
- **Gold and sold ads with your own payment accounts:** PayPal, Stripe
  (cards, Google Pay, Apple Pay), Coinbase and BitPay, set up on an admin
  page.
- **Built-in reading features** that used to need a browser extension:
  night mode, infinite scroll, keyboard navigation, expanding images,
  filters, user tags, new-comment counts and an account switcher.
- **Admin pages** for site settings, email, spam protection, AdSense,
  payments, feeds, language models, cleaning up old posts, backups, users
  and vaults, and a support queue for messages to the admins, without
  editing config files.
- **Backups and server moves:** export the whole site, copy it to another
  server over HTTPS, and restore it there.
- **One server or several:** split a site into a backend and any number of
  frontends, and update every server to a new release from an admin page.
- A new look: teal theme, Noto Sans, the tippr bot.

Developed by TechIdiots LLC.

## License

This project is licensed under the Common Public Attribution License
Version 1.0 (CPAL), the same license as the original reddit code. See the
[LICENSE](LICENSE) file.

**Attribution:** Based on reddit open-source code. Original code © 2006-2015
reddit Inc.

---

## Quickstart (Ubuntu 24.04)

On a fresh server or VM, as root:

```bash
useradd -m -s /bin/bash tippr
git clone https://github.com/TechIdiots-LLC/tippr.git /opt/tippr
cd /opt/tippr
TIPPR_USER=tippr TIPPR_DOMAIN=example.com ./install-tippr.sh
```

Or use a [release](https://github.com/TechIdiots-LLC/tippr/releases): the
Docker Compose bundle ([docker/README.md](docker/README.md)) or the
Proxmox LXC template ([docs/PROXMOX.md](docs/PROXMOX.md)).

A domain ending in `.local`, `.localhost` or `.test` gets a development
install; any other domain gets production settings. For a test site, map
the name to the server in your hosts file (`192.168.1.50 tippr.local`)
and browse to `https://tippr.local`.

The admin account is `tippr`; its password is `TIPPR_ADMIN_PASSWORD` in
`/etc/tippr/secrets.env`. See [docs/INSTALL_tippr.md](docs/INSTALL_tippr.md)
for every option (TLS, Cloudflare, firewall, site name) and what to do
after installing.

## Managing a site

```bash
tippr-start | tippr-stop | tippr-restart     # the whole stack
journalctl -u tippr-paster -f                # web app logs
systemctl list-units 'tippr*'                # service status
sudo tippr-backup export --offline           # back up the site
```

## Documentation

| | |
|---|---|
| [docs/INSTALL_tippr.md](docs/INSTALL_tippr.md) | installing, options, what gets installed, AdSense |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | how the pieces fit together and where data lives |
| [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) | who a site trusts with what, and the known gaps ([SECURITY.md](SECURITY.md): reporting a vulnerability) |
| [docs/SERVERS.md](docs/SERVERS.md) | splitting a site over servers, and updating them |
| [docs/BACKUP.md](docs/BACKUP.md) | backups, moving to new servers, restoring |
| [docker/README.md](docker/README.md) | running tippr with Docker Compose |
| [docs/PROXMOX.md](docs/PROXMOX.md) | the Proxmox LXC template |
| [docs/RELEASING.md](docs/RELEASING.md) | how releases (Docker image, bundles) are built |
| [docs/ADMIN_FEATURES.md](docs/ADMIN_FEATURES.md) | admin mode and admin pages |
| [docs/EMAIL.md](docs/EMAIL.md) | outgoing email (SMTP or Gmail) |
| [docs/gold-payments.md](docs/gold-payments.md) | payments for gold and sold ads |
| [docs/STORAGE.md](docs/STORAGE.md) | where uploads are kept (disk or S3) |
| [docs/SEARCH.md](docs/SEARCH.md) | OpenSearch |
| [docs/CONTENT.md](docs/CONTENT.md) | starter vaults, AI content labels, feeds and sorting them with a language model, scales |
| [docs/PRIVACY_FEATURES.md](docs/PRIVACY_FEATURES.md) | data export and account deletion |
| [docs/ROADMAP.md](docs/ROADMAP.md) | what's planned |
| [docs/policies/](docs/policies/) | content policy, terms, privacy policy, moderator guidelines |
| [docs/help/](docs/help/) | the site's help pages (/help) |

## Contributing

Contributions are welcome. Please open an issue or a pull request; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

- **Original code:** reddit Inc. (2006-2015)
- **Python 3 migration and modernization:** TechIdiots LLC (2024-2026)
