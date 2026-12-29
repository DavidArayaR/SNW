from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse


class AccessControl:
    """Guardas de transporte y límites locales al proceso de aplicación."""

    limits = {"/api/login": 20, "/api/forgot": 5, "/api/reset": 10, "/api/accept": 10}

    def __init__(self, app, cfg):
        self.app = app
        self.production = cfg.env == "production"
        self.origin = cfg.public_url.rstrip("/")
        self.requests = OrderedDict()
        self.lock = Lock()

    def excessive(self, key, limit):
        now = monotonic()
        with self.lock:
            entries = self.requests.pop(key, deque())
            while entries and entries[0] <= now - 60:
                entries.popleft()
            self.requests[key] = entries
            if len(self.requests) > 4096:
                self.requests.popitem(last=False)
            if len(entries) >= limit:
                return True
            entries.append(now)
            return False

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        # El montaje de SNW ya incluye el prefijo en la ruta de los archivos.
        root = scope.get("root_path", "").rstrip("/")
        path = scope["path"]
        if root:
            if path == root or path.startswith(root + "/"):
                path = path[len(root):] or "/"
            else:
                scope = dict(scope, path=root + path)
                if "raw_path" in scope:
                    scope["raw_path"] = root.encode() + scope["raw_path"]
        headers = Headers(scope=scope)
        secure = scope["scheme"] in ("https", "wss")
        if self.production and (not secure or not self.origin.startswith("https://")
                                or "https://" + headers.get("host", "") != self.origin):
            if scope["type"] == "websocket":
                return await send({"type":"websocket.close", "code":1008})
            return await reject(403, "HTTPS_OR_HOST_REQUIRED")(scope, receive, send)
        if scope["type"] == "websocket":
            return await self.app(scope, receive, send)
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            if self.production and headers.get("origin", self.origin) != self.origin:
                return await reject(403, "INVALID_ORIGIN")(scope, receive, send)
            path = path.rstrip("/")
            address = (scope.get("client") or ("unknown",))[0]
            if path in self.limits and self.excessive((address, path), self.limits[path]):
                return await reject(429, "RATE_LIMIT", {"Retry-After":"60"})(scope, receive, send)

        async def protect(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["X-Content-Type-Options"] = "nosniff"
                out["X-Frame-Options"] = "DENY"
                out["Referrer-Policy"] = "no-referrer"
                if path.startswith("/api/"):
                    out["Cache-Control"] = "no-store"
            await send(message)
        await self.app(scope, receive, protect)


def reject(status, code, headers=None):
    return JSONResponse({"data":None,"error":{"code":code}},status_code=status,headers=headers)
