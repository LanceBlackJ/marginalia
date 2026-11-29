"""阅读器所需的查询：大纲、按页段落、选中文字定位、论文内全文检索。"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from typing import Iterable

from .context import AppContext
from .materials.labels import supp_label_fts
from .parsing import inline_math
from .parsing import datablocks
from .parsing.pdf_text_repair import repair_reference_passages
from .parsing.pdf_parser import LIGATURES
from .parsing.layout import clean_caption_text
from .util import ApiError, loads
from .reading_model import canonical_passage

PASSAGE_SQL = """
SELECT p.ord, p.page, p.kind, p.text, p.x0, p.y0, p.x1, p.y1, p.source, p.bold_json, p.math_json, p.italic_json, s.title AS section_title, s.id AS section_id
FROM passages p LEFT JOIN sections s ON s.id = p.section_id
"""


def inline_math_review_tag() -> str:
    """当前行内公式视觉复核版本；延迟导入避免阅读器与视觉模块循环依赖。"""
    from .vision.inline_math_ai import INLINE_MODEL_TAG

    return INLINE_MODEL_TAG


def clean_footnote_text(text: str) -> str:
    """Keep the footnote marker visually separate from its first word.

    PDF text layers often return ``1Some`` instead of the typeset ``1 Some``.
    The missing separator makes a footnote look like it was glued into the
    preceding paragraph, especially in the translated reading view.
    """
    return re.sub(r"^(\s*\d{1,3})(?=[A-Za-z\u3400-\u9fff])", r"\1 ", str(text or ""))


def _sec_id(row: sqlite3.Row) -> str | None:
    """所属章节的 id（和 /outline 里目录项的 id 一致）：同名小节（两个 Results）靠它区分，不能只靠标题。"""
    v = row["section_id"] if "section_id" in row.keys() else None
    return None if v is None else str(v)


def passage_dict(row: sqlite3.Row, *, with_text: bool = True, bar_variables: set[str] | None = None) -> dict:
    d = {
        "ord": row["ord"],
        "page": row["page"],
        "kind": row["kind"],
        "section_title": row["section_title"],
        "section_id": _sec_id(row),
        "source": row["source"] if "source" in row.keys() else "text",
        "bbox": [row["x0"], row["y0"], row["x1"], row["y1"]],
    }
    if with_text:
        raw_text = inline_math.normalize_math_text(row["text"], bar_variables)
        raw_math = loads(row["math_json"], []) if "math_json" in row.keys() and row["math_json"] else []
        raw_text, canonical_math = inline_math.collapse_repeated_math_text(raw_text, raw_math)
        d["math"] = _math_of(row, bar_variables, raw_text, canonical_math)
        d["text"] = clean_caption_text(raw_text) if row["kind"] == "caption" else raw_text
        d["bold"] = _bold_of(row)
        d["italic"] = _bold_of(row, "italic_json")
        # This is the single canonical inline representation consumed by new
        # clients.  Keep the legacy text/math fields for old renderer builds.
        d["content"] = canonical_passage(d["text"], d["math"])["nodes"]
    return d


def _math_of(
    row: sqlite3.Row,
    bar_variables: set[str] | None = None,
    text_override: str | None = None,
    runs_override: list[dict] | None = None,
) -> list[dict]:
    raw = row["math_json"] if "math_json" in row.keys() else None
    runs = runs_override if runs_override is not None else (inline_math.flatten_runs(loads(raw, [])) if raw else [])
    source_text = text_override if text_override is not None else str(row["text"] or "")
    # 旧解析结果可能把裸 TeX 留在 text 里却没有 math_json；读取时动态补成
    # 行内公式，避免把 \beta_{1}、\mathrm{Ca^{2+}}、i_{f} 原样打印出来。
    runs = inline_math.math_runs_for_text(source_text, runs)
    source_text, runs = inline_math.collapse_repeated_math_text(source_text, runs)
    out = []
    for r in runs:
        item = dict(r)
        if item.get("tex"):
            item["tex"] = inline_math.normalize_tex(item["tex"], bar_variables)
            # 通用的行内公式渲染判定：只看候选本身有没有明确的数学结构
            # （下标/上标、命令、希腊字母、运算符、函数调用形态），不依赖
            # 视觉复核标记 ai_checked。这样所有论文——不只被视觉复核过的——
            # 都能渲染真正的公式，而 ``p``/``s, w``/``(x)`` 这类 PDF 文字层
            # 噪声和普通英文词会被拒掉。ai_checked 只是“已人工/视觉确认过”
            # 的加分项：确认过的一律渲染，但是否渲染不再以它为条件。
            reviewed = bool(item.get("ai_checked")) and item.get("ai_model") == inline_math_review_tag()
            _tex = item.get("tex") or ""
            _single_letter = len(_tex.strip()) == 1 and _tex.strip().isalpha()
            if inline_math.is_noise_inline_math(item["tex"], item.get("src"), reviewed):
                # PDF 文字层噪声/明显非公式（普通英文词、孤立字母、裸括号、
                # 纯数字等）永远不渲染——历史 ai_checked 标记可能是噪声误标，
                # 不能绕过这一步。
                #
                # 例外：孤立*单字母*候选（``s``/``w``/``p``/``V``/``θ``）歧义高，
                # 可能是真公式变量（``where x``/``x is``/``V(s)`` 等定义语境），
                # 也可能是正文字母。这里不急着按噪声一刀切丢光，交给
                # canonical 的逐处语境判断（_likely_plain_single_letter）决定哪
                # 一处是变量再渲染，避免把 ``V(s)`` 里的变量丢成纯文本。只有
                # 非单字母的明显噪声才在此直接放弃。
                if not _single_letter:
                    item["tex"] = None
            elif not (reviewed or inline_math.is_renderable_inline_math(item["tex"], item.get("src"), reviewed)):
                item["tex"] = None
        if item.get("src"):
            item["src"] = inline_math.normalize_math_text(item["src"], bar_variables)
        if not item.get("tex") or inline_math.safe_tex(item.get("tex")):
            out.append(item)
    return out


def _display_texts(app: AppContext, paper_id: str, rows: list[sqlite3.Row]) -> tuple[dict[int, str], set[str]]:
    """为阅读器准备文本；参考文献仅在检测到字体损坏时走一次保守回退。"""
    refs = [
        {"ord": r["ord"], "page": r["page"] if "page" in r.keys() else None, "text": r["text"]}
        for r in rows
        if r["kind"] == "reference"
    ]
    repair_reference_passages(app.paths.paper_dir(paper_id) / "original.pdf", refs)
    raw_texts = [str(r["text"] or "") for r in rows]
    bar_variables: set[str] = set()
    for text in raw_texts:
        bar_variables.update(inline_math._bar_variables(text))
    if not bar_variables:
        # 单段接口也必须使用整篇论文的字体证据，否则单独请求“\frac{d^2}{d}”
        # 时看不到另一页已经明确出现的 d̄，无法恢复丢失的分母横线。
        with app.db.session() as conn:
            all_texts = conn.execute("SELECT text FROM passages WHERE paper_id = ?", (paper_id,)).fetchall()
        for r in all_texts:
            bar_variables.update(inline_math._bar_variables(str(r["text"] or "")))
    repaired = {r["ord"]: inline_math.normalize_math_text(r["text"], bar_variables) for r in refs}
    out: dict[int, str] = {}
    for r in rows:
        text = repaired.get(r["ord"], inline_math.normalize_math_text(r["text"], bar_variables))
        if r["kind"] == "caption":
            out[r["ord"]] = clean_caption_text(text)
        elif r["kind"] == "footnote":
            out[r["ord"]] = clean_footnote_text(text)
        else:
            out[r["ord"]] = text
    return out, bar_variables


def _bold_of(row: sqlite3.Row, col: str = "bold_json") -> list[str]:
    raw = row[col] if col in row.keys() else None
    return loads(raw, []) if raw else []


def _ensure_paper(conn: sqlite3.Connection, paper_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT id, has_pdf, page_count FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise ApiError("not_found", "论文不存在", 404)
    return row


def legacy_non_formula_equations(app: AppContext, paper_id: str) -> tuple[set[int], set[int]]:
    """兼容旧解析结果：返回应从公式队列/正文公式块里排除的 equation id 和 passage ord。

    解析器的新版本会在入库前完成这一步；旧库不需要用户先手动清空数据，阅读和公式任务
    也会即时把图表刻度、图例、序号和普通标签排除掉。
    """
    with app.db.session() as conn:
        equations = conn.execute(
            "SELECT id, page, passage_ord, text, x0, y0, x1, y1 FROM equations WHERE paper_id = ?", (paper_id,)
        ).fetchall()
        figures = conn.execute(
            "SELECT page, x0, y0, x1, y1, kind FROM figures WHERE paper_id = ?", (paper_id,)
        ).fetchall()
    by_page = {}
    for f in figures:
        by_page.setdefault(f["page"], []).append((f["x0"], f["y0"], f["x1"], f["y1"], f["kind"]))
    bad_ids, bad_ords = set(), set()
    for e in equations:
        zones = [f[:4] for f in by_page.get(e["page"], []) if f[4] in ("figure", "table")]
        bbox = (e["x0"], e["y0"], e["x1"], e["y1"])
        inside = any(datablocks._center_in(bbox, z) for z in zones)
        if datablocks.obvious_non_formula(e["text"]) or inside:
            bad_ids.add(e["id"])
            if e["passage_ord"] is not None:
                bad_ords.add(e["passage_ord"])
    return bad_ids, bad_ords


def get_outline(app: AppContext, paper_id: str) -> dict:
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)
        rows = conn.execute(
            "SELECT id, title, level, page, source FROM sections WHERE paper_id = ? ORDER BY ord", (paper_id,)
        ).fetchall()
    source = rows[0]["source"] if rows else "none"
    return {
        "source": source,
        "items": [{"id": str(r["id"]), "title": r["title"], "level": r["level"], "page": r["page"]} for r in rows],
    }


def page_passages(app: AppContext, paper_id: str, page: int) -> dict:
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)
        info = conn.execute(
            "SELECT width, height FROM page_info WHERE paper_id = ? AND page = ?", (paper_id, page)
        ).fetchone()
        if info is None:
            raise ApiError("not_found", "页码超出范围", 404)
        rows = conn.execute(
            PASSAGE_SQL + " WHERE p.paper_id = ? AND p.page = ? ORDER BY p.ord", (paper_id, page)
        ).fetchall()
    texts, bar_variables = _display_texts(app, paper_id, list(rows))
    _bad_eq_ids, bad_eq_ords = legacy_non_formula_equations(app, paper_id)
    items = []
    for r in rows:
        item = passage_dict(r, bar_variables=bar_variables)
        if r["ord"] in bad_eq_ords:
            item["kind"] = "figure_text"
        display = texts[r["ord"]]
        item["text"] = _strip_math_delims(display, item.get("content") or [])
        item["content"] = canonical_passage(item["text"], item.get("math", []))["nodes"]
        items.append(item)
    return {"page": page, "width": info["width"], "height": info["height"], "items": items}


def full_text(app: AppContext, paper_id: str) -> dict:
    """整篇论文解析出的文字，按阅读顺序（页、段落序号）排列；不含坐标，供“文本”视图展示与复制。"""
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)
        rows = conn.execute(PASSAGE_SQL + " WHERE p.paper_id = ? ORDER BY p.ord", (paper_id,)).fetchall()
    texts, bar_variables = _display_texts(app, paper_id, list(rows))
    _bad_eq_ids, bad_eq_ords = legacy_non_formula_equations(app, paper_id)
    items = []
    for r in rows:
        content = canonical_passage(texts[r["ord"]], _math_of(r, bar_variables))["nodes"]
        items.append(
            {"ord": r["ord"], "page": r["page"], "kind": "figure_text" if r["ord"] in bad_eq_ords else r["kind"], "section_title": r["section_title"], "section_id": _sec_id(r), "source": r["source"],
             "text": _strip_math_delims(texts[r["ord"]], content),
             "bbox": [r["x0"], r["y0"], r["x1"], r["y1"]], "bold": _bold_of(r), "italic": _bold_of(r, "italic_json"), "math": _math_of(r, bar_variables), "content": canonical_passage(_strip_math_delims(texts[r["ord"]], content), _math_of(r, bar_variables))["nodes"]}
        )
    return {"count": len(items), "chars": sum(len(i["text"]) for i in items), "items": items, "revision": revision(app, paper_id)}


def revision(app: AppContext, paper_id: str) -> str:
    """这篇论文当前这一版段落的“版本号”：段落序号、长度、开头文字有任何变化（例如重新解析之后序号整体前移）它就变。
    阅读页拿着旧版段落去配新版的译文会整体错位；两边各带一个版本号，对不上就重新载入。"""
    with app.db.session() as conn:
        rows = conn.execute("SELECT ord, kind, text FROM passages WHERE paper_id = ? ORDER BY ord", (paper_id,)).fetchall()
    texts, _ = _display_texts(app, paper_id, list(rows))
    h = hashlib.sha1()
    for r in rows:
        text = texts[r["ord"]]
        h.update(f"{r['ord']}:{len(text)}:{text[:16]}\n".encode("utf-8"))
    return h.hexdigest()[:12]


def _strip_math_delims(display: str, content: list[dict]) -> str:
    """剥掉正文里残余的行内公式定界符 ``$…$``。

    旧解析/AI 流程偶尔把公式连同 ``$…$`` 定界符写进段落文本（如
    ``repurpose $p_{\\theta}$ into …``），同一公式又被识别成 content 数学节点。
    用这些已识别公式的原文做匹配键，剥掉定界符：正文不再出现多余的 ``$``、
    复制时不会叠成 ``$$…$$``；货币价格、普通符号和字体乱码（不被识别成公式）
    原样保留。
    """
    math_keys = {re.sub(r"\s+", "", str(n.get("text") or "")) for n in content if n.get("kind") == "math"}
    return inline_math.strip_dollar_delimiters(display, math_keys=math_keys)


def get_passage(app: AppContext, paper_id: str, ord_: int) -> dict:
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)
        row = conn.execute(PASSAGE_SQL + " WHERE p.paper_id = ? AND p.ord = ?", (paper_id, ord_)).fetchone()
    if row is None:
        raise ApiError("not_found", "段落不存在", 404)
    texts, bar_variables = _display_texts(app, paper_id, [row])
    item = passage_dict(row, bar_variables=bar_variables)
    # _display_texts 重新生成了展示文本（含脚注/图注清理），剥掉包裹已识别公式
    # 的冗余 $…$ 定界符：正文不出现多余的 $、复制不叠成 $$…$$。
    display = texts[ord_]
    item["text"] = _strip_math_delims(display, item.get("content") or [])
    item["content"] = canonical_passage(item["text"], item.get("math", []))["nodes"]
    return item


# ---- 文本归一化与匹配 ----
_LIG = re.compile("|".join(map(re.escape, LIGATURES)))
_WORD = re.compile(r"[a-z0-9]{2,}|[一-鿿]")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _LIG.sub(lambda m: LIGATURES[m.group(0)], text)
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)  # 行末连字符
    return re.sub(r"\s+", " ", text).strip().lower()


def words(text: str) -> set[str]:
    return set(_WORD.findall(normalize(text)))


def score_match(selection: str, passage_text: str) -> float:
    ns, npas = normalize(selection), normalize(passage_text)
    if not ns or not npas:
        return 0.0
    if ns in npas:
        return 1.0
    if len(npas) > 20 and npas in ns:
        return min(0.95, len(npas) / len(ns) + 0.3)
    sw = words(ns)
    if not sw:
        return 0.0
    return len(sw & words(npas)) / len(sw) * 0.9


def locate(app: AppContext, paper_id: str, text: str, page: int | None) -> list[dict]:
    if not text or not text.strip():
        raise ApiError("bad_request", "选中文字为空")
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)

        def scan(where: str, args: Iterable) -> list[dict]:
            rows = conn.execute(PASSAGE_SQL + where + " ORDER BY p.ord", tuple(args)).fetchall()
            out = []
            for r in rows:
                if r["kind"] == "reference":
                    continue
                sc = score_match(text, r["text"])
                if sc >= 0.4:
                    d = passage_dict(r, with_text=False)
                    d["score"] = round(sc, 3)
                    out.append(d)
            return sorted(out, key=lambda d: -d["score"])[:5]

        found: list[dict] = []
        if page:
            found = scan(" WHERE p.paper_id = ? AND p.page BETWEEN ? AND ?", (paper_id, page - 1, page + 1))
            # 优先本页：相邻页只在本页没有好结果时采用
            same = [d for d in found if d["page"] == page]
            if same and same[0]["score"] >= 0.6:
                found = same
        if not found or found[0]["score"] < 0.6:
            wider = scan(" WHERE p.paper_id = ?", (paper_id,))
            if wider and (not found or wider[0]["score"] > found[0]["score"]):
                found = wider
    return found


# ---- 论文内全文检索 ----
def fts_query(terms: Iterable[str], *, prefix: bool = False, operator: str = "AND") -> str:
    parts = []
    for t in terms:
        t = t.replace('"', " ").strip()
        if t:
            parts.append(f'"{t}"' + ("*" if prefix else ""))
    return f" {operator} ".join(parts)


def query_terms(q: str) -> list[str]:
    return [t for t in re.split(r"[\s,;，；]+", normalize(q)) if t]


def make_snippet(text: str, terms: list[str], width: int = 160) -> tuple[str, list[list[int]]]:
    low = text.lower()
    first = min((i for i in (low.find(t) for t in terms) if i >= 0), default=0)
    start = max(0, first - width // 3)
    end = min(len(text), start + width)
    snippet = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    sl = snippet.lower()
    ranges: list[list[int]] = []
    for t in terms:
        pos = 0
        while t and (i := sl.find(t, pos)) >= 0:
            ranges.append([i + len(prefix), i + len(prefix) + len(t)])
            pos = i + len(t)
    ranges.sort()
    return prefix + snippet + suffix, ranges


def search(app: AppContext, paper_id: str, q: str, limit: int = 30) -> list[dict]:
    terms = query_terms(q)
    if not terms:
        return []
    with app.db.session() as conn:
        _ensure_paper(conn, paper_id)
        rows: list = []
        match = fts_query(terms, prefix=True)
        alt = supp_label_fts(q)
        if alt:  # “Supplementary Table 5” 在补充材料 PDF 里常写成 “Table S5”：两种写法都要能搜到
            match = f"({match}) OR {alt}"
        try:
            rows = conn.execute(
                "SELECT p.ord, p.page, p.kind, p.text, p.x0, p.y0, p.x1, p.y1, s.title AS section_title, "
                "bm25(passages_fts) AS rank FROM passages_fts f JOIN passages p ON p.id = f.rowid "
                "LEFT JOIN sections s ON s.id = p.section_id "
                "WHERE passages_fts MATCH ? AND p.paper_id = ? ORDER BY rank LIMIT ?",
                (match, paper_id, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        if not rows:  # 中文等无分词语言，或前缀不匹配：退化为子串检索
            like = "%" + "%".join(t.replace("%", "\\%") for t in terms) + "%"
            rows = conn.execute(
                PASSAGE_SQL.replace("s.title AS section_title", "s.title AS section_title, 0.0 AS rank")
                + " WHERE p.paper_id = ? AND lower(p.text) LIKE ? ESCAPE '\\' ORDER BY p.ord LIMIT ?",
                (paper_id, like, limit),
            ).fetchall()
    out = []
    for r in rows:
        snippet, ranges = make_snippet(r["text"], terms)
        d = passage_dict(r, with_text=False)
        d.update({"snippet": snippet, "highlights": ranges, "score": round(-float(r["rank"]), 4)})
        out.append(d)
    return out
