"""Unified domestic-first download URL lists for ALL in-app runtime downloads.

Every consumer still enforces pinned SHA-256 verification on downloaded bytes, so mirrors are
transport accelerators only — a tampered mirror file fails SHA-256 and is deleted/rejected.

Priority order by default:
- Models with verified ModelScope (魔塔) official/identical repos: ModelScope 国内 CDN -> hf-mirror -> HuggingFace official.
- CT2 NMT repos without ModelScope CT2 mirror: hf-mirror -> HuggingFace official.
- GitHub release inference engine (llama.cpp): gh-proxy.com -> ghproxy.net -> GitHub official (SHA-256 pinned).
- Python wheels / pip installer: Aliyun PyPI 镜像 -> 清华 Tsinghua PyPI 镜像 -> PyPI official simple index.
"""
from __future__ import annotations

from typing import Any

MODELSCOPE_BASE = "https://www.modelscope.cn"
HFMIRROR_BASE = "https://hf-mirror.com"
HF_OFFICIAL = "https://huggingface.co"

GITHUB_RELEASE_PROXIES = [
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
]

PYPI_SIMPLE_MIRRORS: list[str] = [
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.tuna.tsinghua.edu.cn/simple/",
    "https://pypi.org/simple/",
]


def hf_file_urls(
    repo_id: str,
    filename: str,
    revision: str = "main",
    *,
    ms_repo: str | None = None,
    ms_branch: str = "master",
) -> list[str]:
    """Ordered download URLs (domestic mirrors first, official HuggingFace last)."""
    urls: list[str] = []
    if ms_repo:
        urls.append(f"{MODELSCOPE_BASE}/models/{ms_repo}/resolve/{ms_branch}/{filename}")
    urls.append(f"{HFMIRROR_BASE}/{repo_id}/resolve/{revision}/{filename}")
    urls.append(f"{HF_OFFICIAL}/{repo_id}/resolve/{revision}/{filename}")
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def github_release_urls(tag: str, asset_name: str) -> list[str]:
    official_path = f"https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{asset_name}"
    return [f"{proxy}{official_path}" for proxy in GITHUB_RELEASE_PROXIES] + [official_path]


def mirror_summary_for_ui() -> dict[str, Any]:
    """Human-readable domestic mirror defaults (for settings display / diagnostics)."""
    return {
        "modelscope": MODELSCOPE_BASE,
        "hf_mirror": HFMIRROR_BASE,
        "pypi_primary": PYPI_SIMPLE_MIRRORS[0],
        "pypi_fallback": PYPI_SIMPLE_MIRRORS[1],
        "github_proxy_primary": GITHUB_RELEASE_PROXIES[0],
        "policy": "国内镜像优先，官方源兜底；所有下载文件均强制校验官方固定 SHA-256",
    }
