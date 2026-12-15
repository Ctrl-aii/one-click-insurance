import asyncio
import json as json_module
from http.cookies import SimpleCookie
from urllib.parse import urlencode, urlsplit


class Response:
    def __init__(self, status_code, headers, body):
        self.status_code = status_code
        self.headers = headers
        self.content = body
        self.text = body.decode("utf-8", errors="replace")

    def json(self):
        return json_module.loads(self.content)


class ASGITestClient:
    def __init__(self, app, **options):
        self.app = app
        self.cookies = {}
        self.loop = None
        self.lifespan_queue = None
        self.lifespan_task = None
        self.startup_result = None
        self.shutdown_result = None

    def __enter__(self):
        self.loop = asyncio.new_event_loop()
        self.loop.run_until_complete(self.startup())
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.loop and self.lifespan_queue:
            self.loop.run_until_complete(self.lifespan_queue.put({"type": "lifespan.shutdown"}))
            self.loop.run_until_complete(self.shutdown_result)
            self.loop.run_until_complete(self.lifespan_task)
            self.loop.close()
        return False

    def get(self, path, headers=None, **options):
        params = options.get("params")
        if params:
            parsed = urlsplit(path)
            query = urlencode(params, doseq=True)
            path = f"{parsed.path}?{parsed.query}&{query}" if parsed.query else f"{parsed.path}?{query}"
        return self.request("GET", path, headers=headers)

    def post(self, path, headers=None, json=None, **options):
        return self.request("POST", path, headers=headers, json=json)

    def request(self, method, path, headers=None, json=None):
        parsed = urlsplit(path)
        body = b"" if json is None else json_module.dumps(json).encode("utf-8")
        request_headers = {key.lower(): str(value) for key, value in (headers or {}).items()}
        request_headers.setdefault("host", "testserver")
        if json is not None:
            request_headers.setdefault("content-type", "application/json")
            request_headers["content-length"] = str(len(body))
        if self.cookies:
            request_headers["cookie"] = "; ".join(f"{key}={value}" for key, value in self.cookies.items())
        raw_headers = [(key.encode("latin-1"), value.encode("latin-1")) for key, value in request_headers.items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": parsed.path,
            "raw_path": parsed.path.encode("ascii", errors="surrogateescape"),
            "query_string": parsed.query.encode("ascii"),
            "root_path": "",
            "headers": raw_headers,
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "state": {},
        }
        messages = []
        body_sent = False

        async def receive():
            nonlocal body_sent
            if body_sent:
                return {"type": "http.disconnect"}
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        async def run_app():
            await self.app(scope, receive, send)

        if self.loop is None:
            self.loop = asyncio.new_event_loop()
        self.loop.run_until_complete(run_app())
        start = next(message for message in messages if message["type"] == "http.response.start")
        response_body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
        response_headers = {}
        for key, value in start.get("headers", []):
            name = key.decode("latin-1").lower()
            decoded = value.decode("latin-1")
            if name == "set-cookie":
                cookies = SimpleCookie()
                cookies.load(decoded)
                for cookie_name, morsel in cookies.items():
                    if morsel["max-age"] == "0":
                        self.cookies.pop(cookie_name, None)
                    else:
                        self.cookies[cookie_name] = morsel.value
            else:
                response_headers[name] = decoded
        return Response(start["status"], response_headers, response_body)

    async def startup(self):
        self.lifespan_queue = asyncio.Queue()
        self.startup_result = self.loop.create_future()
        self.shutdown_result = self.loop.create_future()
        scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}}

        async def send(message):
            if message["type"] == "lifespan.startup.complete":
                self.startup_result.set_result(None)
            elif message["type"] == "lifespan.startup.failed":
                self.startup_result.set_exception(RuntimeError(message.get("message", "Application startup failed")))
            elif message["type"] == "lifespan.shutdown.complete":
                self.shutdown_result.set_result(None)
            elif message["type"] == "lifespan.shutdown.failed":
                self.shutdown_result.set_exception(RuntimeError(message.get("message", "Application shutdown failed")))

        self.lifespan_task = self.loop.create_task(self.app(scope, self.lifespan_queue.get, send))
        await self.lifespan_queue.put({"type": "lifespan.startup"})
        await self.startup_result
