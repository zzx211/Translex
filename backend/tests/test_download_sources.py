from __future__ import annotations

import asyncio
import hashlib

import pytest

from app.services.download_sources import (
    GITHUB_RELEASE_PROXIES,
    HFMIRROR_BASE,
    HF_OFFICIAL,
    MODELSCOPE_BASE,
    PYPI_SIMPLE_MIRRORS,
    github_release_urls,
    hf_file_urls,
    mirror_summary_for_ui,
)
from app.services.model_manager import LLAMA_ARM64_ASSET, MODEL_CATALOG, ModelManager
from app.services.nmt_service import NMT_FILES, NMT_MODEL_ID, NMT_PROVIDER, nmt_download_urls
from app.services.ocr_service import GLM_OCR_FILES


def test_hf_file_urls_order_domestic_first_and_official_last():
    urls = hf_file_urls("tencent/Hy-MT3-1.8B-GGUF", "Hy-MT3-1.8B-Q8_0.gguf", ms_repo="Tencent-Hunyuan/Hy-MT3-1.8B-GGUF")
    assert urls[0].startswith(f"{MODELSCOPE_BASE}/models/Tencent-Hunyuan/Hy-MT3-1.8B-GGUF/resolve/master/")
    assert urls[1] == f"{HFMIRROR_BASE}/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf"
    assert urls[-1] == f"{HF_OFFICIAL}/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf"
    assert len(urls) == len(set(urls))


def test_hf_file_urls_without_modelscope_uses_hfmirror_first():
    urls = hf_file_urls("Zoowr/opus-mt-en-zh-ct2-int8", "model.bin", "abc123")
    assert urls == [
        f"{HFMIRROR_BASE}/Zoowr/opus-mt-en-zh-ct2-int8/resolve/abc123/model.bin",
        f"{HF_OFFICIAL}/Zoowr/opus-mt-en-zh-ct2-int8/resolve/abc123/model.bin",
    ]


def test_github_release_urls_proxy_order_and_official_fallback():
    urls = github_release_urls("b13623", "llama-b13623-bin-macos-arm64.tar.gz")
    assert urls[0] == f"https://gh-proxy.com/https://github.com/ggml-org/llama.cpp/releases/download/b13623/llama-b13623-bin-macos-arm64.tar.gz"
    assert urls[1].startswith("https://ghproxy.net/https://github.com/ggml-org/llama.cpp/")
    assert urls[-1] == "https://github.com/ggml-org/llama.cpp/releases/download/b13623/llama-b13623-bin-macos-arm64.tar.gz"
    assert GITHUB_RELEASE_PROXIES[0] == "https://gh-proxy.com/"


def test_pypi_mirrors_order_and_sha_pins_unchanged():
    assert PYPI_SIMPLE_MIRRORS[0] == "https://mirrors.aliyun.com/pypi/simple/"
    assert PYPI_SIMPLE_MIRRORS[1] == "https://pypi.tuna.tsinghua.edu.cn/simple/"
    assert PYPI_SIMPLE_MIRRORS[-1] == "https://pypi.org/simple/"
    # Official SHA-256 pins unchanged
    assert MODEL_CATALOG["hy-mt3-1.8b-q8"]["sha256"] == "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8"
    assert MODEL_CATALOG["hy-mt3-1.8b-q4"]["sha256"] == "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942"
    assert LLAMA_ARM64_ASSET["sha256"] == "15f87d768eaaf6114cd68cbb83aa03b0162fa6d2397b4f597232538bb8c02529"
    assert MODEL_CATALOG["hy-mt3-1.8b-q8"]["urls"][0].startswith(MODELSCOPE_BASE)
    assert LLAMA_ARM64_ASSET["urls"][0].startswith("https://gh-proxy.com/")
    for f in GLM_OCR_FILES:
        assert f["urls"][0].startswith(MODELSCOPE_BASE)
        assert f["urls"][-1].startswith(HF_OFFICIAL)


def test_nmt_model_only_opus_mt_default_and_hfmirror_primary():
    primary, fallback = nmt_download_urls("model.bin")
    assert primary.startswith(HFMIRROR_BASE)
    assert fallback == [f"{HF_OFFICIAL}/Zoowr/opus-mt-en-zh-ct2-int8/resolve/" + primary.split("/resolve/")[1]]
    # Ensure MADLAD removal left only OPUS-MT constants
    import app.services.nmt_service as nmt_mod

    assert not hasattr(nmt_mod, "MADLAD_FILES")
    assert not hasattr(nmt_mod, "NMT_MODEL_CATALOG")
    assert NMT_PROVIDER == "ct2_nmt"
    assert NMT_MODEL_ID == "opus-mt-en-zh-ct2-int8"
    assert len(NMT_FILES) == 6

    from app.services.settings_service import DEFAULT_SETTINGS

    assert "nmt_model_key" not in DEFAULT_SETTINGS["model"]
    summary = mirror_summary_for_ui()
    assert summary["pypi_primary"] == "https://mirrors.aliyun.com/pypi/simple/"


async def test_stream_download_switches_mirror_on_sha_mismatch(tmp_path):
    from test_model_downloader import RangeHttpServer, _manager

    good_payload = bytes((i * 13) % 256 for i in range(512 * 1024))
    bad_payload = b"\x00" * len(good_payload)
    sha = hashlib.sha256(good_payload).hexdigest()

    with RangeHttpServer(bad_payload) as bad_srv, RangeHttpServer(good_payload) as good_srv:
        mm = _manager(tmp_path)
        part = mm.paths.models_dir / "mirror-failover.part"
        cancel = asyncio.Event()
        await mm._stream_download(
            bad_srv.url,
            part,
            len(good_payload),
            sha,
            cancel,
            fallback_urls=[good_srv.url],
        )
        assert part.read_bytes() == good_payload
