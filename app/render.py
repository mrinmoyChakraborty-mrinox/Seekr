"""Render a shell with network requests fulfilled by the same guarded HTTP client."""

import os

from .access import USER_AGENT, Access, Page, origin, parse


async def render(page: Page, access: Access):
    from playwright.async_api import TimeoutError as BrowserTimeout
    from playwright.async_api import async_playwright

    budget = 24
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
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
        )
        try:
            context = await browser.new_context(
                user_agent=USER_AGENT, service_workers="block", accept_downloads=False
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
                        asset = await access.get(request.url, resource=True)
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
                await tab.wait_for_function(
                    """() => document.body && document.body.innerText.trim().length > 0
                    && !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]')
                    && !/^loading[. …]*$/i.test(document.body.innerText.trim())""",
                    timeout=3000,
                )
                await tab.wait_for_load_state("networkidle", timeout=1500)
            except BrowserTimeout:
                pass
            return await tab.content()
        finally:
            await browser.close()
