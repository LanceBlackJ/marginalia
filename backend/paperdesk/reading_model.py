"""Canonical reading data used by the text reader.

The parser may produce several *candidates* for one piece of text (native PDF
text, MinerU, local formula recognition and visual review).  The UI must not
guess again from the final plain text: doing so is what made articles render
different formulas in the source and translated paragraphs.  This module is
the small boundary between candidates and display data.

Only a formula carrying the current review marker is promoted to a ``math``
node.  Everything else remains text and can be sent to the review queue or
shown as the original PDF/vector fallback by the reader.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .parsing import inline_math


@dataclass(frozen=True)
class InlineNode:
    kind: str
    text: str
    tex: str | None = None
    status: str = "plain"

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"kind": self.kind, "text": self.text, "status": self.status}
        if self.tex is not None:
            value["tex"] = self.tex
        return value


def _span(text: str, src: str, tex: str | None, start: int = 0) -> tuple[int, int] | None:
    """在正文里定位公式片段，容忍 LaTeX↔Unicode/空白/脚本表示差异。

    只使用阅读器已经复核/认可的候选（调用方已做安全过滤），在表示不一致
    （``\\theta`` ↔ ``θ``、``s_i`` ↔ ``s_{i}``、``V(s)`` ↔ ``V (s)`` 等）
    时仍把它精确映射回正文原位置；映射基于字符级对应，不凭空扩到无关文字，
    也不会把普通正文当成公式。找不到才返回 None。
    """
    if not src:
        return None
    return inline_math.locate_math_span(text, src, tex, start)


# 候选里能表明“这是公式”的结构信号：下标/上标、LaTeX 命令、希腊字母、运算符。


def _looks_like_prose_word(span_text: str) -> bool:
    """该跨度里的原文是否像“普通英文单词/数字”，而没有真实数学结构。

    定位容忍 ``_``/``^``/命令 被指纹折叠（``d^i`` → ``di``），但一团纯字母数字
    在正文里更像英文单词而不是公式。当候选本身带有数学结构时，命中的跨度必须是
    ``d^i``/``s_i``/``\\hat{A}`` 这种带结构的形态，不能是 “di”/“si” 这类纯单词。
    """
    if not span_text:
        return False
    for ch in span_text:
        if ch == "_" or ch == "^" or ch == "\\":
            return False
        if ch.isalpha() and not ch.isascii():
            return False  # 非 ASCII：可能是希腊字母/数学符号
    return all(ch.isalnum() for ch in span_text) and any(ch.isascii() for ch in span_text)


def _src_has_math_structure(src: str) -> bool:
    """候选 src 里是否含有公式结构信号（下标/上标/命令/希腊/运算符）。"""
    if not src:
        return False
    if "_" in src or "^" in src or "\\" in src:
        return True
    return any(ch.isalpha() and not ch.isascii() for ch in src) or any(
        ch in "=<>≤≥≠∈∪∩∑∏∫√≈±×÷·−…" for ch in src
    )


def canonical_inline_nodes(text: str, runs: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return non-overlapping text/math nodes in source order.

    ``runs`` is already the reader's gated list.  In particular, callers must
    not pass raw parser candidates here.  A missing or empty ``tex`` value is
    deliberately treated as ordinary text, never as a formula.
    """
    value = str(text or "")
    # 收集所有候选的定位跨度。逐个从头定位（不依赖处理顺序），避免“碎片先于
    # 完整公式”时被前移的 cursor 挡住容器：无论碎片还是容器先出现在 runs 里，
    # 都能各自定位到正确位置，重叠关系留到最后统一解决。
    located: list[tuple[int, int, str, bool]] = []
    for run in runs or ():
        src = str(run.get("src") or "")
        tex = str(run.get("tex") or "").strip()
        if not src or not tex or str(run.get("status") or "verified") not in {"verified", "ok", ""}:
            continue
        # 同一候选可能在正文里出现多次（如 ``l_x`` 在一句里出现两遍），应
        # 每处都渲染成公式。逐个从头定位后，再向后扫描后续出现，收集全部
        # 相互不重叠的跨度；重叠关系统一交给下面的 max-wins 去解决。
        first = _span(value, src, tex)
        if first is None:
            continue
        cursor = first[0]
        has_struct = _src_has_math_structure(src)
        while True:
            hit = _span(value, src, tex, cursor)
            if hit is None:
                break
            # 结构化的数学候选（带下标/上标/命令/希腊）命中了一个“纯英文单词”跨度，
            # 说明是 ``d^i``→``di``、``s_i``→``si`` 这种指纹折叠误配到了普通散文，
            # 而不是真公式，跳过。真正带结构的公式跨度（d^i/s_i/\\hat{A}）不含
            # 纯字母数字，不会命中此守卫。
            if has_struct and _looks_like_prose_word(value[hit[0]:hit[1]]):
                nxt = hit[1]
                if nxt <= cursor:
                    break
                cursor = nxt
                continue
            located.append((hit[0], hit[1], tex, bool(run.get("ai_checked"))))
            # 前进到本次命中之后，继续找下一次出现
            nxt = hit[1]
            if nxt <= cursor:
                break  # 无进展，防止空转
            cursor = nxt
    # “最大公式胜出”：按起点升序、同起点长者优先；完全被更长公式包含的碎片
    # 丢弃，严格更长且完整包含冲突碎片的公式覆盖它们（与是否视觉复核无关）。
    located.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    matches: list[tuple[int, int, str, bool]] = []
    for start, end, tex, verified in located:
        conflicts = [i for i, (a, b, _t, _v) in enumerate(matches) if start < b and end > a]
        if not conflicts:
            matches.append((start, end, tex, verified))
            continue
        incoming_len = end - start
        covers_all = all(start <= matches[i][0] and end >= matches[i][1] for i in conflicts)
        longer_than_all = all(incoming_len > matches[i][1] - matches[i][0] for i in conflicts)
        if not (covers_all and longer_than_all):
            continue
        for i in sorted(conflicts, reverse=True):
            del matches[i]
        matches.append((start, end, tex, verified))
    matches.sort()
    out: list[InlineNode] = []
    pos = 0
    for start, end, tex, _verified in matches:
        if start > pos:
            out.append(InlineNode("text", value[pos:start]))
        out.append(InlineNode("math", value[start:end], tex, "verified"))
        pos = end
    if pos < len(value) or not out:
        out.append(InlineNode("text", value[pos:]))
    if not out:
        out.append(InlineNode("text", ""))
    return [node.as_dict() for node in out if node.text or node.kind == "math" or len(out) == 1]


def canonical_passage(text: str, math_runs: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build the stable display contract for one passage."""
    nodes = canonical_inline_nodes(text, math_runs)
    return {
        "version": 1,
        "nodes": nodes,
        "formula_count": sum(node["kind"] == "math" for node in nodes),
        "has_unresolved_candidates": any(
            str(run.get("tex") or "").strip() == "" for run in (math_runs or ())
        ),
    }
