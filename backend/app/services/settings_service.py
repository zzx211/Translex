from __future__ import annotations

import copy
import os
from typing import Any

from ..db import Database
from ..utils import AppError, json_dumps, json_loads, utc_now

import psutil
DEFAULT_THREADS = max(2, min(8, psutil.cpu_count(logical=False) or (os.cpu_count() or 4)))

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "model": {
        "provider": "ct2_nmt",
        "nmt_beam_size": 2,
        "nmt_threads": DEFAULT_THREADS,
        "nmt_auto_download": True,
        "model_key": "plamo-3-translate-0.8b-q4",
        "custom_model_path": "",
        "binary_path": "",
        "context_size": 4096,
        "threads": DEFAULT_THREADS,
        "temperature": 0.7,
        "top_p": 0.6,
        "top_k": 20,
        "repetition_penalty": 1.05,
        "ollama_url": "http://127.0.0.1:11434",
        "ollama_model": "qwen2.5:1.5b",
        "external_base_url": "",
        "external_model": "Hy-MT3-7B-Q4_K_M",
        "external_api_key": "",
        "external_api_key_clear": False,
        "auto_start": True,
        "auto_resume_on_recovery": True,
        "batch_sentences": 5,
        "batch_max_chars": 1000,
        "min_free_memory_mb": 650,
        "max_concurrency": 1,
        "verified_model_key": "",
        "verified_at": "",
    },
    "translation": {
        "style": "academic",
        "preserve_references": True,
        "ocr_enabled_nmt": False,
        "ocr_enabled_llama": False,
        "ocr_enabled_api": False,
        "target_language": "zh-CN",
        "source_language": "en",
    },
    "reading": {
        "theme": "system",
        "font_size": 16,
        "line_height": 1.8,
        "font_family": "system",
        "sync_scroll": True,
        "highlight_active": True,
        "show_page_markers": True,
    },
    "app": {
        "onboarding_completed": False,
    },
}

ALLOWED_TOP_LEVEL = {"model", "translation", "reading"}


class SettingsService:
    def __init__(self, db: Database):
        self.db = db
        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            for group, values in DEFAULT_SETTINGS.items():
                row = conn.execute(
                    "SELECT value_json FROM app_settings WHERE key = ?", (group,)
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                        (group, json_dumps(values), now),
                    )
                    continue
                stored = json_loads(row["value_json"], {}) or {}
                stored_orig = copy.deepcopy(stored)
                if group == "translation":
                    stored.pop("auto_extract_terms", None)
                merged = self._deep_merge(copy.deepcopy(values), stored)
                if merged != stored_orig:
                    conn.execute(
                        "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE key = ?",
                        (json_dumps(merged), now, group),
                    )

    @staticmethod
    def _deep_merge(base: dict, override: dict) -> dict:
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                base[key] = SettingsService._deep_merge(base[key], value)
            else:
                base[key] = value
        return base

    def get_group(self, group: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT value_json FROM app_settings WHERE key = ?", (group,))
        stored = json_loads(row["value_json"], {}) if row else {}
        defaults = copy.deepcopy(DEFAULT_SETTINGS.get(group, {}))
        merged = self._deep_merge(defaults, stored or {})
        if group in ("model", "translation", "reading"):
            merged = {k: merged[k] for k in defaults if k in merged}
        return merged

    def get_public(self) -> dict[str, Any]:
        out = {group: self.get_group(group) for group in ("model", "translation", "reading")}
        # Never expose plaintext third-party API key to the browser; expose only whether one is saved.
        m = copy.deepcopy(out["model"])
        key_val = str(m.get("external_api_key") or "")
        m["external_api_key"] = ""
        m["external_api_key_set"] = bool(key_val)
        m["external_api_key_clear"] = False
        out["model"] = m
        return out

    def get_app_flag(self, key: str, default: Any = None) -> Any:
        return self.get_group("app").get(key, default)

    def set_app_flag(self, key: str, value: Any) -> None:
        app = self.get_group("app")
        app[key] = value
        self._save_group("app", app)

    def _save_group(self, group: str, value: dict[str, Any]) -> None:
        with self.db.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (group, json_dumps(value), utc_now()),
            )

    def update_public(self, patch: dict[str, Any]) -> dict[str, Any]:
        unknown = set(patch) - ALLOWED_TOP_LEVEL
        if unknown:
            raise AppError(400, f"不支持的设置分类: {', '.join(sorted(unknown))}", "INVALID_SETTINGS_GROUP")
        for group, values in patch.items():
            if not isinstance(values, dict):
                raise AppError(400, f"设置分类 {group} 必须是对象。", "INVALID_SETTINGS")
            current = self.get_group(group)
            for k, v in values.items():
                if group == "model" and k in ("external_api_key", "external_api_key_set", "external_api_key_clear"):
                    continue  # handled securely below
                if k in DEFAULT_SETTINGS[group]:
                    current[k] = v
            if group == "model":
                if values.get("external_api_key_clear") is True:
                    current["external_api_key"] = ""
                elif isinstance(values.get("external_api_key"), str) and values["external_api_key"].strip():
                    key_s = values["external_api_key"].strip()
                    if any(ch in key_s for ch in ("\r", "\n")):
                        raise AppError(400, "API Key 不能包含换行符。", "INVALID_SETTING_VALUE")
                    current["external_api_key"] = key_s
                current["external_api_key_clear"] = False
            self._validate_group(group, current)
            self._save_group(group, current)
        return self.get_public()

    def save_model_field(self, key: str, value: Any) -> None:
        current = self.get_group("model")
        current[key] = value
        self._save_group("model", current)

    @staticmethod
    def _validate_group(group: str, cfg: dict[str, Any]) -> None:
        if group == "model":
            if cfg["provider"] not in ("llama_cpp", "ollama", "external_api", "ct2_nmt"):
                raise AppError(400, "模型提供方只能是本地机翻（CTranslate2）、内置 llama.cpp、本地 Ollama 或第三方 API。", "INVALID_PROVIDER")
            if cfg.get("nmt_beam_size") not in (1, 2, 4) or isinstance(cfg.get("nmt_beam_size"), bool):
                raise AppError(400, "nmt_beam_size 只能是 1（快速）、2（均衡）或 4（高质量）。", "INVALID_SETTING_VALUE")
            if not isinstance(cfg.get("external_model"), str):
                raise AppError(400, "external_model 必须是字符串。", "INVALID_SETTING_VALUE")
            if cfg["external_base_url"]:
                from urllib.parse import urlsplit
                eb = str(cfg["external_base_url"]).strip()
                pr = urlsplit(eb)
                if pr.scheme not in ("http", "https") or not pr.hostname:
                    raise AppError(400, "第三方 API 地址必须是合法的 http:// 或 https:// 地址（如 http://host:port/v1）。", "INVALID_SETTING_VALUE")
            int_ranges = {
                "context_size": (1024, 8192),
                "threads": (1, 16),
                "nmt_threads": (1, 16),
                "batch_sentences": (1, 12),
                "batch_max_chars": (200, 1800),
                "min_free_memory_mb": (300, 4096),
                "max_concurrency": (1, 2),  # 1 serial by default; 2 allowed on >=12GB RAM devices
            }
            for key, (lo, hi) in int_ranges.items():
                val = cfg[key]
                if not isinstance(val, int) or isinstance(val, bool) or not (lo <= val <= hi):
                    raise AppError(400, f"参数 {key} 应在 {lo} 到 {hi} 之间（低内存设备固定单并发）。", "INVALID_SETTING_VALUE")
            if int(cfg["max_concurrency"]) == 2 and (psutil.virtual_memory().total / (1024 ** 3)) < 12:
                raise AppError(400, "双批并发（2）仅建议在 12GB 及以上内存的设备开启。", "INVALID_SETTING_VALUE")
            temp = cfg["temperature"]
            if not isinstance(temp, (int, float)) or isinstance(temp, bool) or not (0.0 <= float(temp) <= 1.5):
                raise AppError(400, "temperature 应在 0 到 1.5 之间。", "INVALID_SETTING_VALUE")
            top_p = cfg.get("top_p", 0.6)
            if not isinstance(top_p, (int, float)) or isinstance(top_p, bool) or not (0.05 <= float(top_p) <= 1.0):
                raise AppError(400, "top_p 应在 0.05 到 1 之间。", "INVALID_SETTING_VALUE")
            top_k = cfg.get("top_k", 20)
            if not isinstance(top_k, int) or isinstance(top_k, bool) or not (0 <= top_k <= 200):
                raise AppError(400, "top_k 应在 0 到 200 之间。", "INVALID_SETTING_VALUE")
            rep = cfg.get("repetition_penalty", 1.05)
            if not isinstance(rep, (int, float)) or isinstance(rep, bool) or not (1.0 <= float(rep) <= 1.5):
                raise AppError(400, "repetition_penalty 应在 1.0 到 1.5 之间。", "INVALID_SETTING_VALUE")
            for flag in ("auto_start", "auto_resume_on_recovery", "nmt_auto_download"):
                if not isinstance(cfg[flag], bool):
                    raise AppError(400, f"{flag} 必须是布尔值。", "INVALID_SETTING_VALUE")
        elif group == "translation":
            if cfg["style"] not in ("academic", "natural"):
                raise AppError(400, "翻译风格仅支持 academic 或 natural。", "INVALID_SETTING_VALUE")
            for ocr_flag in ("ocr_enabled_nmt", "ocr_enabled_llama", "ocr_enabled_api"):
                if not isinstance(cfg.get(ocr_flag, False), bool):
                    raise AppError(400, f"{ocr_flag} 必须是布尔值。", "INVALID_SETTING_VALUE")
            for flag in ("preserve_references",):
                if not isinstance(cfg[flag], bool):
                    raise AppError(400, f"{flag} 必须是布尔值。", "INVALID_SETTING_VALUE")
        elif group == "reading":
            if cfg["theme"] not in ("light", "dark", "system"):
                raise AppError(400, "主题仅支持浅色、深色或跟随系统。", "INVALID_SETTING_VALUE")
            fs = cfg["font_size"]
            lh = cfg["line_height"]
            if not isinstance(fs, (int, float)) or isinstance(fs, bool) or not (13 <= float(fs) <= 24):
                raise AppError(400, "字号应在 13 到 24 之间。", "INVALID_SETTING_VALUE")
            if not isinstance(lh, (int, float)) or isinstance(lh, bool) or not (1.4 <= float(lh) <= 2.4):
                raise AppError(400, "行距应在 1.4 到 2.4 之间。", "INVALID_SETTING_VALUE")
            if cfg["font_family"] not in ("system", "serif", "sans"):
                raise AppError(400, "不支持的字体类型。", "INVALID_SETTING_VALUE")
            for flag in ("sync_scroll", "highlight_active", "show_page_markers"):
                if not isinstance(cfg[flag], bool):
                    raise AppError(400, f"{flag} 必须是布尔值。", "INVALID_SETTING_VALUE")
