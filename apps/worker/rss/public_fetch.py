"""HTTP GET for pages of monitored and candidate sites."""

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import requests

MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 10


def resolve_public_url(url):
    """The URL as requests will send it, once its host is known to be a public address."""
    url = requests.Request("GET", url).prepare().url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise requests.exceptions.InvalidURL(f"unsafe_url: {url}")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise requests.exceptions.ConnectionError(f"dns: {parsed.hostname}: {exc}") from exc
    for info in addresses:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not (getattr(address, "ipv4_mapped", None) or address).is_global:
            raise requests.exceptions.InvalidURL(f"unsafe_url: {url}")
    return url


def public_get(url, *, session=None, allow_redirects=True, **kwargs):
    """requests.get for public sites: every hop is checked and the body size is limited."""
    get = session.get if session is not None else requests.get
    cookies = requests.cookies.RequestsCookieJar()
    for _ in range(MAX_REDIRECTS + 1):
        url = resolve_public_url(url)
        response = get(url, cookies=cookies, allow_redirects=False, stream=True, **kwargs)
        target = requests.sessions.SessionRedirectMixin().get_redirect_target(response) if allow_redirects else None
        if target:
            cookies.update(response.cookies)
            response.close()
            url = urljoin(url, target)
            continue
        body = bytearray()
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) > MAX_RESPONSE_BYTES:
                response.close()
                raise requests.exceptions.ContentDecodingError(f"response_too_large: {url}")
        response._content = bytes(body)
        return response
    raise requests.exceptions.TooManyRedirects(url)
