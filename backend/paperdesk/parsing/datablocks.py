"""图内数据块的归类：落在图版面里的“数字堆砌”“标签堆砌”“子图标题”段落不属于正文阅读流。

解析阶段只检测到图的各个子图区域（矢量图/位图），子图之间的数据网格（如 Fig.5 里每个网络的 Avg score 表）、
坐标轴刻度、方法名图例都是普通文字，会被当成正文段落。这里用图注推出“图的版面区”，再把区内不像句子的段落改成 figure_text。
纯函数，便于测试：输入是已经排好序的段落（dict 或带属性的对象均可，通过 getter 访问）与图实体。
"""
from __future__ import annotations

import re
from typing import Callable, Iterable

CAPTION_FIG_RE = re.compile(r"^\s*(?:(?:Supplementary |Extended Data )?)(?:Fig\.|Figure|FIGURE|图)\s*[A-Z]?\d+[A-Za-z]?\s*[:.|：]")
PANEL_TITLE_RE = re.compile(r"^(?:[a-z]\s+)?[A-Z][A-Za-z0-9\-]*\s*[–—-]\s*\S")  # “d CN – crime – node-unweighted …”
NUM_TOKEN_RE = re.compile(r"^[-+−–]?\d+(?:[.,]\d+)*(?:[%×x]\d*)?$|^NA$|^N/A$|^n\.?a\.?$", re.IGNORECASE)
SENTENCE_END_RE = re.compile(r"[.!?。！？][\"”’)\]]?\s*$")
LIST_INTRO_RE = re.compile(r"(?:as follows|the following|these are|these include|include(?:s)?)\s*[,：:;]\s*$", re.IGNORECASE)
_LIST_BULLET_RE = re.compile(r"[•◦▪‣]\s+(?=[A-Za-zÀ-ÖØ-öø-ÿ一-鿿])")
# Do not treat a decimal/section suffix such as ``Appendix E.1. We ...`` as
# a list item.  The former look-behind only rejected a directly preceding
# letter, so the period before the digit made the suffix look like ``1. We``
# and duplicated the remainder of the paragraph.  Genuine list items at the
# start of a sentence still match; ``E.1.``, ``3.1.`` and ``2024.1.`` do not.
_LIST_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9.])\d{1,2}[.)]\s+(?=[A-ZÀ-ÖØ-öø-ÿ一-鿿])")

MIN_TOKENS = 6


def tokens(text: str) -> list[str]:
    return [t for t in re.split(r"\s+", text.strip()) if t]


def split_bullet_text(text: str) -> list[str]:
    """把被 PDF/MinerU 合并到一个段落里的列表项拆开。

    只在项目符号位于段首，或前文已经结束一个句子/标签时切分；普通正文中的
    装饰性圆点不会因此被强行拆段。返回结果保留项目符号本身，便于原文、译文和
    复制内容都保持原始列表语义。
    """
    s = str(text or "")
    starts: list[int] = []
    for m in _LIST_BULLET_RE.finditer(s):
        before = s[:m.start()].rstrip()
        if not before or re.search(r"[.!?。！？:;；]$", before):
            starts.append(m.start())
    number_starts = [m.start() for m in _LIST_NUMBER_RE.finditer(s)]
    if number_starts and (
        number_starts[0] <= 2
        or re.search(r"[.!?。！？:;；]$", s[:number_starts[0]].rstrip())
        or LIST_INTRO_RE.search(s[:number_starts[0]].rstrip())
    ):
        starts.extend(number_starts)
    starts = sorted(set(starts))
    if not starts or (len(starts) == 1 and starts[0] == 0):
        return [s]
    cuts = starts if starts[0] == 0 else [0, *starts]
    out: list[str] = []
    for i, start in enumerate(cuts):
        end = cuts[i + 1] if i + 1 < len(cuts) else len(s)
        part = s[start:end].strip()
        if part:
            out.append(part)
    return out or [s]


def numeric_ratio(text: str) -> float:
    toks = tokens(text)
    if not toks:
        return 0.0
    return sum(1 for t in toks if NUM_TOKEN_RE.match(t)) / len(toks)


def is_numeric_dense(text: str) -> bool:
    """大部分词是数字（数据网格、坐标轴刻度）。"""
    toks = tokens(text)
    return len(toks) >= MIN_TOKENS and numeric_ratio(text) >= 0.6


def is_data_mixture(text: str) -> bool:
    """数字加上反复出现的行名/列名（“Flickr 5.98 5.78 … HDA CI MinSum BPD CoreHD …”）：每个词不是数字就是反复出现的标签，
    数字占比单独不到 0.6、标签占比也不够，合起来是典型的数据网格。"""
    toks = tokens(text)
    if len(toks) < MIN_TOKENS or SENTENCE_END_RE.search(text):
        return False
    from collections import Counter

    nums = [t for t in toks if NUM_TOKEN_RE.fullmatch(t)]
    words = Counter(t.lower() for t in toks if not NUM_TOKEN_RE.fullmatch(t))
    repeated = sum(c for w, c in words.items() if c >= 2 and len(w) <= 12)
    return len(nums) >= 6 and (len(nums) + repeated) / len(toks) >= 0.8


def is_label_soup(text: str) -> bool:
    """同一组很短的词反复出现（图例：HDA CI RatioCut FINDER HDA CI RatioCut FINDER …），没有句子成分。"""
    toks = tokens(text)
    if len(toks) < MIN_TOKENS or SENTENCE_END_RE.search(text):
        return False
    distinct = len({t.lower() for t in toks})
    avg_len = sum(len(t) for t in toks) / len(toks)
    return distinct / len(toks) <= 0.55 and avg_len <= 10


ROW_RE = re.compile(r"[A-Za-z][\w\-]*(?:\s[A-Za-z][\w\-]*){0,2}\s+(?:[-+−–]?\d[\d.,]*\s+){2,}[-+−–]?\d[\d.,]*")


def tabular_row_count(text: str) -> int:
    """文字里有几处“行标签 + 至少 3 个数字”（数据网格的行，如 “Crime 11.62 12.43 13.83 …”）。"""
    return len(ROW_RE.findall(text))


def is_tabular_rows(text: str) -> bool:
    """这段文字是数据网格的行（而不是曲线图的刻度或图例）：有行标签加数字的写法，且数字占多数。"""
    return tabular_row_count(text) >= 1 and numeric_ratio(text) >= 0.5


def looks_like_sentence(text: str) -> bool:
    """较长的、以句号结尾、含较多小写单词的才算正文句子；图里的短标签不算。"""
    t = text.strip()
    words = [w for w in tokens(t) if re.search(r"[a-z]{3,}", w)]
    return len(t) >= 140 and bool(SENTENCE_END_RE.search(t)) and len(words) >= 18


def figure_zones(passages: list, figures: Iterable, get: Callable[[object, str], object]) -> list[dict]:
    """推出每张图的版面区：[{page, caption_ord, x0, y0, x1, y1}]。

    图注（“Fig. N | …”）在图的下方：同页上、位于图注上方且没有被另一个图注隔开的所有图区域，合起来就是这张图的版面。
    """
    zones: list[dict] = []
    caps = [p for p in passages if get(p, "kind") == "caption" and CAPTION_FIG_RE.match(str(get(p, "text")))]
    by_page: dict[int, list] = {}
    for c in caps:
        by_page.setdefault(get(c, "page"), []).append(c)
    regs = [f for f in figures if get(f, "kind") == "figure"]
    for page, page_caps in by_page.items():
        page_caps.sort(key=lambda p: get(p, "bbox")[1])
        page_regs = [f for f in regs if get(f, "page") == page]
        prev_bottom = 0.0
        for cap in page_caps:
            cy0 = get(cap, "bbox")[1]
            mine = [f for f in page_regs if prev_bottom - 2 <= get(f, "bbox")[1] and get(f, "bbox")[3] <= cy0 + 8]
            if mine:
                x0 = min(get(f, "bbox")[0] for f in mine)
                y0 = min(get(f, "bbox")[1] for f in mine)
                x1 = max(get(f, "bbox")[2] for f in mine)
                # 通栏的大图常常有一两个子图没被识别成图区域（比如最左边一列），版面区会缩在一侧：
                # 图已经很宽并且贴着一侧页边时，把另一侧扩到页边，免得左边的坐标和图例落在区外
                xs = [get(p, "bbox") for p in passages if get(p, "page") == page]
                if xs:
                    px0, px1 = min(b[0] for b in xs), max(b[2] for b in xs)
                    if x1 - x0 >= 0.55 * (px1 - px0):
                        if x1 >= px1 - 24:
                            x0 = min(x0, px0)
                        if x0 <= px0 + 24:
                            x1 = max(x1, px1)
                # 矢量图常只被区域检测器抓到右侧的一块，但正式题注仍然
                # 是整行宽度；左侧坐标轴/图例文字若落在窄区域外，就会被
                # 错当成正文段落。题注明显比检测到的图宽时，用题注的
                # 水平范围扩展“图版面区”，只影响短标签/数据块的归类，
                # 不会把自然语言正文吞进图内。
                caption_width = max(1.0, cap_box[2] - cap_box[0]) if (cap_box := get(cap, "bbox")) else 0.0
                if caption_width >= 1.55 * max(1.0, x1 - x0):
                    x0 = min(x0, cap_box[0])
                    x1 = max(x1, cap_box[2])
                zones.append({"page": page, "caption_ord": get(cap, "ord"), "x0": x0 - 4, "y0": y0 - 4, "x1": x1 + 4, "y1": cy0})
            prev_bottom = get(cap, "bbox")[3]
    return zones


def _inside(bbox, z: dict) -> bool:
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return z["x0"] <= cx <= z["x1"] and z["y0"] <= cy <= z["y1"]


def _overlap_ratio(bbox, z: dict) -> float:
    """返回 bbox 被图版面区覆盖的面积比例。

    仅看中心点会漏掉“图内文字被文字层合成一个长块、块中心已经落到图外”
    的情况。这里用段落自身面积作分母，保守地要求有明显覆盖才归入图内文字。
    """
    if not bbox or not z:
        return 0.0
    ix = max(0.0, min(bbox[2], z["x1"]) - max(bbox[0], z["x0"]))
    iy = max(0.0, min(bbox[3], z["y1"]) - max(bbox[1], z["y0"]))
    area = max(1.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
    return ix * iy / area


PANEL_LETTERS_RE = re.compile(r"^(?:[A-Za-z]\s+){0,7}[A-Za-z]$")
PANEL_LETTER_BAND = 30.0  # 版面区上边缘往上多远算“紧贴”


def _panel_letters_above(text: str, bbox, z: dict) -> bool:
    """文字只由单个字母组成（子图标号），并且紧贴在这张图版面区的上方、水平上落在版面区内。"""
    if not PANEL_LETTERS_RE.match(text.strip()):
        return False
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return z["x0"] <= cx <= z["x1"] and z["y0"] - PANEL_LETTER_BAND <= cy < z["y0"]


def data_reason(text: str, in_zone: bool) -> str | None:
    """这段文字为什么应当归入“图内文字”；None 表示保持正文。"""
    if looks_like_sentence(text):
        return None
    if is_numeric_dense(text) or is_data_mixture(text):
        return "数字密集"
    if is_label_soup(text):
        return "图例或标签堆砌"
    if in_zone and (PANEL_TITLE_RE.match(text.strip()) or len(text.strip()) < 160):
        return "位于图的版面内"
    return None


def reclassify(passages: list, figures: Iterable, get: Callable[[object, str], object], set_kind: Callable[[object, str], None]) -> dict[int, str]:
    """把图版面内不像句子的 paragraph 改成 figure_text；返回 {ord: 原因}。

    只在图的版面区内处理（数字密集或标签堆砌的段落在版面区外保持原样，避免误伤正文里的数据表行）。
    """
    figures = list(figures)
    zones = figure_zones(passages, figures, get)
    # 算法框经常被版面模型标成普通 figure，且其内部文字可能在组装阶段
    # 暂时落成 paragraph。只要实体自身带有 Algorithm/算法题头，就把框内
    # 段落统一恢复为 figure_text，交给算法实体显示，不让伪代码混入正文。
    algorithm_boxes = [
        (get(f, "page"), get(f, "bbox")) for f in figures
        if get(f, "kind") == "figure"
        and re.match(r"(?i)^\s*(?:algorithm|算法)\b", str(get(f, "label") or ""))
    ]
    changed: dict[int, str] = {}
    for p in passages:
        if get(p, "kind") != "paragraph":
            continue
        if any(
            get(p, "page") == page
            and _inside(get(p, "bbox"), {"x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3]})
            for page, box in algorithm_boxes
        ):
            set_kind(p, "figure_text")
            changed[get(p, "ord")] = "算法区域"
            continue
        bbox = get(p, "bbox")
        visual_overlap = next(
            (
                _overlap_ratio(bbox, z)
                for z in zones
                if z["page"] == get(p, "page")
                and (_inside(bbox, z) or _overlap_ratio(bbox, z) >= 0.20)
                and max(0.0, min(bbox[2], z["x1"]) - max(bbox[0], z["x0"]))
                    >= 0.55 * max(1.0, bbox[2] - bbox[0])
            ),
            0.0,
        )
        z = next(
            (
                z
                for z in zones
                if z["page"] == get(p, "page")
                and (_inside(bbox, z) or _overlap_ratio(bbox, z) >= 0.20)
                and max(0.0, min(bbox[2], z["x1"]) - max(bbox[0], z["x0"]))
                >= 0.55 * max(1.0, bbox[2] - bbox[0])
            ),
            None,
        )
        if z is None:
            # 子图字母（“b a”“a b c”）常常在图的上边缘外面一点点：只有单个字母组成的短文字、紧贴在图上方才算图内文字
            above = next((z for z in zones if z["page"] == get(p, "page") and _panel_letters_above(str(get(p, "text")), get(p, "bbox"), z)), None)
            if above is not None:
                set_kind(p, "figure_text")
                changed[get(p, "ord")] = "子图字母"
            continue
        # 如果一个长 paragraph 从图内开始、又有至少四分之一面积落在图版面
        # 中，它通常是图片内部文字与后续正文被 MinerU 合成后的重复块。此时
        # 不能让 looks_like_sentence 把它放回正文流；真正的正文段落一般从
        # 图外开始，或只与图框边缘有很小面积相交。
        why = "图内文字层重复" if visual_overlap >= 0.25 and bbox[1] < z["y1"] else data_reason(str(get(p, "text")), True)
        if why:
            set_kind(p, "figure_text")
            changed[get(p, "ord")] = why
    return changed


# 公式实体是在版面分段时先产生的，图内坐标轴刻度和图例也可能因为数学字体
# 被误标成 formula。它们不应该进入公式识别队列，更不能让视觉模型把“90”或
# “Finance Agent”硬转成 LaTeX。
_AXIS_TICK_RE = re.compile(r"^\s*[([（]?[-+−–]?\d+(?:[.,]\d+)?\s*[]）).:：-]?\s*$")
_WORD_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:[\s\-–—]+[A-Za-z][A-Za-z0-9]*)*$")
_MATH_SIGNAL_RE = re.compile(r"[=<>≤≥≈≠∈∑∫∏√∞±×÷/\\^_{}]|\b(?:frac|sum|prod|int|lim|log|sin|cos|exp|mathrm|mathbf|mathbb)\b", re.I)


def obvious_non_formula(text: str) -> bool:
    """判断一个已被版面规则标成 formula 的块是否明显只是标签/刻度/序号。

    单独的短变量（如 ``x``、``N``）不能在这里否定，因为它可能确实是无编号显示公式；
    数字刻度、括号序号、纯英文标签和图例标题则可以安全排除。
    """
    s = " ".join(str(text or "").split()).strip()
    if not s:
        return True
    if _AXIS_TICK_RE.fullmatch(s):
        return True
    # 一整串刻度/表格数值（例如 ``56 58 60 62 64``）不是一个公式。
    # 这类内容经常被 PDF 的数学字体边界误切成一个 formula passage，
    # 但它不一定落在图框内部，所以不能只依赖 bbox 判断。
    numeric_tokens = [t.strip("[]()（）{}") for t in s.split()]
    if len(numeric_tokens) >= 3 and all(NUM_TOKEN_RE.fullmatch(t) for t in numeric_tokens):
        return True
    # Some PDF layout engines split the tail of a displayed equation into a
    # tiny text block such as ``PEpos.``.  It is a label/fragment, not a
    # standalone formula; sending it to vision produces a plausible-looking
    # but semantically truncated result.  Keep genuine expressions (which
    # contain an operator, subscript, command, or grouping) in the formula
    # queue while filtering bare word fragments with terminal punctuation.
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,}[.!?]", s) and not _MATH_SIGNAL_RE.search(s):
        return True
    return bool(_WORD_LABEL_RE.fullmatch(s) and (" " in s or "-" in s or len(s) > 3) and not _MATH_SIGNAL_RE.search(s))


def _center_in(bbox, zone) -> bool:
    if not bbox or not zone:
        return False
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return zone[0] <= cx <= zone[2] and zone[1] <= cy <= zone[3]


def filter_equations(equations: list, passages: list, figures: Iterable,
                     get: Callable[[object, str], object], set_kind: Callable[[object, str], None]) -> dict[int, str]:
    """移除明显的图内文字/刻度公式，并把对应 passage 改回 figure_text。

    规则解析和 MinerU 都走这里，避免同一类误识别只在某个解析器上修好。
    返回被过滤的 equation id/临时序号到原因，便于测试和日志使用。
    """
    # 图表坐标只能在同一页内比较。此前这里把整篇文章所有页的图表 bbox
    # 放在一个列表里，导致某页公式恰好落在另一页图表的坐标范围内时被误判为
    # “图内文字”，从而丢出公式队列。保留 page=None 的兼容行为，方便旧的
    # 轻量测试对象和没有页码的外部调用继续工作。
    def optional(obj, key):
        try:
            return get(obj, key)
        except (AttributeError, KeyError, TypeError):
            return None

    zones = [
        (optional(f, "page"), get(f, "bbox"))
        for f in figures
        if get(f, "kind") in ("figure", "table")
    ]
    p_by_ord = {get(p, "ord"): p for p in passages}
    kept, removed = [], {}
    for e in equations:
        text = str(get(e, "text") or "")
        bbox = get(e, "bbox")
        reason = None
        # 空公式框仍可能是 MinerU 识别到的真实公式但没有返回文字层内容；
        # 必须保留给后续视觉公式识别，不能把“空文本”当成明确的非公式。
        if text and obvious_non_formula(text):
            reason = "图内标签或刻度"
        elif any(
            (z_page is None or optional(e, "page") is None or z_page == optional(e, "page"))
            and _center_in(bbox, z_bbox)
            for z_page, z_bbox in zones
        ):
            reason = "位于图表区域内"
        if reason is None:
            kept.append(e)
            continue
        key = getattr(e, "id", None) or get(e, "passage_ord")
        removed[key] = reason
        p = p_by_ord.get(get(e, "passage_ord"))
        if p is not None and get(p, "kind") == "formula":
            set_kind(p, "figure_text")
    # 同一个公式块有时会同时出现在 MinerU 的 equation 列表和文字层重建结果里。
    # 这类重复项可能都带有编号，不能只用“无编号片段覆盖有编号公式”的旧规则
    # 过滤；先按“同页 + 文本完全相同 + 版面重叠”去重。相邻但不重叠的同文
    # 公式仍然保留，因为论文确实可能在不同位置重复定义同一个关系式。
    def formula_signature(e) -> str:
        raw = str(optional(e, "latex") or optional(e, "text") or "")
        raw = re.sub(r"\\tag\*?\{[^{}]*\}", "", raw)
        return re.sub(r"\s+", "", raw).strip()

    def overlap_ratio(a, b) -> float:
        ix = min(a[2], b[2]) - max(a[0], b[0])
        iy = min(a[3], b[3]) - max(a[1], b[1])
        if ix <= 0 or iy <= 0:
            return 0.0
        aa = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
        bb = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
        return (ix * iy) / min(aa, bb)

    exact: list = []
    for e in kept:
        duplicate = None
        sig = formula_signature(e)
        if sig:
            for previous in exact:
                if formula_signature(previous) != sig:
                    continue
                if optional(e, "page") is not None and optional(previous, "page") is not None and optional(e, "page") != optional(previous, "page"):
                    continue
                if overlap_ratio(get(e, "bbox"), get(previous, "bbox")) >= 0.35:
                    duplicate = previous
                    break
        if duplicate is None:
            exact.append(e)
            continue
        # 优先保留带正式编号的项；同样有编号时保留 bbox 更大的主块。
        e_no = (optional(e, "number") or "").strip()
        old_no = (optional(duplicate, "number") or "").strip()
        e_area = max(1.0, (get(e, "bbox")[2] - get(e, "bbox")[0]) * (get(e, "bbox")[3] - get(e, "bbox")[1]))
        old_area = max(1.0, (get(duplicate, "bbox")[2] - get(duplicate, "bbox")[0]) * (get(duplicate, "bbox")[3] - get(duplicate, "bbox")[1]))
        if (e_no and not old_no) or (e_no == old_no and e_area > old_area):
            exact[exact.index(duplicate)] = e
            duplicate, kept_item = e, duplicate
        else:
            kept_item = e
        key = getattr(kept_item, "id", None) or get(kept_item, "passage_ord")
        removed[key] = "同一版面公式重复"
        p = p_by_ord.get(get(kept_item, "passage_ord"))
        if p is not None and get(p, "kind") == "formula":
            set_kind(p, "figure_text")

    kept = exact

    # 数学字体经常把矩阵/分情况公式的内部行再次切成一个“无编号公式”。
    # 这类块和带编号的主公式在同页高度重叠，若继续保留，阅读器会把同一
    # 行显示两次，视觉识别也会重复发送同一片内容。只过滤高重叠的无编号
    # 子块；相邻但不重叠的真正无编号公式保留。
    numbered = [e for e in kept if (optional(e, "number") or "").strip()]
    deduped = []
    for e in kept:
        if (optional(e, "number") or "").strip():
            deduped.append(e)
            continue
        eb = get(e, "bbox")
        duplicate = False
        for n in numbered:
            if optional(e, "page") is not None and optional(n, "page") is not None and optional(e, "page") != optional(n, "page"):
                continue
            nb = get(n, "bbox")
            ix = min(eb[2], nb[2]) - max(eb[0], nb[0])
            iy = min(eb[3], nb[3]) - max(eb[1], nb[1])
            if ix <= 0 or iy <= 0:
                continue
            small_area = max(1.0, (eb[2] - eb[0]) * (eb[3] - eb[1]))
            if ix * iy / small_area >= 0.55:
                duplicate = True
                break
        if duplicate:
            key = getattr(e, "id", None) or get(e, "passage_ord")
            removed[key] = "带编号公式内部的重复片段"
            p = p_by_ord.get(get(e, "passage_ord"))
            if p is not None and get(p, "kind") == "formula":
                set_kind(p, "figure_text")
        else:
            deduped.append(e)
    equations[:] = deduped
    return removed
