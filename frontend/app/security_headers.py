"""
HTTP security headers on every response (found missing by an OWASP ZAP baseline scan).

The dashboard loads only its own CSS, JavaScript and images, has no inline scripts or
style attributes and is never meant to be shown inside another site, so a strict policy
costs nothing:

- Content-Security-Policy: only resources from the dashboard itself; no plugins, no
  <base> tricks, forms only to the dashboard. Limits the damage of any HTML injection.
- frame-ancestors 'none' + X-Frame-Options: DENY: no clickjacking through an <iframe>
  (X-Frame-Options for older browsers).
- X-Content-Type-Options: nosniff: files are used only as their declared type.
- Referrer-Policy: same-origin: links to other services (published ports, GitHub) do not
  receive the dashboard URL, which may hold search terms or label filters.
- Permissions-Policy: no camera, microphone, location, ... for the pages.
- Cross-Origin-Opener/Embedder/Resource-Policy: the pages share no window with other sites,
  embed nothing from them, and other sites cannot embed the dashboard's files.
- Cache-Control: no-store for everything except /static: pages show container data,
  logs and inspect output that should not stay in the browser or a proxy cache. Static
  files keep normal caching; their URLs change with their content (?v=...).
"""

from __future__ import annotations

from typing import List, Tuple

from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

SECURITY_HEADERS: List[Tuple[str, str]] = [
    ("Content-Security-Policy", CONTENT_SECURITY_POLICY),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), usb=(), payment=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Embedder-Policy", "require-corp"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
]
NO_STORE = ("Cache-Control", "no-store")
STATIC_PREFIX = "/static/"


class SecurityHeadersMiddleware:
    """
    Plain ASGI middleware: adds the headers when the response starts, so it also works
    for streamed responses and for errors from other middleware (e.g. a wrong Host).
    Headers a route set itself are kept.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        extra = list(SECURITY_HEADERS)
        if not scope["path"].startswith(STATIC_PREFIX):
            extra.append(NO_STORE)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in extra:
                    key = name.lower().encode("latin-1")
                    if key not in present:
                        headers.append((key, value.encode("latin-1")))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
