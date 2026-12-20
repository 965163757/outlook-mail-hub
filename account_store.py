from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class OutlookAccount:
    index: int
    email: str
    password: str
    client_id: str
    refresh_token: str

    def public_view(self) -> Dict[str, object]:
        return {
            "index": self.index,
            "email": self.email,
            "client_id": self.client_id,
            "has_refresh_token": bool(self.refresh_token),
        }


def parse_account_line(raw_line: str, index: int) -> Optional[OutlookAccount]:
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None
    parts = [p.strip() for p in line.split("----")]
    if len(parts) < 4 or "@" not in parts[0]:
        return None
    return OutlookAccount(
        index=index,
        email=parts[0],
        password=parts[1],
        client_id=parts[2],
        refresh_token=parts[3],
    )


class AccountStore:
    def __init__(self, source_path: Path) -> None:
        self._source_path = source_path.resolve()
        self._lock = threading.RLock()
        self._accounts: List[OutlookAccount] = []
        self._by_email: Dict[str, OutlookAccount] = {}
        self.reload()

    @property
    def source_path(self) -> Path:
        return self._source_path

    def reload(self) -> int:
        accounts: List[OutlookAccount] = []
        by_email: Dict[str, OutlookAccount] = {}
        if self._source_path.exists():
            text = self._source_path.read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                acc = parse_account_line(line, idx)
                if acc is None:
                    continue
                key = acc.email.lower()
                if key in by_email:
                    continue
                accounts.append(acc)
                by_email[key] = acc
        with self._lock:
            self._accounts = accounts
            self._by_email = by_email
            return len(self._accounts)

    def count(self) -> int:
        with self._lock:
            return len(self._accounts)

    def get(self, email: str) -> Optional[OutlookAccount]:
        with self._lock:
            return self._by_email.get(email.strip().lower())

    def list_accounts(
        self, query: str = "", offset: int = 0, limit: int = 100
    ) -> Tuple[int, List[Dict[str, object]]]:
        q = query.strip().lower()
        offset = max(0, offset)
        limit = max(1, min(limit, 500))
        with self._lock:
            if q:
                matched = [a for a in self._accounts if q in a.email.lower()]
            else:
                matched = self._accounts
            total = len(matched)
            page = [a.public_view() for a in matched[offset : offset + limit]]
            return total, page

    def import_lines(self, raw_text: str, persist: bool = False) -> Dict[str, int]:
        added = 0
        skipped = 0
        invalid = 0
        new_lines: List[str] = []
        with self._lock:
            next_idx = len(self._accounts) + 1
            for line in raw_text.splitlines():
                if not line.strip():
                    continue
                acc = parse_account_line(line, next_idx)
                if acc is None:
                    invalid += 1
                    continue
                key = acc.email.lower()
                if key in self._by_email:
                    skipped += 1
                    continue
                self._accounts.append(acc)
                self._by_email[key] = acc
                new_lines.append(
                    f"{acc.email}----{acc.password}----{acc.client_id}----{acc.refresh_token}"
                )
                next_idx += 1
                added += 1
            if persist and new_lines:
                self._source_path.parent.mkdir(parents=True, exist_ok=True)
                with self._source_path.open("a", encoding="utf-8") as fh:
                    fh.write("\n" + "\n".join(new_lines) + "\n")
            total = len(self._accounts)
        return {"added": added, "skipped": skipped, "invalid": invalid, "total": total}
