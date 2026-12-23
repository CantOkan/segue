"""In-memory stand-ins for Spotify and Google, served as ASGI apps behind httpx.

`Internet` sends each request to the fake that owns its host and fails the test for any other
host, so no test can reach the real services.
"""

import httpx
from starlette.types import ASGIApp

from fakes.base import FakeService, Recorded


class Internet(httpx.AsyncBaseTransport):
    def __init__(self, hosts: dict[str, ASGIApp]) -> None:
        self._transports = {host: httpx.ASGITransport(app=app) for host, app in hosts.items()}
        self.broken: dict[str, type[httpx.TransportError]] = {}

    def break_host(self, host: str, error: type[httpx.TransportError] = httpx.ConnectError) -> None:
        """Make every request to `host` fail the way an unreachable server does."""
        self.broken[host] = error

    def mend_host(self, host: str) -> None:
        self.broken.pop(host, None)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host not in self._transports:
            raise AssertionError(f"a test tried to reach a real host: {host}")
        if request.url.scheme != "https":
            raise AssertionError(f"{host} must be called over https")
        if host in self.broken:
            raise self.broken[host]("unreachable in this test", request=request)
        return await self._transports[host].handle_async_request(request)


__all__ = ["FakeService", "Internet", "Recorded"]
