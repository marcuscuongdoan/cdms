"""Fault injection for /api/v1/* : random 500s and added latency. Adjustable at runtime."""
import asyncio
import random

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .settings import settings


class FaultConfig:
    error_rate: float = settings.error_rate
    latency_ms: int = settings.latency_ms


faults = FaultConfig()


class FaultInjectionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/api/v1/"):
            if faults.latency_ms > 0:
                await asyncio.sleep(faults.latency_ms / 1000)
            if faults.error_rate > 0 and random.random() < faults.error_rate:
                return JSONResponse(status_code=500,
                                    content={"code": "InjectedFault", "errorMessage": "Injected failure"})
        return await call_next(request)
