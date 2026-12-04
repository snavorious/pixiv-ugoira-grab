# encoding=utf8
"""ArchiveTeam warrior pipeline for pixiv ugoira (animated illustrations).

ArchiveTeam's existing pixiv-2-grab (tracker `pixiv-2`) saves a pixiv
illustration's HTML page and its static first-frame image, but never the
`ugoira_meta` JSON (frame zip URL + per-frame timing) that makes an ugoira
actually move -- confirmed directly from its own `pixiv.lua` source. See
`ugoiracore.py`'s module docstring for the full detail. This pipeline
fetches that endpoint and the zip it names directly instead.

Item names (as handed out by the tracker):

    illust:<id>     one illustration id -- most are NOT ugoira (already
                    covered by pixiv-2-grab's own static-image walk) and
                    are correctly recorded as a non-failure `not_ugoira`
                    skip; the ones that are get their real zip+timing data
                    archived here.

Ids come from the site's own flat, sequential illustration id space -- see
pixiv-ugoira-items, the companion seeder.

###########################################################################
Deployment
###########################################################################
`ugoiracore.py` and `warcutil.py` live at the repo root alongside this
file -- required by `grab-base-df`'s own Dockerfile/
`Warrior.install_project()` git-clone path, which both expect
`pipeline.py` at the repository root.

    run-pipeline --concurrent 2 pipeline.py YOURNICKHERE
"""
from __future__ import annotations

import collections
import collections.abc
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import time

for _name in ("MutableMapping", "Mapping", "MutableSequence", "Sequence",
             "Callable", "Iterable", "Container"):
    if not hasattr(collections, _name):
        setattr(collections, _name, getattr(collections.abc, _name))

import seesaw
from seesaw.config import realize, NumberConfigValue
from seesaw.item import ItemInterpolation, ItemValue
from seesaw.pipeline import Pipeline
from seesaw.project import Project
from seesaw.task import SimpleTask, LimitConcurrent
from seesaw.tracker import GetItemFromTracker, PrepareStatsForTracker, \
    UploadWithTracker, SendDoneToTracker


def _version_tuple(text):
    return tuple(int(p) for p in re.findall(r"\d+", text)[:3])


if _version_tuple(seesaw.__version__) < (0, 8, 5):
    raise Exception("This pipeline needs seesaw version 0.8.5 or higher "
                    "(found %s)." % seesaw.__version__)

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = os.getcwd()
sys.path.insert(0, HERE)   # ugoiracore.py/warcutil.py live right here, repo root
import ugoiracore                                           # noqa: E402
from warcutil import WarcWriter, SOFTWARE, fetch_zstd_dict_meta  # noqa: E402

###########################################################################
VERSION = "20261203.01"
USER_AGENT = ugoiracore.UA
OPERATOR = "Archive Team"
TRACKER_ID = "pixiv-ugoira"
TRACKER_HOST = "legacy-api.arpa.li"
MULTI_ITEM_SIZE = 20

DELAY = float(os.environ.get("PIXIV_UGOIRA_DELAY", "1.0"))

try:
    import zstandard                                       # noqa: F401
    ZSTD_DICT, ZSTD_DICT_ID = fetch_zstd_dict_meta(TRACKER_ID)
except Exception:
    ZSTD_DICT, ZSTD_DICT_ID = None, None
WARC_EXT = "zst" if ZSTD_DICT else "gz"


###########################################################################
class CheckIP(SimpleTask):
    """Standard ArchiveTeam proxy/firewall detector."""

    def __init__(self):
        SimpleTask.__init__(self, "CheckIP")
        self._counter = 0

    def process(self, item):
        if self._counter <= 0:
            item.log_output("Checking IP address.")
            ip_set = set()
            for host in ("twitter.com", "facebook.com", "youtube.com",
                         "microsoft.com", "icanhas.cheezburger.com",
                         "archiveteam.org"):
                ip_set.add(socket.gethostbyname(host))
            if len(ip_set) != 6:
                item.log_output("Got IP addresses: {0}".format(ip_set))
                item.log_output(
                    "Are you behind a firewall/proxy? That is a big no-no!")
                raise Exception(
                    "Are you behind a firewall/proxy? That is a big no-no!")
            self._counter = 10
        else:
            self._counter -= 1


class ResolveItem(SimpleTask):
    """Split `item_name` (NUL-separated `illust:<id>` entries) into
    sub-items."""

    def __init__(self):
        SimpleTask.__init__(self, "ResolveItem")

    def process(self, item):
        names = [n for n in item["item_name"].split("\0") if n.strip()]
        if not names:
            raise Exception("empty item_name")
        subitems = []
        for name in names:
            m = re.match(r"^illust:(\d+)$", name)
            if not m:
                raise Exception("Unknown item type in %r (expected "
                                "illust:<digits>)" % name)
            subitems.append({"name": name, "type": "illust", "id": m.group(1)})
        item["subitems"] = subitems
        item["item_count"] = len(subitems)
        item["item_value"] = subitems[0]["id"]
        item.log_output("resolved %d item(s); first: %s"
                 % (len(subitems), subitems[0]["name"]))


class PrepareDirectories(SimpleTask):
    def __init__(self, warc_prefix):
        SimpleTask.__init__(self, "PrepareDirectories")
        self.warc_prefix = warc_prefix

    def process(self, item):
        item_name = item["item_name"]
        item_name_hash = hashlib.sha1(item_name.encode("utf8")).hexdigest()
        dirname = "/".join((item["data_dir"], item_name_hash))

        if os.path.isdir(dirname):
            shutil.rmtree(dirname)
        os.makedirs(dirname)

        item["item_dir"] = dirname
        item["item_name_hash"] = item_name_hash
        item["warc_file_base"] = "%s-%s-%s" % (
            self.warc_prefix, item_name_hash, time.strftime("%Y%m%d-%H%M%S"))
        item["warc_ext"] = WARC_EXT
        item["dict_project"] = TRACKER_ID
        item["dict_id"] = ZSTD_DICT_ID or "nodict"
        open(("%(item_dir)s/%(warc_file_base)s.warc." + WARC_EXT) % item,
             "w").close()
        open("%(item_dir)s/%(warc_file_base)s_data.txt" % item, "w").close()


NON_FAILURE_STATUSES = {"not_ugoira", "restricted_needs_login"}


class ArchiveItem(SimpleTask):
    """The download stage: run ugoiracore against every sub-item, write the
    per-item WARC. Failures are raised so seesaw retries the item and the
    tracker eventually requeues it."""

    def __init__(self):
        SimpleTask.__init__(self, "ArchiveItem")

    def process(self, item):
        warc_path = ("%(item_dir)s/%(warc_file_base)s.warc." + WARC_EXT) % item
        warc = WarcWriter(warc_path,
                          compress="zstd" if ZSTD_DICT else "gzip",
                          zstd_dict=ZSTD_DICT,
                          extra_fields={
                              "operator": OPERATOR,
                              "http-header-user-agent": USER_AGENT,
                              "x-wget-at-project-version": VERSION,
                              "x-wget-at-project-name": TRACKER_ID,
                              "x-wget-at-project-item-name":
                                  item["item_name"].replace("\0", " ")[:200],
                              "x-wget-at-project-item-count": str(item["item_count"]),
                              "archiver": SOFTWARE,
                          })
        started = time.time()
        done, bad = [], []
        not_ugoira = 0
        restricted = 0
        try:
            for sub in item["subitems"]:
                try:
                    rec = ugoiracore.archive_ugoira(
                        sub["id"], warc=warc, delay=DELAY, log=item.log_output)
                except Exception as exc:
                    bad.append((sub["name"], "%s: %s" % (type(exc).__name__, exc)))
                    item.log_output("  sub-item failed %s: %s" % (sub["name"], exc))
                    continue
                if rec["status"] == "not_found":
                    bad.append((sub["name"], "not found / deleted"))
                    item.log_output("  %s: not found" % sub["name"])
                    continue
                if rec["status"] == "failed_zip_fetch":
                    bad.append((sub["name"], "zip fetch failed"))
                    item.log_output("  %s: zip fetch failed" % sub["name"])
                    continue
                if rec["status"] == "not_ugoira":
                    not_ugoira += 1
                elif rec["status"] == "restricted_needs_login":
                    restricted += 1
                done.append({"name": sub["name"], "type": sub["type"], "record": rec})
        finally:
            warc.close()

        if not done:
            raise Exception("all %d sub-item(s) failed; first error: %s"
                            % (len(item["subitems"]),
                               bad[0][1] if bad else "unknown"))

        with open("%(item_dir)s/%(warc_file_base)s_bad-items.txt" % item, "w",
                  encoding="utf-8") as fh:
            for name, _why in bad:
                fh.write("%s\n" % name)
        item["bad_items"] = [b[0] for b in bad]
        item["bad_item_reasons"] = dict(bad)

        with open("%(item_dir)s/%(warc_file_base)s_data.txt" % item, "w",
                  encoding="utf-8") as fh:
            fh.write(json.dumps({
                "item": item["item_name"][:200],
                "item_count": item["item_count"],
                "archived": sum(1 for d in done
                               if d["record"]["status"] == "archived"),
                "not_ugoira": not_ugoira,
                "restricted_needs_login": restricted,
                "failed": len(bad),
                "bad_items": [b[0] for b in bad],
                "bad_item_reasons": dict(bad),
                "pipeline_version": VERSION,
                "archiver": SOFTWARE,
                "seconds": round(time.time() - started, 2),
                "results": [{"name": d["name"], **{k: v for k, v in
                            d["record"].items() if k != "frames"}}
                           for d in done],
            }, default=str) + "\n")

        item.log_output("item complete: %d/%d archived (%d not-ugoira, %d "
                 "restricted), %d failed, %.1fs"
                 % (sum(1 for d in done if d["record"]["status"] == "archived"),
                    item["item_count"], not_ugoira, restricted, len(bad),
                    time.time() - started))


class SetBadUrls(SimpleTask):
    def __init__(self):
        SimpleTask.__init__(self, "SetBadUrls")

    def process(self, item):
        item["item_name_original"] = item["item_name"]
        items = item["item_name"].split("\0")
        items_lower = [n.lower() for n in items]
        path = "%(item_dir)s/%(warc_file_base)s_bad-items.txt" % item
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                for aborted in fh:
                    aborted = aborted.strip().lower()
                    if not aborted:
                        continue
                    try:
                        index = items_lower.index(aborted)
                    except ValueError:
                        item.log_output("bad-items lists unknown id %r" % aborted)
                        continue
                    item.log_output("Item %s is aborted." % aborted)
                    items.pop(index)
                    items_lower.pop(index)
        item["item_name"] = "\0".join(items)


class MaybeSendDoneToTracker(SendDoneToTracker):
    def enqueue(self, item):
        if len(item["item_name"]) == 0:
            return self.complete_item(item)
        return super(MaybeSendDoneToTracker, self).enqueue(item)


class MoveFiles(SimpleTask):
    def __init__(self):
        SimpleTask.__init__(self, "MoveFiles")

    def process(self, item):
        if os.path.exists("%(item_dir)s/%(warc_file_base)s.warc" % item):
            raise Exception("WARC was not compressed -- check warcutil output")
        if not os.path.getsize(
                ("%(item_dir)s/%(warc_file_base)s.warc." + WARC_EXT) % item):
            raise Exception("WARC is empty -- nothing was captured")

        os.rename(("%(item_dir)s/%(warc_file_base)s.warc." + WARC_EXT) % item,
                  ("%(data_dir)s/%(warc_file_base)s.%(dict_project)s."
                   "%(dict_id)s.warc." + WARC_EXT) % item)
        os.rename("%(item_dir)s/%(warc_file_base)s_data.txt" % item,
                  "%(data_dir)s/%(warc_file_base)s_data.txt" % item)
        bad = "%(item_dir)s/%(warc_file_base)s_bad-items.txt" % item
        if os.path.exists(bad) and os.path.getsize(bad):
            os.rename(bad, "%(data_dir)s/%(warc_file_base)s_bad-items.txt" % item)
        shutil.rmtree("%(item_dir)s" % item)


def get_hash(filename):
    with open(filename, "rb") as in_file:
        return hashlib.sha1(in_file.read()).hexdigest()


CWD = HERE
PIPELINE_SHA1 = get_hash(os.path.join(CWD, "pipeline.py"))
UGOIRACORE_SHA1 = get_hash(os.path.join(CWD, "ugoiracore.py"))
WARCUTIL_SHA1 = get_hash(os.path.join(CWD, "warcutil.py"))


def stats_id_function(item):
    return {
        "pipeline_hash": PIPELINE_SHA1,
        "ugoiracore_hash": UGOIRACORE_SHA1,
        "warcutil_hash": WARCUTIL_SHA1,
        "python_version": sys.version,
    }


###########################################################################
project = Project(
    title="pixiv-ugoira",
    project_html="""
    <h2>pixiv ugoira
        <span class="links">
            <a href="https://www.pixiv.net/">Website</a> &middot;
            <a href="https://tracker.archiveteam.org/pixiv-ugoira/">Leaderboard</a>
        </span>
    </h2>
    <p>pixiv's animated illustrations (ugoira). ArchiveTeam's existing
    pixiv-2-grab saves the static page and first frame, but never the real
    zip-of-frames + per-frame-timing data that makes an ugoira actually
    move -- that only ever exists behind a JSON endpoint the static HTML
    never links to. This pipeline fetches it directly.</p>
    """,
)

pipeline = Pipeline(
    CheckIP(),
    GetItemFromTracker("https://%s/%s/multi=%d/"
                       % (TRACKER_HOST, TRACKER_ID, MULTI_ITEM_SIZE),
                       downloader, VERSION),
    ResolveItem(),
    PrepareDirectories(warc_prefix="pixiv-ugoira"),
    ArchiveItem(),
    SetBadUrls(),
    PrepareStatsForTracker(
        defaults={"downloader": downloader, "version": VERSION},
        file_groups={
            "data": [
                ItemInterpolation(
                    "%(item_dir)s/%(warc_file_base)s.warc." + WARC_EXT)
            ]
        },
        id_function=stats_id_function,
    ),
    MoveFiles(),
    LimitConcurrent(
        NumberConfigValue(min=1, max=6, default="1",
                          name="shared:rsync_threads", title="Rsync threads",
                          description="The maximum number of concurrent uploads."),
        UploadWithTracker(
            "https://%s/%s" % (TRACKER_HOST, TRACKER_ID),
            downloader=downloader,
            version=VERSION,
            files=[
                ItemInterpolation(
                    "%(data_dir)s/%(warc_file_base)s.%(dict_project)s."
                    "%(dict_id)s.warc." + WARC_EXT),
                ItemInterpolation("%(data_dir)s/%(warc_file_base)s_data.txt")
            ],
            rsync_target_source_path=ItemInterpolation("%(data_dir)s/"),
            rsync_extra_args=[
                "--recursive",
                "--partial",
                "--partial-dir", ".rsync-tmp",
                "--min-size", "1",
                "--no-compress",
                "--compress-level", "0"
            ]
        ),
    ),
    MaybeSendDoneToTracker(
        tracker_url="https://%s/%s" % (TRACKER_HOST, TRACKER_ID),
        stats=ItemValue("stats")
    )
)
