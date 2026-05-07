"""
Rate Limiting Middleware
Simple in-memory rate limiter (use Redis in production for multi-instance).
"""

import time
from collections import defaultdict
from typing import Dict, Tuple

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self._requests: Dict[str, Tuple[int, float]] = defaultdict(lambda: (0, 0.0))

    async def dispatch(self, request: Request, call_next):
        # Skip rate limiting for health checks
        if request.url.path == "/health":
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        now = time.time()

        count, window_start = self._requests[client_ip]

        # Reset window if expired
        if now - window_start > settings.RATE_LIMIT_WINDOW_SECONDS:
            count = 0
            window_start = now

        if count >= settings.RATE_LIMIT_REQUESTS:
            return Response(
                content='{"detail": "Rate limit exceeded. Please slow down."}',
                status_code=429,
                media_type="application/json",
                headers={
                    "Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS),
                    "X-RateLimit-Limit": str(settings.RATE_LIMIT_REQUESTS),
                    "X-RateLimit-Reset": str(int(window_start + settings.RATE_LIMIT_WINDOW_SECONDS)),
                },
            )

        self._requests[client_ip] = (count + 1, window_start)
        response = await call_next(request)
        response.headers["X-RateLimit-Remaining"] = str(
            settings.RATE_LIMIT_REQUESTS - count - 1
        )
        return response