import socket
import time

import pytest
import requests

import discovery_bot
import public_fetch as pf
import site_monitor as sm

ADDRESSES = {"site.az": "93.184.216.34", "other.az": "8.8.8.8", "intranet.az": "10.0.0.5"}


class Response:
    def __init__(self, url, status=200, body=b"ok", location=None):
        self.url, self.status_code, self.body = url, status, body
        self.headers = {"location": location} if location else {}
        self.is_redirect = bool(location)
        self.cookies = requests.cookies.cookiejar_from_dict({"seen": "1"} if location else {})

    def iter_content(self, size):
        return (self.body[i:i + size] for i in range(0, len(self.body), size))

    def close(self):
        pass


@pytest.fixture
def web(monkeypatch):
    pages, calls = {}, []

    def lookup(host, *_args, **_kwargs):
        address = ADDRESSES.get(host, host)
        if not address[0].isdigit() and ":" not in address:
            raise socket.gaierror("Name or service not known")
        return [(2, 1, 6, "", (address, 0))]

    def get(url, **kwargs):
        calls.append((url, dict(kwargs["cookies"])))
        return pages[url]

    monkeypatch.setattr(pf.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(requests, "get", get)
    return pages, calls


def test_redirects_are_followed_with_cookies(web):
    pages, calls = web
    pages["https://site.az/a"] = Response("https://site.az/a", 302, location="/b")
    pages["https://site.az/b"] = Response("https://site.az/b", 301, location="https://other.az/c")
    pages["https://other.az/c"] = Response("https://other.az/c", body=b"page")
    assert pf.public_get("https://site.az/a")._content == b"page"
    assert [url for url, _ in calls] == ["https://site.az/a", "https://site.az/b", "https://other.az/c"]
    assert calls[1][1] == {"seen": "1"}


@pytest.mark.parametrize("target", ["http://127.0.0.1/", "http://intranet.az/", "http://[::1]/", "ftp://site.az/"])
def test_only_public_hosts_are_requested(web, target):
    pages, calls = web
    pages["https://site.az/a"] = Response("https://site.az/a", 302, location=target)
    for url in (target, "https://site.az/a"):
        with pytest.raises(requests.exceptions.InvalidURL) as error:
            pf.public_get(url)
        assert sm.classify_fetch_exception(error.value) == "unsafe_url"
    assert [url for url, _ in calls] == ["https://site.az/a"]


def test_unknown_host_is_a_dns_failure(web):
    with pytest.raises(requests.exceptions.ConnectionError) as error:
        pf.public_get("https://missing.az/")
    assert sm.classify_fetch_exception(error.value) == "dns_failure"


def test_body_size_and_redirect_count_are_limited(web, monkeypatch):
    pages, _ = web
    monkeypatch.setattr(pf, "MAX_RESPONSE_BYTES", 100)
    pages["https://site.az/big"] = Response("https://site.az/big", body=b"x" * 200000)
    pages["https://site.az/loop"] = Response("https://site.az/loop", 302, location="/loop")
    with pytest.raises(requests.exceptions.ContentDecodingError):
        pf.public_get("https://site.az/big")
    with pytest.raises(requests.exceptions.TooManyRedirects):
        pf.public_get("https://site.az/loop")


def test_long_titles_and_sitemaps_are_read_quickly(web):
    pages, _ = web
    started = time.monotonic()
    assert len(sm.clean_title_for_message("Neft " + ":" * 100_000 + " qiyməti")) <= sm.MAX_TITLE_CHARS
    assert not sm.title_has_site_suffix("Neft" + "-" * 100_000)
    assert sm.extract_sitemap_locs("<loc>" * 100_000 + "<loc> https://site.az/1 </loc>", "https://site.az") == ["https://site.az/1"]
    link = "https://site.az/xeber/2026/12/23/neftin-qiymeti-bahalasdi-12345"
    body = f"<loc>{' ' * 100_000}</loc><loc> {link} </loc>"
    page = Response("https://site.az/sitemap.xml", body=body.encode())
    page.text = body
    pages["https://site.az/sitemap.xml"] = page
    assert discovery_bot.discover_sitemap_urls(None, "https://site.az", limit=1) == [link]
    assert time.monotonic() - started < 5
