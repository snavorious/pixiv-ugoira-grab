import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
import json

import ugoiracore as U

ILLUST_URL = U.ILLUST_URL_FMT % "100"
META_URL = U.UGOIRA_META_URL_FMT % "100"


class _FakeResp:
    def __init__(self, body, status=200, headers=None):
        self._body = body
        self.status = status
        self._headers = headers or {"Content-Type": "application/json"}

    def read(self):
        return self._body

    def getheaders(self):
        return list(self._headers.items())

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _json(obj):
    return json.dumps(obj).encode("utf-8")


def test_fetch_illust_info_ok(monkeypatch):
    # description: a live sample's exact real shape (pixiv renders it as
    # HTML on the real artwork page) -- an artist linking their own Twitter
    # for commissions.
    body = {"error": False, "message": "", "body": {
        "illustType": 2, "title": "Dancing", "xRestrict": 0, "restrict": 0,
        "urls": {"original": "https://i.pximg.net/x.jpg"},
        "userId": "7", "userName": "artist", "createDate": "2026-01-01T00:00:00+00:00",
        "description": 'Twitter: <a href="https://twitter.com/GomGomArts" '
                       'target="_blank">twitter/GomGomArts</a>'}}

    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))
    info = U.fetch_illust_info("100")
    assert info["status"] == "ok"
    assert info["illust_type"] == 2
    assert info["title"] == "Dancing"
    assert info["description"] == ('Twitter: <a href="https://twitter.com/'
                                   'GomGomArts" target="_blank">twitter/'
                                   'GomGomArts</a>')


def test_extract_outlinks():
    """Real shape: pixiv's own `description` field is HTML, confirmed live
    against a real illustration -- 'Hello everyone! I made a Twitter for
    commissions...Twitter: <strong><a href="https://twitter.com/GomGomArts"
    target="_blank">twitter/GomGomArts</a></strong>...'."""
    desc = ('Hello everyone!<br /><br />Twitter: <strong><a '
           'href="https://twitter.com/GomGomArts" target="_blank">'
           'twitter/GomGomArts</a></strong><br /><br />'
           'Booth: <a href=\'https://example.booth.pm/items/1\'>shop</a>')
    assert U.extract_outlinks(desc) == [
        "https://example.booth.pm/items/1", "https://twitter.com/GomGomArts"]
    assert U.extract_outlinks("") == []
    assert U.extract_outlinks(None) == []
    assert U.extract_outlinks("no links here, just text") == []


def test_fetch_illust_info_not_found(monkeypatch):
    body = {"error": True, "message": "", "body": []}
    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))
    info = U.fetch_illust_info("999999999999")
    assert info["status"] == "not_found"


def test_fetch_ugoira_meta_ok(monkeypatch):
    body = {"error": False, "message": "", "body": {
        "src": "https://i.pximg.net/img-zip-ugoira/.../a600x600.zip",
        "originalSrc": "https://i.pximg.net/img-zip-ugoira/.../a1920x1080.zip",
        "mime_type": "image/jpeg",
        "frames": [{"file": "000000.jpg", "delay": 60}]}}
    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))
    meta = U.fetch_ugoira_meta("100")
    assert meta["originalSrc"].endswith("a1920x1080.zip")
    assert meta["frames"] == [{"file": "000000.jpg", "delay": 60}]


def test_fetch_ugoira_meta_not_ugoira_returns_none(monkeypatch):
    body = {"error": True, "message": "not ugoira", "body": []}
    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))
    assert U.fetch_ugoira_meta("100") is None


def test_archive_ugoira_not_found(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info",
                        lambda iid, warc=None, log=print: {"status": "not_found"})
    result = U.archive_ugoira("999", delay=0)
    assert result == {"id": "999", "status": "not_found"}


def test_archive_ugoira_not_ugoira(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info",
                        lambda iid, warc=None, log=print: {"status": "ok", "illust_type": 0})
    result = U.archive_ugoira("258", delay=0)
    assert result == {"id": "258", "status": "not_ugoira", "illust_type": 0}


def test_archive_ugoira_restricted_needs_login(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info", lambda iid, warc=None, log=print: {
        "status": "ok", "illust_type": 2, "x_restrict": 1, "restrict": 0,
        "title": "secret"})
    monkeypatch.setattr(U, "fetch_ugoira_meta", lambda iid, warc=None, log=print: None)
    result = U.archive_ugoira("500", delay=0)
    assert result == {"id": "500", "status": "restricted_needs_login", "title": "secret"}


def test_archive_ugoira_failed_zip_fetch_when_not_restricted(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info", lambda iid, warc=None, log=print: {
        "status": "ok", "illust_type": 2, "x_restrict": 0, "restrict": 0,
        "title": "glitchy"})
    monkeypatch.setattr(U, "fetch_ugoira_meta", lambda iid, warc=None, log=print: None)
    result = U.archive_ugoira("501", delay=0)
    assert result["status"] == "failed_zip_fetch"


def test_archive_ugoira_success(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info", lambda iid, warc=None, log=print: {
        "status": "ok", "illust_type": 2, "x_restrict": 0, "restrict": 0,
        "title": "Dancing", "user_id": "7", "user_name": "artist",
        "create_date": "2026-01-01T00:00:00+00:00",
        "description": 'Twitter: <a href="https://twitter.com/artist">here</a>'})
    monkeypatch.setattr(U, "fetch_ugoira_meta", lambda iid, warc=None, log=print: {
        "originalSrc": "https://i.pximg.net/x1920x1080.zip",
        "mime_type": "image/jpeg", "frames": [{"file": "000000.jpg", "delay": 60}] * 3})
    monkeypatch.setattr(U, "fetch_zip",
                        lambda url, warc=None, log=print: (200, b"PKfakezipbytes"))
    result = U.archive_ugoira("100", delay=0)
    assert result["status"] == "archived"
    assert result["zip_bytes"] == len(b"PKfakezipbytes")
    assert result["frame_count"] == 3
    assert result["zip_url"] == "https://i.pximg.net/x1920x1080.zip"
    assert result["outlinks"] == ["https://twitter.com/artist"]


def test_archive_ugoira_zip_fetch_fails(monkeypatch):
    monkeypatch.setattr(U, "fetch_illust_info", lambda iid, warc=None, log=print: {
        "status": "ok", "illust_type": 2, "x_restrict": 0, "restrict": 0,
        "title": "T"})
    monkeypatch.setattr(U, "fetch_ugoira_meta", lambda iid, warc=None, log=print: {
        "originalSrc": "https://i.pximg.net/x.zip", "frames": []})
    monkeypatch.setattr(U, "fetch_zip", lambda url, warc=None, log=print: (503, b""))
    result = U.archive_ugoira("100", delay=0)
    assert result["status"] == "failed_zip_fetch"
    assert result["http_status"] == 503


def test_http_get_records_warc(monkeypatch):
    body = {"error": False, "body": {"illustType": 2}}
    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))

    class FakeWarc:
        def __init__(self):
            self.records = []

        def write_record(self, rtype, target, payload, ctype, **kw):
            self.records.append((rtype, target, ctype))

    warc = FakeWarc()
    status, headers, raw = U.http_get(ILLUST_URL, warc=warc)
    assert status == 200
    assert warc.records == [("response", ILLUST_URL, "application/json")]


def test_session_cookie_env_used(monkeypatch):
    monkeypatch.setenv("PIXIV_SESSION_COOKIE", "PHPSESSID=abc123")
    assert U._session_headers() == {"Cookie": "PHPSESSID=abc123"}
    monkeypatch.delenv("PIXIV_SESSION_COOKIE")
    assert U._session_headers() == {}


def test_rate_limit_not_marked_not_found(monkeypatch):
    monkeypatch.setattr(U, "http_get",
                        lambda url, warc=None, log=print, extra_headers=None: (429, {}, b"rate limit"))
    res = U.archive_ugoira("100", delay=0)
    assert res["status"] == "rate_limited"


def test_not_ugoira_does_not_bloat_warc(monkeypatch):
    body = {"error": False, "body": {"illustType": 0, "title": "Static"}}
    monkeypatch.setattr(U.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(_json(body)))

    class FakeWarc:
        def __init__(self):
            self.records = []

        def write_record(self, rtype, target, payload, ctype, **kw):
            self.records.append((rtype, target, ctype))

    warc = FakeWarc()
    res = U.archive_ugoira("100", warc=warc, delay=0)
    assert res["status"] == "not_ugoira"
    assert warc.records == []
