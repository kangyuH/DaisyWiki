"""A WSGI adapter with short-lived browser sessions and stateless MCP. No credentials or request bodies in URLs or logs."""

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from http import HTTPStatus
from importlib.resources import files

from .content import Problem, check, key, label
from .protocol import PROTOCOLS, invoke, mcp
from .store import Identity, encode

TYPES = {
    "/": "text/html",
    "/app.css": "text/css",
    "/app.js": "text/javascript",
    "/reader.js": "text/javascript",
    "/mark.svg": "image/svg+xml",
}
MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}
MAX_REQUEST = 2_500_000
HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Cache-Control", "private, no-store"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    (
        "Content-Security-Policy",
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
]


def parse_accounts(config):
    accounts = {}
    for row in config:
        check(row["role"] in ("reader", "editor", "admin"), "无效角色")
        sha = row["sha256"]
        check(re.fullmatch("[0-9a-f]{64}", sha) and sha not in accounts, "无效或重复的访问令牌摘要")
        check(isinstance(row["libraries"], list) and row["libraries"], "请指定可用知识库")
        accounts[sha] = Identity(
            label(row["name"]), row["role"], tuple(key(lib) for lib in row["libraries"])
        )
    check(accounts, "没有可用账号")
    return accounts


class App:
    def __init__(self, store, accounts, origin):
        self.store = store
        self.accounts = parse_accounts(accounts)
        self.origin = origin.rstrip("/")
        check(
            re.fullmatch(r"https?://[a-zA-Z0-9.-]+(:[0-9]{1,5})?", self.origin),
            "请指定完整站点来源",
        )
        self.sessions = {}
        self.lock = threading.Lock()
        self.assets = {
            path: files("wiki_ui").joinpath(path[1:] or "index.html").read_bytes() for path in TYPES
        }

    def authenticate(self, env):
        value = env.get("HTTP_AUTHORIZATION", "")
        if value.startswith("Session ") and env["PATH_INFO"].startswith("/api/"):
            session_id = hashlib.sha256(value[8:].encode()).digest()
            with self.lock:
                expiry, who = self.sessions.get(session_id, (0, None))
                check(expiry > time.monotonic(), "登录已过期，请重新登录", 401)
                if env["PATH_INFO"] == "/api/logout" and env["REQUEST_METHOD"] == "POST":
                    del self.sessions[session_id]
            return who
        check(value.startswith("Bearer ") and 15 < len(value) < 1024, "请输入有效访问令牌", 401)
        sha = hashlib.sha256(value[7:].encode()).hexdigest()
        for candidate, who in self.accounts.items():
            if hmac.compare_digest(sha, candidate):
                return who
        raise Problem("访问令牌无效", 401)

    def dispatch(self, env):
        path = env["PATH_INFO"]
        method = env["REQUEST_METHOD"]
        if path in TYPES and method in ("HEAD", "GET"):
            return 200, TYPES[path] + "; charset=utf-8", self.assets[path]
        if path == "/health" and method in ("GET", "HEAD"):
            return 200, None, {"ok": True}
        check(path == "/mcp" or path.startswith("/api/"), "找不到该地址", 404)
        check(env.get("HTTP_ORIGIN", self.origin) == self.origin, "来源不匹配", 403)
        who = self.authenticate(env)
        check(method == "POST", "请使用 POST", 405)
        check(
            env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() == "application/json",
            "请使用 JSON",
            415,
        )
        size = int(env.get("CONTENT_LENGTH") or "0")
        check(0 < size <= MAX_REQUEST, "请求为空或超过大小限制", 413)
        try:
            args = json.loads(env["wsgi.input"].read(size).decode("utf8"))
            encode(args).encode("utf8")
        except (ValueError, RecursionError):
            raise Problem("JSON 格式错误") from None
        check(isinstance(args, dict), "需要一个 JSON 对象")
        if path == "/api/login":
            check(
                env.get("HTTP_AUTHORIZATION", "").startswith("Bearer "), "请使用访问令牌登录", 401
            )
            session = secrets.token_urlsafe(36)
            now = time.monotonic()
            with self.lock:
                self.sessions = {k: v for k, v in self.sessions.items() if v[0] > now}
                if len(self.sessions) >= 1024:
                    del self.sessions[next(iter(self.sessions))]
                self.sessions[hashlib.sha256(session.encode()).digest()] = (now + 43200, who)
            return 200, None, dict(self.store.libraries(who), session=session)
        if path == "/api/logout":
            return 200, None, dict(ok=True)
        if path == "/mcp":
            version = env.get("HTTP_MCP_PROTOCOL_VERSION")
            check(not version or version in PROTOCOLS, "Unsupported protocol version")
            result = mcp(self.store, who, args)
            return (202, "text/plain", b"") if result is None else (200, None, result)
        name = path[5:]
        result = invoke(self.store, who, name, args, web=True)
        if name == "export":
            return 200, "application/zip", result
        if name == "image":
            return 200, MIME[args["path"].rsplit(".", 1)[1].lower()], result
        return 200, None, result

    def __call__(self, env, start_response):
        try:
            status, kind, data = self.dispatch(env)
        except Problem as exc:
            status, kind, data = exc.status, None, {"error": str(exc)}
        except Exception as exc:
            logging.error("Request failed (%s)", type(exc).__name__)
            status, kind, data = 500, None, {"error": "操作未完成，请稍后重试"}
        if kind is None:
            data = encode(data).encode()
            kind = "application/json; charset=utf-8"
        headers = HEADERS + [("Content-Type", kind), ("Content-Length", str(len(data)))]
        if status == 405:
            headers.append(("Allow", "POST"))
        if status == 401:
            headers.append(("WWW-Authenticate", 'Bearer realm="DaisyWiki"'))
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [data if env["REQUEST_METHOD"] != "HEAD" else b""]
