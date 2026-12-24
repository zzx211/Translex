from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import APP_VERSION, SCHEMA_VERSION, AppConfig, AppPaths, pointer_file_path
from ..db import Database
from ..utils import AppError, new_id, utc_now

BACKUP_DB_NAME = "academic_translator.db"
BACKUP_FORMAT_VERSION = 1
MAX_BACKUP_ENTRIES = 20000
MAX_MANIFEST_BYTES = 20 * 1024 * 1024


def _macos_trash_dir() -> Path:
    """macOS user Trash directory (monkeypatched in tests; never hardcode deletion of user folders)."""
    return Path.home() / ".Trash"


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def copy_with_hash(src: Path, dst: Path, chunk_size: int = 4 * 1024 * 1024) -> tuple[int, str]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    size = 0
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        while True:
            chunk = fin.read(chunk_size)
            if not chunk:
                break
            fout.write(chunk)
            h.update(chunk)
            size += len(chunk)
        fout.flush()
        os.fsync(fout.fileno())
    return size, h.hexdigest()


def safe_zip_member_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    p = PurePosixPath(name)
    return not any(part in ("..", "") for part in p.parts)


class DataManager:
    def __init__(
        self,
        config: AppConfig,
        db: Database,
        worker,
        model_manager,
        export_service=None,
        broker=None,
        pointer_path: Path | None = None,
        allow_pointer_switch: bool | None = None,
    ):
        self.config = config
        self.db = db
        self.worker = worker
        self.model_manager = model_manager
        self.export_service = export_service
        self.broker = broker
        self.pointer_path = pointer_path or pointer_file_path()
        self.allow_pointer_switch = (
            (not config.locked_by_env) if allow_pointer_switch is None else allow_pointer_switch
        )
        self.paths = config.paths
        self.maintenance_active = False
        self.maintenance_reason: str | None = None
        self.last_operation: dict[str, Any] | None = None
        self.active_api_writes = 0
        self._lock = asyncio.Lock()

    # ---------- Runtime binding & gates ----------

    def rebind_paths(self, paths: AppPaths) -> None:
        self.paths = paths
        self.config.paths = paths

    def _rebind_all(self, paths: AppPaths) -> None:
        self.rebind_paths(paths)
        self.worker.rebind_paths(paths)  # also rebinds doc_service and model_manager paths
        self.model_manager.rebind_paths(paths)
        for extra in getattr(self, 'extra_rebinders', []):
            try:
                extra.rebind_paths(paths)
            except Exception:
                pass
        if self.export_service is not None:
            self.export_service.rebind_paths(paths)

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    def api_write_started(self) -> None:
        self.active_api_writes += 1

    def api_write_finished(self) -> None:
        self.active_api_writes = max(0, self.active_api_writes - 1)

    async def _wait_api_writes_idle(self, timeout: float = 60.0) -> None:
        start = time.monotonic()
        while self.active_api_writes > 0 and time.monotonic() - start < timeout:
            await asyncio.sleep(0.1)
        if self.active_api_writes > 0:
            raise AppError(503, "仍有正在执行的文件写入请求未完成，请稍后重试。", "API_WRITES_BUSY")

    @asynccontextmanager
    async def _maintenance(self, reason: str, pause_model: bool = False):
        if self.maintenance_active:
            raise AppError(409, f"数据维护正在进行中（{self.maintenance_reason}），请勿重复操作。", "MAINTENANCE_ACTIVE")
        install_active = (
            self.model_manager.install_task is not None and not self.model_manager.install_task.done()
        )
        if self.model_manager.download.get("active") or install_active:
            raise AppError(409, "模型正在下载、安装或切换中，请完成或取消后再进行数据维护。", "MODEL_TASK_RUNNING")

        worker_paused = False
        self.maintenance_active = True
        self.maintenance_reason = reason
        self._emit("data.maintenance", {"active": True, "reason": reason})
        try:
            await self._wait_api_writes_idle(timeout=60.0)
            await self.worker.enter_maintenance(timeout=120.0)
            worker_paused = True
            if pause_model:
                await self.model_manager.stop_server(manual=False)
            yield
        finally:
            if worker_paused:
                self.worker.exit_maintenance()
            self.maintenance_active = False
            self.maintenance_reason = None
            self._emit("data.maintenance", {"active": False})

    # ---------- Storage info ----------

    def _dir_size(self, p: Path) -> int:
        total = 0
        if not p.exists():
            return 0
        for root, dirs, files in os.walk(p):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fname in files:
                try:
                    total += (Path(root) / fname).stat().st_size
                except OSError:
                    pass
        return total

    def storage_info(self) -> dict[str, Any]:
        root = self.paths.root
        pdf_size = self._dir_size(self.paths.pdf_dir)
        model_size = self._dir_size(self.paths.models_dir)
        backup_size = self._dir_size(self.paths.backups_dir)
        db_size = self.paths.db_file.stat().st_size if self.paths.db_file.exists() else 0
        disk = shutil.disk_usage(str(root))
        counts = self.db.query_one(
            "SELECT "
            "(SELECT COUNT(*) FROM documents) AS documents, "
            "(SELECT COUNT(*) FROM folders) AS folders, "
            "(SELECT COUNT(*) FROM sentences) AS sentences, "
            "(SELECT COUNT(*) FROM edit_history) AS edit_history"
        ) or {}
        return {
            "data_dir": str(root),
            "pdf_dir": str(self.paths.pdf_dir),
            "backup_dir": str(self.paths.backups_dir),
            "size_bytes": {
                "total": pdf_size + model_size + backup_size + db_size,
                "pdfs": pdf_size,
                "models": model_size,
                "backups": backup_size,
                "database": db_size,
            },
            "disk": {
                "total_bytes": disk.total,
                "free_bytes": disk.free,
                "used_percent": round((disk.used / max(1, disk.total)) * 100, 1),
            },
            "counts": {k: int(v or 0) for k, v in counts.items()},
            "locked_by_env": self.config.locked_by_env,
            "maintenance_active": self.maintenance_active,
            "maintenance_reason": self.maintenance_reason,
            "last_operation": self.last_operation,
            "health": self.db.integrity_check(),
        }

    def reveal_in_finder(self) -> None:
        if os.uname().sysname != "Darwin":
            raise AppError(400, "当前仅支持 macOS 的 Finder 打开操作。", "UNSUPPORTED_PLATFORM")
        import subprocess

        subprocess.run(["open", str(self.paths.root)], check=False, timeout=10)

    def clear_export_cache(self) -> dict[str, Any]:
        removed = 0
        freed = 0
        for cache_root in (self.paths.exports_dir, self.paths.root / "cache"):
            if not cache_root.exists():
                continue
            for p in cache_root.rglob("*"):
                if p.is_file() and not p.name.startswith("."):
                    try:
                        freed += p.stat().st_size
                        p.unlink()
                        removed += 1
                    except OSError:
                        pass
        return {"removed_files": removed, "freed_bytes": freed}

    # ---------- Backup creation ----------

    def _table_counts(self, conn_or_path) -> dict[str, int]:
        close = isinstance(conn_or_path, (str, Path))
        conn = sqlite3.connect(str(conn_or_path)) if close else conn_or_path
        try:
            return {
                table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in (
                    "folders", "documents", "pages", "paragraphs", "sentences",
                    "alignment_groups", "translation_tasks", "edit_history", "glossary_terms", "reading_sessions",
                    "figure_labels",
                )
            }
        finally:
            if close:
                conn.close()

    async def create_backup(self, prefix: str = "academic-translator-backup") -> dict[str, Any]:
        async with self._lock:
            async with self._maintenance("正在创建一致性数据备份"):
                return await asyncio.to_thread(self._create_backup_sync, prefix)

    def _create_backup_sync(self, prefix: str) -> dict[str, Any]:
        backups_dir = self.paths.backups_dir
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_prefix = "".join(c for c in prefix if c.isalnum() or c in "-_") or "backup"
        zip_name = f"{safe_prefix}-{stamp}-{new_id()[:6]}.zip"
        part_path = backups_dir / f"{zip_name}.part"
        final_path = backups_dir / zip_name
        work_dir = self.paths.root / f".backup-work-{new_id()[:8]}"
        work_dir.mkdir(parents=True, exist_ok=False)
        warnings: list[str] = []

        try:
            snapshot_db = work_dir / BACKUP_DB_NAME
            self.db.backup_to(snapshot_db)
            check = self.db.integrity_check(snapshot_db)
            if not check["ok"]:
                raise AppError(500, f"备份快照数据库完整性检查失败：{check['errors']}", "BACKUP_DB_INTEGRITY")

            conn = sqlite3.connect(str(snapshot_db))
            conn.row_factory = sqlite3.Row
            try:
                doc_files = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, file_path, original_filename, sha256 FROM documents"
                    ).fetchall()
                ]
                counts = self._table_counts(conn)
            finally:
                conn.close()

            pdfs_work = work_dir / "pdfs"
            pdfs_work.mkdir(parents=True, exist_ok=True)
            manifest_files: list[dict[str, Any]] = []
            seen_names: set[str] = set()

            for row in doc_files:
                fname = Path(row["file_path"]).name
                if fname in seen_names:
                    continue
                seen_names.add(fname)
                src = self.paths.pdf_dir / fname
                if not src.is_file():
                    raise AppError(
                        500,
                        f"无法创建备份：文献原始 PDF 缺失（{row['original_filename']}）。为保护数据已中止备份。",
                        "BACKUP_SOURCE_MISSING",
                    )
                dst = pdfs_work / fname
                size, digest = copy_with_hash(src, dst)
                if row["sha256"] and digest != row["sha256"]:
                    warnings.append(
                        f"文件 {row['original_filename']} 当前哈希与首次上传记录不同，已按当前内容备份并记录新哈希。"
                    )
                manifest_files.append({"path": f"pdfs/{fname}", "size": size, "sha256": digest})

            work_size = sum(p.stat().st_size for p in work_dir.rglob("*") if p.is_file())
            free = shutil.disk_usage(str(backups_dir)).free
            if free < work_size * 1.1 + 100 * 1024 * 1024:
                raise AppError(507, "磁盘剩余空间不足以写入备份压缩包。", "DISK_FULL")

            manifest = {
                "format_version": BACKUP_FORMAT_VERSION,
                "app_version": APP_VERSION,
                "schema_version": SCHEMA_VERSION,
                "created_at": utc_now(),
                "db_file": BACKUP_DB_NAME,
                "db_size": snapshot_db.stat().st_size,
                "db_sha256": sha256_file(snapshot_db),
                "files": manifest_files,
                "counts": counts,
                "warnings": warnings,
                "notes": "包含原始 PDF、全部译文、人工修改历史、术语表与设置；不含可随时重新下载的模型权重。",
            }
            manifest_path = work_dir / "manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

            with zipfile.ZipFile(part_path, "w", allowZip64=True) as zf:
                zf.write(manifest_path, "manifest.json", compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
                zf.write(snapshot_db, BACKUP_DB_NAME, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
                for item in manifest_files:
                    rel = item["path"]
                    zf.write(work_dir / rel, rel, compress_type=zipfile.ZIP_STORED)

            with zipfile.ZipFile(part_path, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise AppError(500, f"备份压缩包 CRC 校验失败：{bad}", "BACKUP_CORRUPT")

            os.replace(part_path, final_path)
            result = {
                "filename": zip_name,
                "path": str(final_path),
                "size_bytes": final_path.stat().st_size,
                "sha256": sha256_file(final_path),
                "created_at": manifest["created_at"],
                "document_count": counts.get("documents", 0),
                "sentence_count": counts.get("sentences", 0),
                "warnings": warnings,
            }
            self._prune_old_pre_backups(keep=5)
            self._emit("data.backup_created", result)
            return result
        finally:
            part_path.unlink(missing_ok=True)
            shutil.rmtree(work_dir, ignore_errors=True)

    def _prune_old_pre_backups(self, keep: int = 5) -> None:
        pres = sorted(
            self.paths.backups_dir.glob("pre-restore-*.zip"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in pres[keep:]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def list_backups(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not self.paths.backups_dir.exists():
            return items
        for p in self.paths.backups_dir.glob("*.zip"):
            info: dict[str, Any] = {
                "filename": p.name,
                "size_bytes": p.stat().st_size,
                "modified_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(p.stat().st_mtime)),
                "is_pre_restore": p.name.startswith("pre-restore-"),
            }
            try:
                with zipfile.ZipFile(p, "r") as zf:
                    m = json.loads(zf.read("manifest.json").decode("utf-8"))
                info["created_at"] = m.get("created_at")
                info["document_count"] = (m.get("counts") or {}).get("documents")
                info["sentence_count"] = (m.get("counts") or {}).get("sentences")
                info["has_manifest"] = True
            except Exception:
                info["has_manifest"] = False
            items.append(info)
        items.sort(key=lambda x: x["filename"], reverse=True)
        return items

    def resolve_backup_file(self, filename: str) -> Path:
        safe = Path(filename or "").name
        if safe != filename or not safe.endswith(".zip") or safe.startswith("."):
            raise AppError(400, "备份文件名不合法。", "INVALID_BACKUP_FILENAME")
        p = (self.paths.backups_dir / safe).resolve()
        if self.paths.backups_dir.resolve() not in p.parents or not p.is_file():
            raise AppError(404, "备份文件不存在。", "BACKUP_NOT_FOUND")
        return p

    # ---------- Backup verification ----------

    def _verify_and_extract_zip(self, zip_path: Path, dest_dir: Path) -> dict[str, Any]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        try:
            zf = zipfile.ZipFile(zip_path, "r")
        except zipfile.BadZipFile as exc:
            raise AppError(422, "备份文件不是有效的 ZIP 压缩包或已损坏。", "BACKUP_CORRUPT") from exc

        with zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > MAX_BACKUP_ENTRIES:
                raise AppError(422, "备份压缩包内文件数量异常过多，已拒绝解压。", "BACKUP_UNSAFE")
            total_uncompressed = sum(i.file_size for i in infos)
            total_compressed = max(1, sum(i.compress_size for i in infos))
            free = shutil.disk_usage(str(dest_dir)).free
            if total_uncompressed > free * 0.8:
                raise AppError(
                    507,
                    f"磁盘剩余空间不足：解压校验备份需要约 {round(total_uncompressed / 1024**3, 2)} GB 可用空间。",
                    "DISK_FULL",
                )
            if total_uncompressed > 2 * 1024**3 and total_uncompressed / total_compressed > 200:
                raise AppError(422, "备份压缩包压缩比异常，疑似压缩炸弹，已拒绝。", "BACKUP_UNSAFE")

            for i in infos:
                if not safe_zip_member_name(i.filename):
                    raise AppError(422, f"备份压缩包含不安全的文件路径：{i.filename[:80]}", "BACKUP_UNSAFE")
                mode = (i.external_attr >> 16) & 0xFFFF
                if mode and stat.S_ISLNK(mode):
                    raise AppError(422, "备份压缩包含符号链接，已拒绝解压以保护系统安全。", "BACKUP_UNSAFE")

            names = {i.filename for i in infos}
            if "manifest.json" not in names or BACKUP_DB_NAME not in names:
                raise AppError(422, "这不是 Academic Translator 的有效备份（缺少清单或数据库文件）。", "BACKUP_INVALID")
            if zf.getinfo("manifest.json").file_size > MAX_MANIFEST_BYTES:
                raise AppError(422, "备份清单文件过大，格式异常。", "BACKUP_UNSAFE")

            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise AppError(422, "备份清单 JSON 损坏，无法解析。", "BACKUP_CORRUPT") from exc

            if manifest.get("format_version") != BACKUP_FORMAT_VERSION or manifest.get("db_file") != BACKUP_DB_NAME:
                raise AppError(422, "备份格式版本不受支持或清单结构不完整。", "BACKUP_VERSION_UNSUPPORTED")
            listed_files = manifest.get("files")
            if not isinstance(listed_files, list):
                raise AppError(422, "备份清单缺少文件列表。", "BACKUP_CORRUPT")

            db_dst = dest_dir / BACKUP_DB_NAME
            with zf.open(BACKUP_DB_NAME, "r") as src, open(db_dst, "wb") as out:
                shutil.copyfileobj(src, out, length=4 * 1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            if sha256_file(db_dst) != manifest.get("db_sha256"):
                raise AppError(422, "备份中的数据库文件哈希与清单不符，备份可能已损坏。", "BACKUP_CORRUPT")

            seen_paths: set[str] = set()
            for item in listed_files:
                rel = str(item.get("path") or "")
                if not safe_zip_member_name(rel) or not rel.startswith("pdfs/"):
                    raise AppError(422, f"备份清单包含非法文件路径：{rel[:80]}", "BACKUP_UNSAFE")
                if rel not in names:
                    raise AppError(422, f"备份压缩包缺少清单中的文件：{rel}", "BACKUP_CORRUPT")
                seen_paths.add(rel)
                dst = dest_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                size = 0
                with zf.open(rel, "r") as src, open(dst, "wb") as out:
                    while True:
                        chunk = src.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        h.update(chunk)
                        size += len(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if size != item.get("size") or h.hexdigest() != item.get("sha256"):
                    raise AppError(422, f"备份文件完整性校验失败（SHA-256 不匹配）：{Path(rel).name}", "BACKUP_CORRUPT")

            check = self.db.integrity_check(db_dst)
            if not check["ok"]:
                raise AppError(422, f"备份中的数据库完整性检查未通过：{check['errors']}", "BACKUP_DB_CORRUPT")

            conn = sqlite3.connect(str(db_dst))
            try:
                db_pdfs = conn.execute("SELECT file_path FROM documents").fetchall()
            finally:
                conn.close()
            for (file_path,) in db_pdfs:
                rel = f"pdfs/{Path(file_path).name}"
                if rel not in seen_paths or not (dest_dir / rel).is_file():
                    raise AppError(
                        422,
                        "备份缺少数据库所引用的原始 PDF 文件，为保护文献完整性已拒绝恢复。",
                        "BACKUP_INCOMPLETE",
                    )

            conn = sqlite3.connect(str(db_dst))
            try:
                conn.execute("PRAGMA journal_mode = DELETE")
                conn.commit()
            finally:
                conn.close()
            (dest_dir / f"{BACKUP_DB_NAME}-wal").unlink(missing_ok=True)
            (dest_dir / f"{BACKUP_DB_NAME}-shm").unlink(missing_ok=True)

            actual_counts = self._table_counts(db_dst)
            expected_counts = manifest.get("counts") or {}
            for table in ("documents", "folders", "sentences"):
                if table in expected_counts and actual_counts.get(table) != expected_counts[table]:
                    raise AppError(
                        422,
                        f"备份数据表 {table} 记录数（{actual_counts.get(table)}）与清单（{expected_counts[table]}）不一致。",
                        "BACKUP_COUNT_MISMATCH",
                    )
            manifest["verified_counts"] = actual_counts
            return manifest

    async def _materialize_backup_source(self, filename: str | None, upload_file) -> tuple[Path, bool]:
        if filename:
            return self.resolve_backup_file(filename), False
        if upload_file is None:
            raise AppError(400, "请指定已有备份文件或上传备份压缩包。", "BACKUP_SOURCE_REQUIRED")
        uploads_dir = self.paths.root / ".backup-uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        tmp = uploads_dir / f"upload-{new_id()}.zip.part"
        free = shutil.disk_usage(str(uploads_dir)).free
        written = 0
        try:
            with open(tmp, "wb") as f:
                while True:
                    chunk = await upload_file.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    written += len(chunk)
                    if written > 20 * 1024**3:
                        raise AppError(413, "上传的备份文件超过 20 GB 上限。", "BACKUP_TOO_LARGE")
                    if written > free * 0.85:
                        raise AppError(507, "磁盘剩余空间不足，无法接收备份文件。", "DISK_FULL")
                f.flush()
                os.fsync(f.fileno())
            final = uploads_dir / f"upload-{new_id()}.zip"
            os.replace(tmp, final)
            return final, True
        finally:
            tmp.unlink(missing_ok=True)
            await upload_file.close()

    async def verify_backup(self, filename: str | None = None, upload_file=None) -> dict[str, Any]:
        zip_path, is_temp = await self._materialize_backup_source(filename, upload_file)
        work_dir = self.paths.root / f".verify-work-{new_id()[:8]}"
        try:
            manifest = await asyncio.to_thread(self._verify_and_extract_zip, zip_path, work_dir)
            return {
                "ok": True,
                "filename": zip_path.name,
                "created_at": manifest.get("created_at"),
                "counts": manifest.get("verified_counts"),
                "file_count": len(manifest.get("files") or []),
                "warnings": manifest.get("warnings") or [],
            }
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            if is_temp:
                zip_path.unlink(missing_ok=True)

    # ---------- Restore with verified rollback ----------

    async def restore_backup(
        self, filename: str | None = None, upload_file=None, restore_settings: bool = True
    ) -> dict[str, Any]:
        zip_path, is_temp_zip = await self._materialize_backup_source(filename, upload_file)
        async with self._lock:
            old_root = self.paths.root
            staging_dir = old_root / f".restore-staging-{new_id()[:8]}"
            rollback_dir = old_root / f".restore-rollback-{new_id()[:8]}"
            try:
                async with self._maintenance("正在恢复数据备份", pause_model=True):
                    # 1. Verify and extract backup completely BEFORE touching live data.
                    manifest = await asyncio.to_thread(self._verify_and_extract_zip, zip_path, staging_dir)

                    # 2. Snapshot current live data into a safety backup zip (kept after restore).
                    safety_backup = await asyncio.to_thread(self._create_backup_sync, "pre-restore")

                    # 3. Prepare new DB and PDFs under temporary names on the same volume.
                    new_db_file = old_root / f".new-db-{new_id()[:8]}.sqlite"
                    new_pdfs_dir = old_root / f".new-pdfs-{new_id()[:8]}"
                    os.replace(staging_dir / BACKUP_DB_NAME, new_db_file)
                    if (staging_dir / "pdfs").exists():
                        (staging_dir / "pdfs").rename(new_pdfs_dir)
                    else:
                        new_pdfs_dir.mkdir(parents=True)

                    rollback_dir.mkdir(parents=True, exist_ok=True)
                    moved_old_dbs: list[str] = []
                    moved_old_pdfs = False
                    placed_new_db = False
                    placed_new_pdfs = False
                    try:
                        for suffix in ("", "-wal", "-shm"):
                            src = Path(str(self.paths.db_file) + suffix)
                            if src.exists():
                                src.replace(rollback_dir / src.name)
                                moved_old_dbs.append(suffix)
                        if self.paths.pdf_dir.exists():
                            self.paths.pdf_dir.rename(rollback_dir / "pdfs")
                            moved_old_pdfs = True

                        new_db_file.replace(self.paths.db_file)
                        placed_new_db = True
                        new_pdfs_dir.rename(self.paths.pdf_dir)
                        placed_new_pdfs = True

                        live_check = self.db.integrity_check(self.paths.db_file)
                        if not live_check["ok"]:
                            raise RuntimeError(f"restored DB integrity failed: {live_check['errors']}")
                        self.db.init_schema()
                        raw_conn = sqlite3.connect(str(self.paths.db_file), timeout=30.0)
                        try:
                            raw_conn.execute("PRAGMA journal_mode = WAL")
                            raw_conn.execute("SELECT COUNT(*) FROM documents").fetchone()
                        finally:
                            raw_conn.close()
                        expected_docs = (manifest.get("verified_counts") or {}).get("documents")
                        live_docs = self.db.query_one("SELECT COUNT(*) AS c FROM documents")["c"]
                        if expected_docs is not None and live_docs != expected_docs:
                            raise RuntimeError(f"document count mismatch: {live_docs} != {expected_docs}")
                    except Exception as exc:
                        # Precise rollback: remove only files we placed, restore only files we moved.
                        try:
                            for suffix in ("", "-wal", "-shm"):
                                stray = Path(str(self.paths.db_file) + suffix)
                                if suffix == "" and not placed_new_db:
                                    continue
                                stray.unlink(missing_ok=True)
                            if placed_new_pdfs and self.paths.pdf_dir.exists():
                                shutil.rmtree(self.paths.pdf_dir)
                            for suffix in moved_old_dbs:
                                backup_file = rollback_dir / Path(str(self.paths.db_file) + suffix).name
                                if backup_file.exists():
                                    backup_file.replace(self.paths.root / backup_file.name)
                            if moved_old_pdfs:
                                rb_pdfs = rollback_dir / "pdfs"
                                if rb_pdfs.exists():
                                    rb_pdfs.rename(self.paths.pdf_dir)
                        except Exception as rb_exc:
                            raise AppError(
                                500,
                                f"恢复失败且自动回滚异常：{rb_exc}。安全备份在 {safety_backup['path']}。",
                                "RESTORE_ROLLBACK_FAILED",
                            ) from rb_exc
                        raise AppError(
                            500,
                            f"恢复过程中出现异常，已自动回滚到原数据，原数据完好无损。详情：{str(exc)[:120]}",
                            "RESTORE_ROLLED_BACK",
                        ) from exc

                    shutil.rmtree(rollback_dir, ignore_errors=True)
                    shutil.rmtree(staging_dir, ignore_errors=True)
                    self.worker.recover_interrupted_state()

                    self.last_operation = {
                        "type": "restore",
                        "ok": True,
                        "at": utc_now(),
                        "safety_backup": safety_backup["filename"],
                        "restored_counts": manifest.get("verified_counts"),
                    }
                    result = {
                        "restored": True,
                        "message": "备份已成功恢复，所有文献、译文和人工修改已还原。",
                        "safety_backup": safety_backup,
                        "counts": manifest.get("verified_counts"),
                    }
                    self._emit("data.restored", result)
                    self._emit("library.changed", {"reason": "restored"})
                    return result
            finally:
                for pattern in (".new-db-*.sqlite", ".new-pdfs-*"):
                    for p in old_root.glob(pattern):
                        try:
                            if p.is_dir():
                                shutil.rmtree(p, ignore_errors=True)
                            else:
                                p.unlink(missing_ok=True)
                        except OSError:
                            pass
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                if rollback_dir.exists() and rollback_dir.is_dir():
                    # Only remove rollback leftovers when empty (never delete unsafely).
                    try:
                        rollback_dir.rmdir()
                    except OSError:
                        pass
                if is_temp_zip:
                    zip_path.unlink(missing_ok=True)
                    try:
                        parent = zip_path.parent
                        if parent.exists() and not any(parent.iterdir()):
                            parent.rmdir()
                    except OSError:
                        pass

    # ---------- Data directory migration ----------

    def _expected_row_counts(self) -> dict[str, int]:
        with self.db.connect(write=False) as conn:
            return self._table_counts(conn)

    def _validate_migration_target(self, raw_target: str) -> Path:
        if not raw_target or not raw_target.strip():
            raise AppError(400, "请输入目标数据目录路径。", "EMPTY_TARGET_PATH")
        p = Path(raw_target.strip()).expanduser()
        if not p.is_absolute():
            raise AppError(400, "目标路径必须是绝对路径（例如 /Users/你的用户名/Documents/ATData）。", "TARGET_NOT_ABSOLUTE")
        target = p.resolve(strict=False)
        current = self.paths.root.resolve()

        if target == Path("/") or target == Path.home().resolve():
            raise AppError(400, "不能将用户主目录或磁盘根目录直接作为数据目录，请指定一个专用文件夹。", "TARGET_UNSAFE")
        if target == current:
            raise AppError(400, "目标目录与当前数据目录相同，无需迁移。", "TARGET_SAME_AS_CURRENT")
        if target in current.parents or current in target.parents:
            raise AppError(400, "目标目录不能与当前数据目录互相包含（嵌套），否则会导致递归复制。", "TARGET_NESTED")

        if target.exists():
            if not target.is_dir():
                raise AppError(400, "目标路径已存在且是一个文件，请换一个目录路径。", "TARGET_IS_FILE")
            try:
                entries = list(target.iterdir())
            except OSError as exc:
                raise AppError(403, f"无法读取目标目录：{exc}", "TARGET_NOT_WRITABLE") from exc
            if entries:
                raise AppError(400, "目标目录非空。为避免覆盖已有文件，请选择一个空文件夹或尚不存在的新目录。", "TARGET_NOT_EMPTY")

        ancestor = target.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        try:
            test_file = ancestor / f".at-write-test-{new_id()[:6]}"
            with open(test_file, "w") as f:
                f.write("ok")
            test_file.unlink()
        except OSError as exc:
            raise AppError(403, f"目标目录所在位置不可写：{exc}", "TARGET_NOT_WRITABLE") from exc
        return target

    async def migrate_data_directory(self, target_raw: str, include_models: bool = True, trash_old: bool = False) -> dict[str, Any]:
        target = self._validate_migration_target(target_raw)
        if not self.allow_pointer_switch:
            raise AppError(
                400,
                "当前数据目录由环境变量 ACADEMIC_TRANSLATOR_DATA_DIR 锁定。请先移除该环境变量再执行迁移，以免重启后回到旧位置。",
                "DATA_DIR_LOCKED_BY_ENV",
            )

        async with self._lock:
            old_paths = self.paths
            old_root = old_paths.root
            staging = target.parent / f".{target.name}.at-migrating-{new_id()[:8]}"
            pointer_existed = self.pointer_path.exists()
            old_pointer_bytes = self.pointer_path.read_bytes() if pointer_existed else None
            switch_completed = False
            pointer_written = False

            try:
                async with self._maintenance(f"正在迁移数据目录到 {target}", pause_model=True):
                    pre_counts = self._expected_row_counts()
                    result = await asyncio.to_thread(
                        self._migrate_copy_and_verify_sync, target, staging, include_models, pre_counts
                    )

                    # Switch step 1: persist location pointer atomically.
                    self._write_pointer_atomic(target, old_root)
                    pointer_written = True

                    # Switch step 2: switch live runtime pointers and DB handle.
                    new_paths = AppPaths(target)
                    try:
                        self.db.path = new_paths.db_file
                        self.db.init_schema()
                        self._rebind_all(new_paths)
                        post_counts = self._expected_row_counts()
                        if post_counts != pre_counts:
                            raise RuntimeError(f"切换后记录数不一致：{post_counts} != {pre_counts}")
                        health = self.db.integrity_check(new_paths.db_file)
                        if not health["ok"]:
                            raise RuntimeError(f"新位置数据库健康检查失败：{health['errors']}")
                    except Exception as exc:
                        # Roll back pointer and in-memory bindings; old files were never moved or modified.
                        self._restore_pointer_bytes(pointer_existed, old_pointer_bytes)
                        pointer_written = False
                        self.db.path = old_paths.db_file
                        self._rebind_all(old_paths)
                        raise AppError(
                            500,
                            f"切换数据位置时出现异常，已自动切回原位置，原数据完整未动。详情：{str(exc)[:120]}",
                            "MIGRATION_SWITCH_ROLLED_BACK",
                        ) from exc

                    switch_completed = True
                    self.last_operation = {
                        "type": "migrate",
                        "ok": True,
                        "at": utc_now(),
                        "previous_data_dir": str(old_root),
                        "new_data_dir": str(target),
                        "counts": pre_counts,
                    }
                    result_out = {
                        "migrated": True,
                        "previous_data_dir": str(old_root),
                        "new_data_dir": str(target),
                        "include_models": include_models,
                        "old_location_preserved": True,
                        "old_moved_to_trash": False,
                        "trash_path": None,
                        "counts": pre_counts,
                        "message": (
                            f"数据已成功迁移并切换至 {target}。原位置的完整副本仍保留在 {old_root}，"
                            "请确认使用无误后再自行删除旧副本（或在迁移时勾选“移入废纸篓”）。"
                        ),
                    }
            finally:
                if not switch_completed:
                    if staging.exists():
                        shutil.rmtree(staging, ignore_errors=True)
                    if target.exists() and (target / "migration_manifest.json").exists():
                        shutil.rmtree(target, ignore_errors=True)
                    if self.paths.root.resolve() != old_root.resolve():
                        self.db.path = old_paths.db_file
                        self._rebind_all(old_paths)
                    if pointer_written or self.pointer_path.exists() != pointer_existed:
                        self._restore_pointer_bytes(pointer_existed, old_pointer_bytes)

            # Past this point switch_completed is True and model/runtime are resumed on the NEW paths.
            if trash_old:
                try:
                    trash_dest = await asyncio.to_thread(self._move_old_root_to_trash, old_root, target)
                    result_out["old_moved_to_trash"] = True
                    result_out["old_location_preserved"] = False
                    result_out["trash_path"] = str(trash_dest)
                    result_out["message"] = (
                        f"数据已成功迁移并切换至 {target}。原位置副本已移入 macOS 废纸篓（可恢复，清倒废纸篓后释放空间）：{trash_dest}"
                    )
                except Exception as exc:
                    result_out["message"] += f"（自动移入废纸篓未完成，原副本仍完整保留在原位置：{str(exc)[:100]}）"
                self.last_operation["old_moved_to_trash"] = result_out["old_moved_to_trash"]

            self._emit("data.migrated", result_out)
            self._emit("library.changed", {"reason": "migrated"})
            return result_out

    def _move_old_root_to_trash(self, old_root: Path, target: Path) -> Path:
        """Move the verified old data directory atomically into macOS Trash (recoverable, never rm -rf)."""
        old_res = old_root.resolve()
        tgt_res = target.resolve()
        home_res = Path.home().resolve()
        if old_res == tgt_res or old_res in tgt_res.parents:
            raise AppError(400, "旧数据目录与新数据目录相同或包含新数据目录，禁止移入废纸篓。", "TRASH_UNSAFE_PATH")
        if old_res in (Path("/").resolve(), home_res, Path("/Users").resolve(), home_res / "Library"):
            raise AppError(400, "拒绝将系统级目录移入废纸篓。", "TRASH_FORBIDDEN_PATH")
        # Hard guarantee: live database handle must already be on the new directory before moving old files.
        if self.paths.root.resolve() != tgt_res or Path(self.db.path).resolve().parent != tgt_res:
            raise AppError(409, "运行时数据库尚未确认切换至新目录，拒绝移动旧目录。", "TRASH_SWITCH_NOT_CONFIRMED")
        if not old_res.is_dir():
            raise FileNotFoundError(f"旧数据目录不存在：{old_res}")

        trash = _macos_trash_dir()
        trash.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = trash / f"AcademicTranslator-{old_res.name}-备份-{stamp}"
        counter = 1
        while dest.exists():
            counter += 1
            dest = trash / f"AcademicTranslator-{old_res.name}-备份-{stamp}-{counter}"
        try:
            os.rename(str(old_res), str(dest))
        except OSError:
            shutil.move(str(old_res), str(dest))
        return dest

    def _migrate_copy_and_verify_sync(
        self, target: Path, staging: Path, include_models: bool, pre_counts: dict[str, int]
    ) -> dict[str, Any]:
        old_paths = self.paths
        target.parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(str(target.parent)).free
        staging.mkdir(parents=True, exist_ok=False)

        try:
            # 1. Consistent SQLite snapshot into staging.
            db_copy = staging / BACKUP_DB_NAME
            self.db.backup_to(db_copy)

            pdf_files = sorted(p for p in old_paths.pdf_dir.glob("*.pdf") if p.is_file())
            model_files: list[Path] = []
            if include_models:
                model_files = [p for p in sorted(old_paths.models_dir.glob("*.gguf")) if p.is_file()]
                # Include active model even when reused from bundled fallback outside models_dir.
                active_m = self.model_manager.active_model_path()
                if (
                    active_m is not None
                    and active_m.is_file()
                    and active_m.suffix == ".gguf"
                    and all(active_m.resolve() != p.resolve() for p in model_files)
                    and active_m.name not in {p.name for p in model_files}
                ):
                    model_files.append(active_m)
            backup_files = sorted(p for p in old_paths.backups_dir.glob("*.zip") if p.is_file())
            runtime_dir_src = old_paths.runtime_dir / "llama.cpp"
            runtime_files = (
                sorted(p for p in runtime_dir_src.rglob("*") if p.is_file() and not p.is_symlink())
                if runtime_dir_src.exists()
                else []
            )
            est_total = (
                db_copy.stat().st_size
                + sum(p.stat().st_size for p in pdf_files + model_files + backup_files)
                + sum(p.stat().st_size for p in runtime_files)
            )
            if free < est_total * 1.15 + 300 * 1024 * 1024:
                raise AppError(
                    507,
                    f"目标位置磁盘空间不足：需要至少约 {round(est_total / 1024**3, 2)} GB 可用空间。",
                    "MIGRATION_DISK_FULL",
                )

            files_manifest: list[dict[str, Any]] = []
            (staging / "pdfs").mkdir(parents=True, exist_ok=True)
            for src in pdf_files:
                dst = staging / "pdfs" / src.name
                size, digest = copy_with_hash(src, dst)
                files_manifest.append({"path": f"pdfs/{src.name}", "size": size, "sha256": digest})

            if include_models:
                for src in model_files:
                    dst = staging / "models" / src.name
                    size, digest = copy_with_hash(src, dst)
                    files_manifest.append({"path": f"models/{src.name}", "size": size, "sha256": digest})

            if backup_files:
                (staging / "backups").mkdir(parents=True, exist_ok=True)
                for src in backup_files:
                    dst = staging / "backups" / src.name
                    size, digest = copy_with_hash(src, dst)
                    files_manifest.append({"path": f"backups/{src.name}", "size": size, "sha256": digest})

            if runtime_dir_src.exists():
                runtime_dst = staging / "runtime" / "llama.cpp"
                shutil.copytree(runtime_dir_src, runtime_dst, symlinks=True)
                for src in runtime_files:
                    rel = src.relative_to(old_paths.root)
                    st_file = staging / rel
                    if st_file.is_file():
                        files_manifest.append(
                            {
                                "path": str(rel).replace(os.sep, "/"),
                                "size": st_file.stat().st_size,
                                "sha256": sha256_file(st_file),
                            }
                        )

            # 2. Verify staging DB integrity, FK, counts and PDF presence.
            db_check = self.db.integrity_check(db_copy)
            if not db_check["ok"]:
                raise AppError(500, f"迁移暂存数据库完整性检查失败：{db_check['errors']}", "MIGRATION_DB_CORRUPT")
            staging_counts = self._table_counts(db_copy)
            for table, expected in pre_counts.items():
                if staging_counts.get(table) != expected:
                    raise AppError(
                        500,
                        f"迁移完整性检查失败：表 {table} 记录数为 {staging_counts.get(table)}，预期 {expected}。原位置数据未受影响。",
                        "MIGRATION_COUNT_MISMATCH",
                    )

            conn = sqlite3.connect(str(db_copy))
            try:
                db_files = [r[0] for r in conn.execute("SELECT file_path FROM documents").fetchall()]
            finally:
                conn.close()
            manifest_pdf_set = {m["path"] for m in files_manifest if m["path"].startswith("pdfs/")}
            for fp in db_files:
                rel = f"pdfs/{Path(fp).name}"
                if rel not in manifest_pdf_set or not (staging / rel).is_file():
                    raise AppError(500, f"迁移校验失败：数据库引用的 PDF 未成功复制（{Path(fp).name}）。", "MIGRATION_MISSING_PDF")

            manifest = {
                "copy_id": new_id(),
                "created_at": utc_now(),
                "counts": staging_counts,
                "files": files_manifest,
                "include_models": include_models,
            }
            (staging / "migration_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            # Re-hash staged files from disk independently of copy-time hash.
            for item in files_manifest:
                p = staging / item["path"]
                if not p.is_file() or p.stat().st_size != item["size"] or sha256_file(p) != item["sha256"]:
                    raise AppError(500, f"迁移磁盘写入校验失败：{item['path']} 哈希不一致。已中止，原位置不受影响。", "MIGRATION_HASH_MISMATCH")

            # 3. Atomic rename of verified staging directory into target on same filesystem.
            if target.exists() and (not target.is_dir() or any(target.iterdir())):
                raise AppError(409, "目标目录在迁移过程中被写入了其他文件，已中止且保留原位置。", "TARGET_CHANGED")
            os.replace(staging, target)

            # 4. Final verification at ACTUAL destination before pointer switch.
            dest_db = target / BACKUP_DB_NAME
            dest_check = self.db.integrity_check(dest_db)
            if not dest_check["ok"]:
                raise AppError(500, "目标位置数据库落盘复检失败，已中止切换，原位置不变。", "MIGRATION_DEST_CORRUPT")
            if self._table_counts(dest_db) != pre_counts:
                raise AppError(500, "目标位置数据库记录数复检不一致，已中止切换，原位置不变。", "MIGRATION_DEST_COUNT_MISMATCH")
            for item in files_manifest:
                if item["path"].startswith(("pdfs/", "backups/")):
                    p = target / item["path"]
                    if not p.is_file() or p.stat().st_size != item["size"]:
                        raise AppError(500, "目标位置文件落盘复检失败，已中止切换。", "MIGRATION_DEST_FILE_MISMATCH")

            return {"copy_id": manifest["copy_id"], "verified_files": len(files_manifest), "total_bytes": est_total}
        except Exception:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise

    def _write_pointer_atomic(self, target: Path, previous_root: Path) -> None:
        self.pointer_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "data_dir": str(target.resolve()),
            "previous_data_dir": str(previous_root.resolve()),
            "migrated_at": utc_now(),
            "app_version": APP_VERSION,
        }
        tmp = self.pointer_path.with_name(self.pointer_path.name + f".{new_id()[:8]}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.pointer_path)

    def _restore_pointer_bytes(self, existed: bool, content: bytes | None) -> None:
        if existed and content is not None:
            tmp = self.pointer_path.with_name(self.pointer_path.name + ".rollback.tmp")
            with open(tmp, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.pointer_path)
        elif not existed and self.pointer_path.exists():
            self.pointer_path.unlink(missing_ok=True)
