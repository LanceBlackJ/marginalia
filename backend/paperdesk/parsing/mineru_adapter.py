"""把 MinerU 的 middle_json 转成 ParsedDoc（与规则解析的产物同形，下游入库、阅读器、重新解析映射都不用改）。

MinerU 的块 bbox 是 0~1 的归一化坐标；这里乘以页面尺寸（PDF 点，显示方向，左上原点）。
块类型：doc_title / paragraph_title / text / ref_text / equation / image / chart / table / code，
以及要丢弃的 header / footer / page_number / aside_text。

行内公式 span 同时兼容 MinerU 旧版的 ``equation_inline`` 和当前中间 JSON
文档使用的 ``inline_equation``；两者都要在进入普通文字分支前转换成 LaTeX。
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser

from . import datablocks, inline_math, reflow
from .metadata import extract_metadata
from .pdf_parser import (
    ParsedDoc, ParsedEquation, ParsedFigure, ParsedPassage, ParsedSection, PdfError, collapse_duplicate_labeled_figures,
    detect_language, normalize_section_hierarchy,
)

DROP = {"header", "footer", "page_number", "aside_text", "page_footnote_noise"}
FIG_LABEL = re.compile(
    r"(?i)(?<![A-Za-z])((?:extended data |supplementary )?(?:fig(?:ure)?\.?|table|tab\.|algorithm|图|表)\s*[\dA-Z一二三四五六七八九十]+(?:\.\d+)?)")
REF_HEAD = re.compile(r"(?i)^\s*(?:\d+[.\s]*|[IVX]+[.\s]+)?(references?|bibliography|参考文献|literature cited)\s*$")
REF_START = re.compile(r"^\s*(?:\[\d+\]|\d+[.)]\s|\(\d+\))")
TAG_RE = re.compile(r"\\tag\*?\{([^}]*)\}")


def _safe_equation_latex(text: str) -> str | None:
    """MinerU 的公式只在明显通过结构闸门时进入“已识别”缓存。

    文字层/中间 JSON 偶尔会把 `tanh` 拆成 `tan h`、把 10 拆成 `1 0`；这类结果必须交给带截图的公式识别任务，不能标成 high。
    """
    s = re.sub(r"\s+", " ", text or "").strip()
    if not s or "?" in s or re.search(r"\\(?:tan|sin|cos|log)\s+[A-Za-z]", s):
        return None
    if re.search(r"(?<![A-Za-z])\d\s+\d(?![A-Za-z])", s):
        return None
    depth = 0
    for ch in s:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return None
    return s if depth == 0 else None


def _standalone_formula(text: str) -> str | None:
    """从 MinerU ``text`` 块中识别明显独立成行的公式。

    有些 PDF 的公式没有被 MinerU 标成 ``equation``，而是落在普通文字块里。
    这里只接收短、没有句子结构、同时含有明确数学运算符的块；编号、项目序号、
    普通英文句子和冠词不会因为一个数字或斜体字母被误判成公式。编码字体里的
    ``¼``/控制字符也在这里统一还原，避免把“已识别但未渲染”的公式继续当正文。
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > 180 or re.search(r"[.!?。！？]", raw.rstrip()) or len(raw.split()) > 16:
        return None
    normalized = inline_math.normalize_math_text(raw)
    normalized = normalized.replace("¼", "=").replace("\x02", " × ").replace("\x03", "")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    # 公式至少要有一个关系/运算符；单独的“(3)”、a、N 等序号/变量不进入公式。
    if not re.search(r"(?:=|×|·|≤|≥|≠|≈|∈|∑|∏|√|\^|[_{}]|\\(?:times|cdot|sum|prod|frac|in|le|ge|neq)|\s[+\-−/]\s)", normalized):
        return None
    if re.fullmatch(r"[\s\d.,()\[\]{}+\-−×·/=<>≤≥≠≈_\^]+", normalized) is None:
        # 含英文词时仍允许典型的“量 = 量 × 量”公式，但拒绝完整自然语言句子。
        words = re.findall(r"[A-Za-z]{2,}", normalized)
        if len(words) > 8 or re.search(r"\b(?:if|when|where|this|that|which|the|and|for|with|from|is|are)\b", normalized, re.I):
            return None
    return _safe_equation_latex(normalized)
AFFIL_RE = re.compile(
    r"(?i)^\s*(?:\d+\s*[A-Z].{0,120}?(?:universit|institut|college|department|school|laborator|center|centre|academy|hospital|company|inc\.)|[∗*†‡]|check for updates|received\b|accepted\b|published\b|correspondence|e-?mail|"
    r"\S+@\S+|digital object identifier|©|copyright)")
NUMBERED_AFFIL_RE = re.compile(r"(?:^|[\s.;])\d{1,2}\s*(?=[A-Z\u4e00-\u9fff])")
AFFIL_LOCATION_RE = re.compile(r"(?i)\b(?:USA|US|United States|UK|Canada|Australia|Seattle|Cambridge|Mountain View|[A-Z]{2})\b")
KEYWORDS_RE = re.compile(r"(?i)^\s*(?:index terms|key\s*words?|关键词)")
ABSTRACT_RE = re.compile(r"(?i)^\s*(?:abstract|摘要)\s*[:：]?\s*$")
LATE_FRONT_PROSE_RE = re.compile(
    r"(?i)\b(?:conflicts?\s+of\s+interest|corresponding\s+author|"
    r"is\s+(?:a|an)\s+(?:lecturer|professor|researcher|doctor|consultant|fellow|student|director|editor)|"
    r"author\s+biograph)"
)
POST_ABSTRACT_FRONT_RE = re.compile(
    r"(?i)^\s*(?:index terms|key\s*words?|keywords?|关键词|"
    r"royal college of anaesthetists\s+cpd\s+matrix|cpd\s+matrix|"
    r"funding|acknowledg(?:e)?ments?|conflicts?\s+of\s+interest)\b"
)
ROMAN = re.compile(r"^[IVX]+\.\s")
NUM_HEAD = re.compile(r"^(\d+(?:\.\d+){0,4})[.\s]")
LETTER_HEAD = re.compile(r"^[A-Z]\.\s")
CJK_NUM = re.compile(r"^[一二三四五六七八九十]+、")
CJK_SUB = re.compile(r"^[（(][一二三四五六七八九十]+[）)]")


CAPTION_HEAD = re.compile(r"(?i)^\s*(?:supplementary\s+)?(?:tables?|tab\.|fig(?:ure)?s?\.?|表|图)\s*S?\d+")
CAPTION_TEXT_HEAD = re.compile(r"(?i)^\s*(?:supplementary\s+)?(?:tables?|tab\.|fig(?:ure)?s?\.?|表|图)\s*S?[A-Z]?\d+(?:\.\d+)?\s*[:.|]")
SIDEBAR_HEAD = re.compile(
    r"(?i)^\s*(?:learning\s+objectives?|key\s+points?|highlights?|take[- ]home\s+messages?|what\s+you\s+will\s+learn|objectives?)\s*:?\s*$"
)


def _looks_like_affiliation_text(text: str) -> bool:
    """识别编号机构行，不要求第一家机构名必须含 University/Institute。"""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s or LATE_FRONT_PROSE_RE.search(s):
        return False
    marks = len(NUMBERED_AFFIL_RE.findall(s))
    if marks >= 2:
        return bool(AFFIL_RE.match(s) or AFFIL_LOCATION_RE.search(s))
    return marks == 1 and bool(AFFIL_RE.match(s))


def _plain(spans, math: list[dict] | None = None, styled_math: bool = False) -> str:
    """spans → 文字；行内公式直接把 LaTeX 放进文字里，同时登记到 math（src 与 tex 相同，阅读器按 src 替换渲染）。"""
    if isinstance(spans, str):
        return spans
    out: list[str] = []
    for s in spans or []:
        if isinstance(s, str):
            out.append(s)
            continue
        t = s.get("type")
        c = s.get("content")
        if t in ("equation_inline", "inline_equation"):
            tex = inline_math.normalize_tex(c or "")
            if tex:
                out.append(tex)
                if math is not None and not any(m["src"] == tex for m in math):
                    math.append({"src": tex, "tex": tex})
        elif t == "hyperlink":
            out.append(_plain(c, math, styled_math) if c else (s.get("url") or ""))
        elif isinstance(c, list):
            out.append(_plain(c, math, styled_math))
        elif isinstance(c, str):
            styles = set(s.get("styles") or [])
            if styled_math and "superscript" in styles:
                out.append(f"^{{{c.strip()}}}")
            elif styled_math and "subscript" in styles:
                out.append(f"_{{{c.strip()}}}")
            else:
                out.append(c)
    text = "".join(out)
    if styled_math:
        # MinerU 的文字层有时按视觉顺序返回 base^sup_sub；公式语义应统一为
        # base_sub^sup，避免图注中的 p_k^2 变成 p^2_k 或裸字符串。
        text = re.sub(r"([A-Za-z])\^\{([^{}]+)\}\s*_\{([^{}]+)\}", r"\1_{\3}^{\2}", text)
        # 另一种常见文字层顺序是 p1 k：只在题注重建阶段把它还原为 p_k^1。
        text = re.sub(r"(?<![A-Za-z])([A-Za-z])\s*(\d+)\s+([A-Za-z])\b", r"\1_{\3}^{\2}", text)
        text = re.sub(r"\s+([_^]\{)", r"\1", text)
    return text


def _clean(t: str) -> str:
    t = inline_math.normalize_math_text(t)
    # 中间 JSON 中的换行既可能是 PDF 文本块的真实换行，也可能是代码/提示词
    # 的结构换行。不要在解析阶段一律抹掉；正文显示层会按块样式决定如何呈现。
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in re.split(r"\r?\n", t)]
    return "\n".join(line for line in lines if line).strip()


def _cell_clean(t: str) -> str:
    """清理表格单元格但保留 HTML/视觉排版中的换行。"""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in re.split(r"\r?\n", t)]
    return "\n".join(line for line in lines if line)


def _split_embedded_image_body(caption: str, caption_box: tuple[float, float, float, float] | None,
                               image_box: tuple[float, float, float, float]) -> tuple[str, str | None, tuple[float, float, float, float] | None, tuple[float, float, float, float] | None]:
    """把 MinerU 偶尔误并进 image_caption 的正文拆出来。

    期刊双栏 PDF 中，图下只有一行 ``Figure 1``，但某些 MinerU 版本会把图后的
    第一段正文也标成 image_caption。不能把它当成一个超长图注，否则 reflow 会把
    正文一起挪到图的位置，段落顺序和翻译都会错。真正的长图注仍然保留：只有
    同时满足“明确图号 + 后文很长 + 题注框明显高于普通题注”的组合才拆分。
    """
    if not caption or caption_box is None:
        return caption, None, caption_box, None
    m = re.match(
        r"(?is)^\s*((?:extended\s+data\s+|supplementary\s+)?(?:figure|fig\.)\s*[A-Z]?\d+(?:\.\d+)?)\s*[:.|-]?\s*(.*)$",
        caption,
    )
    if not m:
        return caption, None, caption_box, None
    body = m.group(2).strip()
    height = caption_box[3] - caption_box[1]
    below_image = caption_box[1] >= image_box[3] - 8
    # 普通多行图注通常不会同时达到这一长度和高度；保守阈值避免误拆合法长图注。
    if len(body) < 180 or height < 90 or not below_image:
        return caption, None, caption_box, None
    head = m.group(1).strip()
    split_y = min(caption_box[3], caption_box[1] + 20)
    head_box = (caption_box[0], caption_box[1], caption_box[2], split_y)
    body_box = (caption_box[0], split_y, caption_box[2], caption_box[3])
    return head, body, head_box, body_box


def _reading_order(passages: list[ParsedPassage], figures: list[ParsedFigure], equations: list[ParsedEquation],
                   pages: list[tuple[float, float]]) -> None:
    """按页面几何位置恢复 MinerU 的双栏阅读顺序。

    MinerU 的 block 数组在不同版本/版式下不保证是阅读顺序，尤其是“左栏正文、
    右栏侧栏、下一页图注”混在一起时。这里不依赖文章标题或固定栏数：每页用页面
    中线区分左右栏，宽于约 72% 页面宽度的块视为跨栏块；先按页面，再按栏，再按
    y/x 排序。单栏文章自然仍只有一栏，不改变原有顺序语义。
    """
    if len(passages) < 2:
        return
    old = list(passages)

    def key(item: ParsedPassage):
        page_w = pages[item.page - 1][0] if 0 < item.page <= len(pages) else max((p.bbox[2] for p in old), default=1)
        x0, y0, x1, _ = item.bbox
        width = max(0.0, x1 - x0)
        # 跨栏标题/页脚保持在左栏的排序域，位置仍由 y 决定。
        col = 0 if width >= page_w * 0.72 or (x0 + x1) / 2 < page_w * 0.5 else 1
        return (item.page, col, round(y0, 3), round(x0, 3), item.ord)

    ordered = sorted(old, key=key)
    if ordered == old:
        return
    old_to_new = {p.ord: i for i, p in enumerate(ordered)}
    for i, p in enumerate(ordered):
        p.ord = i
    passages[:] = ordered
    for f in figures:
        if f.caption_ord is not None:
            f.caption_ord = old_to_new.get(f.caption_ord, f.caption_ord)
        if f.inner_ord is not None:
            f.inner_ord = old_to_new.get(f.inner_ord, f.inner_ord)
    for e in equations:
        e.passage_ord = old_to_new.get(e.passage_ord, e.passage_ord)


def _repair_sidebars(passages: list[ParsedPassage], sections: list[ParsedSection],
                     pages: list[tuple[float, float]]) -> None:
    """把版面侧栏从正文章节和续段判断中隔离出来。

    期刊常把 Learning objectives/Key points 放在正文右栏中。MinerU 会把它们当成
    普通段落，导致左栏末尾的句子和侧栏标题之间断开，侧栏之后的后半句又被挂到
    侧栏章节。用“侧栏标题 + 同栏连续短块”的版面证据标记 aside；后面的正文块
    归回侧栏前一节，前端仍显示侧栏，但不会把它当成正文续段的阻断点。
    """
    for sec in sections:
        if not SIDEBAR_HEAD.match(sec.title or "") or not (0 < sec.page <= len(pages)):
            continue
        page_w = pages[sec.page - 1][0]
        candidates = sorted(
            [p for p in passages if p.section_ord == sec.ord and p.page == sec.page
             and p.kind == "paragraph" and p.bbox[0] >= page_w * 0.48],
            key=lambda p: (p.bbox[1], p.bbox[0], p.ord),
        )
        if not candidates:
            continue
        heights = sorted(max(1.0, p.bbox[3] - p.bbox[1]) for p in candidates)
        median_h = heights[len(heights) // 2]
        gap_limit = max(14.0, median_h * 1.15)
        side: list[ParsedPassage] = [candidates[0]]
        for p in candidates[1:]:
            if p.bbox[1] - side[-1].bbox[3] > gap_limit:
                break
            side.append(p)
        for p in side:
            p.kind = "aside"
        previous = [s.ord for s in sections if s.ord < sec.ord]
        if previous:
            side_ids = {id(p) for p in side}
            for p in passages:
                if p.section_ord != sec.ord or id(p) in side_ids:
                    continue
                # 侧栏后同页的正文、以及 MinerU 在 block 数组里提前放进来的
                # 下一页图后正文，都应回到侧栏前一节。
                if p.page > sec.page or (p.page == sec.page and p.bbox[1] > side[-1].bbox[3] + gap_limit):
                    p.section_ord = previous[-1]


def _head_space(t: str) -> str:
    """表头里换行的样本数：“Crime(829)” → “Crime (829)”（只在表头里做，正文里的 f(2) 不动）。"""
    return re.sub(r"(?<=[A-Za-z])\((?=[\d,.]+\))", " (", t)


class _Grid(HTMLParser):
    """把 MinerU 的 HTML 表格摊成二维格子：colspan/rowspan 占的格子留空，这样表头和数据列对得上。"""

    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self._pend: dict[int, int] = {}  # 列 -> 还要往下占几行
        self._cell = None
        self._span = (1, 1)
        self.spans: list[tuple[int, int, int, int]] = []  # (行, 列, 跨几行, 跨几列)：只记真正合并了的格子

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("sup", "sub") and self._cell is not None:
            self._cell.append(("^{" if tag == "sup" else "_{"))  # 上标、下标：保留成 ^{3} 的写法，前端把参考文献角标渲染成可点的上标
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")
        elif tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            def num(k):
                try:
                    return max(1, min(40, int(a.get(k) or 1)))
                except ValueError:
                    return 1
            self._span = (num("colspan"), num("rowspan"))
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("sup", "sub") and self._cell is not None:
            self._cell.append("}")
        elif tag in ("td", "th") and self._cell is not None and self.rows:
            row = self.rows[-1]
            while self._pend.get(len(row), 0) > 0:
                self._pend[len(row)] -= 1
                row.append("")
            cs, rs = self._span
            if cs > 1 or rs > 1:
                self.spans.append((len(self.rows) - 1, len(row), rs, cs))
            row.append(_cell_clean("".join(self._cell)))
            for k in range(1, cs):
                row.append("")
            if rs > 1:
                for k in range(cs):
                    self._pend[len(row) - cs + k] = rs - 1
            self._cell = None


def _html_rows_spans(h: str) -> tuple[list[list[str]], list[tuple[int, int, int, int]]]:
    """表格 HTML → (二维格子, 合并单元格)。全空的行去掉，合并单元格的行号跟着改。"""
    h = re.sub(r"<eq>(.*?)</eq>", r"\1", h, flags=re.S)
    g = _Grid()
    g.feed(h)
    keep = [i for i, r in enumerate(g.rows) if any(c for c in r)]
    remap = {old: new for new, old in enumerate(keep)}
    spans = [(remap[r], c, rs, cs) for r, c, rs, cs in g.spans if r in remap]
    return [g.rows[i] for i in keep], spans


def _html_rows(h: str) -> list[list[str]]:
    return _html_rows_spans(h)[0]


def _html_text(h: str) -> str:
    rows = _html_rows(h)
    if not rows:
        h = re.sub(r"</t[dh]>", " | ", h)
        h = re.sub(r"</tr>", "\n", h)
        return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()
    return "\n".join(" | ".join(html.unescape(c) for c in r) + " |" for r in rows)


_NUM_CELL = re.compile(r"^[\s\W]*[-+]?\d[\d.,%/·×x±\s()*†‡§-]*$")


def _is_header_row(row: list[str]) -> bool:
    cells = [c for c in row if c.strip()]
    if not cells:
        return False
    nums = sum(1 for c in cells if _NUM_CELL.match(c))
    return nums / len(cells) < 0.25


def grid_data(rows: list[list[str]], notes: str = "", spans: list[tuple[int, int, int, int]] | None = None) -> dict | None:
    """MinerU 的表格 HTML（合并单元格已展开成二维格子）→ 表格数据 {columns, rows, notes, head, spans}。
    开头连续的“不是数字”的行是表头：多行表头（上一行是 “Analytical method” 跨几列，下一行是各列名）按列合并成一个列名（给复制、翻译用）；
    同时保留表头的原始结构 head 和正文里的合并单元格 spans，前端据此画出真正合并的单元格。"""
    rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        return None
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    if n < 2:
        return None
    k = 0
    # 第一列空着：上一行的表头单元格跨了行（rowspan），这一行还是表头（“(829)”“(1176)”这类样本数也算）
    while k < min(3, len(rows) - 1) and (_is_header_row(rows[k]) or (k >= 1 and not rows[k][0].strip())):
        k += 1
    k = max(1, k)
    head = [[_head_space(c) for c in r] for r in rows[:k]]
    for r in head[:-1]:  # 跨列的上层表头：空格子沿用左边的（第一列除外）
        for j in range(1, n):
            if not r[j] and r[j - 1]:
                r[j] = r[j - 1]
    cols = []
    for j in range(n):
        parts: list[str] = []
        for r in head:
            if r[j] and r[j] not in parts:
                parts.append(r[j])
        cols.append(" · ".join(parts))
    out = {"title": "", "columns": cols, "rows": rows[k:], "notes": notes, "unverified_cells": [], "verified_ratio": None,
           "warnings": [], "unreadable": 0}
    sp = [(r, c, rs, cs) for r, c, rs, cs in (spans or []) if r < len(rows) and c < n]
    if sp:
        covered = {(r + dr, c + dc) for r, c, rs, cs in sp for dr in range(rs) for dc in range(cs) if dr or dc}
        origin = {(r, c): (rs, cs) for r, c, rs, cs in sp}
        out["head"] = [
            [None if (i, j) in covered else {"t": rows[i][j], "rs": min(origin.get((i, j), (1, 1))[0], k - i), "cs": min(origin.get((i, j), (1, 1))[1], n - j)}
             for j in range(n)]
            for i in range(k)
        ]
        out["spans"] = [[r - k, c, min(rs, len(rows) - r), min(cs, n - c)] for r, c, rs, cs in sp if r >= k]
    return out


def _split_footnote(rows: list[list[str]]) -> tuple[list[list[str]], str]:
    """表格最后若有只有一个格子、字很多的行，那是脚注，不是数据。"""
    foot = []
    while len(rows) > 2 and sum(1 for c in rows[-1] if c) == 1 and max(len(c) for c in rows[-1]) > 60:
        foot.insert(0, next(c for c in rows[-1] if c))
        rows = rows[:-1]
    return rows, " ".join(foot)


def _level(title: str, mineru_level: int | None) -> int:
    t = title.strip()
    m = NUM_HEAD.match(t)
    if m:
        return min(4, m.group(1).count(".") + 1)
    if ROMAN.match(t) or CJK_NUM.match(t):
        return 1
    if CJK_SUB.match(t):
        return 2
    if LETTER_HEAD.match(t):
        return 2
    return 1


def _box(b: dict, w: float, h: float) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = b.get("bbox") or (0, 0, 0, 0)
    return (round(x0 * w, 2), round(y0 * h, 2), round(x1 * w, 2), round(y1 * h, 2))


def _union(boxes):
    boxes = [x for x in boxes if x]
    if not boxes:
        return None
    return (min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes))


def build(mid: dict, pages: list[tuple[float, float]], meta_raw: dict | None = None) -> ParsedDoc:
    """mid: MinerU middle_json；pages: 每页（显示方向）宽高，PDF 点；meta_raw: PyMuPDF 的文档元数据。"""
    mpages = mid.get("pages") or []
    if not mpages:
        raise PdfError("MinerU 没有返回任何页面")
    sections: list[ParsedSection] = []
    passages: list[ParsedPassage] = []
    figures: list[ParsedFigure] = []
    equations: list[ParsedEquation] = []
    title_text = ""
    front_extra: list[str] = []

    state = {
        "sec": -1,
        "in_refs": False,
        "refs_sec": None,
        "seen_heading": False,
        "after_abstract": False,
        "abstract_sec": None,
    }

    def add(page, kind, text, bbox, math=None, sec="cur"):
        text = text.strip()
        # MinerU 有时只返回公式框而没有文字/LaTeX。公式框本身仍是后续视觉
        # 识别的必要锚点，不能像普通空文本一样丢掉；其他类型仍跳过空块。
        if (not text and kind != "formula") or bbox is None:
            return None
        so = state["sec"] if sec == "cur" else sec
        pieces = datablocks.split_bullet_text(text) if kind == "paragraph" else [text]
        first = None
        for piece in pieces:
            p = ParsedPassage(len(passages), page, kind, piece, bbox, so, "mineru", [], math or [])
            passages.append(p)
            first = first or p
        return first

    def caption_of(content: list, key: str, w, h):
        parts, boxes = [], []
        for sb in content or []:
            if isinstance(sb, dict) and sb.get("type") == key:
                parts.append(_clean(_plain(sb.get("content"), styled_math=True)))
                boxes.append(_box(sb, w, h))
        return " ".join(x for x in parts if x), _union(boxes)

    def detached_formula_glyph(text: str, box: tuple[float, float, float, float] | None,
                               equation_boxes: list[tuple[float, float, float, float]]) -> bool:
        """过滤被 MinerU 从公式文字层单独拆出的单字母碎片。

        数学公式有时被返回为一个空 ``equation`` 块，公式里的下标/上标字母
        却另成 ``text`` 块（例如 j、i、k）。如果把这些块当正文，会在公式
        之后出现多余的孤立文字。只在字形很短且中心点位于同页公式框内时处理，
        不影响正文中的冠词 a、变量名或图例标签。
        """
        if box is None or not re.fullmatch(r"[A-Za-z](?:\s*[_^]\s*[A-Za-z0-9]+)?", text.strip()):
            return False
        cx = (box[0] + box[2]) / 2
        cy = (box[1] + box[3]) / 2
        return any(x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2
                   for x0, y0, x1, y1 in equation_boxes)

    def bottom_footnote(block: dict, text: str, box: tuple[float, float, float, float] | None,
                        page_height: float) -> bool:
        """识别被 MinerU 标成 text 的页底脚注，不把它接进正文。"""
        if box is None or box[1] < page_height * 0.86:
            return False
        if not re.match(r"^\s*\d{1,2}\s*(?:https?://|www\.|[A-Z][a-z])", text):
            return False
        content = block.get("content")
        if not isinstance(content, list) or not content:
            return False
        first = content[0] if isinstance(content[0], dict) else {}
        styles = set(first.get("styles") or [])
        has_link = any(isinstance(item, dict) and item.get("type") == "hyperlink" for item in content)
        return "superscript" in styles and (has_link or len(text) >= 40)

    for pi, mp in enumerate(mpages):
        pno = int(mp.get("page_idx", pi)) + 1
        if pno - 1 >= len(pages):
            continue
        w, h = pages[pno - 1]
        equation_boxes = [_box(candidate, w, h) for candidate in mp.get("blocks") or []
                          if isinstance(candidate, dict) and candidate.get("type") in ("equation", "interline_equation")]
        equation_boxes = [candidate for candidate in equation_boxes if candidate is not None]
        for b in mp.get("blocks") or []:
            t = b.get("type")
            c = b.get("content")
            box = _box(b, w, h)
            if t in DROP:
                if pno == 1 and t in ("header", "footer"):
                    front_extra.append(_clean(_plain(c)))
                continue
            if t == "doc_title":
                tt = _clean(_plain(c))
                if tt and not title_text:
                    title_text = tt
                    if not state["seen_heading"]:
                        # 标题本身算首部信息的一部分，不另起章节
                        pass
                    continue
                t = "paragraph_title"
            if t == "paragraph_title":
                tt = _clean(_plain(c))
                if not tt:
                    continue
                if not title_text and not sections and pno == 1 and b.get("level") == 1:
                    title_text = tt
                    continue
                if CAPTION_HEAD.match(tt):  # “Table S3 …”“Figure 2 …”被识别成标题：这是图表题注，不进目录
                    add(pno, "paragraph", tt, box)
                    continue
                state["seen_heading"] = True
                state["in_refs"] = bool(REF_HEAD.match(tt))
                s = ParsedSection(len(sections), _level(tt, b.get("level")), tt, pno, "detected")
                sections.append(s)
                state["sec"] = s.ord
                if ABSTRACT_RE.match(tt):
                    state["abstract_sec"] = s.ord
                    state["after_abstract"] = False
                if state["in_refs"]:
                    state["refs_sec"] = s.ord
                continue
            if t == "ref_text":
                add(pno, "reference", _clean(_plain(c)), box)
                continue
            if t == "page_footnote":
                tx = _clean(_plain(c))
                if pno == 1 and len(tx) >= 100 and LATE_FRONT_PROSE_RE.search(tx):
                    # 首页底部的作者简介/利益冲突说明是阅读流中的脚注，
                    # 不能和作者单位、DOI 一起抬到文章顶部。
                    add(pno, "paragraph", tx, box, sec=state["sec"])
                elif pno == 1:  # 首页脚注（单位、收稿日期、DOI）归首部信息
                    front_extra.append(tx)
                    add(pno, "front", tx, box, sec=-1)
                else:
                    add(pno, "footnote", tx, box)
                continue
            if t in ("equation", "interline_equation"):
                latex = (c if isinstance(c, str) else _plain(c)).strip()
                m = TAG_RE.search(latex)
                number = m.group(1).strip().strip("()") if m else None
                body = TAG_RE.sub("", latex).strip().rstrip(",.").strip()
                p = add(pno, "formula", body or latex, box)
                if p is not None:
                    equations.append(ParsedEquation(pno, box, number, p.text, p.ord, latex=_safe_equation_latex(body or latex)))
                continue
            if t in ("image", "chart"):
                kind_key = "image_caption" if t == "image" else "chart_caption"
                sub = c if isinstance(c, list) else []
                body_items = [sb for sb in sub if isinstance(sb, dict) and sb.get("type") in ("image_body", "chart_body")]
                # IEEE 双栏论文常把“表格在上、图在下”作为一个 image block
                # 返回：前面的短题头是 TABLE I，后面的长题注却是 Fig. 4。
                # 这不是一张复合图，而是两个独立实体；若把两个题注拼在一起，
                # 表格会丢失、图表链接也会互相借用。按题头/题注相对 body 的
                # 几何位置切开，分别保留原图裁剪框。
                if t == "image" and len(body_items) == 1:
                    body_box = _box(body_items[0], w, h)
                    cap_items = []
                    for sb in sub:
                        if not isinstance(sb, dict) or sb.get("type") != kind_key:
                            continue
                        st = _clean(_plain(sb.get("content"), styled_math=True))
                        sb_box = _box(sb, w, h)
                        if st:
                            cap_items.append((st, sb_box))
                    table_before = [(st, bb) for st, bb in cap_items
                                    if re.match(r"(?i)^\s*(?:table|tab\.|表)\b", st)
                                    and bb[3] <= body_box[1] + 8]
                    figure_after = [(st, bb) for st, bb in cap_items
                                    if re.match(r"(?i)^\s*(?:fig(?:ure)?\.?|图)\b", st)
                                    and bb[1] >= body_box[3] - 8]
                    if table_before and figure_after:
                        table_text, table_cap_box = table_before[-1]
                        figure_text, figure_cap_box = figure_after[0]
                        split_y = body_box[1] + 0.5 * (body_box[3] - body_box[1])
                        table_box = (body_box[0], body_box[1], body_box[2], split_y)
                        figure_box = (body_box[0], split_y, body_box[2], body_box[3])
                        table_title = _clean(" ".join([table_text, _plain(body_items[0].get("content"))]))
                        table_cp = add(pno, "caption", table_title, table_cap_box)
                        figure_cp = add(pno, "caption", figure_text, figure_cap_box)
                        tm = FIG_LABEL.search(table_title)
                        fm = FIG_LABEL.search(figure_text)
                        figures.append(ParsedFigure(pno, table_box, "table", tm.group(1).strip() if tm else None,
                                                    table_cp.ord if table_cp else None))
                        figures.append(ParsedFigure(pno, figure_box, "figure", fm.group(1).strip() if fm else None,
                                                    figure_cp.ord if figure_cp else None))
                        continue
                cap, cbox = caption_of(sub, kind_key, w, h)
                if cap and len(cap) <= 3 and not FIG_LABEL.match(cap):
                    cap, cbox = "", None  # 子图字母（“b”），不是图注
                foot, fbox = caption_of(sub, "image_footnote" if t == "image" else "chart_footnote", w, h)
                body_boxes = [_box(sb, w, h) for sb in sub if isinstance(sb, dict) and sb.get("type") in ("image_body", "chart_body")]
                fbox_body = _union(body_boxes) or box
                cap, embedded_body, cap_box, embedded_box = _split_embedded_image_body(cap, cbox, fbox_body)
                caption_text = (cap + (" " + foot if foot else "")).strip()
                cp = add(pno, "caption", caption_text, _union([cap_box, fbox]) if cap or foot else None) if (cap or foot) else None
                if embedded_body:
                    # 这是图下正文被 MinerU 错当成 caption 的情况。先放回普通阅读流，
                    # 让跨页/跨栏续段规则能够把它和前一栏的半句接起来。
                    add(pno, "paragraph", embedded_body, embedded_box or fbox_body, sec=state["sec"])
                m = FIG_LABEL.search(cap) if cap else None
                figures.append(ParsedFigure(pno, fbox_body, "figure", m.group(1).strip() if m else None,
                                            cp.ord if cp else None))
                continue
            if t == "table":
                sub = c if isinstance(c, list) else []
                cap, cbox = caption_of(sub, "table_caption", w, h)
                foot, fbox = caption_of(sub, "table_footnote", w, h)
                bodies = [sb for sb in sub if isinstance(sb, dict) and sb.get("type") == "table_body"]
                tbox = _union([_box(sb, w, h) for sb in bodies]) or box
                cp = add(pno, "caption", (cap + (" " + foot if foot else "")).strip(), _union([cbox, fbox])) if (cap or foot) else None
                inner = None
                grid = None
                for sb in bodies:
                    if isinstance(sb.get("content"), str):
                        h_rows, h_spans = _html_rows_spans(sb["content"])
                        rows, extra = _split_footnote(h_rows)
                        grid = grid or grid_data(rows, extra, h_spans)
                        tx = _html_text(sb["content"]) if not rows else "\n".join(
                            " | ".join(html.unescape(c) for c in r) + " |" for r in rows)
                        if extra and cp is not None and extra not in cp.text:
                            cp.text = (cp.text + " " + extra).strip()
                    else:
                        tx = _clean(_plain(sb.get("content")))
                    ip = add(pno, "figure_text", tx, _box(sb, w, h), sec=state["sec"])
                    inner = inner or ip
                m = FIG_LABEL.search(cap) if cap else None
                figures.append(ParsedFigure(pno, tbox, "table", m.group(1).strip() if m else None,
                                            cp.ord if cp else None, inner.ord if inner else None, grid))
                continue
            if t == "algorithm":
                # MinerU 的算法框不是图片：如果把它标成 figure_text，正文阅读器默认会把整块
                # 隐藏掉，附录里的 Algorithm 1/2 就会“识别成功但文章里没有”。算法是带有
                # 固定换行的正文结构，保留为 paragraph，前端才能显示、检索、翻译，并保持伪代码行。
                sub = c if isinstance(c, list) else []
                txt = "\n".join(_plain(sb.get("content")) for sb in sub if isinstance(sb, dict)) or _plain(c)
                add(pno, "paragraph", txt, box)
                continue
            if t == "code":
                sub = c if isinstance(c, list) else []
                code_caption, code_cap_box = caption_of(sub, "code_caption", w, h)
                code_body = "\n".join(_plain(sb.get("content")) for sb in sub
                                          if isinstance(sb, dict) and sb.get("type") == "code_body")
                txt = code_body or _plain(c)
                is_algorithm = bool(re.match(r"(?i)^\s*(?:algorithm|算法)\b", code_caption)) or bool(
                    re.search(r"(?im)^\s*(?:notation|require|ensure)\b", txt)
                    and re.search(r"(?m)^\s*\d+[:.)]", txt)
                )
                if is_algorithm:
                    algorithm_text = (code_caption + ("\n" if code_caption and txt else "") + txt).strip()
                    add(pno, "paragraph", algorithm_text, _union([box, code_cap_box]))
                else:
                    # 普通代码块仍按图内/非正文文字处理。
                    add(pno, "figure_text", txt, box)
                continue
            # text / list / 其他有文字的块
            math: list[dict] = []
            if isinstance(c, list) and c and isinstance(c[0], dict) and c[0].get("type") not in (
                    "text", "equation_inline", "inline_equation", "hyperlink"):
                tx = _clean(" ".join(_plain(x.get("content"), math) for x in c if isinstance(x, dict)))
            else:
                tx = _clean(_plain(c, math))
            if not tx:
                continue
            # MinerU 偶尔把“Table 5. …”作为普通文字块返回；它仍是题注，
            # 否则表格检测和正文里的 Table 5 链接都没有共同的锚点。
            if t == "text" and CAPTION_TEXT_HEAD.match(tx):
                add(pno, "caption", tx, box, math)
                continue
            if t == "text" and bottom_footnote(b, tx, box, h):
                add(pno, "footnote", tx, box, math)
                continue
            if t == "text" and not math and detached_formula_glyph(tx, box, equation_boxes):
                continue
            if t == "text" and not math:
                formula = _standalone_formula(tx)
                if formula:
                    p = add(pno, "formula", tx, box, math)
                    if p is not None:
                        equations.append(ParsedEquation(pno, box, None, p.text, p.ord, latex=formula))
                    continue
            # 有明确 Abstract 标题的期刊首页，摘要结束后的 Keywords/CPD 等元信息
            # 仍常被 MinerU 标成普通 text。它们必须进入首部信息，不能混进摘要或引言。
            if state["abstract_sec"] is not None and state["sec"] == state["abstract_sec"] and POST_ABSTRACT_FRONT_RE.match(tx):
                state["after_abstract"] = True
                state["seen_heading"] = False
                state["sec"] = -1
                add(pno, "front", tx, box, math, sec=-1)
                continue
            if state["in_refs"] and (REF_START.match(tx) or t == "ref_text"):
                add(pno, "reference", tx, box, math, sec=state["refs_sec"])
            elif pno == 1 and _looks_like_affiliation_text(tx):
                add(pno, "front", tx, box, math, sec=-1)  # 单位、通讯作者、“Check for updates”
            elif not state["seen_heading"]:
                words = len(tx.split())
                if state["after_abstract"]:
                    if words >= 40 and not KEYWORDS_RE.match(tx):
                        # 没有标题的引言（Nature 系）：自动补一个“正文”章节，不让它混进首部信息
                        s = ParsedSection(len(sections), 1, "正文", pno, "detected")
                        sections.append(s)
                        state["sec"] = s.ord
                        state["seen_heading"] = True
                        add(pno, "paragraph", tx, box, math)
                    else:
                        add(pno, "front", tx, box, math, sec=-1)
                elif words >= 60:
                    # 标题/作者之后第一段长文字是摘要（可能没有“Abstract”标题）
                    s = ParsedSection(len(sections), 1, "Abstract", pno, "detected")
                    sections.append(s)
                    state["sec"] = s.ord
                    state["after_abstract"] = True
                    add(pno, "paragraph", re.sub(r"(?i)^\s*abstract[\s:：.—-]*", "", tx), box, math)
                else:
                    add(pno, "front", tx, box, math, sec=-1)
            else:
                add(pno, "paragraph", tx, box, math)

    if not passages:
        raise PdfError("MinerU 没有解析出任何文字")

    # 首部信息章节（放最前，序号整体后移）
    if any(p.section_ord == -1 for p in passages):
        for s in sections:
            s.ord += 1
        sections.insert(0, ParsedSection(0, 1, "首部信息", 1, "detected"))
        for p in passages:
            if p.section_ord == -1:
                p.section_ord = 0
            elif p.section_ord is not None:
                p.section_ord += 1

    _repair_sidebars(passages, sections, pages)
    _reading_order(passages, figures, equations, pages)
    _merge_panels(figures)
    collapse_duplicate_labeled_figures(figures)
    normalize_section_hierarchy(sections)
    datablocks.filter_equations(
        equations, passages, figures, lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    # MinerU 的文字层可能同时返回图片内部的文本和图片区域本身。和规则解析
    # 走同一套图内文字归类，避免附录图/提示框里的内容又作为重复正文出现。
    datablocks.reclassify(
        passages, figures, lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    reflow.reflow(passages, figures, equations)
    if reflow._repair_caption_and_front_fragments(passages, figures):
        reflow.reflow(passages, figures, equations)

    # 元数据
    abstract = _find_abstract(passages, sections)
    mu_authors = list(((mid.get("metadata") or {}).get("document") or {}).get("authors") or [])
    front_texts = [p.text for p in passages if p.page == 1 and p.kind in ("front", "paragraph")][:12]
    author_texts = [p.text for p in passages if p.kind == "front"][:6]
    md = extract_metadata(meta_raw or {}, title_text, author_texts,
                          " ".join(front_extra + front_texts), abstract)
    if not md.authors and mu_authors:
        md.authors = mu_authors
    if not md.title:
        md.title = ((mid.get("metadata") or {}).get("document") or {}).get("title") or ""
    full_text = " ".join(p.text for p in passages[:200])
    return ParsedDoc(
        page_count=len(pages), pages=list(pages), sections=sections, passages=passages, metadata=md,
        language=detect_language(full_text), has_text_layer=True, outline_source="mineru",
        figures=figures, equations=equations, warnings=[],
    )


def _merge_panels(figures: list[ParsedFigure]) -> None:
    """MinerU 把一张图的子图拆成多个没有图注的 image 块：并入同页的图注图（并集框）。没有图注可并的保留。"""
    keep: list[ParsedFigure] = []
    for page in sorted({f.page for f in figures}):
        pend: list[ParsedFigure] = []
        last_cap: ParsedFigure | None = None
        for f in [x for x in figures if x.page == page]:
            if f.kind != "figure" or f.caption_ord is not None:
                if f.kind == "figure" and pend:
                    f.bbox = _union([f.bbox] + [p.bbox for p in pend])
                    pend = []
                keep.append(f)
                last_cap = f if f.kind == "figure" else last_cap
            else:
                pend.append(f)
        if pend:
            if last_cap is not None:
                last_cap.bbox = _union([last_cap.bbox] + [p.bbox for p in pend])
            else:
                keep.extend(pend)
    figures[:] = keep


def _find_abstract(passages: list[ParsedPassage], sections: list[ParsedSection]) -> str | None:
    for s in sections:
        if re.match(r"(?i)^\s*(abstract|摘\s*要)\s*$", s.title):
            txt = " ".join(p.text for p in passages if p.section_ord == s.ord and p.kind == "paragraph")
            txt = re.sub(r"(?i)^\s*abstract[\s:：.—-]*", "", txt)
            return txt.strip()[:3000] or None
    for p in passages:
        if p.page == 1 and re.match(r"(?i)^\s*abstract\b", p.text):
            return re.sub(r"(?i)^\s*abstract[\s:：.—-]*", "", p.text).strip()[:3000] or None
    return None
