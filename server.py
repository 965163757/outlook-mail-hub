from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional
import urllib.parse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from account_store import AccountStore, OutlookAccount, parse_account_line
from oauth_mail_client import MailClientError, OAuthMailClient

STATIC_DIR = BASE_DIR / "static"


def _int_param(qs: Dict[str, list[str]], key: str, default: int) -> int:
    raw = (qs.get(key) or [str(default)])[0]
    try:
        return int(raw)
    except ValueError:
        return default


def _str_param(qs: Dict[str, list[str]], key: str, default: str = "") -> str:
    return (qs.get(key) or [default])[0].strip()


class OutlookHubServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        store: AccountStore,
        mail_client: OAuthMailClient,
    ) -> None:
        super().__init__(server_address, OutlookHubHandler)
        self.store = store
        self.mail_client = mail_client


class OutlookHubHandler(BaseHTTPRequestHandler):
    server: OutlookHubServer

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[HTTP] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_bytes: bytes, status: int = 200) -> None:
        self._send_bytes(html_bytes, "text/html; charset=utf-8", status)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > 10 * 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/":
            index_file = STATIC_DIR / "index.html"
            if not index_file.exists():
                self._send_json({"ok": False, "error": "UI file missing"}, 404)
                return
            self._send_html(index_file.read_bytes())
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            target = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in target.parents or not target.is_file():
                self._send_json({"ok": False, "error": "Static asset not found"}, 404)
                return
            ctype_map = {
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".ico": "image/x-icon",
            }
            ctype = ctype_map.get(target.suffix.lower(), "application/octet-stream")
            self._send_bytes(target.read_bytes(), ctype)
            return

        if path == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "accounts": self.server.store.count(),
                    "source": str(self.server.store.source_path),
                }
            )
            return

        if path == "/api/accounts":
            q = _str_param(qs, "q")
            offset = _int_param(qs, "offset", 0)
            limit = _int_param(qs, "limit", 100)
            total, items = self.server.store.list_accounts(q, offset, limit)
            self._send_json(
                {"ok": True, "total": total, "offset": offset, "limit": limit, "items": items}
            )
            return

        if path in ("/api/mail", "/api/mail/latest"):
            email_addr = _str_param(qs, "email")
            folder = _str_param(qs, "folder", "inbox")
            keyword = _str_param(qs, "q")
            protocol = _str_param(qs, "protocol", "auto")
            default_limit = 1 if path == "/api/mail/latest" else 20
            limit = _int_param(qs, "limit", default_limit)
            self._serve_mail(email_addr, folder, limit, keyword, protocol, latest_only=(path == "/api/mail/latest"))
            return

        if path.startswith("/api/accounts/") and path.endswith("/messages"):
            mid = urllib.parse.unquote(path[len("/api/accounts/") : -len("/messages")]).strip("/")
            folder = _str_param(qs, "folder", "inbox")
            keyword = _str_param(qs, "q")
            protocol = _str_param(qs, "protocol", "auto")
            limit = _int_param(qs, "limit", 20)
            self._serve_mail(mid, folder, limit, keyword, protocol, latest_only=False)
            return

        self._send_json({"ok": False, "error": f"Unknown route: {path}"}, 404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        body = self._read_json_body()

        if path == "/api/accounts/reload":
            total = self.server.store.reload()
            self._send_json({"ok": True, "total": total})
            return

        if path == "/api/accounts/import":
            raw_text = str(body.get("lines") or "")
            persist = bool(body.get("persist", False))
            stats = self.server.store.import_lines(raw_text, persist=persist)
            self._send_json({"ok": True, **stats})
            return

        if path in ("/api/mail", "/api/mail/latest"):
            email_addr = str(body.get("email") or "").strip()
            folder = str(body.get("folder") or "inbox").strip()
            keyword = str(body.get("q") or body.get("keyword") or "").strip()
            protocol = str(body.get("protocol") or "auto").strip()
            limit = int(body.get("limit") or (1 if path == "/api/mail/latest" else 20))
            override_account: Optional[OutlookAccount] = None
            raw_line = str(body.get("account_line") or "").strip()
            if raw_line:
                override_account = parse_account_line(raw_line, 0)
            elif body.get("client_id") and body.get("refresh_token") and email_addr:
                override_account = OutlookAccount(
                    index=0,
                    email=email_addr,
                    password=str(body.get("password") or ""),
                    client_id=str(body["client_id"]).strip(),
                    refresh_token=str(body["refresh_token"]).strip(),
                )
            self._serve_mail(
                email_addr,
                folder,
                limit,
                keyword,
                protocol,
                latest_only=(path == "/api/mail/latest"),
                override_account=override_account,
            )
            return

        self._send_json({"ok": False, "error": f"Unknown route: {path}"}, 404)

    def _serve_mail(
        self,
        email_addr: str,
        folder: str,
        limit: int,
        keyword: str,
        protocol: str,
        latest_only: bool,
        override_account: Optional[OutlookAccount] = None,
    ) -> None:
        account = override_account or self.server.store.get(email_addr)
        if account is None:
            self._send_json(
                {"ok": False, "error": f"Account not found in store: {email_addr}"},
                404,
            )
            return
        try:
            used_proto, messages = self.server.mail_client.fetch_messages(
                account=account,
                folder=folder,
                limit=limit,
                keyword=keyword,
                protocol=protocol,
            )
        except MailClientError as exc:
            self._send_json({"ok": False, "error": str(exc)}, exc.status_code)
            return
        except Exception as exc:
            self._send_json({"ok": False, "error": f"Unexpected error: {exc}"}, 500)
            return

        if latest_only:
            msg = messages[0] if messages else None
            self._send_json(
                {
                    "ok": True,
                    "email": account.email,
                    "folder": folder,
                    "protocol": used_proto,
                    "message": msg,
                }
            )
            return

        self._send_json(
            {
                "ok": True,
                "email": account.email,
                "folder": folder,
                "protocol": used_proto,
                "count": len(messages),
                "messages": messages,
            }
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Outlook OAuth2 Mail Hub (Web UI + REST API)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default: 8787)")
    parser.add_argument(
        "--file",
        default=str(BASE_DIR / "outlook.txt"),
        help="Path to outlook.txt credential file",
    )
    parser.add_argument("--timeout", type=float, default=20.0, help="Upstream request timeout (s)")
    args = parser.parse_args()

    store = AccountStore(Path(args.file))
    client = OAuthMailClient(timeout=args.timeout)
    httpd = OutlookHubServer((args.host, args.port), store, client)
    print(f"Outlook Mail Hub listening on http://{args.host}:{args.port} (accounts={store.count()})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
