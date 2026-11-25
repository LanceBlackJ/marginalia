"""把解析器切碎的图区域归并成“逻辑图”。

真实论文（如 Nature 系列）的复合图（Fig. 4 有 2×3 个子图）在解析器里是多个独立的图区域，只有靠近图注的那一排带标签，
上面几排没有标签。直接按区域做理解会得到残缺的结果，所以先按“同一图注”与“紧邻图注上方的无标签区域”归并，
理解、截图、热点都用合并后的外框。归并只在阅读/理解层面进行，不修改解析器的数据。
"""
from __future__ import annotations

import re

from ..context import AppContext
from ..parsing.layout import clean_caption_text

MAX_GAP_BELOW = 420.0  # 无标签区域与其下方图注组的最大垂直间距（pt）
MAX_GAP_ABOVE = 60.0   # 图注在上方（常见于表格）时允许的间距
MAX_GROUP_X_GAP = 48.0  # 同一复合图的相邻子图允许的横向间距；更远通常是另一栏的正文/公式
_PANEL_RE = re.compile(r"^\s*[\(\[（【]?\s*([a-hA-H])\s*[\)\]）】]?\s*$")


def _union(rows) -> tuple[float, float, float, float]:
    return (min(r["x0"] for r in rows), min(r["y0"] for r in rows), max(r["x1"] for r in rows), max(r["y1"] for r in rows))


def figure_groups(app: AppContext, paper_id: str) -> list[dict]:
    with app.db.session() as conn:
        rows = conn.execute(
            "SELECT f.id, f.page, f.x0, f.y0, f.x1, f.y1, f.kind, f.label, f.caption_ord, c.text AS caption "
            "FROM figures f LEFT JOIN passages c ON c.paper_id = f.paper_id AND c.ord = f.caption_ord "
            "WHERE f.paper_id = ? ORDER BY f.page, f.y0, f.x0", (paper_id,),
        ).fetchall()
    by_page: dict[int, list] = {}
    for r in rows:
        by_page.setdefault(r["page"], []).append(r)

    groups: list[dict] = []
    for page, items in by_page.items():
        capt: dict[tuple, list] = {}
        loose: list = []
        for r in items:
            if r["caption_ord"] is not None:
                capt.setdefault((r["kind"], r["caption_ord"]), []).append(r)
            else:
                loose.append(r)
        members: dict[tuple, list] = {k: list(v) for k, v in capt.items()}
        alone: list = []
        for r in loose:
            best, best_gap = None, None
            for key, ms in members.items():
                if key[0] != r["kind"]:
                    continue
                anchor = capt[key]  # 只用带图注的区域做锚点，避免合并进来的区域改变锚点位置
                top, bottom = min(m["y0"] for m in anchor), max(m["y1"] for m in anchor)
                # 只按纵向距离会把“左栏公式 + 右栏图片”或同一排的两张独立图
                # 合到一个逻辑图。复合图的子图之间通常有明显的横向重叠/小间隙；
                # 横向完全分离且间距很大的区域应保留为独立对象。
                anchor_x0 = min(m["x0"] for m in anchor)
                anchor_x1 = max(m["x1"] for m in anchor)
                x_overlap = min(float(r["x1"]), anchor_x1) - max(float(r["x0"]), anchor_x0)
                x_gap = max(anchor_x0 - float(r["x1"]), float(r["x0"]) - anchor_x1, 0.0)
                if x_overlap <= 0 and x_gap > MAX_GROUP_X_GAP:
                    continue
                gap = top - r["y1"]  # 图注组在下方
                if -4.0 <= gap <= MAX_GAP_BELOW:
                    d = max(0.0, gap)
                elif -MAX_GAP_ABOVE <= r["y0"] - bottom <= MAX_GAP_ABOVE:  # 图注组在上方
                    d = abs(r["y0"] - bottom) + 1000.0
                else:
                    continue
                if best_gap is None or d < best_gap:
                    best, best_gap = key, d
            if best is None:
                alone.append(r)
            else:
                members[best].append(r)
        for key, ms in members.items():
            cap_rows = [m for m in ms if m["caption_ord"] is not None]
            primary = min(cap_rows, key=lambda m: m["id"])
            groups.append(_make(page, ms, primary, cap_rows[0]["label"], cap_rows[0]["caption_ord"], cap_rows[0]["caption"]))
        for r in alone:
            groups.append(_make(page, [r], r, r["label"], None, None))
    groups.sort(key=lambda g: (g["page"], g["bbox"][1], g["bbox"][0]))
    _expand_with_text(app, paper_id, groups)
    _attach_panels(app, paper_id, groups)
    return groups


TEXT_NEAR_X = 40.0  # 图外框向左右多远的“图内文字”算图的一部分（纵轴刻度、图例）
TEXT_NEAR_ABOVE = 30.0  # 向上多远（子图标题、子图字母 a b c）
TEXT_NEAR_BELOW = 6.0


def _expand_with_text(app: AppContext, paper_id: str, groups: list[dict]) -> None:
    """图的外框只包着矢量图/位图本身，旁边的坐标刻度、子图标题、子图字母在框外，截图会被裁掉。
    把紧挨着外框的“图内文字”并进来（扩两轮：刻度数字是一列一列的）；不会扩进图注，也不会越过图注去拿下面那张图的文字。"""
    with app.db.session() as conn:
        texts = conn.execute(
            "SELECT page, x0, y0, x1, y1 FROM passages WHERE paper_id = ? AND kind = 'figure_text'", (paper_id,)).fetchall()
        caps = {r["ord"]: (r["y0"], r["y1"]) for r in conn.execute(
            "SELECT ord, y0, y1 FROM passages WHERE paper_id = ? AND kind = 'caption'", (paper_id,)).fetchall()}
        # figure_text 既可能是真正的坐标轴/图例文字，也可能是表格识别器
        # 为表格生成的整块文字。后者不能被相邻的图吸收，否则同一版面上的
        # Table I、Table II、Fig. 4、Fig. 5 会被显示成一个大图。
        regions = conn.execute(
            "SELECT id, page, x0, y0, x1, y1 FROM figures WHERE paper_id = ?", (paper_id,)
        ).fetchall()
    by_page: dict[int, list] = {}
    for t in texts:
        by_page.setdefault(t["page"], []).append(t)
    regions_by_page: dict[int, list] = {}
    for r in regions:
        regions_by_page.setdefault(r["page"], []).append(r)

    def inside_other_region(t, own_ids: set[int], page_regions: list) -> bool:
        cx = (float(t["x0"]) + float(t["x1"])) / 2
        cy = (float(t["y0"]) + float(t["y1"])) / 2
        for r in page_regions:
            if int(r["id"]) in own_ids:
                continue
            if float(r["x0"]) - 1 <= cx <= float(r["x1"]) + 1 and float(r["y0"]) - 1 <= cy <= float(r["y1"]) + 1:
                return True
        return False

    def can_touch_side(t, x0: float, x1: float) -> bool:
        """只把窄的轴标签/图例补进图框，不把左侧整行公式当成图内文字。

        旧条件只要求文字块和图框相距不超过 TEXT_NEAR_X。双栏 PDF 中，图左边
        紧挨着一行很长的公式时，这会把整行公式也吸进图的 bbox。真正需要补的
        侧边标签通常是窄块；若文字已经横向进入图框则仍允许保留。
        """
        tx0, tx1 = float(t["x0"]), float(t["x1"])
        if min(tx1, x1) - max(tx0, x0) > 0:
            return True
        side_width = tx1 - tx0
        side_height = max(1.0, float(t["y1"]) - float(t["y0"]))
        if tx1 < x0:
            return x0 - tx1 <= TEXT_NEAR_X and side_width <= max(80.0, side_height * 2.5)
        if tx0 > x1:
            return tx0 - x1 <= TEXT_NEAR_X and side_width <= max(80.0, side_height * 2.5)
        return True

    for g in groups:
        if g["kind"] != "figure":
            continue
        x0, y0, x1, y1 = g["bbox"]
        limit = caps[g["caption_ord"]][0] if g["caption_ord"] in caps else None
        own_ids = {int(v) for v in g.get("member_ids", [])}
        page_regions = regions_by_page.get(g["page"], [])
        for _ in range(2):
            for t in by_page.get(g["page"], []):
                if limit is not None and t["y1"] > limit + 1:
                    continue  # 在图注的位置或下面：不是这张图的
                if inside_other_region(t, own_ids, page_regions):
                    continue  # 这是同页另一张图/表的文字，不能跨对象吸收
                if can_touch_side(t, x0, x1) and t["y1"] >= y0 - TEXT_NEAR_ABOVE and t["y0"] <= y1 + TEXT_NEAR_BELOW:
                    x0, y0, x1, y1 = min(x0, t["x0"]), min(y0, t["y0"]), max(x1, t["x1"]), max(y1, t["y1"])
        g["bbox"] = [x0, y0, x1, y1]


def _make(page: int, ms: list, primary, label: str | None, caption_ord: int | None, caption: str | None) -> dict:
    x0, y0, x1, y1 = _union(ms)
    return {
        "id": primary["id"], "member_ids": sorted(m["id"] for m in ms), "page": page, "bbox": [x0, y0, x1, y1],
        "kind": primary["kind"], "label": label, "caption_ord": caption_ord,
        "caption": clean_caption_text(caption or ""),
        "panels": [],
    }


def _panel_label(text: str) -> str | None:
    m = _PANEL_RE.match(str(text or ""))
    return m.group(1).lower() if m else None


def _clusters(values: list[float], threshold: float) -> list[float]:
    """把同一排/同一列的子图标签坐标合成一个中心。"""
    if not values:
        return []
    groups: list[list[float]] = [[values[0]]]
    for value in values[1:]:
        if value - sum(groups[-1]) / len(groups[-1]) <= threshold:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(g) / len(g) for g in groups]


def _panel_specs(bbox: list[float] | tuple[float, float, float, float], anchors: list[dict]) -> list[dict]:
    """根据图内 (a)/(b)/(c) 标签推断子图网格的裁剪框。

    解析器有时只返回整张复合图一个区域，有时返回多个碎片；两种情况都用标签坐标
    建立同一套子图框，因而不会依赖某个 PDF 模板的具体区域数量。
    """
    if len(anchors) < 2:
        return []
    x0, y0, x1, y1 = map(float, bbox)
    width, height = max(1.0, x1 - x0), max(1.0, y1 - y0)
    unique: dict[str, dict] = {}
    for a in sorted(anchors, key=lambda v: (v["y0"], v["x0"])):
        label = _panel_label(a.get("text", ""))
        if not label or label in unique:
            continue
        unique[label] = {**a, "label": label, "cx": (a["x0"] + a["x1"]) / 2, "cy": (a["y0"] + a["y1"]) / 2}
    if len(unique) < 2:
        return []
    anchors = list(unique.values())
    cols = _clusters(sorted(a["cx"] for a in anchors), max(18.0, width * 0.12))
    rows = _clusters(sorted(a["cy"] for a in anchors), max(18.0, height * 0.12))
    xbounds = [x0, *[(a + b) / 2 for a, b in zip(cols, cols[1:])], x1]
    ybounds = [y0, *[(a + b) / 2 for a, b in zip(rows, rows[1:])], y1]

    def nearest(value: float, centers: list[float]) -> int:
        return min(range(len(centers)), key=lambda i: abs(centers[i] - value))

    out = []
    for a in anchors:
        col, row = nearest(a["cx"], cols), nearest(a["cy"], rows)
        out.append({"label": a["label"], "bbox": [xbounds[col], ybounds[row], xbounds[col + 1], ybounds[row + 1]]})
    return sorted(out, key=lambda p: p["label"])


def _attach_panels(app: AppContext, paper_id: str, groups: list[dict]) -> None:
    """把图内独立的 (a)/(b)/(c) 文字标记转成可定位的子图框。"""
    with app.db.session() as conn:
        labels = conn.execute(
            "SELECT page, x0, y0, x1, y1, text FROM passages "
            "WHERE paper_id = ? AND kind = 'figure_text'", (paper_id,),
        ).fetchall()
    for g in groups:
        if g["kind"] != "figure":
            continue
        x0, y0, x1, y1 = g["bbox"]
        anchors = [
            dict(r)
            for r in labels
            if r["page"] == g["page"]
            and x0 - 20 <= (r["x0"] + r["x1"]) / 2 <= x1 + 20
            and y0 - 20 <= (r["y0"] + r["y1"]) / 2 <= y1 + 20
            and _panel_label(r["text"])
        ]
        g["panels"] = _panel_specs(g["bbox"], anchors)


def group_for(app: AppContext, paper_id: str, figure_id: int) -> dict | None:
    for g in figure_groups(app, paper_id):
        if figure_id in g["member_ids"]:
            return g
    return None
