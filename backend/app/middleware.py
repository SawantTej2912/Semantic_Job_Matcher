"""
Request tracing middleware (pure ASGI, so contextvars set here are visible to the route code).

For POST requests under /api/resume/ and /api/search/ it sets a request id (contextvar, see
services/observability/trace.py), returns it in `X-Request-ID`, and writes one `request_traces` row after the
response has been sent. A trace failure is logged at WARNING (exception type only) and never affects the request.
"""
import asyncio
import logging
import time

from services.observability import trace

logger = logging.getLogger(__name__)
TRACED_PREFIXES = ("/api/resume/", "/api/search/")


def _is_traced(scope) -> bool:
    return scope["type"] == "http" and scope["method"] == "POST" and scope["path"].startswith(TRACED_PREFIXES)


def _endpoint_name(scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None) or scope["path"]
    return f"{scope['method']} {path}"


class RequestTraceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not _is_traced(scope):
            await self.app(scope, receive, send)
            return
        t = trace.start()
        t0 = time.time()
        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", t.request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as e:
            trace.set_error_kind(type(e).__name__)
            raise
        finally:
            total_ms = (time.time() - t0) * 1000
            t.endpoint = _endpoint_name(scope)
            try:
                await asyncio.to_thread(trace.write, t, status["code"], total_ms)
            except Exception as e:  # trace.write already swallows; this covers thread-pool failures
                logger.warning("could not write request trace: %s", type(e).__name__)
            trace.clear()
