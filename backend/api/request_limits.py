from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class RequestSizeLimit:
    """Bound streamed requests as well as requests carrying Content-Length."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        # Allow room for multipart headers around a 10 MiB upload or an 8 MiB notebook.
        limit = 11 * 1024 * 1024
        length = Headers(scope=scope).get("content-length", "")
        if length.isdigit() and int(length) > limit:
            return await JSONResponse({"detail": "Request exceeds 11 MiB."}, 413)(scope, receive, send)
        count = 0

        async def bounded_receive():
            nonlocal count
            message = await receive()
            count += len(message.get("body", b""))
            if count > limit:
                raise HTTPException(413, "Request exceeds 11 MiB.")
            return message

        await self.app(scope, bounded_receive, send)
