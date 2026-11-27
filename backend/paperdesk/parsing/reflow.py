"""阅读流重排：图和表不切断正文，并紧跟在首次提到它的段落后面。

PDF 里图表按版面位置夹在正文中间：常常把一个句子从中间切成两半（“…methods that use | 图 1 | pyramids of images…”），
或者离提到它的地方隔了好几页。这里把每张图/表（图注 + 图里的文字 + 表里的数据）作为一组拿出正文流，
放回“第一次提到它的段落”后面（没有段落提到它就放回原来前一段的后面），并保证不会插进被切成两半的句子里。
纯函数、不依赖 PDF：输入段落、图实体、公式实体，原地改顺序并重新编号（ord 即阅读顺序）。
"""
from __future__ import annotations

import re
from typing import Any

SENTENCE_END = re.compile(r"[.!?。！？:：;；][\"”’)\]）]*\s*$")
DANGLING_END = re.compile(r"\b(?:in|of|the|a|an|and|or|to|for|with|on|by|as|at|from|that|which|is|are|be|its|their|this|these|than|into|between)\s*$", re.IGNORECASE)
ABBREVIATED_REFERENCE_END = re.compile(
    r"\b(?:fig(?:ure)?s?|tbls?|tables?|eq(?:uation)?s?|sec(?:tion)?s?|refs?|apps?|algorithms?)\.?\s*$",
    re.IGNORECASE,
)
_ID = r"[A-Z]?\d+(?:\.\d+)?"
_SEP = r"(?:\s*(?:,|，|、|and|&|和|与|及|–|—|-|to)\s*)"
# 正文里的“提到”：Figure 1 / Figs. 2 and 3 / Fig. 4(a) / 图 5 / Table 2 / 表 3
MENTION_RE = re.compile(
    rf"(?<![A-Za-z])(Figures?|Figs?\.?|图|Tables?|表)\s*({_ID}[a-z]?(?:{_SEP}{_ID}[a-z]?)*)", re.IGNORECASE
)
CAPTION_RE = re.compile(rf"(?<![A-Za-z])(Figure|Fig\.?|FIGURE|图|Table|TABLE|表)\s*({_ID})", re.IGNORECASE)
ID_RE = re.compile(_ID)


def _kind_of(word: str) -> str:
    return "table" if word.lower().startswith(("table", "表")) else "fig"


def caption_key(text: str) -> tuple[str, str] | None:
    m = CAPTION_RE.search(text or "")
    return (_kind_of(m.group(1)), m.group(2).upper()) if m else None


def mentioned(text: str) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for m in MENTION_RE.finditer(text or ""):
        kind = _kind_of(m.group(1))
        for i in ID_RE.findall(m.group(2)):
            out.add((kind, i.upper()))
    return out


def _continues(prev: Any, nxt: Any) -> bool:
    """nxt 是 prev 被切断的后半段：prev 末尾没有句末标点，nxt 以小写字母开头；或（专有名词被栏尾切开，“…the Hugging | Face community”）
    nxt 以大写单词开头，但确实换了页/栏、prev 够长。和前端接段落的规则一致（textModel.continuesAcrossPage）。"""
    if prev.kind != "paragraph" or nxt.kind != "paragraph":
        return False
    if ABBREVIATED_REFERENCE_END.search(prev.text.strip()) and re.match(r"\s*\d", nxt.text):
        return True
    if SENTENCE_END.search(prev.text.strip()):
        return False
    if re.match(r"\s*[a-zà-ÿ]", nxt.text):
        return True
    if re.search(r"-\s*$", prev.text) or DANGLING_END.search(prev.text.strip()):
        return True
    if len(prev.text.strip()) < 80 or not re.match(r"\s*[A-ZÀ-Þ][a-zà-ÿ]+[\s,]", nxt.text):
        return False
    return nxt.page > prev.page or (nxt.bbox[1] < prev.bbox[1] - 50 and nxt.bbox[0] > prev.bbox[0] + 80)


def _inside(p: Any, box: tuple[float, float, float, float], pad: float = 4.0) -> bool:
    cx, cy = (p.bbox[0] + p.bbox[2]) / 2, (p.bbox[1] + p.bbox[3]) / 2
    return box[0] - pad <= cx <= box[2] + pad and box[1] - pad <= cy <= box[3] + pad


def _same_page_visual_anchor(passages: list[Any], main: list[int], first_k: int,
                             original_k: int, caption_index: int, figure_box: tuple[float, float, float, float] | None) -> int:
    """同页正文已经完整结束时，把图表留在原始视觉位置之后。

    “第一次引用后立即插入”只适用于图表确实切断了正在阅读的句子。若同一页
    还有完整的后续段落，并且图/表在这些段落之后才出现，强行提前会把图注
    插进正文中间（例如先讨论 Fig. 11a，后面还有 Fig. 11b 和 Overall 两段）。
    这里用图区域/题注的页面坐标找最后一个位于图前的正文段落；跨页情况仍
    保留原有的“首次引用后”策略。
    """
    if original_k <= first_k or caption_index < 0:
        return first_k
    first = passages[main[first_k]]
    caption = passages[caption_index]
    if first.page != caption.page:
        return first_k
    visual_y = figure_box[1] if figure_box is not None else caption.bbox[1]
    candidates = [
        k for k in range(first_k, original_k + 1)
        if passages[main[k]].page == caption.page
        and passages[main[k]].kind == "paragraph"
        and passages[main[k]].bbox[3] <= visual_y + 4.0
    ]
    return max(candidates) if candidates else first_k


def _visual_anchor(passages: list[Any], main: list[int], fallback: int, caption_index: int,
                   figure_box: tuple[float, float, float, float] | None) -> int:
    """按同页视觉坐标求图表前的最后一个正文位置。

    这和“首次引用后插入”是两个不同问题：若图/题注在原文视觉上位于
    首次引用之前（典型是整宽图在正文段落之前），阅读流也必须保留这个
    位置；否则图会被挪到列表或后续段落后面。跨页时调用方仍使用首次
    引用策略。
    """
    if caption_index < 0:
        return fallback
    caption = passages[caption_index]
    if figure_box is None:
        return fallback
    visual_top = figure_box[1]
    candidates = [
        k for k, idx in enumerate(main)
        if passages[idx].page == caption.page
        and passages[idx].kind == "paragraph"
        and passages[idx].bbox[3] <= visual_top + 4.0
    ]
    if candidates:
        return max(candidates)
    # A float at the very top of a later page has no same-page paragraph
    # above it.  ``-1`` means "before the whole document", which is only
    # correct for a first-page front-matter float.  Preserve the page break by
    # anchoring it after the last body/front block on the preceding page.
    previous_page = [k for k, idx in enumerate(main) if passages[idx].page < caption.page]
    return max(previous_page) if previous_page else -1


def _merge_visual_continuations(passages: list[Any]) -> None:
    """在图表重排前合并被版面浮动区域切开的正文段落。

    双栏论文常把左栏末尾、右栏开头按 y 坐标分成两个段落；图表也可能
    夹在一个句子的中间。只合并同页、前段未结束且后段以续句形态开头的
    普通段落，题注、参考文献、公式和脚注都保持为结构边界。
    """
    terminal = set(".!?:;。？！：；")

    def starts_continuation(text: str) -> bool:
        t = (text or "").lstrip()
        # 编号列表项是新的语义块，不是上一段在换栏后的续句。
        # 旧规则把 ``1)`` / ``2.`` 当成“以数字开头的续句”，会在图表
        # 重排后把“列表引导语 + 第一项”重新合并，抵消前面的列表拆分。
        if re.match(r"^\d{1,2}[.)]\s+(?=[A-ZÀ-ÖØ-öø-ÿ一-鿿])", t):
            return False
        if re.match(r"^[•◦▪‣]\s+", t):
            return False
        return bool(t and (t[0].islower() or t[0].isdigit() or t[0] in ")]},.;:!?！？。，、：；"))

    def unfinished(text: str) -> bool:
        t = (text or "").rstrip()
        return bool(t and (t[-1] not in terminal or t[-1] in ",;:([{（【"))

    def join(a: Any, b: Any) -> None:
        left, right = a.text.rstrip(), b.text.lstrip()
        if left.endswith("-") and len(left) > 1 and left[-2].isalpha() and right[:1].islower():
            # 这一条短横线可能是断行连字符，也可能是词本身的连字符
            # （例如 chain-of-thought）。先保留为软连字符，交给解析器在
            # 全文词汇上下文中统一决定保留还是去掉，不能在阅读流重排时
            # 直接删掉，否则会生成 chainof-thought 这类不可逆的错误。
            # layout.SOFT_HYPHEN 是解析器内部的私有占位符（\ue000），不是
            # Unicode 的真实软连字符；只有这个占位符会进入全文词汇消歧。
            a.text = left[:-1] + "\ue000" + right
        elif left and right and re.search(r"[一-鿿]$", left) and re.match(r"[一-鿿]", right):
            a.text = left + right
        else:
            a.text = f"{left} {right}".strip()
        a.bbox = (
            min(a.bbox[0], b.bbox[0]), min(a.bbox[1], b.bbox[1]),
            max(a.bbox[2], b.bbox[2]), max(a.bbox[3], b.bbox[3]),
        )
        a.bold = list(getattr(a, "bold", []) or []) + list(getattr(b, "bold", []) or [])
        a.italic = list(getattr(a, "italic", []) or []) + list(getattr(b, "italic", []) or [])
        a.math = list(getattr(a, "math", []) or []) + list(getattr(b, "math", []) or [])
        if getattr(a, "source", "text") != getattr(b, "source", "text"):
            a.source = "text"

    removed: set[int] = set()
    for i, p in enumerate(passages):
        if id(p) in removed or p.kind != "paragraph":
            continue
        j = i + 1
        while j < len(passages) and passages[j].kind in {"figure_text", "caption"}:
            j += 1
        if j >= len(passages):
            continue
        q = passages[j]
        if q.kind != "paragraph" or id(q) in removed or p.page != q.page:
            continue
        if getattr(p, "section_ord", None) != getattr(q, "section_ord", None):
            # Some conference PDFs assign the second half of one visually
            # continuous abstract to the preceding front-matter section. In
            # that case section_ord is not a trustworthy boundary: the two
            # blocks have the same column, overlap vertically, and neither is
            # a list item/heading. Merge only this strong visual pattern;
            # ordinary section changes still remain boundaries below.
            same_column = abs(p.bbox[0] - q.bbox[0]) <= 8.0 and abs(p.bbox[2] - q.bbox[2]) <= 8.0
            overlap = min(p.bbox[3], q.bbox[3]) - max(p.bbox[1], q.bbox[1])
            listish = re.match(r"^\s*(?:[•◦▪‣]|\d{1,2}[.)])\s+", q.text or "")
            if not (same_column and overlap >= 4.0 and len((p.text or '').strip()) >= 180 and len((q.text or '').strip()) >= 180 and not listish):
                continue
            join(p, q)
            removed.add(id(q))
            continue
        # 双栏换栏时，下一段的 y 坐标会回到页面顶部，不能再用垂直
        # gap 判断；句末未完 + 小写续句是更可靠的跨栏证据。
        if _continues(p, q):
            join(p, q)
            removed.add(id(q))
            continue
        gap = q.bbox[1] - p.bbox[3]
        if gap < -4.0 or gap > 2.8 * max(1.0, q.bbox[3] - q.bbox[1], p.bbox[3] - p.bbox[1]):
            continue
        if not unfinished(p.text) or not starts_continuation(q.text):
            continue
        join(p, q)
        removed.add(id(q))
    if removed:
        passages[:] = [p for p in passages if id(p) not in removed]


def _repair_caption_and_front_fragments(passages: list[Any], figures: list[Any]) -> bool:
    """Repair caption notes and front-matter fragments swallowed by layout boxes.

    The PDF text layer sometimes splits a publisher metadata block at exactly
    the same rectangle: the first half (``Received ... The authors are with``)
    is emitted as a body paragraph and the continuation (``3LE Durham...``)
    as front matter.  That is not a real paragraph boundary, so repair it
    before the figure/table reflow stage.
    """
    changed = False
    by_caption = {p.ord: p for p in passages if p.kind == "caption"}
    figure_by_caption = {
        f.caption_ord: f for f in figures
        if getattr(f, "caption_ord", None) in by_caption
    }
    removed: set[int] = set()
    for p in passages:
        if p.kind != "paragraph" or id(p) in removed:
            continue
        choices: list[tuple[float, Any]] = []
        for cap_ord, cap in by_caption.items():
            py0, py1 = p.bbox[1], p.bbox[3]
            cx0, cx1 = cap.bbox[0], cap.bbox[2]
            cy0, cy1 = cap.bbox[1], cap.bbox[3]
            if cap.page != p.page or py0 < cy1 - 1.0:
                continue
            gap = py0 - cy1
            if gap > 8.0:
                continue
            overlap = max(0.0, min(cx1, p.bbox[2]) - max(cx0, p.bbox[0]))
            cap_width = max(1.0, cx1 - cx0)
            same_column = overlap / cap_width >= 0.45 or abs(p.bbox[0] - cx0) <= 10.0
            fig = figure_by_caption.get(cap_ord)
            if not same_column or fig is None or fig.bbox[3] > cy0 + 12.0:
                continue
            choices.append((gap, cap))
        if choices:
            cap = min(choices, key=lambda x: x[0])[1]
            # A complete caption is a hard visual boundary.  The next block
            # can be the first line of the body column below/alongside the
            # figure (or the continuation of a paragraph that started in the
            # other column), so it must not be absorbed into the caption just
            # because the figure happens to end above it.  Only an unfinished
            # caption may use this repair path.
            if (
                re.search(r"[.!?。！？][\"”’)\]]?\s*$", (cap.text or "").rstrip())
                and (p.text or "").lstrip()[:1].islower()
            ):
                continue
            cap.text = cap.text.rstrip() + " " + p.text.lstrip()
            cap.bbox = (
                min(cap.bbox[0], p.bbox[0]), min(cap.bbox[1], p.bbox[1]),
                max(cap.bbox[2], p.bbox[2]), max(cap.bbox[3], p.bbox[3]),
            )
            removed.add(id(p))
            changed = True

    fronts = [p for p in passages if p.kind == "front" and id(p) not in removed]
    for p in passages:
        if p.kind != "figure_text" or id(p) in removed:
            continue
        if not re.match(r"\s*[,;:)]", p.text or ""):
            continue
        candidates = [
            f for f in fronts
            if f.page == p.page
            and min(f.bbox[3], p.bbox[3]) - max(f.bbox[1], p.bbox[1]) >= -2.0
            and abs(f.bbox[1] - p.bbox[1]) <= 12.0
        ]
        if not candidates:
            continue
        target = min(candidates, key=lambda f: abs(f.bbox[2] - p.bbox[0]))
        target.text = target.text.rstrip() + " " + p.text.lstrip()
        target.bbox = (
            min(target.bbox[0], p.bbox[0]), min(target.bbox[1], p.bbox[1]),
            max(target.bbox[2], p.bbox[2]), max(target.bbox[3], p.bbox[3]),
        )
        removed.add(id(p))
        changed = True
    if removed:
        passages[:] = [p for p in passages if id(p) not in removed]

    # Promote unmistakable publication metadata that was misclassified as a
    # body paragraph, then join a same-box continuation.  Keep this narrow:
    # ordinary body prose can mention an author or a date, but it does not
    # normally begin with these publisher metadata markers.
    front_note = re.compile(
        r"(?i)^\s*(?:received\s+\d|accepted\s+\d|date\s+of\s+(?:publication|current version)|"
        r"this article (?:was recommended|has supplementary)|the authors are with|corresponding author\s*:|"
        r"digital object identifier|copyright\b|licensed under)"
    )
    promoted: set[int] = set()
    body_lead = re.compile(
        r"(?i)^\s*(?:furthermore|moreover|however|specifically|recent(?:ly)?|"
        r"we\b|this\b|the\b|our\b|in\b|for\b|although\b|when\b|as\b|to\b)"
    )
    for p in passages:
        if p.page == 1 and front_note.search(p.text or "") and p.kind in ("paragraph", "front"):
            p.kind = "front"
            promoted.add(id(p))
            changed = True
        elif (
            p.kind == "front" and p.page == 1 and len((p.text or '').strip()) >= 90
            and body_lead.search(p.text or '')
            and not front_note.search(p.text or '')
            and not re.match(r"\s*\d{1,2}[A-Z]", p.text or '')
        ):
            # The inverse failure also occurs: an abstract/body continuation
            # inherits the front kind because an affiliation appears in the
            # same PDF text box.  Long sentence-like prose must remain in the
            # reading flow, otherwise a one-paragraph abstract is split and
            # later displayed as author/affiliation metadata.
            p.kind = "paragraph"
            changed = True

    def merge_front(a: Any, b: Any) -> None:
        left, right = (a.text or "").rstrip(), (b.text or "").lstrip()
        a.text = f"{left} {right}".strip()
        a.bbox = (
            min(a.bbox[0], b.bbox[0]), min(a.bbox[1], b.bbox[1]),
            max(a.bbox[2], b.bbox[2]), max(a.bbox[3], b.bbox[3]),
        )
        a.bold = list(getattr(a, "bold", []) or []) + list(getattr(b, "bold", []) or [])
        a.italic = list(getattr(a, "italic", []) or []) + list(getattr(b, "italic", []) or [])
        a.math = list(getattr(a, "math", []) or []) + list(getattr(b, "math", []) or [])

    remove_front: set[int] = set()
    for i, p in enumerate(passages):
        if id(p) not in promoted or p.kind != "front":
            continue
        for q in passages[i + 1:]:
            if q.kind != "front" or q.page != p.page:
                continue
            y_overlap = min(p.bbox[3], q.bbox[3]) - max(p.bbox[1], q.bbox[1])
            x_overlap = min(p.bbox[2], q.bbox[2]) - max(p.bbox[0], q.bbox[0])
            same_box = max(abs(p.bbox[j] - q.bbox[j]) for j in range(4)) <= 2.0
            continuation = bool(re.match(r"\s*\d{1,2}[A-Z]", q.text or ""))
            if x_overlap >= -2.0 and (same_box or (y_overlap >= -2.0 and continuation)):
                merge_front(p, q)
                remove_front.add(id(q))
                changed = True
            break
    if remove_front:
        passages[:] = [p for p in passages if id(p) not in remove_front]
    return changed


def _reorder_two_column_runs(passages: list[Any], main: list[int]) -> list[int]:
    """修复同页双栏正文的对象流乱序。

    一些 PDF 的内容流不是按阅读顺序写入的：左栏第二段可能先于左栏
    第一段出现，或者右栏的首段被插到了左栏中间。只对连续的、同页同
    小节的普通正文段落做保守的两栏重排；题注、公式、脚注、列表框和
    跨页内容都会成为边界，不参与这个修复。

    这里不把所有页面强行当成双栏。只有在段落宽度明显小于页面宽度、
    且段落起始 x 坐标形成两个清晰簇时才重排，从而保留单栏正文和
    特殊版式的原有顺序。
    """
    if len(main) < 4:
        return main

    def section_key(p: Any) -> Any:
        return getattr(p, "section_ord", None)

    def desired_order(run: list[int]) -> list[int]:
        if len(run) < 4:
            return run
        items = []
        for idx in run:
            p = passages[idx]
            box = getattr(p, "bbox", None)
            if not box or len(box) < 4:
                return run
            items.append((idx, float(box[0]), float(box[1]), float(box[2]), float(box[3])))

        page_left = min(item[1] for item in items)
        page_right = max(item[3] for item in items)
        page_width = page_right - page_left
        if page_width <= 0:
            return run

        # 任何明显的整宽段落都说明这不是一个可以整体按两栏读取的连续段。
        if any((x2 - x0) > page_width * 0.78 for _, x0, _, x2, _ in items):
            return run

        starts = sorted({round(x0, 1) for _, x0, _, _, _ in items})
        if len(starts) < 2:
            return run
        gaps = [(starts[i + 1] - starts[i], i) for i in range(len(starts) - 1)]
        gap, split_at = max(gaps)
        if gap < max(18.0, page_width * 0.12):
            return run
        split_x = (starts[split_at] + starts[split_at + 1]) / 2.0
        left = [item for item in items if item[1] < split_x]
        right = [item for item in items if item[1] >= split_x]
        if len(left) < 2 or len(right) < 2:
            return run

        left.sort(key=lambda item: (item[2], item[1], item[0]))
        right.sort(key=lambda item: (item[2], item[1], item[0]))
        ordered = [item[0] for item in left + right]
        # 只在确实改变对象流时返回新顺序；这样重复解析保持幂等。
        return ordered if ordered != run else run

    out: list[int] = []
    i = 0
    while i < len(main):
        idx = main[i]
        p = passages[idx]
        if p.kind != "paragraph":
            out.append(idx)
            i += 1
            continue
        j = i + 1
        while j < len(main):
            q = passages[main[j]]
            if q.kind != "paragraph" or q.page != p.page or section_key(q) != section_key(p):
                break
            j += 1
        out.extend(desired_order(main[i:j]))
        i = j
    return out


def _deduplicate_exact_passages(passages: list[Any], figures: list[Any], equations: list[Any]) -> bool:
    """删除同一页同一坐标的完全重复文字块，并同步所有锚点。

    某些 PDF 同时有两份相同的文字层（或版面模型把同一块返回两次）。
    这不是正常的重复段落：页码、类别、坐标和正文都完全相同。只按这四项
    精确匹配，不合并同文但位置不同的合法重复句子。
    """
    if len(passages) < 2:
        return False
    original = list(passages)
    old_ord = {id(p): p.ord for p in original}
    first_for_key: dict[tuple, Any] = {}
    keep: list[Any] = []
    duplicate_of: dict[int, Any] = {}
    for passage in original:
        text = re.sub(r"\s+", " ", str(getattr(passage, "text", "") or "")).strip()
        box = tuple(round(float(v), 2) for v in (getattr(passage, "bbox", ()) or ()))
        key = (getattr(passage, "page", None), getattr(passage, "kind", None), box, text)
        first = first_for_key.get(key)
        if first is None:
            first_for_key[key] = passage
            keep.append(passage)
            continue
        duplicate_of[id(passage)] = first
        # 识别结果相同但样式信息可能来自不同文字层，保留两边的标记。
        for attr in ("bold", "italic", "math"):
            values = list(getattr(first, attr, []) or [])
            for value in list(getattr(passage, attr, []) or []):
                if value not in values:
                    values.append(value)
            setattr(first, attr, values)

    if not duplicate_of:
        return False
    new_index = {id(p): i for i, p in enumerate(keep)}
    old_to_new: dict[int, int] = {}
    for passage in original:
        target = duplicate_of.get(id(passage), passage)
        old_to_new[old_ord[id(passage)]] = new_index[id(target)]
    for i, passage in enumerate(keep):
        passage.ord = i
    passages[:] = keep
    for figure in figures:
        if getattr(figure, "caption_ord", None) is not None:
            figure.caption_ord = old_to_new.get(figure.caption_ord, figure.caption_ord)
        if getattr(figure, "inner_ord", None) is not None:
            figure.inner_ord = old_to_new.get(figure.inner_ord, figure.inner_ord)
    for equation in equations:
        equation.passage_ord = old_to_new.get(equation.passage_ord, equation.passage_ord)
    return True


def reflow(passages: list[Any], figures: list[Any], equations: list[Any]) -> bool:
    """返回是否改动了顺序。passages 原地重排并重新编号；figures 的 caption_ord/inner_ord、equations 的 passage_ord 同步更新。"""
    deduplicated = _deduplicate_exact_passages(passages, figures, equations)
    n = len(passages)
    if n == 0:
        return deduplicated
    fragments_repaired = _repair_caption_and_front_fragments(passages, figures)
    n = len(passages)
    _merge_visual_continuations(passages)
    n = len(passages)
    by_ord = {p.ord: i for i, p in enumerate(passages)}

    # 1. 每张图/表一组：图注 + 落在它版面区里的“图内文字”
    group_of: dict[int, int] = {}  # 段落下标 → 图注下标
    for f in figures:
        if f.caption_ord is None or f.caption_ord not in by_ord:
            continue
        ci = by_ord[f.caption_ord]
        if passages[ci].kind != "caption":
            continue
        group_of[ci] = ci
        for i, p in enumerate(passages):
            if p.kind == "figure_text" and p.page == f.page and i not in group_of and _inside(p, f.bbox):
                group_of[i] = ci
    for i, p in enumerate(passages):  # 没有对应图实体的图注也单独成组
        if p.kind == "caption" and i not in group_of:
            group_of[i] = i

    groups: dict[int, list[int]] = {}
    for i in sorted(group_of):
        groups.setdefault(group_of[i], []).append(i)
    # 图注放在组的最前面，图内文字跟在后面（原有相对顺序不变）
    for ci, members in groups.items():
        groups[ci] = [ci] + [m for m in members if m != ci]

    main = [i for i in range(n) if i not in group_of]
    # 先修正文段本身的同页双栏顺序，再计算图表的落点和引用位置。
    # 否则图表虽然能按坐标放对，图表之间的正文仍可能保持错误的对象流顺序。
    reordered_main = _reorder_two_column_runs(passages, main)
    main_changed = reordered_main != main
    main = reordered_main
    if not groups:
        return deduplicated or fragments_repaired or main_changed
    pos_in_main = {idx: k for k, idx in enumerate(main)}

    # 2. 每组的落点：第一次提到它的段落（找不到就是原来紧挨着的前一段）
    first_mention: dict[tuple[str, str], int] = {}  # 提到某图/表的第一个正文段落（在 main 里的位置）
    # 同页引用单独记录。跨页的正文引用不能把本页视觉上已经出现的图
    # 拖到后面的引用处；先按当前页的版面位置放置，再用跨页引用做兜底。
    same_page_mention: dict[tuple[int, tuple[str, str]], int] = {}
    for k, idx in enumerate(main):
        p = passages[idx]
        if p.kind != "paragraph":
            continue
        for key in mentioned(p.text):
            first_mention.setdefault(key, k)
            same_page_mention.setdefault((p.page, key), k)

    anchor_of: dict[int, int] = {}  # 组（图注下标）→ main 里的落点位置
    figure_box_of: dict[int, tuple[float, float, float, float]] = {}
    for f in figures:
        if f.caption_ord is not None:
            figure_box_of.setdefault(f.caption_ord, f.bbox)
    for ci in groups:
        key = caption_key(passages[ci].text)
        page = passages[ci].page
        k = first_mention.get(key) if key else None
        same_k = same_page_mention.get((page, key)) if key else None
        before = [pos_in_main[i] for i in main if i < ci]
        original_k = (before[-1]) if before else -1
        figure_box = figure_box_of.get(passages[ci].ord)
        has_same_page_body = any(passages[idx].page == page for idx in main)
        if same_k is not None:
            # 同页正文引用优先于跨页的全局首次引用；视觉坐标可以判断
            # 图是在引用之前还是之后，避免图注被插入句子或段落中间。
            k = same_k
            # 同页的版面坐标优先于“首次引用”启发式：图在首次引用之前
            # 就应留在正文之前；图在首次引用之后则不能跳过同页完整段落。
            visual_k = _visual_anchor(passages, main, k, ci, figure_box)
            if figure_box is not None and figure_box[1] < passages[main[k]].bbox[1] - 2.0:
                k = visual_k
            elif original_k > k:
                k = _same_page_visual_anchor(passages, main, k, original_k, ci, figure_box)
        elif figure_box is not None and has_same_page_body:
            # 没有同页正文引用时，即使全文稍后才第一次提到该图，也要
            # 先把图放回它在当前页面的真实视觉位置。ReAct 的右栏图、
            # 页面顶部整宽图等都会走这里；这是通用的页面级规则。
            visual_k = _visual_anchor(passages, main, original_k, ci, figure_box)
            # 如果对象流顺序本来就和页面坐标一致，不要破坏原有的
            # “首次引用后插入”行为；只有坐标明确证明它被放错位置时才
            # 用视觉落点覆盖跨页首次引用。
            if k is None or visual_k != original_k:
                k = visual_k
            elif original_k < 0:
                # 已经在当前页流的最前面且视觉位置同样在正文之前，
                # 再次重排时保持这个落点，避免二次重排又被跨页首次引用拖走。
                k = original_k
        elif k is None:
            # 没有段落提到，且没有足够的同页坐标：退回原始相邻位置。
            k = original_k
        elif passages[main[k]].page == page:
            # 兼容没有图实体坐标但题注仍在同页的情况。
            k = _same_page_visual_anchor(passages, main, k, original_k, ci, figure_box)

        # 首页双栏论文常把 Figure 1 放在摘要右栏。视觉坐标会让它落到
        # main 的最前面，但人类阅读顺序应先看到标题/作者/摘要，再看到
        # 这张浮动图，之后才进入 Introduction。仅在首页同时存在 front
        # 元信息、两个不同正文 section 且图被算到最前面时调整，避免影响
        # 没有摘要或真正位于正文前的整宽图。
        if k == -1 and page == 1 and not any(passages[idx].kind == "paragraph" for idx in main):
            front_positions = [pos for pos, idx in enumerate(main) if passages[idx].kind == "front"]
            if front_positions:
                k = max(front_positions)
        if k == -1 and page == 1 and any(passages[idx].kind == "front" and passages[idx].page == 1 for idx in main):
            page_paragraphs = [
                (pos, passages[idx]) for pos, idx in enumerate(main)
                if passages[idx].page == 1 and passages[idx].kind == "paragraph"
            ]
            if page_paragraphs:
                first_section = page_paragraphs[0][1].section_ord
                section_ids = {p.section_ord for _, p in page_paragraphs if p.section_ord is not None}
                abstract_tail = [pos for pos, p in page_paragraphs if p.section_ord == first_section]
                if first_section is not None and len(section_ids) >= 2 and abstract_tail:
                    k = max(abstract_tail)
        # 落点段落如果被切成两半（后面接着它的后半段），放到后半段之后，不能插进句子中间
        while 0 <= k < len(main) - 1 and _continues(passages[main[k]], passages[main[k + 1]]):
            k += 1
        anchor_of[ci] = k

    # 3. 重新排列
    at: dict[int, list[int]] = {}
    # 题注 passage 的原始顺序可能来自 PDF 绘图对象流，而不是页面视觉顺序。
    # 例如下方的大图先被写入对象流，导致 Figure 17 的题注排在 Figure 16
    # 前面。实体已经带有可靠的页面坐标：同一落点下按图/表的视觉位置排序，
    # 同一横排子图（共享 caption_ord）仍自然归为同一组。
    visual_group_key: dict[int, tuple[float, float, float, float]] = {}
    visual_group_box: dict[int, tuple[float, float, float, float, float]] = {}
    for f in figures:
        if f.caption_ord is None or f.caption_ord not in groups:
            continue
        key = (float(f.page), float(f.bbox[1]), float(f.bbox[0]), float(f.bbox[2]))
        old = visual_group_key.get(f.caption_ord)
        if old is None or key < old:
            visual_group_key[f.caption_ord] = key
        box = (float(f.page), *(float(v) for v in f.bbox))
        old_box = visual_group_box.get(f.caption_ord)
        if old_box is None or (box[2], box[1], box[3], box[4]) < (old_box[2], old_box[1], old_box[3], old_box[4]):
            visual_group_box[f.caption_ord] = box

    # 同一横排的对象要先按 x 排序，而不是只按 y 排序。PDF 中左右两栏
    # 的顶部通常相差几像素，纯 y 排序会把右栏图放到左栏表格前面。
    visual_row_key: dict[int, tuple[int, int]] = {}
    for page in sorted({box[0] for box in visual_group_box.values()}):
        page_items = [
            (ci, box) for ci, box in visual_group_box.items() if box[0] == page
        ]
        page_items.sort(key=lambda item: (item[1][1], item[1][0], item[0]))
        rows: list[dict[str, float]] = []
        for ci, box in page_items:
            _, x0, y0, x1, y1 = box
            height = max(1.0, y1 - y0)
            best_row = None
            best_score = None
            for row_index, row in enumerate(rows):
                overlap = min(y1, row["bottom"]) - max(y0, row["top"])
                top_tolerance = max(6.0, min(height, row["height"]) * 0.08)
                close_top = abs(y0 - row["top"]) <= top_tolerance
                if overlap <= 0 and not close_top:
                    continue
                score = (0 if overlap > 0 else 1, abs(y0 - row["top"]))
                if best_score is None or score < best_score:
                    best_row, best_score = row_index, score
            if best_row is None:
                rows.append({"top": y0, "bottom": y1, "height": height})
                best_row = len(rows) - 1
            else:
                row = rows[best_row]
                row["top"] = min(row["top"], y0)
                row["bottom"] = max(row["bottom"], y1)
                row["height"] = max(row["height"], height)
            visual_row_key[ci] = (int(page), best_row)

    def group_sort_key(ci: int) -> tuple[float, float, float, float, int]:
        if ci in visual_group_key:
            page, row = visual_row_key.get(ci, (int(visual_group_key[ci][0]), 0))
            return (float(page), float(row), visual_group_key[ci][2], visual_group_key[ci][1], ci)
        p = passages[ci]
        return (float(p.page), float(p.bbox[1]), float(p.bbox[0]), float(p.bbox[2]), ci)

    for ci in sorted(groups, key=group_sort_key):  # 同一落点按页面视觉位置排序
        at.setdefault(anchor_of[ci], []).append(ci)
    new_order: list[int] = []
    sec_for: dict[int, Any] = {}
    for ci in at.get(-1, []):
        new_order.extend(groups[ci])
    for k, idx in enumerate(main):
        new_order.append(idx)
        for ci in at.get(k, []):
            new_order.extend(groups[ci])
            for m in groups[ci]:
                sec_for[m] = passages[idx].section_ord

    reordered = [passages[i] for i in new_order]
    if new_order != list(range(n)):
        # 4. 重新编号，并同步引用 ord 的实体
        old_to_new = {passages[i].ord: j for j, i in enumerate(new_order)}
        for m, sec in sec_for.items():  # 被挪走的图/表归到新位置所在的章节
            if sec is not None:
                passages[m].section_ord = sec
        for j, p in enumerate(reordered):
            p.ord = j
        passages[:] = reordered
        for f in figures:
            if f.caption_ord is not None:
                f.caption_ord = old_to_new.get(f.caption_ord, f.caption_ord)
            if getattr(f, "inner_ord", None) is not None:
                f.inner_ord = old_to_new.get(f.inner_ord, f.inner_ord)
        for e in equations:
            e.passage_ord = old_to_new.get(e.passage_ord, e.passage_ord)

    # 图表落点调整后，原本被图表组或双栏顺序暂时隔开的两个正文片段
    # 可能才会成为相邻的连续句。再做一次相同的通用合并，避免最终阅读流
    # 仍出现“上一段以 a 结尾、下一段以 only 开头”的人为断段；合并后同步
    # 所有依赖 passage_ord 的实体。
    before_merge = {id(p): p.ord for p in passages}
    old_count = len(passages)
    _merge_visual_continuations(passages)
    if len(passages) != old_count:
        merged_ord = {old_ord: i for i, p in enumerate(passages) if (old_ord := before_merge.get(id(p))) is not None}
        for j, p in enumerate(passages):
            p.ord = j
        for f in figures:
            if f.caption_ord is not None:
                f.caption_ord = merged_ord.get(f.caption_ord, f.caption_ord)
            if getattr(f, "inner_ord", None) is not None:
                f.inner_ord = merged_ord.get(f.inner_ord, f.inner_ord)
        for e in equations:
            e.passage_ord = merged_ord.get(e.passage_ord, e.passage_ord)
    return deduplicated or fragments_repaired or main_changed or new_order != list(range(n)) or len(passages) != old_count
