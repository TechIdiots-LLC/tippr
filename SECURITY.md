# Security

## Reporting a vulnerability

Please report security problems in tippr privately, to
[security@tippr.net](mailto:security@tippr.net) or through GitHub's
"Report a vulnerability" on this repository's Security tab, not in a
public issue.

Say what's affected (the version or commit, and which part), how to
reproduce it, and what someone could do with it. We'll answer as soon as
we can, keep you posted while it's fixed, and credit you in the release
notes if you'd like.

This covers the tippr software: this repository, its installer, Docker
image and Proxmox template. A problem with a particular site running
tippr, ours included, goes to that site's admins as well.

## Supported versions

Fixes go into the next release. Keep a site on the latest release
(/admin/servers shows when one is out); older releases don't get fixes.

## How tippr is secured

[docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) describes who a site
trusts with what, its boundaries, and the gaps we know of.
