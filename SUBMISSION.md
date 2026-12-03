# Submission notes: pixiv-ugoira-grab

## 0. Why this, why now

Started from a direct claim made in this session: "ArchiveTeam's pixiv
project... did not save two specific things: ugoira and novels."
Confirmed directly, not assumed: `pixiv-2-grab`'s own `pixiv.lua` was
read in full. Its `find_item`/URL-allow logic only ever matches
`www.pixiv.net/artworks/<id>` and `i.pximg.net/img-original/.../<id>_p<N>`
-- the static page and its first-frame image. There is no reference
anywhere in that file to `ugoira_meta`, `img-zip-ugoira`, or `/novel/`.
The claim checked out.

## 1. What this project is, in brief

Two repositories, the same two-stage shape every project in this warrior
family uses:

* `pixiv-ugoira-items` (seeder): pixiv illustration ids are a flat,
  sequential space with no separate "ugoira only" index, so this walks
  the same id space pixiv-2-grab does and emits every id in range --
  `pixiv-ugoira-grab` itself decides, per id, whether it's actually an
  ugoira.
* `pixiv-ugoira-grab` (this repo): consumes `illust:<id>` items,
  determines via `/ajax/illust/<id>` whether the id is a real ugoira,
  and if so fetches its real zip + frame-timing data via
  `/ajax/illust/<id>/ugoira_meta`.

## 2. Test status

```
$ python3 -m pytest tests/   # pixiv-ugoira-grab: 19 tests, all pass
                             #   (12 ugoiracore, 7 pipeline)
$ python3 -m pytest tests/   # pixiv-ugoira-items: 9 tests, all pass
```

All offline (mocked HTTP responses, stubbed seesaw); pass on a fresh
clone.

**Live-verified against the real site, not just unit-tested**:
`archive_ugoira()` was run directly against a real, current ugoira
(id `152753639`, found via `ranking.php?content=ugoira&format=json`) --
correctly archived 49 real frames and a real 4,324,399-byte zip, recorded
into a valid WARC (13 records, confirmed via `warcio`'s own
`ArchiveIterator`). Also run against a real non-ugoira illustration
(`44525295`, `illustType: 0` -> correctly `not_ugoira`) and a clearly
nonexistent id (`999999999999` -> correctly `not_found`). The
restricted-content path was exercised against a real R-18 illustration
(`74335866`) to confirm the general `/ajax/illust/<id>` response's
`xRestrict`/nulled-`urls` shape (that id turned out to be `illustType: 0`,
not itself a usable ugoira example, but the shape of a real restricted
response was confirmed directly, which is what the `restricted_needs_login`
branch depends on).

`pixiv-ugoira-items`' frontier detection found a real bug during
development (full detail in that project's own SUBMISSION.md): a naive
single-probe binary search converged on `229`-equivalent wrong answers
because illustration/novel id existence has real, scattered gaps
(deleted/cancelled works), not the clean "exists below the frontier,
doesn't above" shape a binary search assumes. Fixed with a run-confirmed
coarse-to-fine search (`_exists_confirmed`: only treat a position as past
the frontier once an entire run of consecutive ids, not just one, comes
back not-yet-issued). Re-verified live after the fix: converged on
`152785337` as the current id ceiling, consistent with manual probing
done during development (`152772241` confirmed existing, `152800000`
confirmed not, as of 2026-12-03). A 5-id sequential seed and a 15-id
random density survey were both run live successfully.

**`run-warrior3`-equivalent validation: done.** The actual, unmodified
`run-pipeline3` (seesaw-kit 0.10.3) was run against this project, live,
end to end, against the real live site -- only the tracker (a local mock
HTTP server) and the upload target (a local `rsync --daemon`) were
mocked. One real item (`illust:152753639`, the same real ugoira used
above) went through the complete pipeline: fetched the real zip and
frame-timing data from the live site, archived correctly, produced a
real 3,861,052-byte WARC, uploaded it via a real rsync transfer under the
correct `<prefix>-<hash>-<timestamp>.<project>.<dict_id>.warc.gz` naming
convention, and got a real tracker `done` confirmation.

## 3. Still open

* **No real tracker, channel, or project id.**
* **Scale is unknown but large and sparse.** A 15-id random sample found
  0 ugoira (small-sample noise -- ugoira are a real but clearly minority
  tag among all illustrations, per pixiv's own Encyclopedia describing
  it as a 2014-introduced opt-in feature, not every artist's default
  upload type). A larger, dedicated density survey before a real
  tracker launch would give a better scale estimate than this pass's
  quick spot-check.
* **`restricted_needs_login` works (R-18/R-18G ugoira) are a real,
  deliberate pixiv access control** and are recorded as skipped, not
  attempted with any workaround, matching this family's standing "never
  bypass a real access control" line. An operator may supply their own
  session cookie via `PIXIV_SESSION_COOKIE` if they choose to cover that
  content themselves; none is bundled or assumed here.
