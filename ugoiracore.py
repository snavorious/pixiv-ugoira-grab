"""ugoiracore.py - archive one pixiv ugoira (animated illustration).

ArchiveTeam's existing pixiv-2-grab (tracker `pixiv-2`) crawls
`pixiv.net/artworks/<id>` pages and the static `i.pximg.net/img-original/
.../<id>_p<N>.<ext>` frame-zero images they link. An ugoira (illustType 2)
never exposes its zip of frames or per-frame delay timing in static HTML:
it lives in `/ajax/illust/<id>/ugoira_meta`.

No login is needed for an all-ages ugoira's full metadata+zip (confirmed
live). A restricted (R-18/R-18G) work's general `/ajax/illust/<id>`
response is still visible (title, xRestrict, ...) but its `urls` are
nulled out without a logged-in, R-18-enabled session. That is recorded as
`restricted_needs_login` and left alone, UNLESS an operator configures
`PIXIV_SESSION_COOKIE`.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://www.pixiv.net"
ILLUST_URL_FMT = BASE + "/ajax/illust/%s"
UGOIRA_META_URL_FMT = BASE + "/ajax/illust/%s/ugoira_meta"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 pixiv-ugoira-grab/0.1")
REFERER = "https://www.pixiv.net/"
ILLUST_TYPE_UGOIRA = 2

# Outlinks: pixiv's own `/ajax/illust/<id>` response's `description` field is
# raw HTML (pixiv itself renders it that way on the real artwork page), and
# artists routinely link their own Twitter/X, Fanbox, Booth, commission
# info, etc. there -- confirmed live, a real illustration's own
# `description` field reads (in full): 'Hello everyone! I made a Twitter
# for commissions in case you needed another place to reach me<br /><br />
# Twitter: <strong><a href="https://twitter.com/GomGomArts"
# target="_blank">twitter/GomGomArts</a></strong>...' -- a plain `<a
# href="http...">` regex over it, the same shape this warrior family's
# other HTML-content projects already use, finds these without needing to
# otherwise parse pixiv's description markup at all.
HREF_RE = re.compile(r'href=["\']?(https?://[^"\'<>\s]+)', re.IGNORECASE)


def extract_outlinks(description):
    if not description:
        return []
    return sorted(set(HREF_RE.findall(description)))


def _record_http(warc, url, status, resp_headers, body, request_line,
                 request_headers, ip=None):
    if warc is None:
        return
    status_line = "HTTP/1.1 %d %s" % (status, "OK" if status == 200 else "")
    head_lines = [status_line] + ["%s: %s" % (k, v) for k, v in
                                  resp_headers.items()]
    http_head = ("\r\n".join(head_lines) + "\r\n\r\n").encode("utf-8", "replace")
    ctype = resp_headers.get("Content-Type") or \
        resp_headers.get("content-type") or "application/octet-stream"
    warc.write_record("response", url, body, ctype, http_head=http_head,
                      ip=ip, request_line=request_line,
                      request_headers=request_headers)


def http_get(url, warc=None, timeout=30, log=print, extra_headers=None,
             max_retries=4):
    headers = {
        "User-Agent": UA,
        "Referer": REFERER,
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    headers.update(extra_headers or {})
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    request_line = "GET %s HTTP/1.1" % path
    request_headers = (
        [("Host", parsed.netloc)]
        + list(headers.items())
        + [("Connection", "close")]
    )

    tries = 0
    ip = None
    while True:
        tries += 1
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.getheaders())
                body = resp.read()
                try:
                    ip = resp.fp.raw._sock.getpeername()[0]
                except Exception:
                    ip = None
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = dict(exc.headers or {})
            body = exc.read()
        except (OSError, TimeoutError) as exc:
            if tries >= max_retries:
                raise
            log("  retrying %s after %r (%d/%d)" % (url, exc, tries, max_retries))
            time.sleep(min(2 ** tries, 30))
            continue

        if (status == 429 or status >= 500) and tries < max_retries:
            wait = min(2 ** tries, 30)
            ra = resp_headers.get("Retry-After") or resp_headers.get("retry-after")
            if ra and str(ra).isdigit():
                wait = min(int(ra), 60)
            log("  retrying %s after HTTP %d (%d/%d)" % (url, status, tries, max_retries))
            time.sleep(wait)
            continue
        break

    _record_http(warc, url, status, resp_headers, body,
                 request_line, request_headers, ip=ip)
    return status, resp_headers, body


def _session_headers():
    cookie = os.environ.get("PIXIV_SESSION_COOKIE")
    return {"Cookie": cookie} if cookie else {}


def fetch_illust_info(illust_id, warc=None, log=print, _capture_raw=False):
    url = ILLUST_URL_FMT % illust_id
    status, headers, body = http_get(
        url, warc=warc, log=log, extra_headers=_session_headers())
    if status == 429:
        return {"status": "rate_limited", "http_status": status}
    if status >= 500:
        return {"status": "failed", "http_status": status}
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        if status == 403:
            return {"status": "failed", "http_status": status}
        return {"status": "malformed_response", "http_status": status}
    if status == 404 or (status == 200 and data.get("error")) or data.get("error"):
        if status in (403, 429) or status >= 500:
            return {"status": "failed", "http_status": status}
        return {"status": "not_found", "http_status": status}
    if status != 200:
        return {"status": "failed", "http_status": status}
    b = data.get("body") or {}
    out = {
        "status": "ok",
        "illust_type": b.get("illustType"),
        "title": b.get("title"),
        "x_restrict": b.get("xRestrict"),
        "restrict": b.get("restrict"),
        "urls": b.get("urls") or {},
        "user_id": b.get("userId"),
        "user_name": b.get("userName"),
        "create_date": b.get("createDate"),
        "description": b.get("description") or "",
    }
    if _capture_raw:
        out["_raw"] = (url, status, headers, body)
    return out


_ORIG_FETCH_ILLUST = fetch_illust_info


def fetch_ugoira_meta(illust_id, warc=None, log=print):
    status, _headers, body = http_get(
        UGOIRA_META_URL_FMT % illust_id, warc=warc, log=log,
        extra_headers=_session_headers())
    if status == 429 or status >= 500:
        return {"_error_status": "rate_limited" if status == 429 else "failed",
                "http_status": status}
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
    """Archive one illust id's ugoira content, if it has any."""
    unpatched = (fetch_illust_info is _ORIG_FETCH_ILLUST)
    if unpatched:
        # Probe without writing to WARC first so >99% non-ugoira illustrations
        # (already archived by pixiv-2-grab) do not bloat ugoira WARCs.
        info = fetch_illust_info(illust_id, warc=None, log=log, _capture_raw=True)
    else:
        info = fetch_illust_info(illust_id, warc=warc, log=log)
    time.sleep(delay)

    if info["status"] in ("rate_limited", "failed", "malformed_response"):
        return {"id": illust_id, "status": info["status"],
                "http_status": info.get("http_status")}
    if info["status"] != "ok":
        return {"id": illust_id, "status": "not_found"}
    if info["illust_type"] != ILLUST_TYPE_UGOIRA:
        return {"id": illust_id, "status": "not_ugoira",
                "illust_type": info["illust_type"]}

    if warc is not None and "_raw" in info:
        u, st, hdrs, raw_body = info["_raw"]
        parsed = urllib.parse.urlsplit(u)
        path = parsed.path or "/"
        req_hdrs = ([("Host", parsed.netloc), ("User-Agent", UA),
                     ("Referer", REFERER), ("Accept", "application/json"),
                     ("Accept-Encoding", "identity")]
                    + list(_session_headers().items())
                    + [("Connection", "close")])
        _record_http(warc, u, st, hdrs, raw_body, "GET %s HTTP/1.1" % path, req_hdrs)

    meta = fetch_ugoira_meta(illust_id, warc=warc, log=log)
    time.sleep(delay)
    if isinstance(meta, dict) and meta.get("_error_status"):
        return {"id": illust_id, "status": meta["_error_status"],
                "http_status": meta.get("http_status")}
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
        "outlinks": extract_outlinks(info.get("description")),
    }
