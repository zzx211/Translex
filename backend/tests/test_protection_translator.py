from __future__ import annotations

import json

import pytest

from app.services.protection import protect_text, restore_text
from app.services.providers import BaseModelProvider, ModelError
from app.services.translator import (
    BatchItem,
    TranslationEngine,
    TranslationValidationError,
    parse_model_payload,
)


def test_protection_roundtrip_preserves_special_content():
    samples = [
        "Prior work [1] and later studies [12, 15] and ranges [3-5] all cite (Smith et al., 2023).",
        "Brown and Wilson (2020) extended this idea, as noted by Smith et al. (2023) in their survey.",
        "Download at https://arxiv.org/abs/2301.12345 or visit https://doi.org/10.1038/s41586-023-12345-x.",
        "Compile with `/usr/local/bin/python3 setup.py build` on path ~/projects/exp/run.py.",
        "The BERT and GPT-4 baselines outperform CNN models on RNA sequencing data.",
        "Energy satisfies $E = mc^2$ and inline \\(x_i = \\sum_j w_{ij}\\) notation.",
    ]
    for s in samples:
        p = protect_text(s)
        restored, missing = restore_text(p.text, p, strict=True)
        assert not missing, (s, p.text, missing)
        assert restored == s, (s, restored)
        # No leftover placeholders after restore.
        assert "__AC" not in restored


def test_parse_model_payload_handles_formats_and_rejects_bad():
    expected = ["id-a", "id-b"]
    # Fenced JSON + surrounding prose
    raw = 'Here is the result:\n```json\n{"translations":[{"id":"id-b","text":"第二句"},{"id":"id-a","text":"第一句"}]}\n```\nDone.'
    got = parse_model_payload(raw, expected)
    assert got == {"id-a": "第一句", "id-b": "第二句"}

    # Dict mapping style
    got2 = parse_model_payload('{"id-a":"甲","id-b":"乙"}', expected)
    assert got2["id-a"] == "甲"

    # Missing IDs are NOT fabricated by array index — engine must retry missing IDs.
    got3 = parse_model_payload('{"translations":[{"id":"id-a","text":"甲"}]}', expected)
    assert "id-a" in got3 and "id-b" not in got3

    with pytest.raises(TranslationValidationError):
        parse_model_payload("This is not JSON at all, sorry!", expected)


async def test_engine_numeric_mismatch_retry_and_chinese_magnitude_equivalence():
    calls = []

    class P(BaseModelProvider):
        async def health_check(self):
            return {"reachable": True}

        async def chat(self, messages, json_mode=True, **kwargs):
            import re as _re
            if not json_mode:
                tail = messages[-1]["content"].split("不要额外解释：")[-1]
                tokens = _re.findall(r"__AC\d+__", tail)
                return "单句正确翻译提升了 12.5%。" + "".join(tokens)
            calls.append(messages[-1]["content"])
            payload = json.loads(messages[-1]["content"].splitlines()[-1])
            out = []
            for t in payload["translations"]:
                toks = "".join(_re.findall(r"__AC\d+__", t["text"]))
                if len(calls) == 1 and t["id"] == "n1":
                    out.append({"id": t["id"], "text": "准确率提高了 99.9%。" + toks})  # wrong number!
                else:
                    out.append({"id": t["id"], "text": "我们的方法将准确率提升了 12.5%。" + toks})
            return json.dumps({"translations": out}, ensure_ascii=False)

    engine = TranslationEngine(P(), prompt_profile="hy_mt3")
    outs, fails = await engine.translate_batch(
        [BatchItem("n1", "Our method improves accuracy by 12.5% [1].")]
    )
    assert not fails and outs[0].sentence_id == "n1"
    assert len(calls) == 2  # First failed numeric check, second corrected.
    assert "12.5" in calls[1]

    # 1,250,000 translated as 125万 is numerically equal -> no false failure.
    class P2(BaseModelProvider):
        async def health_check(self):
            return {"reachable": True}

        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[-1]["content"].splitlines()[-1])
            return json.dumps({"translations": [{"id": t["id"], "text": "该数据集包含 125 万条句子。"} for t in payload["translations"]]}, ensure_ascii=False)

    e2 = TranslationEngine(P2(), prompt_profile="hy_mt3")
    o2, f2 = await e2.translate_batch([BatchItem("m1", "The dataset contains 1,250,000 sentences.")])
    assert not f2 and "125 万" in o2[0].translation


async def test_engine_only_retries_missing_ids_not_successful_ones():
    calls_ids = []

    class P(BaseModelProvider):
        async def health_check(self):
            return {"reachable": True}

        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[-1]["content"].splitlines()[-1])
            items = payload["translations"]
            ids = [t["id"] for t in items]
            calls_ids.append(ids)
            if len(calls_ids) == 1:
                # Omit second ID only, include good first and third.
                items = [items[0], items[2]]
            return json.dumps({"translations": [{"id": t["id"], "text": f"完整翻译 {t['id']}"} for t in items]}, ensure_ascii=False)

    engine = TranslationEngine(P(), prompt_profile="hy_mt3")
    outs, fails = await engine.translate_batch([
        BatchItem("A", "Sentence one is clear."),
        BatchItem("B", "Sentence two was omitted."),
        BatchItem("C", "Sentence three is also clear."),
    ])
    assert not fails and len(outs) == 3
    # First call had A,B,C; retry call must contain ONLY missing B.
    assert calls_ids[0] == ["A", "B", "C"]
    assert calls_ids[1] == ["B"], calls_ids


async def test_engine_split_and_single_plain_fallback_isolates_poison():
    calls_plain = []

    class P(BaseModelProvider):
        async def health_check(self):
            return {"reachable": True}

        async def chat(self, messages, json_mode=True, **kwargs):
            import re as _re
            if not json_mode:
                calls_plain.append(messages[-1]["content"])
                if "POISON" in messages[-1]["content"]:
                    return "这是坏输出，丢了占位符。"
                toks = "".join(_re.findall(r"__AC\d+__", messages[-1]["content"]))
                return "这句直译正常完成。" + toks
            payload = json.loads(messages[-1]["content"].splitlines()[-1])
            out = []
            for t in payload["translations"]:
                toks = "".join(_re.findall(r"__AC\d+__", t["text"]))
                if "POISON" in t["text"]:
                    out.append({"id": t["id"], "text": "缺占位符的中文"})  # drops citation placeholder
                else:
                    out.append({"id": t["id"], "text": f"正常译文 {t['id']}。" + toks})
            return json.dumps({"translations": out}, ensure_ascii=False)

    engine = TranslationEngine(P(), prompt_profile="hy_mt3")
    outs, fails = await engine.translate_batch([
        BatchItem("ok1", "Good academic finding [1]."),
        BatchItem("bad", "POISON token test [2]."),
        BatchItem("ok2", "Another valid discovery."),
    ])
    ok_ids = {o.sentence_id for o in outs}
    assert "ok1" in ok_ids and "ok2" in ok_ids
    assert "bad" in fails and "bad" not in ok_ids
    assert len(calls_plain) >= 1  # Single plain fallback attempted for stubborn item.


async def test_transport_model_error_propagates_to_worker_not_swallowed():
    class P(BaseModelProvider):
        async def health_check(self):
            raise ModelError("offline", "down")

        async def chat(self, messages, **kwargs):
            raise ModelError("offline", "connection refused")

    engine = TranslationEngine(P(), prompt_profile="hy_mt3")
    with pytest.raises(ModelError):
        await engine.translate_batch([BatchItem("x", "A sentence to translate.")])


async def test_prompt_prefix_first_for_kv_cache_and_context_isolation():
    from app.services.translator import build_prompt_messages

    m1 = build_prompt_messages([BatchItem("1", "First sentence.")], context_before="ctxA")
    m2 = build_prompt_messages([BatchItem("2", "Second sentence.")], context_before="ctxB")
    assert m1[0]["role"] == "user" and "system" not in [m["role"] for m in m1]  # Hy-MT3 user-only convention
    # Fixed rule prefix is identical so llama.cpp LCP cache reuses it.
    prefix1 = m1[0]["content"].split("输入 JSON 数据")[0]
    prefix2 = m2[0]["content"].split("输入 JSON 数据")[0]
    assert prefix1 == prefix2 and len(prefix1) > 150
    # Context marked do-not-translate and source sentence present.
    assert "First sentence." in m1[0]["content"]
    assert "严禁翻译" in m1[0]["content"]


def test_path_regex_does_not_split_slash_modality_labels():
    # Regression from real user paper: "RGB/D/T" had "/D/T" falsely protected as filesystem path.
    p = protect_text("RGB/D/T Video/Remote Sensing")
    assert "/D/T" not in p.tokens
    assert p.tokens == ["RGB"], p.tokens
    restored, missing = restore_text(p.text, p, strict=True)
    assert missing == [] and restored == "RGB/D/T Video/Remote Sensing"

    p2 = protect_text("使用 /usr/local/bin/python3 与 ~/projects/exp/run.py 脚本，以及 [12] 引用。")
    restored2, missing2 = restore_text(p2.text, p2, strict=True)
    assert missing2 == [] and restored2 == "使用 /usr/local/bin/python3 与 ~/projects/exp/run.py 脚本，以及 [12] 引用。"


async def test_engine_unmasked_fallback_rescues_placeholder_drop_and_rejects_lost_citation():
    import re as _re

    class DropPlaceholderProvider(BaseModelProvider):
        def __init__(self, lose_literals_in_unmasked=False):
            self.lose_literals = lose_literals_in_unmasked

        async def health_check(self):
            return {"reachable": True}

        async def chat(self, messages, json_mode=True, **kwargs):
            content = messages[-1]["content"]
            if json_mode:
                payload = json.loads(content.splitlines()[-1])
                out = [
                    {"id": t["id"], "text": _re.sub(r"__AC\d+__", "", "译文" + t["text"])}  # drop all __AC tokens
                    for t in payload["translations"]
                ]
                return json.dumps({"translations": out}, ensure_ascii=False)
            input_seg = content.split("不要额外解释：")[-1]
            if "__AC" in input_seg:
                # Protected single-plain still drops placeholder -> must fail.
                return "该模式提升了准确率 12.5%，详见正文。" if self.lose_literals else "该模式提升了准确率 12.5%（缺占位符）。"
            # Unmasked original prompt -> no __AC in prompt at all.
            if self.lose_literals:
                return "该模式提升了准确率，详见正文。"  # missing 12.5, [1], URL -> must be rejected
            return "该模式将准确率提升了 12.5% [1]，详见 https://doi.org/10.1000/abc123。"

    src = "Our method improves accuracy by 12.5% [1], see https://doi.org/10.1000/abc123."
    engine_ok = TranslationEngine(DropPlaceholderProvider(False), prompt_profile="hy_mt3")
    outs, fails = await engine_ok.translate_batch([BatchItem("s1", src)], max_attempts=2)
    assert fails == {}, fails
    assert len(outs) == 1
    assert "12.5" in outs[0].translation and "[1]" in outs[0].translation
    assert "https://doi.org/10.1000/abc123" in outs[0].translation
    assert "__AC" not in outs[0].translation

    engine_bad = TranslationEngine(DropPlaceholderProvider(True), prompt_profile="hy_mt3")
    outs_b, fails_b = await engine_bad.translate_batch([BatchItem("s1", src)], max_attempts=2)
    assert outs_b == [] and "s1" in fails_b, (outs_b, fails_b)
