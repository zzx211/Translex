from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Academic Translator"
APP_VERSION = "1.0.0"
SCHEMA_VERSION = 1

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
DEFAULT_POINTER_FILE = Path.home() / ".academic-translator" / "data-location.json"


def pointer_file_path() -> Path:
    override = os.environ.get("ACADEMIC_TRANSLATOR_POINTER_FILE")
    if override:
        return Path(override).expanduser()
    return DEFAULT_POINTER_FILE


def default_data_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "AcademicTranslator"


def supports_local_llama() -> bool:
    """Whether this build/runtime includes local llama.cpp features (local LLM translation & GLM-OCR).

    Intel macOS builds intentionally ship WITHOUT llama.cpp (CTranslate2 local NMT + third-party APIs only).
    Non-macOS dev/test hosts keep default True unless explicitly on macOS x86_64.
    """
    if platform.system() == "Darwin" and platform.machine() in ("x86_64", "amd64"):
        return False
    return True


def resolve_data_dir() -> tuple[Path, bool]:
    """Return (data_dir, locked_by_env)."""
    env_dir = os.environ.get("ACADEMIC_TRANSLATOR_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve(), True
    pf = pointer_file_path()
    if pf.exists():
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            raw = data.get("data_dir")
            if raw:
                candidate = Path(raw).expanduser()
                if candidate.is_absolute() and (candidate.exists() or candidate.parent.exists()):
                    return candidate.resolve(), False
        except (OSError, ValueError):
            pass
    return default_data_dir(), False


@dataclass
class AppPaths:
    root: Path

    def ensure(self) -> "AppPaths":
        self.root = self.root.expanduser().resolve()
        for directory in (
            self.root,
            self.pdf_dir,
            self.models_dir,
            self.runtime_dir,
            self.backups_dir,
            self.exports_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def db_file(self) -> Path:
        return self.root / "academic_translator.db"

    @property
    def pdf_dir(self) -> Path:
        return self.root / "pdfs"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def runtime_dir(self) -> Path:
        return self.root / "runtime"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"


@dataclass
class AppConfig:
    paths: AppPaths
    locked_by_env: bool = False
    host: str = "127.0.0.1"
    port: int = 8787
    max_upload_mb: int = 300
    worker_poll_seconds: float = 0.5
    pointer_file: Path | None = None
    auto_start_worker: bool = True
    warmup_model: bool = True

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @classmethod
    def from_env(cls) -> "AppConfig":
        root, locked = resolve_data_dir()
        port = int(os.environ.get("ACADEMIC_TRANSLATOR_PORT", "8787"))
        max_mb = int(os.environ.get("ACADEMIC_TRANSLATOR_MAX_UPLOAD_MB", "300"))
        warmup_env = os.environ.get("ACADEMIC_TRANSLATOR_WARMUP_MODEL", "1").lower()
        auto_worker_env = os.environ.get("ACADEMIC_TRANSLATOR_AUTO_WORKER", "1").lower()
        return cls(
            paths=AppPaths(root).ensure(),
            locked_by_env=locked,
            host=os.environ.get("ACADEMIC_TRANSLATOR_HOST", "127.0.0.1"),
            port=port,
            max_upload_mb=max_mb,
            warmup_model=warmup_env not in ("0", "false", "no"),
            auto_start_worker=auto_worker_env not in ("0", "false", "no"),
        )

    def is_apple_silicon(self) -> bool:
        return platform.machine() in ("arm64", "aarch64")
