from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse, Response

CSRF_HEADER = "x-hlbt-csrf-token"


@dataclass(frozen=True)
class SecurityConfig:
    host: str
    port: int
    dev_origin: str | None = None

    @property
    def allowed_hosts(self) -> set[str]:
        hosts = {self.host, "127.0.0.1", "localhost", "[::1]"}
        return {f"{host}:{self.port}" for host in hosts} | hosts

    @property
    def allowed_origins(self) -> set[str]:
        origins = {
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            f"http://[::1]:{self.port}",
        }
        if self.host not in {"127.0.0.1", "localhost", "[::1]"}:
            origins.add(f"http://{self.host}:{self.port}")
        if self.dev_origin:
            origins.add(self.dev_origin.rstrip("/"))
        return origins


class LocalSecurity:
    def __init__(self, config: SecurityConfig) -> None:
        self.config = config
        self.csrf_token = secrets.token_urlsafe(32)

    async def middleware(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        host = request.headers.get("host", "")
        if host not in self.config.allowed_hosts:
            return _error(400, "bad_host", "Host header is not allowed")

        if request.method in {"POST", "PATCH", "DELETE"}:
            token = request.headers.get(CSRF_HEADER)
            if not token or not secrets.compare_digest(token, self.csrf_token):
                return _error(403, "csrf_failed", "Missing or invalid CSRF token")

            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") not in self.config.allowed_origins:
                return _error(403, "bad_origin", "Origin is not allowed")

            fetch_site = request.headers.get("sec-fetch-site")
            if fetch_site == "cross-site":
                return _error(403, "cross_site_request", "Cross-site mutations are blocked")

        return await call_next(request)


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "field_errors": {}, "details": {}},
    )
