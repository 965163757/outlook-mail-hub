from __future__ import annotations

import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import html
import imaplib
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

from account_store import OutlookAccount

TOKEN_ENDPOINT = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
IMAP_HOST = "outlook.office365.com"
IMAP_PORT = 993

GRAPH_SCOPE = "https://graph.microsoft.com/Mail.Read offline_access"
IMAP_SCOPE = "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"

FOLDER_MAP = {
    "inbox": ("inbox", "INBOX"),
    "junk": ("junkemail", "Junk"),
    "sent": ("sentitems", "Sent"),
    "deleted": ("deleteditems", "Deleted"),
    "all": ("", "INBOX"),
}


class MailClientError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


_TAG_RE = re.compile(r"<(?:script|style)[^>]*>.*?</(?:script|style)>|<[^>]+>", re.I | re.S)
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_OTP_CONTEXT_RE = re.compile(
    r"(?:code|otp|pin|passcode|verification|verify|安全代码|验证码|校验码)[^\dA-Z]{0,24}(\d{4,8})\b",
    re.I,
)
_OTP_STANDALONE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = _TAG_RE.sub(" ", raw_html)
    text = html.unescape(text)
    lines = [_WS_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


def extract_codes(subject: str, body_text: str) -> List[str]:
    blob = _EMAIL_RE.sub(" ", f"{subject}\n{body_text}")
    found: List[str] = []
    for match in _OTP_CONTEXT_RE.findall(blob):
        if match not in found:
            found.append(match)
    if not found:
        for match in _OTP_STANDALONE_RE.findall(blob):
            if match not in found:
                found.append(match)
            if len(found) >= 3:
                break
    return found


def decode_mime_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts: List[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


class OAuthMailClient:
    def __init__(self, timeout: float = 20.0) -> None:
        self._timeout = timeout
        self._lock = threading.Lock()
        self._token_cache: Dict[Tuple[str, str], Tuple[str, float]] = {}

    def _get_access_token(self, account: OutlookAccount, mode: str) -> str:
        cache_key = (account.email.lower(), mode)
        now = time.time()
        with self._lock:
            cached = self._token_cache.get(cache_key)
            if cached and cached[1] > now + 60:
                return cached[0]

        scope = GRAPH_SCOPE if mode == "graph" else IMAP_SCOPE
        payload = {
            "client_id": account.client_id,
            "refresh_token": account.refresh_token,
            "grant_type": "refresh_token",
            "scope": scope,
        }
        data = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(
            TOKEN_ENDPOINT,
            data=data,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise MailClientError(f"OAuth token exchange failed ({exc.code}): {detail}", 502) from exc
        except Exception as exc:
            raise MailClientError(f"OAuth network error: {exc}", 502) from exc

        token = obj.get("access_token")
        if not token:
            raise MailClientError("OAuth response missing access_token", 502)
        expires_in = int(obj.get("expires_in", 3500))
        with self._lock:
            self._token_cache[cache_key] = (token, time.time() + expires_in)
        return token

    def _graph_get_json(self, token: str, path_and_query: str) -> Dict[str, Any]:
        req = urllib.request.Request(
            f"{GRAPH_BASE}{path_and_query}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise MailClientError(f"Graph API error ({exc.code}): {detail}", 502) from exc
        except Exception as exc:
            raise MailClientError(f"Graph network error: {exc}", 502) from exc

    @staticmethod
    def _normalize_graph_message(item: Dict[str, Any]) -> Dict[str, Any]:
        sender_obj = (item.get("from") or {}).get("emailAddress") or {}
        body_obj = item.get("body") or {}
        content_type = (body_obj.get("contentType") or "text").lower()
        raw_content = body_obj.get("content") or ""
        body_html = raw_content if content_type == "html" else ""
        body_text = html_to_text(raw_content) if content_type == "html" else raw_content.strip()
        subject = item.get("subject") or ""
        return {
            "id": item.get("id") or "",
            "subject": subject,
            "from_name": sender_obj.get("name") or "",
            "from_email": sender_obj.get("address") or "",
            "received_at": item.get("receivedDateTime") or "",
            "is_read": bool(item.get("isRead", False)),
            "preview": item.get("bodyPreview") or body_text[:200],
            "body_text": body_text,
            "body_html": body_html,
            "codes": extract_codes(subject, body_text),
            "protocol": "graph",
        }

    def _fetch_via_graph(
        self, account: OutlookAccount, folder: str, limit: int, keyword: str
    ) -> List[Dict[str, Any]]:
        token = self._get_access_token(account, "graph")
        graph_folder, _ = FOLDER_MAP.get(folder, ("inbox", "INBOX"))
        fetch_n = min(max(limit * 3 if keyword else limit, 1), 100)
        select = "id,subject,from,receivedDateTime,isRead,bodyPreview,body"
        if graph_folder:
            base = f"/me/mailFolders/{graph_folder}/messages"
        else:
            base = "/me/messages"
        qs = urllib.parse.urlencode(
            {"$top": str(fetch_n), "$orderby": "receivedDateTime desc", "$select": select}
        )
        data = self._graph_get_json(token, f"{base}?{qs}")
        items = [self._normalize_graph_message(m) for m in data.get("value", [])]
        return self._filter_messages(items, keyword, limit)

    @staticmethod
    def _filter_messages(
        messages: List[Dict[str, Any]], keyword: str, limit: int
    ) -> List[Dict[str, Any]]:
        kw = keyword.strip().lower()
        if not kw:
            return messages[:limit]
        out: List[Dict[str, Any]] = []
        for msg in messages:
            haystack = "\n".join(
                [msg["subject"], msg["from_name"], msg["from_email"], msg["body_text"]]
            ).lower()
            if kw in haystack:
                out.append(msg)
                if len(out) >= limit:
                    break
        return out

    @staticmethod
    def _extract_mime_bodies(msg: email.message.Message) -> Tuple[str, str]:
        text_parts: List[str] = []
        html_parts: List[str] = []
        parts = msg.walk() if msg.is_multipart() else [msg]
        for part in parts:
            if part.get_content_maintype() == "multipart":
                continue
            disp = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            ctype = part.get_content_type().lower()
            if ctype == "text/plain":
                text_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
        body_html = "\n".join(html_parts).strip()
        body_text = "\n".join(text_parts).strip()
        if not body_text and body_html:
            body_text = html_to_text(body_html)
        return body_text, body_html

    def _fetch_via_imap(
        self, account: OutlookAccount, folder: str, limit: int, keyword: str
    ) -> List[Dict[str, Any]]:
        token = self._get_access_token(account, "imap")
        _, imap_folder = FOLDER_MAP.get(folder, ("inbox", "INBOX"))
        auth_bytes = f"user={account.email}\x01auth=Bearer {token}\x01\x01".encode("utf-8")
        conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=self._timeout)
        try:
            conn.authenticate("XOAUTH2", lambda _x: auth_bytes)
            st, _ = conn.select(imap_folder, readonly=True)
            if st != "OK":
                raise MailClientError(f"IMAP select {imap_folder} failed: {st}", 502)
            st, data = conn.uid("SEARCH", None, "ALL")
            if st != "OK" or not data or not data[0]:
                return []
            uids = data[0].split()
            fetch_n = min(max(limit * 3 if keyword else limit, 1), 60)
            target_uids = list(reversed(uids[-fetch_n:]))
            items: List[Dict[str, Any]] = []
            for uid_b in target_uids:
                st_f, msg_data = conn.uid("FETCH", uid_b, "(RFC822)")
                if st_f != "OK" or not msg_data:
                    continue
                raw_bytes = next(
                    (p[1] for p in msg_data if isinstance(p, tuple) and len(p) > 1), b""
                )
                if not raw_bytes:
                    continue
                parsed = email.message_from_bytes(raw_bytes)
                subject = decode_mime_header(parsed.get("Subject"))
                from_raw = decode_mime_header(parsed.get("From"))
                name_part, addr_part = email.utils.parseaddr(from_raw)
                date_raw = parsed.get("Date") or ""
                try:
                    iso_dt = parsedate_to_datetime(date_raw).isoformat()
                except Exception:
                    iso_dt = date_raw
                body_text, body_html = self._extract_mime_bodies(parsed)
                items.append(
                    {
                        "id": uid_b.decode("ascii", errors="ignore"),
                        "subject": subject,
                        "from_name": name_part or from_raw,
                        "from_email": addr_part or from_raw,
                        "received_at": iso_dt,
                        "is_read": False,
                        "preview": body_text[:200],
                        "body_text": body_text,
                        "body_html": body_html,
                        "codes": extract_codes(subject, body_text),
                        "protocol": "imap",
                    }
                )
            return self._filter_messages(items, keyword, limit)
        except MailClientError:
            raise
        except Exception as exc:
            raise MailClientError(f"IMAP fetch error: {exc}", 502) from exc
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    def fetch_messages(
        self,
        account: OutlookAccount,
        folder: str = "inbox",
        limit: int = 20,
        keyword: str = "",
        protocol: str = "auto",
    ) -> Tuple[str, List[Dict[str, Any]]]:
        folder_key = folder.strip().lower()
        if folder_key not in FOLDER_MAP:
            folder_key = "inbox"
        limit = max(1, min(limit, 100))
        proto = protocol.strip().lower()

        if proto == "imap":
            return "imap", self._fetch_via_imap(account, folder_key, limit, keyword)
        if proto == "graph":
            return "graph", self._fetch_via_graph(account, folder_key, limit, keyword)

        try:
            return "graph", self._fetch_via_graph(account, folder_key, limit, keyword)
        except MailClientError as graph_err:
            try:
                return "imap", self._fetch_via_imap(account, folder_key, limit, keyword)
            except MailClientError as imap_err:
                raise MailClientError(
                    f"Both Graph and IMAP failed. Graph: {graph_err} | IMAP: {imap_err}",
                    502,
                ) from imap_err
