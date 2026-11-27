"""参考文献解析：把解析阶段得到的 kind='reference' 段落整理成一条条参考文献，并保守地抽取题录字段。

原则：解析不出的字段留空，绝不编造；双栏交错、一条被拆成几段、行首编号乱序这类脏数据尽量按编号锚点整理，
整理不干净的条目标记 `messy`，让界面提示“请对照原文”。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

# 行首编号：“12. ”“[12] ”“12 Author,”（后一种要求紧跟“姓氏,”的形式，避免把正文数字当编号）
_NUM_PREFIX = re.compile(r"^\s*(?:\[(\d{1,3})\]\s*|(\d{1,3})\.\s+|(\d{1,3})\s+(?=[A-ZÀ-Þ][\w’'\-À-ÿ]+,))")
# 参考文献后面的“致谢/声明/出版说明”等：不属于任何一条参考文献
_BACKMATTER = re.compile(
    r"(Publisher[’']s note|We are grateful|This work is (?:partially )?supported|The authors declare|Supplementary information"
    r"|Correspondence and requests|Reprints and permissions|Author contributions|Competing interests|Additional information"
    r"|Acknowledg|designed and managed the project|Scholarship offered by|Foundation Grant|published maps)",
    re.I,
)
# 一条参考文献“写完了”的标志：以带年份的括号结尾，如 “(2002).” “(ACM, 2012).”
_COMPLETE = re.compile(r"\((?:[^()]*?[\s,])?\d{4}[a-z]?\)\.?\s*$")

# 姓氏前的小写前缀（van der Maaten, de Jong）：APA 里很常见
_PARTICLE = r"(?:(?:van|von|de|der|den|di|da|del|della|la|le|ten|ter|bin|al|el|du|dos|das)\s+){0,2}"
_SURNAME = _PARTICLE + r"[A-ZÀ-ÖØ-Þ][\w’'\-À-ÿ]*(?: [\w’'\-À-ÿ]+){0,2}?"
_INITIALS = r"(?:[A-ZÀ-Þ]\.[ \-]?){1,4}"
_AUTHOR = re.compile(rf"\s*({_SURNAME}),\s*({_INITIALS})")
_SEP = re.compile(r"\s*(?:,\s*(?:(?:\.\.\.|…)\s*)?(?:&\s*|and\s+)?|(?:\.\.\.|…)\s*|&\s*|and\s+)")
# APA 的条目开头：作者（个人或机构）后面紧跟“(年份).”，如 “Smith, J. (2020).”“OpenAI. (2023).”“World Health Organization. (2020, March 5).”
_APA_START = re.compile(r"^\s*[A-ZÀ-Þa-z][^()]{1,300}?\.?\s*\(\s*(?:19|20)\d{2}[a-z]?(?:\s*,\s*[A-Za-z]+\.?(?:\s*\d{1,2})?)?\s*\)\s*\.")
_APA_ORG = re.compile(r"^\s*([A-ZÀ-Þ][^()]{1,100}?)\.?\s*\(\s*(?:19|20)\d{2}[a-z]?[^()]*\)\s*\.")
# 机构作者不一定使用 APA 的 ``Org. (2024).`` 形式。部分预印本把
# 机构名直接写成 ``DeepSeek-AI. Deepseek-r1: ... arXiv ... 2025.``。
# 只接受明显的组织/缩写形态（连字符或连续大写），避免把普通标题的
# ``This.``、``A.`` 误当成作者。
_CORPORATE_AUTHOR = re.compile(
    r"^\s*((?:[A-ZÀ-Þ][A-Za-z0-9À-ÿ]*-[A-Za-z0-9À-ÿ][A-Za-z0-9À-ÿ&-]*|[A-ZÀ-Þ][A-Za-z0-9À-ÿ]*[A-ZÀ-Þ][A-Za-z0-9À-ÿ]*))\.\s+(?=[A-ZÀ-Þ])"
)
_ETAL = re.compile(r"\s*,?\s*et al\.?")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_ARXIV_NEW = re.compile(r"(?:arxiv[.:/ ]*\s*(?:abs/)?\s*|abs/\s*)(\d{4}\.\d{4,5})(v\d+)?", re.I)
_ARXIV_OLD = re.compile(r"arxiv[:/ ]\s*([a-z\-]+(?:\.[A-Z]{2})?/\d{7})", re.I)
_YEAR_PAREN = re.compile(r"\((?:[^()]*?[\s,])?((?:19|20)\d{2})[a-z]?\)")
_YEAR_ANY = re.compile(r"(?<![\d–\-.])((?:19|20)\d{2})(?![\d–\-]|\.\d)")


@dataclass
class RefEntry:
    index: int
    ord: int
    page: int
    ords: list[int]
    raw: str
    authors: list[str] = field(default_factory=list)
    title: str = ""
    year: int | None = None
    venue: str = ""
    doi: str = ""
    arxiv: str = ""
    url: str = ""
    merged: bool = False  # 双栏被合并成一行/一条被拆成几段，文字可能夹杂别的条目的片段
    messy: bool = False  # 抽出的字段不可靠


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("­", "")).strip()


def _has_unrecoverable_text(text: str) -> bool:
    """PDF 字体映射损坏时会产生 replacement character；不要据此编造字段。"""
    return "�" in text or "\ufffd" in text


def detect_style(texts: list[str]) -> str:
    """'numeric'：多数条目以编号开头；'author-year'：以“姓氏, 名首字母”开头；否则 'unknown'。"""
    numbered = sum(1 for t in texts if _NUM_PREFIX.match(t))
    author_first = sum(1 for t in texts if re.match(rf"^\s*{_SURNAME},\s*{_INITIALS}", t) or _APA_START.match(t))
    # ICLR/NeurIPS 等会议论文常用“全名作者列表. 标题… 年份.”，没有
    # 编号，也不把名字写成“姓, 名首字母”。这些条目仍然可以通过双栏
    # 的左边界与缩进续行稳定分开；不识别这一类时会把整页合成一条文献。
    full_name_author_first = sum(1 for t in texts if _looks_like_full_name_reference(t))
    if numbered >= max(2, 0.3 * len(texts)):
        return "numeric"
    if author_first >= max(2, 0.3 * len(texts)):
        return "author-year"
    # 全名格式的样本可能恰好被文字层拆成“作者续行 + 标题续行”，
    # 因而只有一个块露出完整的作者列表。该形态本身比普通句子更有
    # 约束力，允许用较低比例识别；编号格式已经在上面优先返回。
    if full_name_author_first >= max(1, 0.1 * len(texts)):
        return "author-year"
    if _is_acl(texts):
        return "author-year"
    return "unknown"


_FULL_NAME_AUTHOR_START = re.compile(
    r"^\s*[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+){1,3},\s+"
    r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+){1,3}(?:,|\.)"
)
_FULL_NAME_LEAD = re.compile(
    r"^\s*[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’\-]+){1,5}"
    r"(?:,|\s+(?:and|&)\s+|\.)"
)


def _looks_like_full_name_reference(text: str) -> bool:
    """是否像“全名作者列表 + 后续年份”的无编号参考文献开头。"""
    return bool(_FULL_NAME_AUTHOR_START.match(text) and re.search(r"\b(?:19|20)\d{2}\b", text))


# ACL / NLP 论文常见的“全名 + 年份 + 句点”格式：Jacob Devlin, Ming-Wei Chang, and Kristina Toutanova. 2019. BERT: …（没有括号，换行后年份常在下一行行首）
_ACL_YEAR = re.compile(r"[A-Za-z’'\-]\.?\s+(?:19|20)\d{2}[a-z]?\.\s+[A-Z0-9]")
_ACL_YEAR_LINE = re.compile(r"^\s*(?:19|20)\d{2}[a-z]?\.\s")
_ACL_SPLIT = re.compile(r"^(.{3,1400}?[\w’'\-])\.\s+((?:19|20)\d{2})[a-z]?\.\s*(.*)$", re.S)
# 另一种常见的 ACL/NLP 参考文献格式是“作者. 标题, 2022.”。
_ACL_COMMA_YEAR = re.compile(
    r"[A-ZÀ-Þ][^.!?\n]{1,700}\.\s+[^.!?\n]{3,500},\s+(?:19|20)\d{2}[a-z]?\.\s+"
)
_ACL_COMMA_SPLIT = re.compile(
    # 作者姓名里可能有中间名首字母（如 “Noah D. Goodman.”），因此作者段
    # 必须贪婪到能让“标题, 年份.”唯一成立的位置。
    r"^(.{3,1400}\.)\s+(.{3,700}),\s+((?:19|20)\d{2})[a-z]?\.\s*(.*)$", re.S
)
# 版面解析器有时会把参考文献页的一整栏合并成一个文本块。ACL/NeurIPS
# 风格的条目仍然有稳定的“作者末尾句点 + 年份 + 句点”锚点；先把同一块
# 中的多个条目展开成伪段落，再交给下面的正常字段解析。
_ACL_ENTRY_ANCHOR = re.compile(
    r"[A-ZÀ-Þ][^.!?\n]{1,800}?[.!?]\s+(?:(?:19|20)\d{2}[a-z]?\.\s+|[^.!?\n]{3,500},\s+(?:19|20)\d{2}[a-z]?\.\s+)"
)
_NAME_PARTICLES = {"van", "von", "de", "der", "den", "di", "da", "del", "della", "la", "le", "ten", "ter", "bin", "al", "el", "du", "dos", "das"}


def _is_acl(texts: list[str]) -> bool:
    n = sum(1 for t in texts if _ACL_YEAR.search(t[:260]) or _ACL_YEAR_LINE.match(t) or _ACL_COMMA_YEAR.search(t[:900]))
    return n >= max(3, 0.3 * len(texts))


def _split_acl_block(text: str) -> list[str]:
    """拆分被版面识别器合并的 ACL 风格参考文献块。

    只在“看起来是完整作者列表的开头”处切分；没有足够证据时保留原块，
    让后面的 messy 标记和原图对照继续兜底。
    """
    text = _clean(text)
    if not text:
        return []
    starts: list[int] = []
    for m in _ACL_ENTRY_ANCHOR.finditer(text):
        start = m.start()
        if start == 0:
            starts.append(start)
            continue
        prefix = text[:start].rstrip()
        if prefix.endswith((".", "?", "!")):
            starts.append(start)
    starts = sorted(set(starts))
    if len(starts) < 2:
        return [text]
    return [text[a:b].strip() for a, b in zip(starts, [*starts[1:], len(text)]) if text[a:b].strip()]


def _expand_acl_passages(passages: list[dict]) -> list[dict]:
    """把合并的 ACL 参考文献块展开，同时保留原页、坐标和段落锚点。"""
    out: list[dict] = []
    for p in passages:
        pieces = _split_acl_block(str(p.get("text") or ""))
        if len(pieces) <= 1:
            out.append(p)
            continue
        for piece in pieces:
            q = dict(p)
            q["text"] = piece
            out.append(q)
    return out


def _full_name_to_surname_initials(name: str) -> str:
    """“Ming-Wei Chang”→“Chang, M.-W.”；“Inigo Lopez- Gazpio”→“Lopez-Gazpio, I.”；“Rie Kubota Ando”→“Ando, R. K.”；“Jan van der Berg”→“van der Berg, J.”"""
    toks = re.sub(r"-\s+", "-", name.strip()).split()
    if len(toks) < 2:
        return name.strip()
    sur = [toks.pop()]
    while toks and toks[-1].lower() in _NAME_PARTICLES:
        sur.insert(0, toks.pop())
    if not toks:
        return " ".join(sur)
    initials = " ".join("-".join(f"{part[0]}." for part in t.split("-") if part) for t in toks if t[0].isalpha())
    return f"{' '.join(sur)}, {initials}"


def _parse_acl(e: "RefEntry") -> bool:
    m = _ACL_SPLIT.match(e.raw)
    comma_m = _ACL_COMMA_SPLIT.match(e.raw) if not m else None
    if not m and not comma_m:
        return False
    if comma_m:
        author_text = comma_m.group(1).rstrip(" .")
        names = [n.strip() for n in re.split(r",\s*(?:and\s+)?|\s+and\s+", author_text) if n.strip()]
        year = int(comma_m.group(3))
        title = comma_m.group(2).strip(" .")
        venue = comma_m.group(4).strip(" .,;")
    else:
        names = [n.strip() for n in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if n.strip()]
        year = int(m.group(2))
        rest = m.group(3).strip()
        end = _title_end_with_subtitle(rest)
        title = ""
        venue = ""
        if end >= 0:
            title = rest[: end + (1 if rest[end] in "?!" else 0)].strip(" .")
            venue = rest[end + 1:].strip(" .,;")
    # ACL/NeurIPS 参考文献常把长作者表写成 ``..., et al.``。如果把
    # 这个省略标记当作一个普通全名，会被转换成错误的 ``al, e.``，
    # 进而污染作者显示和作者-年份引用匹配；它应作为独立的省略标记保留。
    has_etal = bool(names and re.fullmatch(r"et\s+al\.?", names[-1], re.I))
    if has_etal:
        names.pop()
    # ``_ACL_COMMA_SPLIT`` is intentionally permissive because a title can
    # contain commas, but it must never claim a surname/initials list such as
    # ``Yao, S., Zhao, J. ...``.  Such a list belongs to the normal
    # initials-after-surname parser below.  Without this guard the permissive
    # ACL branch can consume each surname and initial as separate authors and
    # return an empty title for otherwise parseable references.
    if not names or any(
        len(n.split()) < 2 or len(n.split()) > 5 or any(ch.isdigit() for ch in n)
        for n in names
    ):
        return False
    if len(title) < 8:
        return False
    e.authors = [_full_name_to_surname_initials(n) if len(n.split()) >= 2 else n for n in names]
    if has_etal:
        e.authors.append("et al.")
    e.year = year
    if len(title) >= 8:
        e.title = title
        e.venue = venue
    return True


def _parse_full_name_reference(e: "RefEntry") -> bool:
    """解析“全名作者列表. 标题. 出处, 年份”的会议论文参考文献。"""
    raw = _clean(e.raw)
    if not raw:
        return False
    # 作者名中的中间名首字母会产生 ``S. Behl.`` 这样的假句点；
    # 只接受句点前最后一个词不是单字母的候选，直到真正的作者列表结尾。
    for m in re.finditer(r"\.\s+(?=[A-ZÀ-ÖØ-Þ])", raw):
        author_text = raw[:m.start()].strip(" .")
        suffix = raw[m.end():].strip()
        if not suffix or len(author_text) > 1800:
            continue
        # 参考文献页中也常见只有一个作者的全名（例如
        # ``François Chollet. On the Measure of Intelligence. ...``）。
        # 旧规则只接受逗号或 ``and``，导致这类条目被当成没有作者。
        # 同时保留对 ``... and et al.`` 长作者表的支持，避免把 et al.
        # 拆成一个假的作者名。
        author_text = re.sub(r"\s*(?:,?\s+and)?\s+et\s+al\.?\s*$", "", author_text, flags=re.I)
        last = author_text.split()[-1].strip(".,;:")
        if len(last.rstrip(".")) <= 1:
            continue
        names = [n.strip(" .") for n in re.split(r",\s*(?:and\s+)?|\s+(?:and|&)\s+", author_text) if n.strip()]
        if len(names) > 120:
            continue
        if len(names) == 1:
            # 单作者全名必须至少包含名字和姓氏；标题中的 ``The Llama``、
            # ``A Survey`` 等两词短语不能通过这个条件。
            words = names[0].split()
            if len(words) < 2 or len(words) > 6 or any(ch.isdigit() for ch in names[0]):
                continue
            if words[0].lower() in {"a", "an", "the", "in", "on", "for", "from", "towards"}:
                continue
        elif len(names) < 2:
            continue
        if any(
            len(n.split()) < 2 or len(n.split()) > 6 or
            re.search(r"\b(?:the|in|proceedings|conference|journal|arxiv|url)\b", n, re.I)
            for n in names
        ):
            continue
        e.authors = names
        e.year = _year(raw)
        end = _title_end_with_subtitle(suffix)
        if end >= 0:
            e.title = suffix[:end + (1 if suffix[end] in "?!" else 0)].strip(" .")
            e.venue = suffix[end + 1:].strip(" .,;")
        elif suffix:
            e.title = suffix.strip(" .")
        e.title = _strip_trailing_publication_year(e.title, e.year)
        return bool(e.authors and e.title)
    return False


def _is_wide(bbox: list[float] | None, page_w: float | None) -> bool:
    """一个段落的宽度超过版心的 70%：双栏论文里这通常意味着两栏的行被合并到了一起。"""
    return bool(bbox and page_w and (bbox[2] - bbox[0]) > 0.7 * page_w)


def _box_overlap_ratio(a: object, b: object) -> float:
    """返回两个版面框相交面积占较小框面积的比例。

    参考文献页的文字层有时会把一条很长的作者列表和它的后续行导出为
    两个完全相同的 bbox。若只按左边界判断，这种续行会被误切成新文献。
    该几何判断只用于同页参考文献的续行，不参与正文段落或图表识别。
    """
    try:
        ax0, ay0, ax1, ay1 = [float(v) for v in a]  # type: ignore[arg-type]
        bx0, by0, bx1, by1 = [float(v) for v in b]  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    if inter <= 0:
        return 0.0
    aa = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    ba = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    small = min(aa, ba)
    return inter / small if small > 0 else 0.0


def split_entries(passages: list[dict], page_widths: dict[int, float] | None = None) -> tuple[str, list[RefEntry]]:
    """passages：按段落序号排好的 reference 段落 [{ord, page, text, bbox}]。返回（编号风格, 条目列表）。"""
    page_widths = page_widths or {}
    # 先展开同一文本块中连续的作者-年份条目；对数字编号、APA 等其他
    # 风格不做任何改动，避免影响已经能正确分条的文章。
    raw_texts = [_clean(p["text"]) for p in passages]
    if _is_acl(raw_texts):
        passages = _expand_acl_passages(passages)
    texts = [_clean(p["text"]) for p in passages]
    style = detect_style(texts)
    surname_first = sum(1 for t in texts if re.match(rf"^\s*{_SURNAME},\s*{_INITIALS}", t) or _APA_START.match(t))
    acl = style == "author-year" and surname_first < max(2, 0.3 * len(texts))  # 全名格式：靠“首行顶格、续行缩进”分条
    margins: dict[tuple[int, int], float] = {}
    if acl:
        for p in passages:
            if p.get("bbox"):
                key = (p["page"], int(p["bbox"][0] // ((page_widths.get(p["page"]) or 600) * 0.3)))
                margins[key] = min(margins.get(key, 1e9), p["bbox"][0])
    entries: list[RefEntry] = []
    cur: RefEntry | None = None
    seq = 0
    for passage_index, (p, text) in enumerate(zip(passages, texts)):
        if not text:
            continue
        bm = _BACKMATTER.search(text)
        if bm:
            text = text[: bm.start()].strip()  # 把混进来的致谢/声明部分切掉
            if not text:
                continue
        wide = _is_wide(p.get("bbox"), page_widths.get(p["page"]))
        previous_p = passages[passage_index - 1] if passage_index else None
        same_visual_block = bool(
            previous_p
            and previous_p.get("page") == p.get("page")
            and _box_overlap_ratio(previous_p.get("bbox"), p.get("bbox")) >= 0.5
        )
        # 参考文献续行常以版面结构词开头，且可能因为双栏/URL换行而
        # 出现在右侧或下一行。它们不是新作者。只在参考文献格式分支
        # 使用，避免影响正文和编号格式。
        continuation_hint = bool(
            re.match(
                r"^\s*(?:in\b|representations\b|url\b|id\s*=|\d{1,2}\s+[A-Z][a-z]+)",
                text,
                re.I,
            )
        )
        m = _NUM_PREFIX.match(text) if style == "numeric" else None
        starts_new = bool(m)
        if acl:
            bb = p.get("bbox")
            key = (p["page"], int(bb[0] // ((page_widths.get(p["page"]) or 600) * 0.3))) if bb else None
            leftish = bool(bb) and bb[0] <= margins.get(key, bb[0]) + 3.0
            likely_author_start = bool(_FULL_NAME_AUTHOR_START.match(text) or _FULL_NAME_LEAD.match(text))
            # 长作者表可能被拆成“作者列表 / 续作者 / 标题”三块。只有
            # 看起来确实是新作者列表时才允许左边界开启新条目；右侧的
            # ``The title... 2024`` 不能因为 x 坐标较大而被误切出去。
            acl_current_complete = bool(
                cur is not None
                and re.search(r"\b(?:19|20)\d{2}[a-z]?(?:\.|,|\s)", cur.raw)
            )
            starts_new = leftish and not _ACL_YEAR_LINE.match(text)
            if starts_new and cur is not None and not likely_author_start and not acl_current_complete:
                # 左边界之外的 ``The title...``、``URL...`` 或日期续行
                # 属于当前条目；不能因为文字层给了一个新的 x 坐标就开新条。
                starts_new = False
            if starts_new and cur is not None and likely_author_start and not acl_current_complete:
                # 仍在作者列表中（例如 Llama 3 的第二行作者）时，
                # 看起来像作者的续行也必须留在当前条目。
                starts_new = False
            if same_visual_block or continuation_hint:
                starts_new = False
        elif style == "author-year":
            starts_new = bool(
                re.match(rf"^\s*{_SURNAME},\s*{_INITIALS}", text)
                or _APA_START.match(text)
                or _CORPORATE_AUTHOR.match(text)
            )
        if style == "unknown":
            starts_new = cur is None or bool(_COMPLETE.search(cur.raw))
        if starts_new:
            seq += 1
            idx = int(next(g for g in m.groups() if g)) if m else seq
            body = text[m.end():] if m else text
            cur = RefEntry(index=idx, ord=p["ord"], page=p["page"], ords=[p["ord"]], raw=body.strip(), merged=wide)
            entries.append(cur)
        elif cur is not None and (same_visual_block or continuation_hint or not _COMPLETE.search(cur.raw)) and (
            len(text) < 400
            or same_visual_block
            # 全名作者表（ACL/NeurIPS 常见格式）的续行可能是整页的
            # 长作者列表。旧的 400 字符保护会直接丢掉这类续行，导致
            # 下一条参考文献被拼进上一条，进而让正文作者-年份引用少候选。
            or (acl and not _ACL_YEAR_LINE.match(text) and not _FULL_NAME_AUTHOR_START.match(text))
        ):
            cur.raw = f"{cur.raw} {text}".strip()
            cur.ords.append(p["ord"])
            cur.merged = cur.merged or wide
    # 同一编号只保留第一条，并按编号排序
    seen: set[int] = set()
    uniq = []
    for e in entries:
        if e.index in seen:
            continue
        seen.add(e.index)
        uniq.append(e)
    uniq.sort(key=lambda e: e.index)
    for e in uniq:
        parse_fields(e, style)
        if _has_unrecoverable_text(e.raw):
            e.messy = True
            # raw 保留给用户对照；损坏字段不进入翻译或联网匹配。
            e.authors = []
            e.title = ""
            e.venue = ""
    # 版面/文字层偶尔会把同一条全名参考文献输出两次（常见于跨栏
    # 复制或同一文本框重复）。完全相同的题录不是两篇候选；保留第一
    # 条可定位的记录，避免同一作者-年份被判定为“无法消歧”。
    deduped: list[RefEntry] = []
    seen_entries: set[tuple[object, ...]] = set()
    for e in uniq:
        key = (
            e.year,
            tuple(a.casefold() for a in e.authors),
            re.sub(r"\s+", " ", e.title).strip().casefold(),
            re.sub(r"\s+", " ", e.raw).strip().casefold(),
        )
        if key in seen_entries:
            continue
        seen_entries.add(key)
        deduped.append(e)
    uniq = deduped
    if acl:
        # 全名格式的每一条都有“. 年份.”：没有年份的是附录等混进来的正文段落，不是参考文献；去掉后重新编号，保持连续
        uniq = [e for e in uniq if e.year]
        for i, e in enumerate(uniq, 1):
            e.index = i
    return style, uniq


def _year(raw: str) -> int | None:
    last = None
    for m in _YEAR_PAREN.finditer(raw):
        last = int(m.group(1))
    if last is None:
        for m in _YEAR_ANY.finditer(raw):
            last = int(m.group(1))
    if last is not None and not (1900 <= last <= date.today().year + 1):
        return None
    return last


def _parse_authors(text: str) -> tuple[list[str], int]:
    authors: list[str] = []
    pos = 0
    while True:
        m = _AUTHOR.match(text, pos)
        if not m:
            break
        authors.append(f"{m.group(1).strip()}, {m.group(2).strip()}")
        pos = m.end()
        et = _ETAL.match(text, pos)
        if et:
            authors.append("et al.")
            pos = et.end()
            break
        sep = _SEP.match(text, pos)
        if not sep:
            break
        pos = sep.end()
    return authors, pos


_INIT_FIRST_HYPHEN = re.compile(
    r"\s*(?:and\s+|&\s*)?((?:[A-Z]\.-[A-Z]\.\s?|(?:[A-Z]\.\s?){1,3})"
    r"(?:[a-z]+\s)?[A-Z][\w'’\-]+(?:\s[A-Z][\w'’\-]+)?)\s*(?:,|$)"
)
_INIT_FIRST = re.compile(
    r"\s*(?:and\s+|&\s*)?((?:[A-Z]\.\s?){1,3}(?:[a-z]+\s)?[A-Z][\w'’\-]+"
    r"(?:\s[A-Z][\w'’\-]+)?)\s*(?:,\s*|(?=\s+(?:and|&)\s+|$))"
)


_INIT_FIRST_ETAL = re.compile(r"\s*((?:[A-Z]\.\s?){1,3}[A-Z][\w'’\-]+)\s+et al\.?\s*,?")
# IEEE：标题用引号括起来，逗号在引号里面：“Differentiable collision-free parametric corridors,” in Proc. …
_QUOTED_TITLE = re.compile(r"[“\"]([^”\"]{8,}?)[,.]?[”\"]\s*,?\s*(.*)$", re.S)


def _parse_initials_first(text: str) -> tuple[list[str], int]:
    """“Y. Dong, X. Zhu, Z. Pan, Title. Venue (2024)”：名字首字母在前的作者表（Springer 等）。"""
    authors: list[str] = []
    pos = 0
    while True:
        m = _INIT_FIRST_HYPHEN.match(text, pos) or _INIT_FIRST.match(text, pos)
        if not m:
            break
        authors.append(m.group(1).strip())
        pos = m.end()
    et = _INIT_FIRST_ETAL.match(text, pos)  # “…, R. Julian et al., Title.”：最后一位作者后面直接跟 et al.
    if et:
        authors += [et.group(1).strip(), "et al."]
        pos = et.end()
    return (authors, pos) if authors else ([], 0)


def _title_end(rest: str) -> int:
    """标题结束的位置（句末标点的下标）：括号内部的句点不算，如 “Network Science (Cambridge Univ. Press, 2016)”。"""
    depth = 0
    for i, ch in enumerate(rest):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in ".?!" and depth == 0:
            nxt = rest[i + 1] if i + 1 < len(rest) else ""
            if nxt == "" or nxt.isspace() or nxt.isupper():
                return i
    return -1


_VENUE_START = re.compile(
    r"(?:in|proceedings|journal|transactions|trans\.|conference|arxiv|preprint|nature|science|ieee|acm|advances|annual|workshop|symposium|"
    r"international|findings|biorxiv|technical report|ph\.?d|thesis|book|chapter|vol\.?)\b", re.I)
_FUNCTION_WORDS = frozenset("a an the of for and in on with to via at by from as or is are".split())


def _title_end_with_subtitle(rest: str) -> int:
    """_title_end 的升级版：标题以问号/感叹号结尾、后面紧跟一句像副标题的话时（“Did Aristotle Use a Laptop? A question answering
    benchmark with implicit reasoning strategies. TACL.”），标题要带上副标题，否则副标题会被当成出处、拿去检索就配错论文。
    副标题的特征：句子式（至少两个小写的实词）、不以 In / Proceedings / Journal 之类的出处词开头；期刊名是首字母大写的几个词，不会满足。"""
    end = _title_end(rest)
    if end < 0 or rest[end] not in "?!":
        return end
    after = rest[end + 1:]
    tail = after.lstrip()
    if not tail[:1].isupper() or _VENUE_START.match(tail):
        return end
    e2 = _title_end(tail)
    if e2 < 0 or tail[e2] != ".":
        return end
    words = tail[:e2].split()
    content = [w for w in words[1:] if w[:1].islower() and w.lower() not in _FUNCTION_WORDS]
    if len(words) >= 4 and len(content) >= 2:
        return end + 1 + (len(after) - len(tail)) + e2
    return end


def _strip_trailing_publication_year(title: str, year: int | None) -> str:
    """Remove a trailing ``, YYYY`` that is publication metadata, not title text.

    Full-name reference styles often write ``Title, 2024.`` without a venue.
    The generic sentence-end detector cannot distinguish that comma from a
    genuine subtitle comma, so use the already extracted year as a conservative
    consistency check.  A title ending in a year without the metadata comma is
    left untouched.
    """
    if year is None:
        return title
    return re.sub(rf"\s*[,;]\s*{year}[a-z]?\s*$", "", title, flags=re.I).strip(" .")


def parse_fields(e: RefEntry, style: str) -> None:
    raw = e.raw
    m = _DOI.search(raw.replace("doi.org/ ", "doi.org/"))
    if m:
        e.doi = m.group(1).rstrip(".,;)").lower()
    am = _ARXIV_NEW.search(raw)
    if am:
        e.arxiv = am.group(1)
    else:
        ao = _ARXIV_OLD.search(raw)
        if ao:
            e.arxiv = ao.group(1)
    if e.doi:
        e.url = f"https://doi.org/{e.doi}"
    elif e.arxiv:
        e.url = f"https://arxiv.org/abs/{e.arxiv}"
    else:
        um = re.search(r"https?://\S+", raw)
        if um:
            e.url = um.group(0).rstrip(".,;)")
    e.year = _year(raw)
    if style == "author-year":
        fm = _YEAR_PAREN.search(raw)
        if fm and 1900 <= int(fm.group(1)) <= date.today().year + 1:
            e.year = int(fm.group(1))  # APA：年份紧跟在作者后面；条目里后面出现的括号年份（会议年份等）不算

    # ACL/NeurIPS 的“全名作者. 年份. 标题”格式优先走规范化分支，
    # 否则通用全名解析会把“Roland Vollgraf. 2018”误吞进作者名，
    # 参考文献虽然看似存在，作者-年份匹配却会失真。
    if style == "author-year" and (_parse_acl(e) or _parse_full_name_reference(e)):
        return
    authors, pos = _parse_authors(raw)
    if not authors:
        authors, pos = _parse_initials_first(raw)
    if not authors and style == "author-year":  # 机构作者：“OpenAI. (2023).”“World Health Organization. (2020).”
        om = _APA_ORG.match(raw)
        if om:
            authors, pos = [om.group(1).strip(" .,")], om.end(1)
        else:
            cm = _CORPORATE_AUTHOR.match(raw)
            if cm:
                authors, pos = [cm.group(1).strip(" .,")], cm.end()
    rest = raw[pos:].lstrip(" .,:;")
    if style == "author-year":  # “Smith, J. & Lee, K. (2020). Title. Venue.”
        ym = re.match(r"\(?\s*(?:19|20)\d{2}[a-z]?\s*\)?[.,]?\s*", rest)
        if ym:
            rest = rest[ym.end():]
    e.authors = authors if len(authors) >= 1 else []
    if not authors or rest[:3] in ("In ", "in "):
        return
    qm = _QUOTED_TITLE.match(rest)
    if qm:
        e.title = qm.group(1).strip(" ,.")
        e.venue = qm.group(2).strip(" .,;")
        e.messy = e.merged
        return
    end = _title_end_with_subtitle(rest)
    if end < 0:
        return
    title = rest[: end + (1 if rest[end] in "?!" else 0)].strip(" .")
    title = re.sub(r"\s*\(\s*(?:19|20)\d{2}[a-z]?\s*\)$", "", title)  # Science 格式：“Title (2023). arXiv…”，纯年份括号在句号前；带出版社的括号是书名的一部分，不动
    venue = rest[end + 1:].strip(" .,;")
    # 标题里夹着页码区间或括号年份，说明这一条被别的栏的文字弄乱了：不报告标题，只留原文
    if len(title) < 8 or re.search(r"\d{3,}[–\-]\d{2,}|\(\w*,?\s*\d{4}\)", title):
        e.messy = True
        return
    e.title = title
    e.venue = re.sub(r"\s*\((?:[^()]*?[\s,])?\d{4}[a-z]?\)\.?\s*$", "", venue).strip(" .,;")
    if e.merged:
        e.messy = True


def entry_to_dict(e: RefEntry) -> dict:
    return {
        "index": e.index, "ord": e.ord, "page": e.page, "ords": e.ords, "raw": e.raw, "authors": e.authors,
        "title": e.title, "year": e.year, "venue": e.venue, "doi": e.doi, "arxiv": e.arxiv, "url": e.url,
        "merged": e.merged, "messy": e.messy,
    }


def first_author_surname(e: dict) -> str:
    """第一作者姓氏（用于作者-年份引用的匹配）。

    题录中的作者字段不一定都是 ``Surname, Initials``：联网题录、不同
    PDF 解析器和人工导入还会产生 ``Initials Surname`` 或完整姓名。只
    取逗号前的内容会把 ``M. Ghafarollahi`` 误识别成 ``m``，从而使正文
    中的 ``Ghafarollahi & Buehler, 2024`` 无法映射到参考文献。
    """
    for a in e.get("authors") or []:
        if a and a != "et al.":
            value = re.sub(r"\s+", " ", str(a).strip())
            if "," in value:
                # ``van der Berg, J.`` 保留姓氏中的粒子；题录的逗号后面
                # 是名字/首字母，因此只看逗号前。
                family = value.split(",", 1)[0].strip()
            else:
                words = [w for w in re.split(r"\s+", value) if w]
                # 完整姓名和“首字母 姓氏”都取最后一个非首字母词。
                # 例如 ``M. Ghafarollahi`` -> ``Ghafarollahi``。
                family = next((w for w in reversed(words) if not re.fullmatch(r"[A-Za-zÀ-ÿ](?:[.-])?", w)), words[-1] if words else "")
            return re.sub(r"[^\w\-]", "", family).lower()
    return ""
