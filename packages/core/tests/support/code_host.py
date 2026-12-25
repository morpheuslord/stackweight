"""A stand-in for the comments of GitHub and GitLab on this machine. No real host is called."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit


class CodeHost:
    """Comments in memory.

    Attributes:
        rows: The comments, oldest first.
        me: What ``/user`` answers; ``None`` refuses, as GitHub does for a build's token.
        say: Answers to give before anything else, as status and headers.
        seen: The method, path and headers of every call.
    """

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.rows: list[dict[str, Any]] = []
        self.me: str | None = None if kind == "github" else "project_7_bot"
        self.say: list[tuple[int, dict[str, str]]] = []
        self.lose_answer = False
        self.seen: list[tuple[str, str, dict[str, str]]] = []
        self.url = ""

    def add(self, body: str, login: str, kind: str = "User") -> dict[str, Any]:
        row: dict[str, Any] = {"id": len(self.rows) + 100, "body": body}
        if self.kind == "github":
            row["user"] = {"login": login, "type": kind}
        else:
            row["author"] = {"username": login}
        self.rows.append(row)
        return row

    def answer(self, method: str, target: str, sent: dict[str, Any]) -> tuple[int, object]:
        url = urlsplit(target)
        asked = parse_qs(url.query)
        if url.path == "/user":
            name = {"login": self.me, "username": self.me}
            return (200, name) if self.me is not None else (403, {"message": "no"})
        if method == "GET":
            size, page = int(asked["per_page"][0]), int(asked["page"][0])
            return 200, self.rows[(page - 1) * size : page * size]
        if len(sent["body"]) > 65_536:
            return 422, {"message": "body is too long"}
        if method == "POST":
            return 201, self.add(sent["body"], self.me or "github-actions[bot]", "Bot")
        row = next(r for r in self.rows if r["id"] == int(url.path.rsplit("/", 1)[1]))
        row["body"] = sent["body"]
        return 200, row


@contextmanager
def serving(kind: str) -> Iterator[CodeHost]:
    """Run a stand-in for ``github`` or ``gitlab``."""
    host = CodeHost(kind)

    class Handler(BaseHTTPRequestHandler):
        def _any(self) -> None:
            size = int(self.headers.get("Content-Length", 0))
            sent = json.loads(self.rfile.read(size)) if size else {}
            host.seen.append((self.command, self.path, dict(self.headers)))
            if host.say:
                status, extra = host.say.pop(0)
                body: object = {}
            else:
                (status, body), extra = host.answer(self.command, self.path, sent), {}
            if self.command == "POST" and host.lose_answer:
                host.lose_answer = False
                self.close_connection = True
                return
            raw = json.dumps(body).encode()
            self.send_response(status)
            for name, value in ({"Content-Length": str(len(raw))} | extra).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PATCH = do_PUT = _any

        def log_message(self, *_args: object) -> None:
            """Keep the tests quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield host
    finally:
        server.shutdown()
        server.server_close()
