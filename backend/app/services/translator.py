from __future__ import annotations

import asyncio

import json
import re
from dataclasses import dataclass
from typing import Any

from .protection import ProtectedText, protect_text, restore_text, is_dense_numeric_data, looks_like_reference_entry, is_non_sentence_label, is_table_header_list_row, is_code_config_label, is_person_name_list, is_pseudocode_statement
from .providers import BaseModelProvider, ModelError

TOKEN_RE = re.compile(r"_+\s*AC\s*\d+\s*_+", re.IGNORECASE)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
WORD_RE = re.compile(r"[A-Za-z]{3,}")


class TranslationValidationError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class BatchItem:
    sentence_id: str
    source_text: str
    kind: str = "paragraph"


@dataclass
class TranslationOutput:
    sentence_id: str
    translation: str
    warning: str | None = None


HY_MT3_FIXED_RULES = """请将英文内容准确翻译为简体中文，并严格遵守以下规则：
1. 只输出翻译后的紧凑 JSON（不要缩进换行），格式为 {"translations":[{"id":"原样id","text":"中文译文"}]}；不要输出 Markdown 代码块或任何解释。
2. 输入 JSON 中每个 id 必须原样出现在输出中且各恰好一次，只翻译 text 字段的值，绝不修改 id。
3. 形如 __AC0__、__AC1__ 的下划线占位符必须原样保留且各恰好出现一次，严禁修改或遗漏；原文中的所有数值、百分比、化学式和物理单位数值必须保留原样阿拉伯数字写法，不得改写或换算为“万/亿”。
4. Figure 1、Table 2 中的编号不能改变，可将 Figure 译为“图”、Table 译为“表”；专业缩写、模型名和数学变量保留原文。
5. 忠实原文，不增删信息，不遗漏引用，保持论证逻辑、否定与限定词，并遵守 style 指定的文体风格。
6. background（context_before/context_after/section）仅供理解上下文指代，严禁翻译或写入输出结果。"""


def build_prompt_messages(
    items: list[BatchItem],
    context_before: str = "",
    context_after: str = "",
    section_title: str = "",
    style: str = "academic",
    retry_feedback: str = "",
    profile: str = "hy_mt3",
) -> list[dict[str, str]]:
    style_text = (
        "严谨、忠实、简洁的学术论文风格，保持论证逻辑"
        if style == "academic"
        else "自然流畅、忠实原意的简体中文风格"
    )

    if profile == "hy_mt3":
        payload: dict[str, Any] = {"style": style_text}
        bg: dict[str, str] = {}
        if context_before:
            bg["context_before"] = context_before[-450:]
        if context_after:
            bg["context_after"] = context_after[:450]
        if section_title:
            bg["section"] = section_title[:120]
        if bg:
            payload["background"] = bg
        if retry_feedback:
            payload["fix_previous_error"] = retry_feedback[:400]
        payload["translations"] = [{"id": it.sentence_id, "text": it.source_text} for it in items]
        user = (
            HY_MT3_FIXED_RULES
            + "\n\n输入 JSON 数据（键名与 id 保持不变，只翻译 text 的值）：\n"
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        )
        return [{"role": "user", "content": user}]

    system = (
        "你是专业的英中学术文献翻译引擎。只输出紧凑 JSON："
        '{"translations":[{"id":"原样id","text":"中文译文"}]}，不含 Markdown 或解释，每个 id 恰好一次。\n'
        "忠实原文不增删；保持" + style_text + "；形如 __AC0__ 的占位符必须原样保留一次；"
        "所有数值和化学式保持不变；专业缩写保留原文；context_before/context_after 仅供理解上下文严禁输出。"
    )
    payload = {
        "context_before": context_before[-450:],
        "context_after": context_after[:450],
        "section_title": section_title,
        "translations": [{"id": it.sentence_id, "text": it.source_text} for it in items],
    }
    if retry_feedback:
        payload["previous_attempt_error"] = retry_feedback[:400]
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ]


def build_single_prompt_messages(
    protected_text: str,
    context_before: str = "",
    context_after: str = "",
    section_title: str = "",
    style: str = "academic",
    retry_feedback: str = "",
    profile: str = "hy_mt3",
) -> list[dict[str, str]]:
    if profile == "hy_mt3":
        fixed = (
            "请将文本准确翻译为简体中文，风格为"
            + ("严谨、忠实的学术论文风格。" if style == "academic" else "自然流畅的学术简体中文。")
            + "必须保留所有形如 __AC0__、__AC1__ 的占位符（数量完全一致，不可遗漏、修改或翻译）；"
            "所有数值、化学式和单位数值不得改变或遗漏；专业缩写、模型名与变量名保留原文；"
            "只输出翻译后的结果，不要任何额外解释或引号。\n\n"
        )
        tail: list[str] = []
        bg = []
        if context_before:
            bg.append(f"前文（勿译）：{context_before[-350:]}")
        if context_after:
            bg.append(f"后文（勿译）：{context_after[:350]}")
        if bg:
            tail.extend(["【背景信息】"] + bg + [""])
        if retry_feedback:
            tail.extend([f"请修正以下问题：{retry_feedback[:300]}", ""])
        tail.extend(["将以下文本翻译为简体中文，注意只需要输出翻译后的结果，不要额外解释：", "", protected_text])
        return [{"role": "user", "content": fixed + "\n".join(tail)}]

    system = (
        "Translate the English academic sentence into Simplified Chinese faithfully. "
        "Keep tokens like __AC0__ unchanged (each exactly once). Keep technical abbreviations. "
        "Use context only to understand meaning. Output ONLY the Chinese translation, no explanation."
    )
    user = protected_text
    if context_before or context_after:
        user = f"[Context only, do not translate: {context_before[-250:]} ... {context_after[:250]}]\n\n{protected_text}"
    if retry_feedback:
        user += f"\n\n[Fix previous issue: {retry_feedback[:250]}]"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


_JSON_STRUCT_TAIL_RE = re.compile(r'[”"\'"]?\s*}\s*(?:,\s*\{|\]\s*\}?)[\s\S]*$')
_JSON_VALUE_PREFIX_RE = re.compile(r'^\s*\{?\s*"(?:text|zh|translation|target)"\s*:\s*"')


def _strip_json_struct_leak(text: str) -> str:
    """Remove JSON array/object delimiters and next-task bleed from single-sentence plain output.

    Hy-MT3 occasionally answers a plain prompt with fragments like `译文。”,{` or `译文。”}]} <next task>`
    because earlier turns in its session used JSON. Only cut delimiters that cannot appear as ordinary
    prose punctuation (`}, {` or `}]}`), so inline math sets like `{0,1,2,3}` or `{F}` stay intact.
    """
    s = (text or "").strip()
    if not s:
        return s
    s = _JSON_STRUCT_TAIL_RE.sub("", s).strip()
    # Also handle literal `"},` or `"},` without closing quote pair or `"}]` without outer `}`.
    s = re.sub(r'"\s*}\s*,\s*$', "", s)
    s = re.sub(r'"\s*\}\s*\]\s*$', "", s).strip()
    # Drop trailing unmatched closing quote introduced by a stripped JSON string wrapper.
    if s.endswith("”") and s.count("“") < s.count("”"):
        s = s[:-1].rstrip()
    if s.endswith('"') and s.count('"') % 2 == 1:
        s = s[:-1].rstrip()
    return s.strip()


def parse_single_output(raw: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:\w+)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned.strip())
    cleaned = cleaned.strip()
    # Model returned a JSON object/array despite plain-text instruction: parse it properly.
    if cleaned[:1] in ("{", "["):
        try:
            data = json.loads(cleaned)
            if isinstance(data, list) and data and isinstance(data[0], dict):
                data = data[0]
            if isinstance(data, dict):
                for k in ("text", "zh", "translation", "target"):
                    if isinstance(data.get(k), str) and data[k].strip():
                        cleaned = data[k].strip()
                        break
                else:
                    found_alt = None
                    for ck in ("translations", "results"):
                        arr = data.get(ck)
                        if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                            for k in ("text", "zh", "translation", "target"):
                                if isinstance(arr[0].get(k), str) and arr[0][k].strip():
                                    found_alt = arr[0][k].strip()
                                    break
                        if found_alt:
                            break
                    if found_alt:
                        cleaned = found_alt
        except ValueError:
            pass
    cleaned = _JSON_VALUE_PREFIX_RE.sub("", cleaned)
    cleaned = _strip_json_struct_leak(cleaned)
    for lq, rq in (("“", "”"), ('"', '"'), ("'", "'")):
        if len(cleaned) >= 2 and cleaned.startswith(lq) and cleaned.endswith(rq):
            cleaned = cleaned[len(lq) : -len(rq)].strip()
            break
    cleaned = re.sub(r"^(?:译文|翻译结果|中文译文|Translation)\s*[:：]\s*", "", cleaned)
    cleaned = _strip_json_struct_leak(cleaned)
    cleaned = re.sub(r"\s*\n\s*", " ", cleaned).strip()
    if not cleaned:
        raise TranslationValidationError("empty_result", "模型返回了空译文。")
    return cleaned


def looks_corrupt_json_leak(text: str) -> bool:
    t = text or ""
    if re.search(r"[”\"']\s*}\s*(?:,\s*\{|\]\s*\}?)", t):
        return True
    if re.search(r'"\s*:\s*"', t) and ("{" in t or "}" in t):
        return True
    if re.search(r"\}\s*\]\s*\}", t):
        return True
    return False


def _balanced_json_candidate(raw: str) -> str | None:
    start_obj = raw.find("{")
    start_arr = raw.find("[")
    candidates = [x for x in (start_obj, start_arr) if x >= 0]
    if not candidates:
        return None
    start = min(candidates)
    opener = raw[start]
    closer = "}" if opener == "{" else "]"
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(raw)):
        ch = raw[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return raw[start : i + 1]
    return None


def parse_model_payload(raw: str, expected_ids: list[str]) -> dict[str, str]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json|JSON)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned.strip())

    data: Any = None
    try:
        data = json.loads(cleaned)
    except ValueError:
        # Try decoding multiple concatenated JSON values first (e.g. `{...}\n{...}` without outer array).
        decoder = json.JSONDecoder()
        docs: list[Any] = []
        pos = 0
        n = len(cleaned)
        while pos < n:
            while pos < n and cleaned[pos].isspace():
                pos += 1
            if pos < n and cleaned[pos] in ",;":
                pos += 1
                continue
            while pos < n and cleaned[pos] not in "{[":
                pos += 1
            if pos >= n:
                break
            try:
                obj, end_pos = decoder.raw_decode(cleaned, pos)
                docs.append(obj)
                pos = end_pos
            except ValueError:
                pos += 1
        if len(docs) >= 2:
            data = docs
        else:
            candidate = _balanced_json_candidate(cleaned)
            if candidate is not None:
                try:
                    data = json.loads(candidate)
                except ValueError as exc:
                    raise TranslationValidationError(
                        "json_parse", f"模型输出不是有效 JSON：{str(exc)[:100]}"
                    ) from exc
            elif len(docs) == 1:
                data = docs[0]
            else:
                raise TranslationValidationError("json_parse", "模型输出中未找到 JSON 对象。")

    entries: list[dict[str, Any]] = []
    if isinstance(data, dict):
        container = data.get("translations", data.get("results", data))
        if isinstance(container, list):
            entries = [e for e in container if isinstance(e, dict)]
        elif isinstance(container, dict):
            for k, v in container.items():
                if isinstance(v, str):
                    entries.append({"id": k, "text": v})
        elif all(isinstance(v, str) for v in data.values()):
            entries = [{"id": k, "text": v} for k, v in data.items()]
    elif isinstance(data, list):
        entries = [e for e in data if isinstance(e, dict)]

    expected_set = set(expected_ids)
    result: dict[str, str] = {}
    for entry in entries:
        eid = str(entry.get("id", "")).strip()
        value = (
            entry.get("text")
            if entry.get("text") is not None
            else entry.get("zh")
            if entry.get("zh") is not None
            else entry.get("translation")
        )
        if eid not in expected_set or eid in result:
            continue  # Ignore unknown or duplicate IDs safely.
        if isinstance(value, str) and value.strip():
            result[eid] = value.strip()
    return result


_SECTION_TITLE_MAP = {
    "abstract": "摘要", "introduction": "引言", "background": "背景", "related work": "相关工作",
    "related works": "相关工作", "methods": "方法", "method": "方法", "methodology": "方法论",
    "materials and methods": "材料与方法", "results": "结果", "results and discussion": "结果与讨论",
    "discussion": "讨论", "conclusion": "结论", "conclusions": "结论", "experiments": "实验",
    "experiment": "实验", "experimental results": "实验结果", "evaluation": "评估",
    "experimental setup": "实验设置", "experimental setup and details": "实验设置与细节",
    "experimental details": "实验细节", "implementation details": "实现细节", "implementation": "实现",
    "analysis": "分析", "limitations": "局限性", "limitation": "局限性", "applications": "应用",
    "application": "应用", "references": "参考文献", "bibliography": "参考文献",
    "acknowledgements": "致谢", "acknowledgments": "致谢", "acknowledgement": "致谢", "acknowledgment": "致谢",
    "appendix": "附录", "datasets": "数据集", "dataset": "数据集", "overview": "概述",
    "framework overview": "框架概述", "training": "训练", "inference": "推理", "settings": "设置",
    "biographies": "作者简介", "literature review": "文献综述", "literature cited": "参考文献",
}


def local_heading_translation(text: str) -> str | None:
    """Deterministic Chinese translation for standard academic section headings (incl. ALL-CAPS)."""
    t = (text or "").strip()
    if not t or len(t) > 90 or re.search(r"[.!?。！？]$", t):
        return None
    m = re.fullmatch(r"\s*(?:([0-9]+(?:\.[0-9]+)*)[.)]?\s+)?([A-Za-z][A-Za-z \-]*?)\s*", t)
    if not m:
        return None
    num = m.group(1) or ""
    phrase = (m.group(2) or "").strip()
    key = re.sub(r"\s+", " ", phrase.lower())
    zh = _SECTION_TITLE_MAP.get(key)
    if not zh:
        return None
    return f"{num} {zh}" if num else zh


def looks_untranslated(source: str, zh: str) -> bool:
    cjk_count = len(CJK_RE.findall(zh))
    if local_heading_translation(source) is not None and cjk_count == 0:
        return True
    source_words = [w.lower() for w in WORD_RE.findall(source)]
    if len(source_words) < 4:
        return False
    if cjk_count == 0:
        return True
    zh_words = {w.lower() for w in WORD_RE.findall(zh)}
    src_set = set(source_words)
    overlap = len(src_set & zh_words) / max(1, len(src_set))
    return overlap > 0.85 and len(zh) >= len(source) * 0.65 and cjk_count < max(4, len(source) * 0.05)


from decimal import Decimal, InvalidOperation

SUPERSCRIPT_TRANS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
# Decimal numbers are matched FIRST as a whole (even when PDF glues adjacent letters like 'to0.1' or
# 'approximately2.5'), so the fractional tail ('1' or '5' after '.') is never extracted as a bare integer.
# Integer branch excludes preceding letters/dots so model codes ('K2', 'Face3') and decimal tails stay intact.
NUMBER_RE = re.compile(r"(?<![\d.])\d+\.\d+(?!\d)|(?<![A-Za-z0-9.,])\d+(?:,\d{3})*(?![\d.])")
CODE_NUM_TOKEN_RE = re.compile(r"\b[A-Z][A-Za-z0-9]*\d[A-Za-z0-9]*\b")


_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _chinese_number_value(expr: str) -> Decimal | None:
    """Parse simple Chinese numerals like '二十七' / '两千七百' / '三亿零五百万' (with optional decimal after 点)."""
    if not expr or not all(ch in _CN_DIGITS or ch in "十百千万元亿点" for ch in expr):
        return None
    if "点" in expr:
        int_part, dec_part = expr.split("点", 1)
    else:
        int_part, dec_part = expr, ""
    try:
        total = Decimal(0)
        section = 0
        number = 0
        small_units = {"十": 10, "百": 100, "千": 1000}
        big_units = {"万": 10000, "亿": 100000000}
        for ch in int_part:
            if ch in _CN_DIGITS:
                number = _CN_DIGITS[ch]
            elif ch in small_units:
                section += (number if number else 1) * small_units[ch]
                number = 0
            elif ch in big_units:
                section += number
                total += (section if section else 1) * big_units[ch]
                section = 0
                number = 0
        total += section + number
        if dec_part:
            frac_str = "".join(str(_CN_DIGITS.get(ch, 0)) for ch in dec_part)
            total += Decimal("0." + frac_str) if frac_str else Decimal(0)
        return total
    except Exception:
        return None


def _numeric_counter(text: str) -> dict[str, int]:
    from collections import Counter

    norm = text.translate(SUPERSCRIPT_TRANS)
    counts: Counter[str] = Counter()

    # English magnitude words like '27 million' represent 27,000,000 (not standalone 27); skip raw 27 inside span.
    mag_factor = {"thousand": Decimal(1000), "million": Decimal(1000000), "billion": Decimal(1000000000)}
    mag_spans: list[tuple[int, int]] = []
    for m in re.finditer(r"(?<![\d.])(\d+(?:,\d{3})*(?:\.\d+)?)\s+(thousand|million|billion)\b", norm, re.I):
        try:
            val = (Decimal(m.group(1).replace(",", "")) * mag_factor[m.group(2).lower()]).normalize()
            counts[format(val, "f")] += 1
            mag_spans.append((m.start(), m.end()))
        except InvalidOperation:
            pass

    # Compact ML magnitude suffixes: '17M sentences' == 17,000,000 (translated as '1700万' or kept '17M'),
    # '2.8B' == 2.8e9, '500K' == 500,000, '2T' == 2e12. Skip inner bare digits via mag_spans so '17' is never
    # demanded as a standalone integer when the model faithfully writes '1700万'.
    suffix_factor = {"K": Decimal(1000), "M": Decimal(1000000), "B": Decimal(1000000000), "T": Decimal(1000000000000)}
    for m in re.finditer(r"(?<![\d.])(\d+(?:,\d{3})*(?:\.\d+)?)([KMBT])(?![A-Z0-9])", norm):
        try:
            val = (Decimal(m.group(1).replace(",", "")) * suffix_factor[m.group(2)]).normalize()
            counts[format(val, "f")] += 1
            mag_spans.append((m.start(), m.end()))
        except InvalidOperation:
            pass

    def _in_mag_span(pos: int) -> bool:
        return any(a <= pos < b for a, b in mag_spans)

    for m in NUMBER_RE.finditer(norm):
        if _in_mag_span(m.start()):
            continue
        raw = m.group(0).replace(",", "")
        try:
            key = format(Decimal(raw).normalize(), "f")
        except InvalidOperation:
            key = raw
        counts[key] += 1
    # Accept equivalent Chinese magnitude expressions (e.g. 125万 == 1250000, 2700万 == 27 million) as faithful values.
    unit_map = {"百": 100, "千": 1000, "万": 10000, "百万": 1000000, "千万": 10000000, "亿": 100000000}
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(百万|千万|亿|万|千|百)", text):
        try:
            val = (Decimal(m.group(1)) * unit_map[m.group(2)]).normalize()
            counts[format(val, "f")] += 1
        except InvalidOperation:
            pass
    # Chinese numeral equivalents (e.g. '两千七百万' == 27000000, '二十七' == 27).
    for m in re.finditer(r"[零〇一二两三四五六七八九十百千万亿]{2,8}(?:点[零〇一二两三四五六七八九]+)?", text):
        val = _chinese_number_value(m.group(0))
        if val is not None:
            try:
                counts[format(val.normalize(), "f")] += 1
            except InvalidOperation:
                pass
    return dict(counts)


def _code_num_tokens(text: str) -> list[str]:
    # Only pure uppercase chemical formulas / model codes containing digits (H2O, CO2, CH4, BERT2).
    # CamelCase words with a superscript footnote digit glued on (e.g. 'Face3' from 'Hugging Face³')
    # are NOT chemical codes and must not force literal 'Face3' retention. Digits are still guarded
    # by the numeric consistency check above.
    return sorted(
        set(
            m.group(0)
            for m in CODE_NUM_TOKEN_RE.finditer(text)
            if len(re.findall(r"[A-Z]", m.group(0))) >= 2 and not re.search(r"[a-z]", m.group(0))
        )
    )


_PLAMO_STOP_TOKENS = ["<|plamo:tag|>", "<|plamo:bos|>"]
_PLAMO_LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}


def _plamo_pfml3_prompt(text: str) -> str:
    """Official PFML3 prompt format for English -> Simplified Chinese (no bos: llama.cpp prepends it automatically)."""
    return (
        "<|plamo:tag|>dataset<|plamo:msg|>translation"
        "<|plamo:tag|>input<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>"
        + text
        + "<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>zh-hans<|plamo:msg|>"
    )


def _plamo_clean_source(text: str) -> str:
    """Clean PDF encoding artifacts (ligatures, redundant spaces outside inline LaTeX) without touching formulas."""
    t = "".join(_PLAMO_LIGATURES.get(ch, ch) for ch in (text or ""))
    parts = t.split("$")
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"[ \t]{2,}", " ", parts[i])
    return "$".join(parts).strip()


def _plamo_clean_output(text: str) -> str:
    """Safe output normalization: removes wrappers/label leaks only; never reorders clauses or injects content."""
    t = (text or "").strip()
    t = re.sub(r"<\|plamo:[^|]*\|>", "", t).strip()
    if len(t) >= 2 and ((t.startswith('"') and t.endswith('"')) or (t.startswith("“") and t.endswith("”"))):
        t = t[1:-1].strip()
    t = re.sub(r"^(译文|翻译|中文译文)\s*[:：]\s*", "", t)
    t = t.replace("智能智能体", "智能体")
    # Tidy spaces adjacent to CJK punctuation/brackets only (never touch ASCII periods/URLs/math).
    t = re.sub(r"[ \t]+([，。！？；：、）】》」])", r"\1", t)
    t = re.sub(r"([（【《「])[ \t]+", r"\1", t)
    return t.strip()


def _plamo_missing_literals(src: str, zh: str) -> list[str]:
    """Semantic literal validation (zero false positives on unwrapped $2.3$->2.3 or omitted trailing URL dot)."""
    norm = lambda s: re.sub(r"\s+", "", s).replace("\\%", "%")
    nzh = norm(zh)
    misses: list[str] = []
    for m in re.finditer(r"https?://[^\s,，。]+", src):
        u = m.group(0).rstrip(".")
        if norm(u) not in nzh:
            misses.append(u)
    for m in re.finditer(r"\[\d+(?:\s*[,\-–]\s*\d+)*\]", src):
        c = m.group(0)
        if norm(c) not in nzh:
            misses.append(c)
    src_no_cmds = re.sub(r"\\[a-zA-Z]+", " ", src)
    for m in re.finditer(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?(?![A-Za-z0-9])", src_no_cmds):
        num = m.group(0)
        if num not in zh:
            misses.append(num)
    for m in re.finditer(r"\$([^$]+)\$", src):
        f = m.group(1)
        if ("\\" in f or "^" in f or "_" in f) and len(f.strip()) >= 8:
            if norm(f) not in nzh:
                misses.append("$" + f[:30] + "...$")
    return misses


class TranslationEngine:
    def __init__(self, provider: BaseModelProvider, prompt_profile: str = "hy_mt3"):
        self.provider = provider
        self.prompt_profile = prompt_profile

    def _sampling(self, provider_settings: dict[str, Any] | None) -> dict[str, Any]:
        ps = provider_settings or {}
        default_temp = 0.7 if self.prompt_profile == "hy_mt3" else 0.1
        return {
            "temperature": float(ps.get("temperature", default_temp)),
            "top_p": ps.get("top_p") if self.prompt_profile == "hy_mt3" else None,
            "top_k": ps.get("top_k") if self.prompt_profile == "hy_mt3" else None,
            "repeat_penalty": ps.get("repetition_penalty") if self.prompt_profile == "hy_mt3" else None,
        }

    def _validate_item_translation(
        self, item: BatchItem, raw_zh: str, protected_map: dict[str, ProtectedText]
    ) -> tuple[str | None, str | None]:
        prot = protected_map[item.sentence_id]
        raw_zh = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", raw_zh or "")
        restored, missing_tokens = restore_text(raw_zh, prot, strict=True)
        if missing_tokens:
            token_names = ", ".join(f"__AC{k}__" for k in missing_tokens[:8])
            return None, f"句子 {item.sentence_id} 的占位符 {token_names} 数量不正确（须原样且恰好出现一次）。"
        if TOKEN_RE.search(restored):
            return None, f"句子 {item.sentence_id} 存在残留异常占位符。"
        if item.kind not in ("formula", "reference") and not is_non_sentence_label(item.source_text) and looks_untranslated(item.source_text, restored):
            return None, f"句子 {item.sentence_id} 未翻译成中文。"
        if item.kind not in ("formula", "reference") and looks_corrupt_json_leak(restored):
            return None, f"句子 {item.sentence_id} 译文混入了 JSON 结构符（如 }}, {{ 或 }}]）。请只输出纯中文译文，不要输出任何 JSON 或花括号分隔符。"
        src_nums = _numeric_counter(item.source_text)
        dst_nums = _numeric_counter(restored)
        # Inline math sets/indices like {0,1,2,3} or subscript runs extracted as ',03' produce tiny index
        # integers (0-9) that models legitimately reformat or fold into ranges; never stall retries on them.
        # Real scientific values (decimals, integers >= 10, percentages) stay strictly enforced.
        has_math_context = bool(
            re.search(r"[∈⊙∑∫βγλασ{}_←→±~]|\d\s*[–-]\s*[a-zA-Z]|,\d{2}(?!\d)|\d,\d", item.source_text)
        )
        missing_nums = []
        for num, cnt in src_nums.items():
            if has_math_context and "." not in num and num.isdigit() and int(num) < 10:
                continue
            if dst_nums.get(num, 0) < cnt:
                missing_nums.append(num)
        if missing_nums:
            return None, (
                f"句子 {item.sentence_id} 遗漏或改动了数值：{', '.join(missing_nums[:8])}。"
                "请确保这些数值原样出现在译文中且数值不变。"
            )
        missing_codes = [t for t in _code_num_tokens(item.source_text) if t not in restored]
        if missing_codes:
            return None, (
                f"句子 {item.sentence_id} 遗漏了化学式或型号标识：{', '.join(missing_codes[:6])}，请原样保留。"
            )
        return restored, None

    async def _translate_batch_once(
        self,
        items: list[BatchItem],
        protected_map: dict[str, ProtectedText],
        context_before: str,
        context_after: str,
        section_title: str,
        style: str,
        sampling: dict[str, Any],
        retry_feedback: str = "",
        original_sources: dict[str, str] | None = None,
    ) -> tuple[list[TranslationOutput], list[BatchItem], str, dict[str, str]]:
        messages = build_prompt_messages(
            items=items,
            context_before=context_before,
            context_after=context_after,
            section_title=section_title,
            style=style,
            retry_feedback=retry_feedback,
            profile=self.prompt_profile,
        )
        max_input_chars = sum(len(protected_map[i.sentence_id].text) for i in items)
        max_tokens = min(3200, max(700, int(max_input_chars * 1.3) + len(items) * 160))
        raw = await self.provider.chat(
            messages,
            max_tokens=max_tokens,
            temperature=sampling["temperature"],
            json_mode=True,
            top_p=sampling["top_p"],
            top_k=sampling["top_k"],
            repeat_penalty=sampling["repeat_penalty"],
        )
        expected_ids = [i.sentence_id for i in items]
        parsed = parse_model_payload(raw, expected_ids)

        good: list[TranslationOutput] = []
        bad: list[BatchItem] = []
        problems: list[str] = []

        for item in items:
            sid = item.sentence_id
            if sid not in parsed:
                bad.append(item)
                problems.append(f"模型遗漏了句子 ID {sid}，请补上该句。")
                continue
            view_item = BatchItem(sid, (original_sources or {}).get(sid, item.source_text), item.kind)
            restored, err = self._validate_item_translation(view_item, parsed[sid], protected_map)
            if err:
                bad.append(item)
                problems.append(err)
            else:
                assert restored is not None
                good.append(
                    TranslationOutput(sentence_id=sid, translation=restored, warning=None)
                )

        return good, bad, "；".join(problems[:4]), {}

    async def _translate_single_plain(
        self,
        item: BatchItem,
        protected_map: dict[str, ProtectedText],
        context_before: str,
        context_after: str,
        section_title: str,
        style: str,
        sampling: dict[str, Any],
        original_source: str,
        max_attempts: int = 2,
    ) -> tuple[TranslationOutput | None, str]:
        prot = protected_map[item.sentence_id]
        feedback = ""
        last_err = "单句直译未通过校验"
        for _ in range(max_attempts):
            messages = build_single_prompt_messages(
                protected_text=prot.text,
                context_before=context_before,
                context_after=context_after,
                section_title=section_title,
                style=style,
                retry_feedback=feedback,
                profile=self.prompt_profile,
            )
            raw = await self.provider.chat(
                messages,
                max_tokens=max(400, int(len(prot.text) * 1.4) + 200),
                temperature=sampling["temperature"],
                json_mode=False,
                top_p=sampling["top_p"],
                top_k=sampling["top_k"],
                repeat_penalty=sampling["repeat_penalty"],
            )
            try:
                text = parse_single_output(raw)
            except TranslationValidationError as exc:
                feedback = exc.message
                continue
            view_item = BatchItem(item.sentence_id, original_source, item.kind)
            restored, err = self._validate_item_translation(view_item, text, protected_map)
            if err:
                feedback = err
                last_err = err
                continue
            assert restored is not None
            return TranslationOutput(sentence_id=item.sentence_id, translation=restored, warning=None), ""
        return None, last_err

    async def _translate_single_unmasked(
        self,
        item: BatchItem,
        original_source: str,
        context_before: str,
        context_after: str,
        section_title: str,
        style: str,
        sampling: dict[str, Any],
        max_attempts: int = 2,
    ) -> tuple[TranslationOutput | None, str]:
        """Last-resort plain-text translation on the ORIGINAL text (no __AC placeholders to drop).

        Still strictly verifies no leftover placeholders, translation into Chinese, all numbers,
        chemical/model codes, and verbatim URLs / DOIs / numeric bracket citations.
        """
        prot_empty = ProtectedText(text=original_source, tokens=[], labels=[])
        view_item = BatchItem(item.sentence_id, original_source, item.kind)
        literals = [
            m.group(0).rstrip(".,;:")
            for m in re.finditer(
                r"(?:https?://|www\.)[^\s<>\"'\]]+|\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+|\[(?:\s*\d+\s*(?:[-–—,;]\s*\d+\s*)*)\]",
                original_source,
                flags=re.IGNORECASE,
            )
            if m.group(0).strip()
        ]
        feedback = ""
        last_err = "原文直译未通过关键内容校验"
        for _ in range(max_attempts):
            messages = build_single_prompt_messages(
                protected_text=original_source,
                context_before=context_before,
                context_after=context_after,
                section_title=section_title,
                style=style,
                retry_feedback=feedback,
                profile=self.prompt_profile,
            )
            raw = await self.provider.chat(
                messages,
                max_tokens=max(400, int(len(original_source) * 1.4) + 200),
                temperature=sampling["temperature"],
                json_mode=False,
                top_p=sampling["top_p"],
                top_k=sampling["top_k"],
                repeat_penalty=sampling["repeat_penalty"],
            )
            try:
                text = parse_single_output(raw)
            except TranslationValidationError as exc:
                feedback = exc.message
                continue
            restored, err = self._validate_item_translation(view_item, text, {item.sentence_id: prot_empty})
            if err:
                feedback = err
                last_err = err
                continue
            assert restored is not None
            missing_lit = [lit for lit in literals if lit not in restored]
            if missing_lit:
                last_err = f"原文直译遗漏关键引用/链接：{', '.join(missing_lit[:4])}。"
                feedback = last_err + "请将 DOI、URL、引用编号原样写入译文。"
                continue
            return TranslationOutput(sentence_id=item.sentence_id, translation=restored, warning=None), ""
        return None, last_err

    async def translate_batch(
        self,
        items: list[BatchItem],
        context_before: str = "",
        context_after: str = "",
        section_title: str = "",
        style: str = "academic",
        temperature: float | None = None,
        max_attempts: int = 3,
        provider_settings: dict[str, Any] | None = None,
    ) -> tuple[list[TranslationOutput], dict[str, str]]:
        ps = dict(provider_settings or {})
        if temperature is not None:
            ps["temperature"] = temperature
        if getattr(self.provider, "kind", None) == "ct2_nmt":
            return await self._translate_batch_nmt(
                items,
                provider_settings=ps,
            )
        if self.prompt_profile == "plamo_pfml3" and getattr(self.provider, "complete_text", None) is not None:
            return await self._translate_batch_plamo(
                items,
                provider_settings=ps,
            )
        sampling = self._sampling(ps)

        protected_map: dict[str, ProtectedText] = {}
        outputs: list[TranslationOutput] = []
        failures: dict[str, str] = {}
        to_translate: list[BatchItem] = []

        for item in items:
            # Never spend LLM retries translating pure numeric table rows, or references when preserve_references is on.
            if item.kind == "formula" or is_dense_numeric_data(item.source_text) or (item.kind != "heading" and (is_non_sentence_label(item.source_text) or is_code_config_label(item.source_text) or is_pseudocode_statement(item.source_text) or is_person_name_list(item.source_text))):
                outputs.append(TranslationOutput(sentence_id=item.sentence_id, translation=item.source_text))
                continue
            zh_head = local_heading_translation(item.source_text)
            if zh_head is not None and (item.kind == "heading" or re.fullmatch(r"\s*(?:\d+(?:\.\d+)*)?\.?\s*[A-Za-z &\-]+\s*", item.source_text)):
                outputs.append(TranslationOutput(sentence_id=item.sentence_id, translation=zh_head))
                continue
            prot = protect_text(item.source_text)
            remaining = TOKEN_RE.sub("", prot.text)
            if len(WORD_RE.findall(remaining)) == 0:
                restored, missing = restore_text(prot.text, prot, strict=True)
                if not missing and restored.strip():
                    outputs.append(TranslationOutput(sentence_id=item.sentence_id, translation=restored))
                    continue
            protected_map[item.sentence_id] = prot
            to_translate.append(BatchItem(item.sentence_id, prot.text, item.kind))

        # Note: item.source_text sent into prompts must be protected text; validation uses original text.
        original_sources = {i.sentence_id: i.source_text for i in items}

        async def run_group(group: list[BatchItem], depth: int) -> None:
            if not group:
                return
            pending = list(group)
            feedback = ""
            last_error = "模型输出未通过完整性检查"
            for attempt in range(max_attempts):
                try:
                    good, bad, fb, _extra = await self._translate_batch_once(
                        items=pending,
                        protected_map=protected_map,
                        context_before=context_before,
                        context_after=context_after,
                        section_title=section_title,
                        style=style,
                        sampling=sampling,
                        retry_feedback=feedback,
                        original_sources=original_sources,
                    )
                except ModelError:
                    raise
                except TranslationValidationError as exc:
                    good, bad, fb, _extra = [], list(pending), exc.message, {}

                outputs.extend(good)
                pending = bad
                feedback = fb
                last_error = fb or last_error
                if not pending:
                    return

            if len(pending) > 1 and depth < 3:
                mid = max(1, len(pending) // 2)
                await run_group(pending[:mid], depth + 1)
                await run_group(pending[mid:], depth + 1)
                return

            # Single-sentence native plain-text fallback for stubborn cases.
            for item in pending:
                single_out, s_err = await self._translate_single_plain(
                    item=item,
                    protected_map=protected_map,
                    context_before=context_before,
                    context_after=context_after,
                    section_title=section_title,
                    style=style,
                    sampling=sampling,
                    original_source=original_sources.get(item.sentence_id, item.source_text),
                    max_attempts=1,
                )
                if single_out is None:
                    # Placeholders are only an internal aid: if they cause repeated failures on a stubborn
                    # short label/fragment, translate original text directly with strict literal checks.
                    single_out, u_err = await self._translate_single_unmasked(
                        item=item,
                        original_source=original_sources.get(item.sentence_id, item.source_text),
                        context_before=context_before,
                        context_after=context_after,
                        section_title=section_title,
                        style=style,
                        sampling=sampling,
                        max_attempts=2,
                    )
                    if single_out is None and u_err:
                        s_err = f"{s_err}；{u_err}"
                if single_out is not None:
                    outputs.append(single_out)
                else:
                    src_orig = original_sources.get(item.sentence_id, item.source_text)
                    if is_table_header_list_row(src_orig) or is_code_config_label(src_orig) or is_pseudocode_statement(src_orig):
                        # Pure dataset/model/code config labels are non-prose labels: keep verbatim instead of failing page.
                        outputs.append(TranslationOutput(sentence_id=item.sentence_id, translation=src_orig))
                    else:
                        failures[item.sentence_id] = (
                            f"本地模型多次输出未通过完整性检查（{(s_err or last_error)[:90]}）。原文与已完成译文已保留，可稍后重试。"
                        )

        await run_group(to_translate, 0)

        order_map = {item.sentence_id: idx for idx, item in enumerate(items)}
        outputs.sort(key=lambda o: order_map.get(o.sentence_id, 0))
        return outputs, failures

    async def _translate_batch_plamo(
        self,
        items: list[BatchItem],
        provider_settings: dict[str, Any] | None = None,
    ) -> tuple[list[TranslationOutput], dict[str, str]]:
        """Tuned PLaMo PFML3 direct path: per-sentence PFML3 prompts with bounded parallelism (matches llama KV slots),
        source ligature/space cleanup, dynamic max_tokens, safe output normalization and semantic literal checks.

        Never uses JSON wrappers (PLaMo is a translation-only model, not instruction-tuned), never injects user
        glossaries or fake few-shot history pairs, and never splices fragmented clauses back together.
        """
        complete_fn = getattr(self.provider, "complete_text", None)
        if complete_fn is None:
            raise ModelError("config", "当前模型服务不支持 PFML3 直连翻译接口。")

        ps = provider_settings or {}
        conc = max(1, min(4, int(ps.get("plamo_parallelism") or 4)))
        sem = asyncio.Semaphore(conc)

        results_by_id: dict[str, tuple[str, str | None]] = {}
        to_translate: list[BatchItem] = []

        for item in items:
            src = item.source_text
            if item.kind == "formula" or is_dense_numeric_data(src) or (item.kind != "heading" and (is_non_sentence_label(src) or is_table_header_list_row(src) or is_code_config_label(src) or is_pseudocode_statement(src) or is_person_name_list(src))):
                results_by_id[item.sentence_id] = (src, None)
                continue
            zh_head = local_heading_translation(src)
            if zh_head is not None and (item.kind == "heading" or re.fullmatch(r"\s*(?:\d+(?:\.\d+)*)?\.?\s*[A-Za-z &\-]+\s*", src)):
                results_by_id[item.sentence_id] = (zh_head, None)
                continue
            to_translate.append(item)

        async def _one(item: BatchItem) -> None:
            clean_src = _plamo_clean_source(item.source_text)
            if not clean_src:
                results_by_id[item.sentence_id] = (item.source_text, None)
                return
            mt = max(96, min(768, int(len(clean_src.split()) * 2.5) + 64))
            prompt = _plamo_pfml3_prompt(clean_src)
            async with sem:
                try:
                    raw = await complete_fn(prompt, max_tokens=mt, temperature=0.0, stop=_PLAMO_STOP_TOKENS)
                    best = _plamo_clean_output(raw)
                    m1 = len(_plamo_missing_literals(clean_src, best))
                    if m1 > 0:
                        raw2 = await complete_fn(prompt, max_tokens=min(768, mt + 128), temperature=0.2, stop=_PLAMO_STOP_TOKENS)
                        cand = _plamo_clean_output(raw2)
                        if len(_plamo_missing_literals(clean_src, cand)) < m1:
                            best = cand
                    missing = _plamo_missing_literals(clean_src, best)
                    if not best.strip():
                        results_by_id[item.sentence_id] = (item.source_text, "模型该句返回为空，已保留原文。")
                    else:
                        warn = "个别数值或链接与原文不完全一致，建议核对。" if missing else None
                        results_by_id[item.sentence_id] = (best, warn)
                except ModelError as exc:
                    if exc.kind in ("offline", "crash"):
                        raise
                    results_by_id[item.sentence_id] = ("", None)
                except Exception:
                    results_by_id[item.sentence_id] = ("", None)

        # Run concurrently but preserve ModelError propagation for server-down cases: use tasks and inspect.
        tasks = [asyncio.create_task(_one(it)) for it in to_translate]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        except BaseException:
            for t in tasks:
                if not t.done():
                    t.cancel()
            raise

        failures: dict[str, str] = {}
        fatal_offline: ModelError | None = None
        for it, r in zip(to_translate, results):
            if isinstance(r, BaseException):
                if isinstance(r, ModelError) and r.kind in ("offline", "crash") and fatal_offline is None:
                    fatal_offline = r
                else:
                    failures[it.sentence_id] = f"模型重译该句异常：{str(r)[:120]}"
                continue
            txt, warn = results_by_id.get(it.sentence_id, ("", None))
            if not txt:
                failures[it.sentence_id] = "本地模型该句未返回有效译文，原文已保留，可稍后重试。"
                continue
            results_by_id[it.sentence_id] = (txt, warn)

        if fatal_offline is not None:
            raise fatal_offline

        pos_map = {it.sentence_id: i for i, it in enumerate(items)}
        out_ids = list(results_by_id.keys())
        out_ids.sort(key=lambda sid: pos_map.get(sid, 0))
        all_out = [TranslationOutput(sentence_id=sid, translation=results_by_id[sid][0], warning=results_by_id[sid][1]) for sid in out_ids]
        return all_out, failures

    async def _translate_batch_nmt(
        self,
        items: list[BatchItem],
        provider_settings: dict[str, Any] | None = None,
    ) -> tuple[list[TranslationOutput], dict[str, str]]:
        """Direct CTranslate2 + OPUS-MT translation with verbatim literal segmentation and splicing."""
        from .nmt_service import join_nmt_pieces, segment_text_for_nmt

        ps = provider_settings or {}
        beam = ps.get("nmt_beam_size")
        translate_fn = getattr(self.provider, "translate_texts", None)
        if translate_fn is None:
            raise ModelError("config", "当前提供方不是 CTranslate2 本地机翻。")

        results_by_id: dict[str, tuple[str, str | None]] = {}
        flat_prose: list[str] = []
        # Per item: list of (is_verbatim, literal_or_flat_index, original_text_for_verbatim)
        per_item: dict[str, list[tuple[bool, int | str, str]]] = {}
        order: list[str] = []

        for item in items:
            src = item.source_text
            # Identical non-prose protections to the LLM route: formulas, numeric rows, code/config,
            # pseudocode, person-name lists and standard headings never hit the NMT model.
            if item.kind == "formula" or is_dense_numeric_data(src) or (item.kind != "heading" and (is_non_sentence_label(src) or is_table_header_list_row(src) or is_code_config_label(src) or is_pseudocode_statement(src) or is_person_name_list(src))):
                results_by_id[item.sentence_id] = (src, None)
                continue
            zh_head = local_heading_translation(src)
            if zh_head is not None and (item.kind == "heading" or re.fullmatch(r"\s*(?:\d+(?:\.\d+)*)?\.?\s*[A-Za-z &\-]+\s*", src)):
                results_by_id[item.sentence_id] = (zh_head, None)
                continue

            raw_pieces = segment_text_for_nmt(src)
            entries: list[tuple[bool, int | str, str]] = []
            for is_lit, content in raw_pieces:
                # Literals and segments without English letters (pure numbers / operators / punctuation)
                # are never sent to NMT — they stay byte-for-byte verbatim.
                if is_lit or not re.search(r"[A-Za-z]", content):
                    entries.append((True, content, content))
                else:
                    idx = len(flat_prose)
                    flat_prose.append(content.strip())
                    entries.append((False, idx, content))
            per_item[item.sentence_id] = entries
            order.append(item.sentence_id)

        translated_flat: list[str] = []
        if flat_prose:
            # Strip leading/trailing whitespace sent to NMT so SentencePiece sees clean word boundaries.
            translated_flat = await translate_fn(flat_prose, beam_size=beam)
            if len(translated_flat) < len(flat_prose):
                translated_flat = list(translated_flat) + [""] * (len(flat_prose) - len(translated_flat))

        failures: dict[str, str] = {}
        for item in items:
            sid = item.sentence_id
            if sid in results_by_id:
                txt, warn = results_by_id[sid]
                results_by_id[sid] = (txt or item.source_text, warn)
                continue
            entries = per_item.get(sid, [])
            pieces: list[tuple[bool, str]] = []
            for is_verbatim, key, orig in entries:
                if is_verbatim:
                    pieces.append((True, str(key)))
                else:
                    z = translated_flat[int(key)] if int(key) < len(translated_flat) else ""
                    # Extreme edge-case fallback: never emit an empty sentence for non-empty prose.
                    pieces.append((False, z if z.strip() else orig.strip()))
            joined = join_nmt_pieces(pieces).strip() or item.source_text

            warning: str | None = None
            if len(WORD_RE.findall(item.source_text)) >= 4 and len(CJK_RE.findall(joined)) == 0:
                warning = "本地机翻该句未产生中文字符（含较多专名或缩写），可在编辑中修改或切换本地大模型重译。"

            results_by_id[sid] = (joined, warning)

        # All items (both pre-filtered and NMT-translated) returned in original input order.
        pos_map = {it.sentence_id: i for i, it in enumerate(items)}
        all_out = [TranslationOutput(sentence_id=sid, translation=results_by_id[sid][0], warning=results_by_id[sid][1]) for sid in results_by_id]
        all_out.sort(key=lambda o: pos_map.get(o.sentence_id, 0))
        return all_out, failures
