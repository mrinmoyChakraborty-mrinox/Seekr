"""Request-local HTTP access. No automatic redirects, proxy inheritance or shared cookies."""

import asyncio
from collections import OrderedDict
from threading import Lock
import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from .diagnostics import source_status
from .schemas import Account, Failure, web_url

# Optional public project URL or operator email, never benchmark credentials.
_contact = os.getenv("CONTEXTLENS_CONTACT", "").strip()
USER_AGENT = "ContextLens/1.0 (local search engine)"
if _contact and _contact.isascii() and _contact.isprintable():
    USER_AGENT = f"ContextLens/1.0 (local search engine; {_contact})"

MAX_BYTES = 24 * 1024 * 1024
SITE = re.compile(r"[a-z0-9-]+-[a-z0-9-]+\.sites\.hack\.produck\.dev")


def parse(raw):
    try:
        url = httpx.URL(web_url(raw))
        if not url.host or "%" in url.host or url.userinfo:
            raise ValueError
        return url
    except (ValueError, httpx.InvalidURL, UnicodeError):
        raise Failure("blocked") from None


def origin(url):
    return url.scheme, url.raw_host, url.port


async def resolve(url):
    records = await asyncio.get_running_loop().getaddrinfo(
        url.raw_host.decode(),
        url.port or (443 if url.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    addresses = [ipaddress.ip_address(row[4][0]) for row in records]
    for ip in addresses:
        if (
            not ip.is_global
            or ip.is_multicast
            or str(ip) == "168.63.129.16"
            or ip.is_reserved
            or (
                ip.version == 6
                and (
                    ip.is_site_local
                    or ip.ipv4_mapped
                    or ip.sixtofour
                    or ip.teredo
                    or ip in ipaddress.ip_network("64:ff9b::/96")
                )
            )
        ):
            raise Failure("blocked")
    if not addresses:
        raise Failure("internal")
    return str(min(addresses, key=lambda ip: ip.version))


@dataclass(frozen=True)
class Page:
    url: str
    body: bytes
    mime: str
    status: int = 200

    reusable: bool = False

    def text(self):
        encoding = httpx.Response(200, headers={"content-type": self.mime}).encoding
        try:
            return self.body.decode(encoding or "utf-8", "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


# Retain only bounded anonymous responses and always revalidate before use.
_validators = OrderedDict()
_validator_lock = Lock()


def update_validator(key, page, headers):
    etag = headers.get("etag")
    modified = headers.get("last-modified")
    with _validator_lock:
        _validators.pop(key, None)
        if not page.reusable or not (etag or modified) or headers.get("vary") == "*":
            return
        conditional = {}
        if etag and etag.isascii() and etag.isprintable():
            conditional["If-None-Match"] = etag
        if modified and modified.isascii() and modified.isprintable():
            conditional["If-Modified-Since"] = modified
        if conditional:
            _validators[key] = (page, conditional)
        while (
            len(_validators) > 16
            or sum(len(entry[0].body) for entry in _validators.values())
            > 32 * 1024 * 1024
        ):
            _validators.popitem(last=False)


class RetryLater(Failure):
    """Only a short, explicit server delay can fit inside the route budget."""

    def __init__(self, delay):
        super().__init__("internal")
        self.delay = delay


class Access:
    def __init__(self, raw: str, account: Account | None):
        self.start = parse(raw)
        self.anonymous = account is None and not SITE.fullmatch(self.start.host)
        self.cookie = ""
        self.account = None
        if account and SITE.fullmatch(self.start.host) and self.start.scheme == "https":
            if origin(parse(account.login_url)) == origin(self.start):
                self.account = account
                if "=" in account.cookie:
                    self.cookie = account.cookie

    async def get(self, raw, *, resource=False, form=None):
        url = parse(raw)
        public = self.anonymous and form is None and not resource
        for _ in range(6):
            same = origin(url) == origin(self.start)
            if not same and (resource or self.account or form is not None):
                raise Failure("blocked")
            address = await resolve(url)
            # A fresh pool per hop prevents cross-host TLS connection reuse.
            headers = {
                "Host": url.netloc.decode(),
                "Accept-Encoding": "identity",
                "User-Agent": USER_AGENT,
            }
            if same and self.cookie:
                headers["Cookie"] = self.cookie
            public = public and not self.cookie and not SITE.fullmatch(url.host)
            key = str(url)
            with _validator_lock:
                cached = _validators.get(key) if public else None
            if cached:
                headers.update(cached[1])
            async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
                async with client.stream(
                    "POST" if form else "GET",
                    url.copy_with(host=address),
                    headers=headers,
                    data=form,
                    extensions={"sni_hostname": url.raw_host.decode()},
                ) as response:
                    status = response.status_code
                    source_status(status)
                    private = (
                        "set-cookie" in response.headers
                        or response.headers.get("vary") == "*"
                        or re.search(
                            r"no-store|private",
                            response.headers.get("cache-control", ""),
                            re.I,
                        )
                    )
                    if public and private:
                        with _validator_lock:
                            _validators.pop(key, None)
                    if status == 304 and cached:
                        if private:
                            return Page(key, cached[0].body, cached[0].mime)
                        return cached[0]
                    if form and response.cookies:
                        self.cookie = "; ".join(
                            f"{c.name}={c.value}" for c in response.cookies.jar
                        )
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location or (form and status in (307, 308)):
                            raise Failure("blocked")
                        url = parse(urljoin(str(url), location))
                        form = None
                        continue
                    if status in (404, 410):
                        raise Failure("not_found")
                    if status in (401, 403):
                        return Page(str(url), b"", "", status)
                    if status in (429, 503) and not form:
                        delay = response.headers.get("retry-after", "").strip()
                        if delay in {"0", "1", "2"}:
                            raise RetryLater(int(delay))
                    if not response.is_success:
                        raise Failure("internal")
                    if (
                        response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise Failure("unsupported")
                    reusable = bool(public and status == 200 and not private)
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise Failure("unsupported")
                        data.extend(chunk)
                    page = Page(
                        str(url),
                        bytes(data),
                        response.headers.get("content-type", "text/html"),
                        status,
                        reusable,
                    )
                    if public:
                        update_validator(key, page, response.headers)
                    return page
        raise Failure("blocked")

    async def login(self):
        if not self.account:
            return False
        account = self.account
        response = await self.get(
            account.login_url,
            form={"username": account.username, "password": account.password},
        )
        return response.status < 400 and bool(self.cookie)
