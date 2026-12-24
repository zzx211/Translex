from __future__ import annotations

import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_id() -> str:
    return str(uuid.uuid4())


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def json_loads(value: str | None, default: Any = None) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def sanitize_filename(name: str, default: str = "document.pdf", max_length: int = 180) -> str:
    name = unicodedata.normalize("NFC", name or "")
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]", "_", name).strip(" .")
    if not name:
        name = default
    if len(name) > max_length:
        stem, suffix = os_path_splitext(name)
        keep = max(1, max_length - len(suffix))
        name = stem[:keep] + suffix
    return name


def os_path_splitext(name: str) -> tuple[str, str]:
    p = Path(name)
    return p.stem, p.suffix


def ensure_within(child: Path, parent: Path) -> Path:
    resolved_child = child.expanduser().resolve()
    resolved_parent = parent.expanduser().resolve()
    if resolved_child != resolved_parent and resolved_parent not in resolved_child.parents:
        raise ValueError(f"路径越界: {resolved_child} 不在允许目录 {resolved_parent} 内")
    return resolved_child


class AppError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "BAD_REQUEST", details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"detail": self.message, "code": self.code}
        if self.details is not None:
            payload["details"] = self.details
        return payload
