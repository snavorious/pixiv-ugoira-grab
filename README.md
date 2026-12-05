# pixiv-ugoira-grab

An ArchiveTeam-style warrior pipeline for pixiv's ugoira (うごイラ,
animated illustrations) -- the real moving content ArchiveTeam's existing
[pixiv-2-grab](https://github.com/ArchiveTeam/pixiv-2-grab) never saves.

## Why this, why now

pixiv-2-grab (tracker `pixiv-2`) crawls `pixiv.net/artworks/<id>` pages
and the static `i.pximg.net/img-original/.../<id>_p<N>.<ext>` images they
link, confirmed directly by reading its own `pixiv.lua` source. An
ugoira's real content -- a zip of every frame plus the per-frame delay
timing that makes it animate -- is never a link anywhere in that static
HTML; it only exists behind `/ajax/illust/<id>/ugoira_meta`, a JSON
endpoint the page's own JavaScript calls at view time. `pixiv.lua` never
calls it. So pixiv-2-grab saves an ugoira's page and its still first
frame, never the actual animation.

Confirmed live: for an all-ages ugoira, both `/ajax/illust/<id>` and
`/ajax/illust/<id>/ugoira_meta` answer real data with no login at all,
and the zip URL they name (`i.pximg.net/img-zip-ugoira/...`) downloads
freely. Tested end-to-end against a real, current ugoira
(id 152753639): 49 real frames, a 4.3 MB zip, correct frame-delay
metadata.

## What's a genuine access-control gate here

A restricted (R-18/R-18G) illustration's general metadata is still
visible anonymously (confirmed live against a real R-18 artwork: title
and tags come through), but its `urls` are nulled out by pixiv itself
without a logged-in, R-18-viewing-enabled session. This project does not
attempt to get around that -- it records `restricted_needs_login`, a
real and expected outcome, not a bug. An operator may optionally supply
their own session cookie via the `PIXIV_SESSION_COOKIE` environment
variable (never bundled, never defaulted, and never anyone else's
credential) if they choose to cover that content themselves.

## Item shape and outcomes

Items are `illust:<id>` -- the same flat pixiv illustration id space
pixiv-2-grab already covers, since ugoira are not a separate id space,
just `illustType == 2` among all the rest. Most ids a tracker hands out
will turn out not to be ugoira at all; that's recorded as `not_ugoira`,
a legitimate skip, not a failure -- the regular illustration itself is
pixiv-2-grab's job, not this project's.

| status | meaning |
|---|---|
| `archived` | real zip + frame-timing data fetched |
| `not_ugoira` | a real, existing illustration, just not this project's content type |
| `not_found` | the id doesn't exist (deleted, or never issued) |
| `restricted_needs_login` | a real ugoira, genuinely access-controlled (see above) |
| `failed_zip_fetch` | transient network/server issue fetching the zip itself |

Outbound links an artist put in their own illustration description
(`ugoiracore.extract_outlinks()` -- pixiv renders `description` as real
HTML, `<a href="http...">` and all; confirmed live against a real
illustration linking the artist's own Twitter) are collected across the
whole batch and, for an operator who configures
`PIXIV_UGOIRA_URLS_BACKFEED_KEY`, submitted to ArchiveTeam's separate URLs
project -- off by default, since that key is a credential only ArchiveTeam
issues once a project is registered, which this project isn't (see
SUBMISSION.md).

## Deployment

`ugoiracore.py` and `warcutil.py` live at the repo root alongside
`pipeline.py` -- required by `grab-base-df`'s own
`Warrior.install_project()` git-clone path.

```
run-pipeline --concurrent 2 pipeline.py YOURNICKHERE
```

Environment knobs: `PIXIV_UGOIRA_DELAY` (seconds between requests,
default 1.0), `PIXIV_SESSION_COOKIE` (optional, operator's own).

## Legal / etiquette

`robots.txt` is not consulted, per this warrior family's standing
"robots.txt does not bind archival preservation crawling" convention.
