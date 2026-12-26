"""Render a shell with network requests fulfilled by the same guarded HTTP client."""

import asyncio
import os

from .access import USER_AGENT, Access, Page, origin, parse
from .diagnostics import mark

READY_SCRIPT = """() => {
  const body = document.body;
  if (!body) return false;
  const text = body.innerText.trim();
  if (!text) return false;
  if (document.querySelector('[aria-busy="true"]')) return false;
  if (document.querySelector('#app:empty, #root:empty, #__next:empty, [data-reactroot]:empty')) return false;
  if (/^loading[. …]*$/i.test(text)) return false;
  const pending = document.querySelector(
    '[data-reply-count]:empty, .comments:empty, .replies:empty, .discussion:empty'
  );
  if (pending) return false;
  return true;
}"""


async def render(page: Page, access: Access):
    from playwright.async_api import TimeoutError as BrowserTimeout
    from playwright.async_api import async_playwright

    mark(render_attempted=True)
    budget = 64
    async with async_playwright() as pw:
        try:
            browser = await asyncio.wait_for(
                pw.chromium.launch(
                    channel=os.getenv("CONTEXTLENS_CHANNEL") or None,
                    chromium_sandbox=True,
                    proxy={
                        "server": "http://unreachable.invalid:8080",
                        "bypass": "<-loopback>",
                    },
                    args=[
                        "--disable-background-networking",
                        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    ],
                ),
                timeout=7,
            )
        except Exception:
            mark(error_category="render_launch")
            raise
        try:
            context = await browser.new_context(
                user_agent=USER_AGENT,
                service_workers="block",
                accept_downloads=False,
                java_script_enabled=True,
            )
            tab = await context.new_page()

            async def handle(route):
                nonlocal budget
                request = route.request
                try:
                    budget -= 1
                    if budget < 0 or request.method != "GET":
                        return await route.abort()
                    if (
                        request.resource_type == "document"
                        and request.is_navigation_request()
                    ):
                        if request.url.split("#")[0] != page.url.split("#")[0]:
                            return await route.abort()
                        asset = page
                    elif request.resource_type in {
                        "script",
                        "fetch",
                        "xhr",
                        "stylesheet",
                    } and origin(parse(request.url)) == origin(parse(page.url)):
                        asset = await access.get(request.url, resource=True, timeout=4)
                    else:
                        return await route.abort()
                    await route.fulfill(
                        body=asset.body, status=asset.status, content_type=asset.mime
                    )
                except Exception:
                    await route.abort()

            await context.route("**/*", handle)
            await context.route_web_socket("**/*", lambda ws: ws.close())
            await tab.goto(page.url, wait_until="domcontentloaded", timeout=5000)
            try:
                await tab.wait_for_function(READY_SCRIPT, timeout=3500)
                await tab.wait_for_load_state("networkidle", timeout=1500)
            except BrowserTimeout:
                pass
            return await tab.content()
        except Exception:
            mark(error_category="render")
            raise
        finally:
            try:
                await browser.close()
            except Exception:
                pass
