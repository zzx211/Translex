from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pymupdf
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from ..db import Database
from ..utils import AppError, json_loads, sanitize_filename, utc_now
from .document_service import DocumentService

logger = logging.getLogger(__name__)

TOKEN_WRAP_RE = re.compile(r"\s+|[A-Za-z0-9]+(?:[._/\-'][A-Za-z0-9]+)*|[^\x00-\x7f]|.", re.DOTALL)
CLOSING_PUNCT = set("，。！？；：、）》】”’,.!?;:%°)")

# XML 1.0 (and therefore DOCX via lxml) only allows TAB, LF and CR among control characters.
# PDF text layers frequently carry NUL, BEL, vertical-tab, form-feed, C0/C1 control codes or noncharacters.
_EXPORT_DISALLOWED_RE = re.compile(
    r"[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufdd0-\ufdef\ufffe\uffff]"
)


def clean_export_text(value: Any) -> str:
    """Make extracted text safe for DOCX XML, PDF embedding and plain-text Markdown.

    Form-feed (\\x0c) maps to a line break and vertical-tab (\\x0b) to a space so words
    separated by PDF layout control codes are not glued together; TAB/LF/CR are kept.
    """
    if value is None:
        return ""
    s = str(value).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\x0c", "\n").replace("\x0b", " ")
    s = _EXPORT_DISALLOWED_RE.sub("", s)
    # Also filter XML 1.0 noncharacters (e.g. U+1FFFE/U+1FFFF in any Unicode plane)
    return "".join(ch for ch in s if (ord(ch) & 0xFFFE) != 0xFFFE)


@dataclass
class ExportUnit:
    page_number: int
    paragraph_id: str | None
    kind: str
    source_text: str
    target_text: str
    has_translation: bool
    sentence_ids: list[str]
    order_index: float


def wrap_lines(text: str, font: pymupdf.Font, fontsize: float, max_width: float) -> list[str]:
    lines: list[str] = []
    cur = ""
    for raw_tok in TOKEN_WRAP_RE.findall(text):
        tok = raw_tok
        if tok.isspace():
            if cur and not cur.endswith(" "):
                tok = " "
            else:
                continue
        # Split overly long tokens (e.g. bare URLs without spaces) character by character.
        if font.text_length(tok, fontsize=fontsize) > max_width:
            pieces = []
            buf = ""
            for ch in tok:
                if font.text_length(buf + ch, fontsize=fontsize) > max_width and buf:
                    pieces.append(buf)
                    buf = ch
                else:
                    buf += ch
            if buf:
                pieces.append(buf)
        else:
            pieces = [tok]

        for idx, piece in enumerate(pieces):
            candidate = cur + piece
            if not cur.strip() and piece == " ":
                continue
            if font.text_length(candidate, fontsize=fontsize) > max_width and cur.strip():
                if piece.strip() and piece[0] in CLOSING_PUNCT and font.text_length(candidate, fontsize=fontsize) <= max_width + fontsize * 1.5:
                    cur = candidate
                    continue
                lines.append(cur.rstrip())
                cur = "" if piece.isspace() else piece.lstrip()
            else:
                cur = candidate
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [""]


class PdfWriter:
    def __init__(self, doc_title: str):
        self.doc = pymupdf.open()
        self.font = pymupdf.Font("china-s")
        self.doc_title = doc_title[:60]
        self.width = 595.28
        self.height = 841.89
        self.left = 52.0
        self.right = 52.0
        self.top = 58.0
        self.bottom = 58.0
        self.page = None
        self.tw = None
        self.y = self.top
        self.page_index = 0
        self._new_page()

    def _new_page(self) -> None:
        if self.page is not None and self.tw is not None:
            self._draw_header_footer()
            self.tw.write_text(self.page)
        self.page = self.doc.new_page(width=self.width, height=self.height)
        self.tw = pymupdf.TextWriter(self.page.rect)
        self.y = self.top
        self.page_index += 1

    def _draw_header_footer(self) -> None:
        assert self.page is not None and self.tw is not None
        self.tw.append(
            (self.left, 32),
            self.doc_title,
            font=self.font,
            fontsize=8.5,
        )
        footer = f"第 {self.page_index} 页"
        fw = self.font.text_length(footer, fontsize=8.5)
        self.tw.append(
            ((self.width - fw) / 2, self.height - 26),
            footer,
            font=self.font,
            fontsize=8.5,
        )

    def _ensure_line(self, line_step: float) -> None:
        if self.y + line_step > self.height - self.bottom:
            self._new_page()

    def add_space(self, points: float) -> None:
        self.y += points

    def add_paragraph(
        self,
        text: str,
        size: float = 11.0,
        leading: float = 1.55,
        color: tuple[float, float, float] = (0.12, 0.13, 0.14),
        space_before: float = 0.0,
        space_after: float = 6.0,
        indent: float = 0.0,
        background: tuple[float, float, float] | None = None,
        keep_together: bool = False,
    ) -> None:
        self.add_space(space_before)
        max_width = self.width - self.left - self.right - indent
        lines = wrap_lines(text, self.font, size, max_width)
        line_step = size * leading

        if keep_together and len(lines) * line_step < self.height - self.top - self.bottom:
            needed = len(lines) * line_step + size * 0.4
            if self.y + needed > self.height - self.bottom:
                self._new_page()

        for line in lines:
            self._ensure_line(line_step)
            assert self.page is not None and self.tw is not None
            if background is not None:
                self.page.draw_rect(
                    pymupdf.Rect(self.left + indent - 4, self.y - size * 0.2, self.width - self.right + 4, self.y + line_step - 2),
                    color=None,
                    fill=background,
                    overlay=False,
                )
            self.tw.append((self.left + indent, self.y + size), line, font=self.font, fontsize=size)
            self.y += line_step
        self.add_space(space_after)

    def add_page_divider(self, page_number: int) -> None:
        if self.y > self.top + 20:
            self.add_space(8)
            self._ensure_line(20)
            if self.page is not None:
                self.page.draw_line(
                    (self.left, self.y), (self.width - self.right, self.y),
                    color=(0.86, 0.87, 0.86), width=0.7,
                )
            self.y += 6
        self.add_paragraph(
            f"— 原文第 {page_number} 页 —",
            size=8.5,
            color=(0.45, 0.48, 0.46),
            space_before=0,
            space_after=8,
            keep_together=True,
        )

    def save(self, path: Path) -> None:
        self._draw_header_footer()
        if self.tw is not None and self.page is not None:
            self.tw.write_text(self.page)
        try:
            self.doc.subset_fonts(verbose=False)
        except Exception:
            try:
                self.doc.subset_fonts()
            except Exception:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.pdf")
        self.doc.save(str(tmp), garbage=4, deflate=True)
        self.doc.close()
        tmp.replace(path)


class ExportService:
    def __init__(self, db: Database, doc_service: DocumentService, paths):
        self.db = db
        self.doc_service = doc_service
        self.paths = paths

    def rebind_paths(self, paths) -> None:
        self.paths = paths

    def collect_units(
        self,
        doc_id: str,
        mode: str = "bilingual",
        start_page: int | None = None,
        end_page: int | None = None,
        include_untranslated: bool = True,
    ) -> tuple[dict[str, Any], list[ExportUnit]]:
        doc_row = self.doc_service.get_row(doc_id)
        if doc_row["deleted_at"] is not None:
            raise AppError(400, "文献在回收站中，请先恢复后再导出。", "DOCUMENT_IN_TRASH")
        if mode not in ("bilingual", "zh", "en"):
            raise AppError(400, "导出内容模式仅支持 bilingual、zh 或 en。", "INVALID_EXPORT_MODE")

        page_count = max(1, int(doc_row["page_count"] or 1))
        sp = max(1, min(int(start_page or 1), page_count))
        ep = max(sp, min(int(end_page or page_count), page_count))
        doc_row["page_count"] = page_count

        rows = self.db.query_all(
            "SELECT g.*, p.status AS page_status FROM alignment_groups g "
            "LEFT JOIN pages p ON p.document_id=g.document_id AND p.page_number=g.page_number "
            "WHERE g.document_id=? AND g.page_number BETWEEN ? AND ? ORDER BY g.page_number ASC, g.order_index ASC, g.rowid ASC",
            (doc_id, sp, ep),
        )
        # Fetch sentences once for document slice (avoids N+1 queries).
        srows = self.db.query_all(
            "SELECT * FROM sentences WHERE document_id=? AND page_number BETWEEN ? AND ?",
            (doc_id, sp, ep),
        )
        s_map = {s["sentence_id"]: s for s in srows}

        units: list[ExportUnit] = []
        covered: set[str] = set()
        for g in rows:
            ids = json_loads(g["source_sentence_ids"], []) or []
            members = [s_map[sid] for sid in ids if sid in s_map]
            if not members:
                continue
            for m in members:
                covered.add(m["sentence_id"])
            kind = members[0]["kind"]
            source_text = " ".join(m["source_text"] for m in members)
            manual_or_custom = g["custom_translation"] is not None or any(m["is_manually_edited"] for m in members)
            finals = [m["final_translation"] for m in members if m["final_translation"] is not None]
            if g["custom_translation"] is not None:
                target = g["custom_translation"]
                has_trans = True
            elif len(finals) == len(members) and all(f is not None for f in finals):
                target = "".join(f for f in finals) if not any(f.endswith(" ") for f in finals) else " ".join(finals)
                # Better Chinese joining without losing space-needed English tokens:
                target = self._join_zh_translations(finals)
                has_trans = True
            else:
                target = ""
                has_trans = False

            if not has_trans and include_untranslated and mode in ("bilingual", "zh"):
                target = f"[未翻译] {source_text}"
            units.append(
                ExportUnit(
                    page_number=int(g["page_number"]),
                    paragraph_id=g["paragraph_id"],
                    kind=kind,
                    source_text=clean_export_text(source_text),
                    target_text=clean_export_text(target),
                    has_translation=has_trans or include_untranslated,
                    sentence_ids=ids,
                    order_index=float(g["order_index"]),
                )
            )

        # Include any orphaned sentences safely.
        for s in srows:
            if s["sentence_id"] not in covered and sp <= s["page_number"] <= ep:
                has_t = s["final_translation"] is not None
                target = s["final_translation"] or (f"[未翻译] {s['source_text']}" if include_untranslated else "")
                units.append(
                    ExportUnit(
                        page_number=s["page_number"], paragraph_id=s["paragraph_id"], kind=s["kind"],
                        source_text=clean_export_text(s["source_text"]), target_text=clean_export_text(target), has_translation=has_t,
                        sentence_ids=[s["sentence_id"]], order_index=float(s["order_index"] * 10),
                    )
                )
        units.sort(key=lambda u: (u.page_number, u.order_index, u.sentence_ids[0]))
        doc_row["export_start_page"] = sp
        doc_row["export_end_page"] = ep
        doc_row["export_mode"] = mode
        doc_row["manual_or_custom_units"] = sum(1 for u in units if u.has_translation)  # informational
        return doc_row, units

    @staticmethod
    def _join_zh_translations(parts: list[str]) -> str:
        out = ""
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if out and out[-1].isascii() and out[-1].isalnum() and p[0].isascii() and p[0].isalnum():
                out += " " + p
            else:
                out += p
        return out

    def export(
        self,
        doc_id: str,
        fmt: str,
        mode: str = "bilingual",
        start_page: int | None = None,
        end_page: int | None = None,
        include_untranslated: bool = True,
    ) -> tuple[Path, str, str]:
        fmt = fmt.lower().strip()
        if fmt in ("md", "markdown"):
            fmt = "markdown"
        elif fmt in ("docx", "word"):
            fmt = "docx"
        elif fmt != "pdf":
            raise AppError(400, "导出格式仅支持 pdf、markdown、docx。", "INVALID_EXPORT_FORMAT")

        doc_row, units = self.collect_units(doc_id, mode, start_page, end_page, include_untranslated)
        doc_row = {
            **doc_row,
            "title": clean_export_text(doc_row.get("title")),
            "authors": clean_export_text(doc_row.get("authors")),
            "doi": clean_export_text(doc_row.get("doi")),
        }
        export_dir = self.paths.exports_dir / doc_id
        export_dir.mkdir(parents=True, exist_ok=True)
        title_clean = sanitize_filename(doc_row["title"], "文献", max_length=70)
        title_clean = Path(title_clean).stem
        mode_label = {"bilingual": "中英对照", "zh": "纯中文", "en": "英文原文"}[mode]

        path = None
        try:
            if fmt == "pdf":
                filename = f"{title_clean}_{mode_label}.pdf"
                path = export_dir / f"{doc_id[:8]}-{new_stamp()}.pdf"
                self._build_pdf(doc_row, units, path, mode)
                media = "application/pdf"
            elif fmt == "docx":
                filename = f"{title_clean}_{mode_label}.docx"
                path = export_dir / f"{doc_id[:8]}-{new_stamp()}.docx"
                self._build_docx(doc_row, units, path, mode)
                media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            else:
                filename = f"{title_clean}_{mode_label}.md"
                path = export_dir / f"{doc_id[:8]}-{new_stamp()}.md"
                self._build_markdown(doc_row, units, path, mode)
                media = "text/markdown; charset=utf-8"
        except AppError:
            raise
        except Exception as exc:
            logger.exception("Export build failed (doc=%s, format=%s, mode=%s)", doc_id, fmt, mode)
            if path is not None:
                for tmp in (path, path.with_suffix(".tmp.docx"), path.with_suffix(".tmp.md")):
                    try:
                        if tmp.exists():
                            tmp.unlink()
                    except OSError:
                        pass
            raise AppError(500, f"导出文件生成失败：{exc}", "EXPORT_BUILD_FAILED") from exc

        return path, filename, media

    @staticmethod
    def _header_titles(doc_row: dict[str, Any], units: list[ExportUnit], mode: str) -> tuple[str, str | None]:
        title_unit = next((u for u in units if u.kind == "title"), None)
        main_src = title_unit.source_text if title_unit is not None else doc_row["title"]
        title_zh = None
        if title_unit is not None and title_unit.has_translation and title_unit.target_text:
            t = title_unit.target_text
            if not t.startswith("[未翻译]"):
                title_zh = t
        if mode == "zh":
            return (title_zh or doc_row["title"], None)
        return (main_src, title_zh if mode == "bilingual" else None)

    def _build_pdf(self, doc_row: dict[str, Any], units: list[ExportUnit], path: Path, mode: str) -> None:
        main_title, sub_title_zh = self._header_titles(doc_row, units, mode)
        writer = PdfWriter(main_title)
        writer.add_paragraph(main_title, size=17, leading=1.35, color=(0.1, 0.16, 0.15), space_after=4 if sub_title_zh else 6, keep_together=True)
        if sub_title_zh:
            writer.add_paragraph(sub_title_zh, size=14, leading=1.35, color=(0.12, 0.32, 0.26), space_after=6, keep_together=True)
        info_bits = []
        if doc_row.get("authors"):
            info_bits.append(str(doc_row["authors"]))
        if doc_row.get("doi"):
            info_bits.append(f"DOI: {doc_row['doi']}")
        if info_bits:
            writer.add_paragraph("  ·  ".join(info_bits)[:400], size=9.5, color=(0.4, 0.43, 0.42), space_after=4, keep_together=True)
        writer.add_paragraph(
            f"导出模式：{'中英对照' if mode=='bilingual' else ('纯中文' if mode=='zh' else '英文原文')}  ·  第 {doc_row['export_start_page']}–{doc_row['export_end_page']} 页",
            size=9,
            color=(0.45, 0.48, 0.46),
            space_after=8,
        )

        last_page = None
        last_para = None
        for u in units:
            if u.page_number != last_page:
                if last_page is not None:
                    writer.add_page_divider(u.page_number)
                else:
                    writer.add_space(2)
                last_page = u.page_number
            if u.kind == "title":
                last_para = None
                continue

            same_para = u.paragraph_id is not None and u.paragraph_id == last_para and u.kind in ("paragraph", "reference")
            para_gap = 1.5 if same_para else 7.0
            last_para = u.paragraph_id

            if u.kind == "heading":
                if mode != "zh":
                    writer.add_paragraph(u.source_text, size=12.5, leading=1.35, color=(0.12, 0.28, 0.25), space_before=10, space_after=2, keep_together=True)
                if mode != "en" and u.target_text:
                    writer.add_paragraph(u.target_text, size=12.5, leading=1.4, color=(0.08, 0.26, 0.22), space_after=6, keep_together=True)
            elif u.kind == "formula":
                writer.add_paragraph(u.source_text, size=10, leading=1.4, space_before=4, space_after=6, indent=12, background=(0.96, 0.965, 0.96), keep_together=True)
            elif u.kind == "caption":
                if mode != "zh":
                    writer.add_paragraph(u.source_text, size=9.5, leading=1.4, color=(0.35, 0.37, 0.38), space_before=4, space_after=2, keep_together=True)
                if mode != "en" and u.target_text:
                    writer.add_paragraph(u.target_text, size=9.5, leading=1.4, color=(0.3, 0.33, 0.32), space_after=6, keep_together=True)
            elif u.kind == "list_item":
                src = re.sub(r"^\s*([•●▪◦‣·]|\(?\d{1,2}[.)]|[a-z][.)])\s+", "", u.source_text)
                tgt = u.target_text
                if mode != "zh":
                    writer.add_paragraph("• " + src, size=10, leading=1.45, color=(0.28, 0.29, 0.3), space_before=3 if not same_para else 1, space_after=1, indent=10)
                if mode != "en" and tgt:
                    writer.add_paragraph("• " + tgt, size=10.8, leading=1.55, space_after=para_gap, indent=10)
            elif u.kind == "reference":
                # References preserved by default; still show manual edits if user made any.
                text = u.target_text if (mode == "zh" and u.has_translation) else u.source_text
                if mode == "bilingual" and u.has_translation and u.target_text != u.source_text:
                    writer.add_paragraph(u.source_text, size=9, leading=1.4, color=(0.3, 0.3, 0.32), space_before=2, space_after=1, indent=6)
                    writer.add_paragraph(u.target_text, size=9.5, leading=1.45, space_after=para_gap, indent=6)
                else:
                    writer.add_paragraph(text, size=9.5, leading=1.45, color=(0.25, 0.26, 0.27), space_before=2, space_after=para_gap, indent=6)
            elif u.kind == "footnote":
                if mode != "zh":
                    writer.add_paragraph(u.source_text, size=8.5, leading=1.35, color=(0.38, 0.39, 0.4), space_before=3 if not same_para else 1, space_after=1)
                if mode != "en" and u.target_text:
                    writer.add_paragraph(u.target_text, size=9, leading=1.4, color=(0.3, 0.31, 0.32), space_after=para_gap)
            else:
                if mode != "zh":
                    writer.add_paragraph(u.source_text, size=10, leading=1.5, color=(0.27, 0.29, 0.3), space_before=3 if not same_para else 1, space_after=2 if mode == "bilingual" else para_gap)
                if mode != "en" and u.target_text:
                    writer.add_paragraph(u.target_text, size=11, leading=1.6, color=(0.1, 0.12, 0.12), space_after=para_gap)

        writer.save(path)

    def _build_docx(self, doc_row: dict[str, Any], units: list[ExportUnit], path: Path, mode: str) -> None:
        d = DocxDocument()
        section = d.sections[0]
        from docx.shared import Cm

        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.2)

        def set_run_font(run, size: float, color=(0, 0, 0), bold: bool = False):
            run.font.name = "Times New Roman"
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.color.rgb = RGBColor(*color)
            rpr = run._element.get_or_add_rPr()
            rfonts = rpr.rFonts
            if rfonts is None:
                from docx.oxml import OxmlElement

                rfonts = OxmlElement("w:rFonts")
                rpr.insert(0, rfonts)
            rfonts.set(qn("w:eastAsia"), "宋体")

        normal = d.styles["Normal"]
        normal.font.name = "Times New Roman"
        normal.font.size = Pt(11)
        normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

        main_title, sub_title_zh = self._header_titles(doc_row, units, mode)
        title_p = d.add_paragraph()
        set_run_font(title_p.add_run(clean_export_text(main_title)), 18, (24, 40, 38), bold=True)
        if sub_title_zh:
            sub_p = d.add_paragraph()
            set_run_font(sub_p.add_run(clean_export_text(sub_title_zh)), 14, (28, 78, 64), bold=True)
        meta = []
        if doc_row.get("authors"):
            meta.append(f"作者：{doc_row['authors']}")
        if doc_row.get("doi"):
            meta.append(f"DOI: {doc_row['doi']}")
        meta.append(f"导出模式：{'中英对照' if mode=='bilingual' else ('纯中文' if mode=='zh' else '英文原文')}")
        mp = d.add_paragraph()
        set_run_font(mp.add_run(clean_export_text("  |  ".join(meta))[:500]), 9, (100, 105, 103))

        last_page = None
        last_para = None
        for u in units:
            if u.page_number != last_page:
                if last_page is not None:
                    pp = d.add_paragraph()
                    pp.paragraph_format.space_before = Pt(10)
                    set_run_font(pp.add_run(f"— 原文第 {u.page_number} 页 —"), 9, (120, 125, 122))
                last_page = u.page_number
                last_para = None
            if u.kind == "title":
                continue
            same_para = u.paragraph_id is not None and u.paragraph_id == last_para and u.kind in ("paragraph", "reference")
            last_para = u.paragraph_id

            def add_p(text: str, size: float, color=(30, 32, 32), bold=False, after=6, before=0, indent=0):
                text = clean_export_text(text)
                p = d.add_paragraph()
                p.paragraph_format.space_after = Pt(after)
                p.paragraph_format.space_before = Pt(before)
                p.paragraph_format.line_spacing = 1.4
                if indent:
                    p.paragraph_format.left_indent = Pt(indent)
                set_run_font(p.add_run(text), size, color, bold)
                return p

            if u.kind == "heading":
                size = 12.5
                if mode != "zh":
                    add_p(u.source_text, size, (30, 70, 62), bold=True, after=2, before=10)
                if mode != "en" and u.target_text:
                    add_p(u.target_text, size, (24, 60, 52), bold=True, after=6)
            elif u.kind == "formula":
                add_p(u.source_text, 10, (40, 40, 45), after=6, before=4, indent=12)
            elif u.kind in ("caption", "footnote", "reference"):
                size = 9 if u.kind != "caption" else 9.5
                if mode != "zh":
                    add_p(u.source_text, size, (90, 92, 94), after=1, before=2)
                if mode != "en" and u.target_text and (u.kind != "reference" or u.target_text != u.source_text or mode == "zh"):
                    add_p(u.target_text, size + 0.5, (55, 58, 58), after=4)
            else:
                if mode != "zh":
                    src = u.source_text
                    if u.kind == "list_item":
                        src = "• " + re.sub(r"^\s*([•●▪◦‣·]|\(?\d{1,2}[.)]|[a-z][.)])\s+", "", src)
                    add_p(src, 10, (70, 72, 74), after=2 if mode == "bilingual" else 5, before=2 if not same_para else 0, indent=10 if u.kind == "list_item" else 0)
                if mode != "en" and u.target_text:
                    tgt = u.target_text
                    if u.kind == "list_item":
                        tgt = "• " + tgt
                    add_p(tgt, 11, (25, 28, 28), after=2 if same_para else 7, indent=10 if u.kind == "list_item" else 0)

        tmp = path.with_suffix(".tmp.docx")
        d.save(str(tmp))
        tmp.replace(path)

    def _build_markdown(self, doc_row: dict[str, Any], units: list[ExportUnit], path: Path, mode: str) -> None:
        main_title, sub_title_zh = self._header_titles(doc_row, units, mode)
        out: list[str] = [f"# {main_title}", ""]
        if sub_title_zh:
            out.extend([f"**{sub_title_zh}**", ""])
        meta = []
        if doc_row.get("authors"):
            meta.append(f"作者：{doc_row['authors']}")
        if doc_row.get("doi"):
            meta.append(f"DOI：{doc_row['doi']}")
        meta.append(f"导出模式：{'中英对照' if mode=='bilingual' else ('纯中文' if mode=='zh' else '英文原文')}")
        meta.append(f"导出时间：{utc_now()}")
        out.extend(["> " + "  ·  ".join(meta), ""])

        last_page = None
        last_para = None
        for u in units:
            if u.page_number != last_page:
                out.extend(["", f"<!-- 原文第 {u.page_number} 页 -->", ""])
                last_page = u.page_number
                last_para = None
            if u.kind == "title":
                continue
            same_para = u.paragraph_id is not None and u.paragraph_id == last_para and u.kind in ("paragraph", "reference")
            last_para = u.paragraph_id

            sid_comment = f"<!-- sentence_ids: {', '.join(u.sentence_ids)} -->\n"

            def esc_md(text: str) -> str:
                # Escape leading markdown block markers only when not intentional heading.
                return clean_export_text(text).strip()

            if u.kind == "heading":
                if mode != "zh":
                    out.extend([f"## {esc_md(u.source_text)}", ""])
                if mode != "en" and u.target_text:
                    out.extend([f"**{esc_md(u.target_text)}**", ""])
            elif u.kind == "formula":
                out.extend([sid_comment.rstrip(), "```text", clean_export_text(u.source_text), "```", ""])
            elif u.kind == "caption":
                if mode != "zh":
                    out.extend([f"*{esc_md(u.source_text)}*", ""])
                if mode != "en" and u.target_text:
                    out.extend([f"*{esc_md(u.target_text)}*", ""])
            elif u.kind == "list_item":
                src = re.sub(r"^\s*([•●▪◦‣·]|\(?\d{1,2}[.)]|[a-z][.)])\s+", "", u.source_text)
                if mode != "zh":
                    out.extend([f"- {src}", ""])
                if mode != "en" and u.target_text:
                    out.extend([f"- {u.target_text}", ""])
            else:
                # Paragraph-level merging for cleaner Markdown when consecutive 1:1 groups belong to one paragraph.
                out.append(sid_comment.rstrip())
                if mode != "zh":
                    out.append(esc_md(u.source_text))
                    out.append("")
                if mode != "en" and u.target_text:
                    out.append(esc_md(u.target_text))
                    out.append("")

        tmp = path.with_suffix(".tmp.md")
        tmp.write_text("\n".join(out).strip() + "\n", encoding="utf-8")
        tmp.replace(path)


def content_disposition_header(filename: str) -> str:
    ascii_fallback = "export"
    ext = Path(filename).suffix
    if ext:
        ascii_fallback += ext
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"


def new_stamp() -> str:
    import time

    return str(int(time.time() * 1000))
