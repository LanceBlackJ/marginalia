"""统一的解析入口：MinerU 可用就用它，任何失败回退到规则解析（parse_pdf）。"""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from pathlib import Path
from typing import Callable

import pymupdf

from . import font_style, inline_letters, list_restore, mineru_adapter, mineru_client, section_templates
from .pdf_parser import _PARSE_LOCK, ParsedDoc, PdfError, clean_text, parse_pdf, repair_heading_spacing

log = logging.getLogger("paperdesk.parse")

_CAPTION_HEAD = re.compile(r"(?i)^\s*(?:table|figure|fig\.)\s+[A-Za-z0-9IVX]+(?:\s*[:.])?")
_CAPTION_LABEL = re.compile(r"(?i)\b(?:table|figure|fig\.)\s+[A-Za-z0-9IVX]+(?:\s*[:.])?")
_SECTION_PREFIX = re.compile(
    r"^\s*(?P<prefix>(?:\d+(?:\.\d+){0,4}|[A-Z](?:\.\d+)+|[IVX]{1,5}))\s*[.)]?\s+(?P<body>.+?)\s*$"
)


def _section_key(text: str) -> str:
    """比较小节标题正文，不把 PDF 文字层的编号差异算成不同标题。"""
    value = repair_heading_spacing(re.sub(r"\s+", " ", str(text or "")).strip())
    match = _SECTION_PREFIX.match(value)
    if match:
        value = match.group("body")
    return re.sub(r"[^\w\u4e00-\u9fff]+", " ", value.casefold()).strip()


def _section_letters_key(text: str) -> str:
    """用于识别标题中被 PDF 文字层插入的词内空格。

    例如同一页的原始文字层是 ``2. Related Work``，版面解析结果却
    可能变成 ``2. Rel ated Work``。这里只作为“同页、同编号、已经被
    识别成标题”时的二次证据，不对普通正文做全局去空格。
    """
    value = repair_heading_spacing(re.sub(r"\s+", " ", str(text or "")).strip())
    match = _SECTION_PREFIX.match(value)
    if match:
        value = match.group("body")
    return re.sub(r"[^A-Za-z\u4e00-\u9fff0-9]+", "", value.casefold())


def _pdf_section_candidates(path: Path) -> list[tuple[int, str, str]]:
    """从 PDF 原始文字层收集带编号标题，作为 MinerU 章节编号的校验源。

    MinerU 偶尔会把 ``3.1. Analysis`` 的父级 ``3.`` 丢掉，只返回
    ``1. Analysis``。标题正文仍然相同，因此用同页 PDF 文字层恢复完整编号；
    这一步只接受能和已识别章节正文精确对应的候选，不会把正文里的数字句子
    变成章节，也不依赖任何具体论文的标题。
    """
    candidates: list[tuple[int, str, str]] = []
    try:
        doc = pymupdf.open(str(path))
    except Exception:
        return candidates
    try:
        for page_no, page in enumerate(doc, 1):
            raw = page.get_text("dict")
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                line_texts: list[str] = []
                for line in block.get("lines", []):
                    text = clean_text("".join(str(span.get("text") or "") for span in line.get("spans", []))).strip()
                    if text:
                        line_texts.append(text)
                if not line_texts:
                    continue
                # 标题可能被 PDF 拆成两行；逐行和整块都尝试，但不跨文本块猜测。
                options = list(line_texts)
                if len(line_texts) > 1:
                    options.append(" ".join(line_texts))
                for text in options:
                    match = _SECTION_PREFIX.match(text)
                    if not match or len(match.group("body").strip()) < 2:
                        continue
                    prefix = match.group("prefix")
                    body = repair_heading_spacing(re.sub(r"\s+", " ", match.group("body")).strip())
                    candidates.append((page_no, prefix, f"{prefix}. {body}"))
    finally:
        doc.close()
    return candidates


def _restore_section_prefixes(parsed: ParsedDoc, path: Path) -> ParsedDoc:
    """用同页原始文字层恢复被 MinerU 截短的层级编号。"""
    candidates = _pdf_section_candidates(path)
    if not candidates:
        return parsed
    by_page: dict[int, list[tuple[str, str]]] = {}
    for page, prefix, title in candidates:
        by_page.setdefault(page, []).append((prefix, title))
    for section in parsed.sections:
        if section.title in {"首部信息", "正文"}:
            continue
        current = _SECTION_PREFIX.match(str(section.title or "").strip())
        if not current:
            continue
        current_key = _section_key(section.title)
        if not current_key:
            continue
        current_prefix = current.group("prefix")
        current_letters = _section_letters_key(section.title)
        matches = [
            item for item in by_page.get(section.page, [])
            if _section_key(item[1]) == current_key
            or (
                item[0] == current_prefix
                and current_letters
                and _section_letters_key(item[1]) == current_letters
            )
        ]
        if not matches:
            continue
        # 候选中优先保留层级更完整的编号；若当前已经正确，则不会产生变化。
        prefix, title = max(matches, key=lambda item: (item[0].count("."), len(item[0])))
        if title != section.title:
            section.title = title
        section.level = max(1, min(4, prefix.count(".") + 1))
    return parsed


def _repair_side_by_side_captions(parsed: ParsedDoc, path: Path) -> ParsedDoc:
    """从 PDF 文字层恢复被 MinerU 交错合并的并排图/表注。

    有些双栏页面把左栏和右栏的 caption 按行交错返回，形成
    “Table 3 ... Table 4 ...”的伪段落。对含有两个明确 caption
    起点的块，重新读取同一页的带坐标文字行，按水平列簇拆开；普通正文、
    单个 caption 和没有明确坐标证据的块保持不变。
    """
    changed = False
    expanded: list = []
    first_map: dict[int, int] = {}
    split_boxes: dict[int, list] = {}
    try:
        doc = pymupdf.open(str(path))
    except Exception:
        return parsed
    try:
        for passage in parsed.passages:
            text = str(passage.text or "")
            if passage.kind != "caption" or len(_CAPTION_LABEL.findall(text)) < 2:
                expanded.append(passage)
                continue
            if not (1 <= passage.page <= len(doc)):
                expanded.append(passage)
                continue
            page = doc[passage.page - 1]
            px0, py0, px1, py1 = passage.bbox
            lines: list[tuple[float, float, float, float, str]] = []
            raw = page.get_text("dict")
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = [s for s in line.get("spans", []) if s.get("text")]
                    if not spans:
                        continue
                    bx0, by0, bx1, by1 = line.get("bbox", (0, 0, 0, 0))
                    if bx1 <= px0 - 3 or bx0 >= px1 + 3 or by1 <= py0 - 3 or by0 >= py1 + 3:
                        continue
                    line_text = clean_text(" ".join(str(s.get("text") or "") for s in spans).strip())
                    if line_text:
                        lines.append((bx0, by0, bx1, by1, line_text))
            if len(lines) < 4:
                expanded.append(passage)
                continue
            lines.sort(key=lambda x: (x[0], x[1]))
            threshold = max(24.0, page.rect.width * 0.12)
            groups: list[list[tuple[float, float, float, float, str]]] = []
            centers: list[float] = []
            for line in lines:
                if not groups or line[0] - centers[-1] > threshold:
                    groups.append([line])
                    centers.append(line[0])
                else:
                    groups[-1].append(line)
                    centers[-1] = sum(item[0] for item in groups[-1]) / len(groups[-1])
            valid = [g for g in groups if any(_CAPTION_HEAD.match(line[4]) for line in g)]
            if len(valid) < 2:
                expanded.append(passage)
                continue
            valid.sort(key=lambda g: min(line[0] for line in g))
            first_map[id(passage)] = passage.ord
            split_boxes[id(passage)] = []
            for group in valid:
                group.sort(key=lambda x: x[1])
                box = (
                    min(line[0] for line in group), min(line[1] for line in group),
                    max(line[2] for line in group), max(line[3] for line in group),
                )
                split_boxes[id(passage)].append(box)
                words: list[str] = []
                for line in group:
                    current = line[4]
                    if words and words[-1].endswith("-") and current[:1].islower():
                        words[-1] = words[-1][:-1] + current
                    else:
                        words.append(current)
                expanded.append(replace(passage, text=clean_text(" ".join(words)), bbox=box))
            changed = True
        if not changed:
            return parsed
        ord_map: dict[int, int] = {}
        for new_ord, passage in enumerate(expanded):
            old_ord = passage.ord
            ord_map.setdefault(old_ord, new_ord)
            expanded[new_ord] = replace(passage, ord=new_ord)
        parsed.passages = expanded
        for eq in parsed.equations:
            eq.passage_ord = ord_map.get(eq.passage_ord, eq.passage_ord)
        for fig in parsed.figures:
            fig.caption_ord = ord_map.get(fig.caption_ord, fig.caption_ord) if fig.caption_ord is not None else None
        # 这是成功完成的版面修复，不是 PDF 解析失败。不要把它写入
        # ParsedDoc.warnings：reparse/importer 会把 warnings 展示到
        # papers.parse_error，前端随后会把 ready 论文误显示成“有错误”。
        # 修复本身已经体现在 passages/figures 中，不需要额外提示用户。
        return parsed
    finally:
        doc.close()


def _probe(path: Path) -> tuple[list[tuple[float, float]], dict, int]:
    """页面尺寸（显示方向）、文档元数据、文字层字符数。"""
    with _PARSE_LOCK:
        try:
            doc = pymupdf.open(str(path))
        except Exception as exc:  # noqa: BLE001
            raise PdfError(f"无法打开 PDF：{exc}") from exc
        try:
            if doc.needs_pass:
                raise PdfError("PDF 已加密")
            sizes = [(round(p.rect.width, 2), round(p.rect.height, 2)) for p in doc]
            chars = sum(len(doc[i].get_text()) for i in range(min(doc.page_count, 6)))
            return sizes, dict(doc.metadata or {}), chars
        finally:
            doc.close()


def parse_with_mineru(path: Path, say: Callable[[str], None] | None = None) -> ParsedDoc | None:
    """成功返回 ParsedDoc；MinerU 不可用、扫描件、结果太差都返回 None（调用方走规则解析）。"""
    if not mineru_client.available():
        return None
    try:
        sizes, meta_raw, chars = _probe(path)
        if chars < 200:        # 没有文字层的扫描件：沿用现有 OCR 流程
            return None
        mid = mineru_client.parse_pdf_file(path, say)
        parsed = mineru_adapter.build(mid, sizes, meta_raw)
        if len(parsed.passages) < 5:
            return None
        _restore_section_prefixes(parsed, path)
        section_templates.apply(parsed.sections)  # 按出版社版式修正章节层级（Results / Methods 下面是小节）
        list_restore.restore_lists_safe(parsed, path)
        inline_letters.add_letters_safe(parsed, path)  # 行内单个字母的变量（N、s、d…）补成公式
        font_style.annotate_safe(parsed, path)
        return _repair_side_by_side_captions(parsed, path)
    except Exception as exc:  # noqa: BLE001  MinerU 只是增强，任何失败都不影响导入
        log.warning("MinerU 解析失败，改用规则解析：%s", exc)
        if say:
            say("MinerU 解析失败，改用内置规则解析")
        return None


def parse_best(path: Path, say: Callable[[str], None] | None = None, **kwargs) -> ParsedDoc:
    parsed = parse_with_mineru(path, say)
    if parsed is not None:
        return parsed
    parsed = parse_pdf(path, **kwargs)
    return _repair_side_by_side_captions(_restore_section_prefixes(parsed, path), path)
