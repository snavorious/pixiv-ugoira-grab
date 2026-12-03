"""ugoiracore.py - archive one pixiv ugoira (animated illustration).

ArchiveTeam's existing pixiv-2-grab (tracker `pixiv-2`) crawls
`pixiv.net/artworks/<id>` pages and the static `i.pximg.net/img-original/
.../<id>_p<N>.<ext>` frame-zero images they link -- confirmed directly from
its own `pixiv.lua` source (`find_item`/the `img-original` walk). An ugoira
(illustType 2) never exposes its real content -- the zip of every frame
plus the per-frame delay timing that makes it animate -- as a link in that
static HTML at all: it only exists as the `originalSrc`/`frames` fields of
a JSON response from `/ajax/illust/<id>/ugoira_meta`, fetched by the page's
own JavaScript at view time. pixiv-2-grab's own lua never calls this
endpoint (confirmed by reading it directly) -- so an ugoira's real moving
content, distinct from its already-saved static first frame, is not
reachable by that project's crawl shape. This project fetches that
endpoint and the zip it names directly instead.

No login is needed for an all-ages ugoira's full metadata+zip (confirmed
live). A restricted (R-18/R-18G) work's general `/ajax/illust/<id>`
response is still visible (title, xRestrict, ...) but its `urls` are
nulled out without a logged-in, R-18-enabled session -- confirmed live
against a real R-18 artwork. That is pixiv's own real, deliberate
restriction, not a crawler gap, so this is recorded as
`restricted_needs_login` and left alone, UNLESS an operator has configured
their own session cookie (`PIXIV_SESSION_COOKIE`; never bundled or
defaulted here -- see README).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "https://www.pixiv.net"
ILLUST_URL_FMT = BASE + "/ajax/illust/%s"
UGOIRA_META_URL_FMT = BASE + "/ajax/illust/%s/ugoira_meta"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 pixiv-ugoira-grab/0.1")
REFERER = "https://www.pixiv.net/"
ILLUST_TYPE_UGOIRA = 2


def http_get(url, warc=None, timeout=30, log=print, extra_headers=None,
             max_retries=4):
    headers = {"User-Agent": UA, "Referer": REFERER, "Accept": "application/json"}
    headers.update(extra_headers or {})
    tries = 0
    while True:
        tries += 1
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.getheaders())
                body = resp.read()
                break
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = dict(exc.headers or {})
            body = exc.read()
            break
        except (OSError, TimeoutError) as exc:
            if tries >= max_retries:
                raise
            log("  retrying %s after %r (%d/%d)" % (url, exc, tries, max_retries))
            time.sleep(min(2 ** tries, 30))

    if warc is not None:
        status_line = "HTTP/1.1 %d %s" % (status, "OK" if status == 200 else "")
        head_lines = [status_line] + ["%s: %s" % (k, v) for k, v in
                                      resp_headers.items()]
        http_head = ("\r\n".join(head_lines) + "\r\n\r\n").encode("utf-8", "replace")
        ctype = resp_headers.get("Content-Type") or \
            resp_headers.get("content-type") or "application/octet-stream"
        warc.write_record("response", url, body, ctype, http_head=http_head,
                          request_line="GET %s HTTP/1.1" % url,
                          request_headers=list(headers.items()))
    return status, resp_headers, body


def _session_headers():
    import os
    cookie = os.environ.get("PIXIV_SESSION_COOKIE")
    return {"Cookie": cookie} if cookie else {}


def fetch_illust_info(illust_id, warc=None, log=print):
    status, _headers, body = http_get(
        ILLUST_URL_FMT % illust_id, warc=warc, log=log,
        extra_headers=_session_headers())
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return {"status": "malformed_response", "http_status": status}
    if status != 200 or data.get("error"):
        return {"status": "not_found", "http_status": status}
    b = data.get("body") or {}
    return {
        "status": "ok",
        "illust_type": b.get("illustType"),
        "title": b.get("title"),
        "x_restrict": b.get("xRestrict"),
        "restrict": b.get("restrict"),
        "urls": b.get("urls") or {},
        "user_id": b.get("userId"),
        "user_name": b.get("userName"),
        "create_date": b.get("createDate"),
    }


def fetch_ugoira_meta(illust_id, warc=None, log=print):
    status, _headers, body = http_get(
        UGOIRA_META_URL_FMT % illust_id, warc=warc, log=log,
        extra_headers=_session_headers())
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return None
    if status != 200 or data.get("error"):
        return None
    return data.get("body") or {}


def fetch_zip(url, warc=None, log=print):
    status, _headers, body = http_get(url, warc=warc, log=log,
                                       extra_headers=_session_headers())
    return status, body


def archive_ugoira(illust_id, warc=None, delay=0.0, log=print):
    """Archive one illust id's ugoira content, if it has any.

    Returns a dict with `status` one of:
      not_found                 -- the illust doesn't exist (deleted, or id
                                    never issued)
      not_ugoira                -- a real, existing illust, just not an
                                    ugoira (illustType != 2) -- a legitimate
                                    skip, not a failure; pixiv-2-grab (or
                                    this id's own static first frame) is
                                    the right place for it, not here
      restricted_needs_login    -- a real ugoira, but pixiv has nulled its
                                    urls for an anonymous/non-R18 session;
                                    a genuine access control, not attempted
      archived                  -- the zip and frame-timing metadata were
                                    fetched successfully
      failed_zip_fetch          -- ugoira_meta resolved but the zip itself
                                    could not be fetched (network issue,
                                    5xx, ...)
    """
    info = fetch_illust_info(illust_id, warc=warc, log=log)
    time.sleep(delay)
    if info["status"] != "ok":
        return {"id": illust_id, "status": "not_found"}
    if info["illust_type"] != ILLUST_TYPE_UGOIRA:
        return {"id": illust_id, "status": "not_ugoira",
                "illust_type": info["illust_type"]}

    meta = fetch_ugoira_meta(illust_id, warc=warc, log=log)
    time.sleep(delay)
    if meta is None or not meta.get("originalSrc"):
        if info.get("x_restrict") or info.get("restrict"):
            return {"id": illust_id, "status": "restricted_needs_login",
                    "title": info.get("title")}
        return {"id": illust_id, "status": "failed_zip_fetch",
                "title": info.get("title")}

    zip_url = meta["originalSrc"]
    status, zip_bytes = fetch_zip(zip_url, warc=warc, log=log)
    time.sleep(delay)
    if status != 200 or not zip_bytes:
        return {"id": illust_id, "status": "failed_zip_fetch",
                "title": info.get("title"), "zip_url": zip_url,
                "http_status": status}

    return {
        "id": illust_id, "status": "archived",
        "title": info.get("title"), "user_id": info.get("user_id"),
        "user_name": info.get("user_name"), "create_date": info.get("create_date"),
        "zip_url": zip_url, "zip_bytes": len(zip_bytes),
        "mime_type": meta.get("mime_type"), "frame_count": len(meta.get("frames") or []),
        "frames": meta.get("frames"),
    }
