"""Request-local HTTP access. No automatic redirects, proxy inheritance or shared cookies."""

import asyncio
import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from .schemas import Account, Failure, web_url

# Optional public project URL or operator email, never benchmark credentials.
_contact = os.getenv("CONTEXTLENS_CONTACT", "").strip()
USER_AGENT = "ContextLens/1.0 (local search engine)"
if _contact and _contact.isascii() and _contact.isprintable():
    USER_AGENT = f"ContextLens/1.0 (local search engine; {_contact})"

MAX_BYTES = 8 * 1024 * 1024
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

    def text(self):
        encoding = httpx.Response(200, headers={"content-type": self.mime}).encoding
        try:
            return self.body.decode(encoding or "utf-8", "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


class Access:
    def __init__(self, raw: str, account: Account | None):
        self.start = parse(raw)
        self.cookie = ""
        self.account = None
        if account and SITE.fullmatch(self.start.host) and self.start.scheme == "https":
            if origin(parse(account.login_url)) == origin(self.start):
                self.account = account
                if "=" in account.cookie:
                    self.cookie = account.cookie

    async def get(self, raw, *, resource=False, form=None):
        url = parse(raw)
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
            async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
                async with client.stream(
                    "POST" if form else "GET",
                    url.copy_with(host=address),
                    headers=headers,
                    data=form,
                    extensions={"sni_hostname": url.raw_host.decode()},
                ) as response:
                    status = response.status_code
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
                    if not response.is_success:
                        raise Failure("internal")
                    if (
                        response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise Failure("unsupported")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise Failure("unsupported")
                        data.extend(chunk)
                    return Page(
                        str(url),
                        bytes(data),
                        response.headers.get("content-type", "text/html"),
                        status,
                    )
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
