from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.config import AppPaths
from app.db import Database
from app.services.model_manager import DEFAULT_MODEL_KEY, MODEL_CATALOG, ModelManager
from app.services.providers import BaseModelProvider, ModelError
from app.services.settings_service import DEFAULT_SETTINGS, SettingsService
from app.services.translator import (
    BatchItem,
    TranslationEngine,
    _plamo_clean_output,
    _plamo_clean_source,
    _plamo_missing_literals,
)


class FakePlamoProvider(BaseModelProvider):
    kind = "plamo_fake"

    def __init__(self, handler):
        self.handler = handler
        self.prompts: list[tuple[str, float, int]] = []

    async def chat(self, *args, **kwargs):
        raise AssertionError("PLaMo path must never call chat/completions JSON pipeline!")

    async def complete_text(self, prompt: str, max_tokens: int = 512, temperature: float = 0.0, stop=None):
        self.prompts.append((prompt, temperature, max_tokens))
        return await self.handler(len(self.prompts) - 1, prompt, temperature)

    async def health_check(self):
        return {"reachable": True, "models": []}


async def test_plamo_pfml3_dispatch_1to1_no_glossary_no_json():
    async def handler(idx, prompt, temp):
        if "Each convolutional layer extracts feature maps." in prompt:
            return "每个卷积层提取特征图。"
        if "Dropout reduces overfitting" in prompt:
            return "Dropout 减少过拟合。"
        return "中文译文" + str(idx)

    prov = FakePlamoProvider(handler)
    engine = TranslationEngine(prov, prompt_profile="plamo_pfml3")
    items = [
        BatchItem("s0", "Each convolutional layer extracts feature maps."),
        BatchItem("s1", "Dropout reduces overfitting"),
        BatchItem("s2", "\\alpha + \\beta = 1", "formula"),
        BatchItem("s3", "Another plain sentence here."),
    ]
    outs, failures = await engine.translate_batch(items, provider_settings={"plamo_parallelism": 4})
    assert failures == {}
    assert [o.sentence_id for o in outs] == ["s0", "s1", "s2", "s3"]
    assert outs[0].translation == "每个卷积层提取特征图。"
    assert outs[1].translation == "Dropout 减少过拟合。"
    assert outs[2].translation == "\\alpha + \\beta = 1"  # formula kind preserved verbatim

    # Only prose sentences (3) hit complete_text; every prompt is official PFML3 en -> zh-hans with zero glossary
    assert len(prov.prompts) == 3
    for p, t, mt in prov.prompts:
        assert p.startswith("<|plamo:tag|>dataset<|plamo:msg|>translation<|plamo:tag|>input<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>")
        assert p.endswith("<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>zh-hans<|plamo:msg|>")
        assert "glossary" not in p.lower() and "<|plamo:index|>" not in p and "examples" not in p.lower()
        assert t == 0.0 and 96 <= mt <= 768


async def test_plamo_parallelism_bounded_by_slots_and_overlap_cleanup():
    active = {"cur": 0, "max": 0}

    async def handler_overlap(idx, prompt, temp):
        active["cur"] += 1
        active["max"] = max(active["max"], active["cur"])
        await asyncio.sleep(0.02)
        active["cur"] -= 1
        return '"我们训练智能智能体，以最大化奖励。"'

    prov = FakePlamoProvider(handler_overlap)
    engine = TranslationEngine(prov, prompt_profile="plamo_pfml3")
    items = [BatchItem(f"s{i}", f"This is an academic sentence about method {chr(97 + i)} with details.") for i in range(12)]
    outs, failures = await engine.translate_batch(items, provider_settings={"plamo_parallelism": 4})
    assert failures == {}
    assert len(prov.prompts) == 12  # no retries triggered because semantic literals all preserved
    assert 2 <= active["max"] <= 4, f"expected parallel concurrency 2..4, got {active['max']}"
    assert all(o.translation == "我们训练智能体，以最大化奖励。" for o in outs)


async def test_plamo_clean_source_and_output_and_semantic_literals():
    assert _plamo_clean_source("The  ﬁnal  classiﬁcation head maps $x  +  y$") == "The final classification head maps $x  +  y$"
    assert _plamo_clean_output("“译文：结果提升了 12.5% 。”") == "结果提升了 12.5%。"
    # Unwrapped $2.3$ -> 2.3 and URL without trailing dot are NOT considered missing
    src = "Cost is $2.3$ MB, see https://doi.org/10.1000/xyz123."
    zh = "成本为 2.3 MB，见 https://doi.org/10.1000/xyz123。"
    assert _plamo_missing_literals(src, zh) == []
    # Complex LaTeX formula normalized whitespace check passes
    src2 = "We minimize $\\mathcal{L} = \\sum_{i=1}^{N} x_i^2$ on $10$ samples."
    zh2 = "我们在10个样本上最小化 $\\mathcal{L}=\\sum_{i=1}^{N} x_i^2$。"
    assert _plamo_missing_literals(src2, zh2) == []
    # Missing number & URL detected
    assert len(_plamo_missing_literals(src, "成本见原文。")) >= 2


async def test_plamo_literal_retry_once_adopts_better_and_never_fails_page():
    calls = {"n": 0}

    async def handler(idx, prompt, temp):
        calls["n"] += 1
        if calls["n"] == 1:
            # First attempt drops 12.5 number
            return "结果提升了准确度，见 https://doi.org/10.1000/xyz123。"
        return "结果提升了 12.5% 的准确度，见 https://doi.org/10.1000/xyz123。"

    prov = FakePlamoProvider(handler)
    engine = TranslationEngine(prov, prompt_profile="plamo_pfml3")
    src = "Results improve accuracy by 12.5%, see https://doi.org/10.1000/xyz123."
    outs, failures = await engine.translate_batch([BatchItem("a", src)], provider_settings={"plamo_parallelism": 4})
    assert failures == {}
    assert calls["n"] == 2  # one retry performed
    assert prov.prompts[0][1] == 0.0 and prov.prompts[1][1] == 0.2
    assert "12.5" in outs[0].translation
    assert outs[0].warning is None


async def test_plamo_persistent_missing_gets_warning_not_failure():
    async def handler(idx, prompt, temp):
        return "结果提升了准确度。"  # never includes URL or 12.5

    prov = FakePlamoProvider(handler)
    engine = TranslationEngine(prov, prompt_profile="plamo_pfml3")
    src = "Results improve accuracy by 12.5%, see https://doi.org/10.1000/xyz123."
    outs, failures = await engine.translate_batch([BatchItem("a", src)])
    assert failures == {}  # does NOT fail page
    assert len(prov.prompts) == 2  # tried once extra, then accepted best
    assert outs[0].warning is not None


async def test_plamo_offline_error_propagates_for_worker_recovery():
    async def handler(idx, prompt, temp):
        raise ModelError("offline", "llama-server 未连接")

    prov = FakePlamoProvider(handler)
    engine = TranslationEngine(prov, prompt_profile="plamo_pfml3")
    with pytest.raises(ModelError) as exc:
        await engine.translate_batch([BatchItem("a", "Test sentence one."), BatchItem("b", "Test sentence two.")])
    assert exc.value.kind == "offline"


def test_plamo_catalog_default_and_domestic_mirrors():
    first_key = next(iter(MODEL_CATALOG))
    assert first_key == "plamo-3-translate-0.8b-q4"
    assert DEFAULT_MODEL_KEY == first_key
    assert DEFAULT_SETTINGS["model"]["model_key"] == first_key
    spec = MODEL_CATALOG[first_key]
    assert spec["profile"] == "plamo_pfml3"
    assert spec["sha256"] == "70891ec70dc7ab4205745a38307867c2881b99239f20327927633abfe4bc9ec6"
    assert spec["size_bytes"] == 573126848
    urls = spec["urls"]
    assert urls[0].startswith("https://www.modelscope.cn/")
    assert urls[1].startswith("https://hf-mirror.com/")
    assert urls[-1].startswith("https://huggingface.co/")


def test_legacy_glossary_table_backed_up_to_csv_and_dropped(tmp_path):
    import csv
    import sqlite3

    db_path = tmp_path / "data" / "test.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE glossary_terms (id TEXT PRIMARY KEY, source_term TEXT, target_term TEXT)")
    conn.execute("INSERT INTO glossary_terms VALUES ('1', 'attention', '注意力')")
    conn.execute("INSERT INTO glossary_terms VALUES ('2', 'decoder stage', '个解码器阶段')")
    conn.commit()
    conn.close()

    db = Database(db_path)
    db.init_schema()

    # Table dropped from live schema
    c2 = sqlite3.connect(str(db_path))
    exists = c2.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='glossary_terms'").fetchone()
    c2.close()
    assert exists is None

    # CSV backup written into data/backups with original rows intact
    backups = list((tmp_path / "data" / "backups").glob("glossary_terms_removed_backup_*.csv"))
    assert len(backups) == 1
    with open(backups[0], encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["id", "source_term", "target_term"]
    assert ["2", "decoder stage", "个解码器阶段"] in rows

    # Idempotent second run: no crash, no duplicate backup created when table no longer exists
    db.init_schema()
    assert len(list((tmp_path / "data" / "backups").glob("glossary_terms_removed_backup_*.csv"))) == 1
