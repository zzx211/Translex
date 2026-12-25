from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import SCHEMA_VERSION
from .utils import AppError


class Database:
    """Small, explicit SQLite helper. Each operation gets its own connection.

    This avoids cross-thread connection sharing and makes file-swap restore and
    data-directory migration safe once writers are paused by a maintenance lock.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._write_lock = threading.RLock()

    def _new_conn(self, write: bool = True) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        if write:
            conn.execute("PRAGMA synchronous = FULL")
        return conn

    @contextmanager
    def connect(self, write: bool = True) -> Iterator[sqlite3.Connection]:
        if write:
            with self._write_lock:
                conn = self._new_conn(write=True)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()
        else:
            conn = self._new_conn(write=False)
            try:
                yield conn
            finally:
                conn.close()

    def init_schema(self) -> None:
        schema_path = Path(__file__).with_name("schema.sql")
        schema_sql = schema_path.read_text(encoding="utf-8")
        with self._write_lock:
            conn = self._new_conn(write=True)
            try:
                conn.executescript(schema_sql)
                # Glossary/terminology feature removed: back up legacy rows once to CSV, then drop the table.
                has_gloss = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='glossary_terms'"
                ).fetchone()
                if has_gloss:
                    import csv as _csv
                    from datetime import datetime as _dt

                    cur = conn.execute("SELECT * FROM glossary_terms")
                    rows = cur.fetchall()
                    cols = [d[0] for d in cur.description] if cur.description else []
                    if rows and cols:
                        bdir = self.path.parent / "backups"
                        bdir.mkdir(parents=True, exist_ok=True)
                        ts = _dt.now().strftime("%Y%m%d_%H%M%S")
                        bpath = bdir / f"glossary_terms_removed_backup_{ts}.csv"
                        with open(bpath, "w", encoding="utf-8-sig", newline="") as bf:
                            w = _csv.writer(bf)
                            w.writerow(cols)
                            for r in rows:
                                w.writerow([r[c] for c in cols])
                    conn.execute("DROP TABLE IF EXISTS glossary_terms")
                # Idempotent column migrations for databases created by older versions.
                doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
                if "completion_confirmed" not in doc_cols:
                    conn.execute(
                        "ALTER TABLE documents ADD COLUMN completion_confirmed INTEGER NOT NULL DEFAULT 0"
                    )
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                conn.commit()
            finally:
                conn.close()

    def checkpoint(self) -> None:
        with self._write_lock:
            conn = self._new_conn(write=True)
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.commit()
            finally:
                conn.close()

    def integrity_check(self, target: Path | str | None = None) -> dict:
        path = Path(target) if target is not None else self.path
        if not path.exists():
            return {"ok": False, "errors": ["数据库文件不存在"], "foreign_key_errors": []}
        conn = sqlite3.connect(str(path), timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            rows = conn.execute("PRAGMA integrity_check").fetchall()
            integrity = [r[0] for r in rows]
            fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            required = {
                "folders",
                "documents",
                "pages",
                "sentences",
                "translation_tasks",
                "edit_history",
                "app_settings",
            }
            missing = sorted(required - tables)
            errors = [m for m in integrity if m != "ok"]
            if missing:
                errors.append(f"缺少数据表: {', '.join(missing)}")
            return {
                "ok": not errors and not fk_rows,
                "errors": errors,
                "foreign_key_errors": [tuple(r) for r in fk_rows[:20]],
            }
        except sqlite3.Error as exc:
            return {"ok": False, "errors": [str(exc)], "foreign_key_errors": []}
        finally:
            conn.close()

    def backup_to(self, destination: Path | str) -> None:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock:
            src = sqlite3.connect(str(self.path), timeout=30.0)
            dst = sqlite3.connect(str(destination), timeout=30.0)
            try:
                src.backup(dst)
                dst.commit()
            finally:
                dst.close()
                src.close()

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        with self.connect(write=False) as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def query_all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.connect(write=False) as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self.connect(write=True) as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount


def translate_db_error(exc: Exception) -> AppError:
    text = str(exc).lower()
    if "full" in text and ("disk" in text or "database" in text):
        return AppError(507, "磁盘空间不足，操作已中止。已保存的数据不会丢失，请释放磁盘空间后重试。", "DISK_FULL")
    if "locked" in text or "busy" in text:
        return AppError(503, "数据库正忙，请稍后重试。", "DATABASE_BUSY")
    return AppError(500, "本地数据库操作出现异常，请尝试从备份恢复或重启应用。", "DATABASE_ERROR")
