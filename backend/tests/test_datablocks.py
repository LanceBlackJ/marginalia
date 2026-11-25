from types import SimpleNamespace

from paperdesk.parsing import datablocks


def test_obvious_chart_labels_are_not_formulas():
    assert datablocks.obvious_non_formula("90")
    assert datablocks.obvious_non_formula("(1)")
    assert datablocks.obvious_non_formula("56 58 60 62 64")
    assert datablocks.obvious_non_formula("(1) (2) (3)")
    assert datablocks.obvious_non_formula("BrowserComp-Plus")
    assert datablocks.obvious_non_formula("Finance Agent")
    assert not datablocks.obvious_non_formula("x_{t+1} = f(x_t)")


def test_split_bullets_repairs_inline_list_items_without_splitting_plain_dots():
    assert datablocks.split_bullet_text("• first item. • second item.") == ["• first item.", "• second item."]
    assert datablocks.split_bullet_text("A completed sentence. • next item.") == ["A completed sentence.", "• next item."]
    assert datablocks.split_bullet_text("a · b is ordinary prose") == ["a · b is ordinary prose"]


def test_figure_text_paragraph_is_reclassified_when_its_bbox_crosses_the_figure_edge():
    """图片内文字被 PDF 合成成长段时，中心点在图外也不能回到正文流。"""
    caption = SimpleNamespace(ord=1, page=15, kind="caption", text="Figure 5: Example", bbox=(100, 246, 500, 280))
    figure = SimpleNamespace(page=15, kind="figure", bbox=(109, 80, 502, 236), label="Figure 5")
    inside = SimpleNamespace(ord=2, page=15, kind="paragraph", text="Act 17: Think ...", bbox=(114, 96, 487, 108))
    crossing = SimpleNamespace(
        ord=3,
        page=15,
        kind="paragraph",
        text="Act 18: this long text block starts inside the image and continues below it, so it looks like a sentence even though it is duplicate image text.",
        bbox=(108, 143, 504, 390),
    )
    below = SimpleNamespace(ord=4, page=15, kind="paragraph", text="The next paragraph starts below the figure.", bbox=(108, 400, 504, 440))
    passages = [caption, inside, crossing, below]
    changed = datablocks.reclassify(
        passages,
        [figure],
        lambda obj, key: getattr(obj, key),
        lambda obj, value: setattr(obj, "kind", value),
    )
    assert inside.kind == "figure_text"
    assert crossing.kind == "figure_text"
    assert below.kind == "paragraph"
    assert changed[3] != ""


def test_filter_equations_moves_figure_text_out_of_formula_queue():
    passage = SimpleNamespace(ord=7, kind="formula")
    equation = SimpleNamespace(id=3, passage_ord=7, text="90", bbox=(10, 10, 20, 20))
    figure = SimpleNamespace(kind="figure", bbox=(0, 0, 100, 100))
    removed = datablocks.filter_equations(
        [equation], [passage], [figure], lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    assert removed == {3: "图内标签或刻度"}
    assert passage.kind == "figure_text"


def test_filter_equations_does_not_use_other_pages_figure_bounds():
    """同一坐标在另一页是图，也不能把当前页的公式误删。"""
    passage = SimpleNamespace(ord=8, kind="formula")
    equation = SimpleNamespace(id=4, passage_ord=8, page=3, text="x = y", bbox=(10, 10, 20, 20))
    other_page_figure = SimpleNamespace(kind="figure", page=1, bbox=(0, 0, 100, 100))
    removed = datablocks.filter_equations(
        [equation], [passage], [other_page_figure], lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    assert removed == {}
    assert equation in [equation]
    assert passage.kind == "formula"


def test_filter_equations_still_filters_same_page_figure_bounds():
    passage = SimpleNamespace(ord=9, kind="formula")
    equation = SimpleNamespace(id=5, passage_ord=9, page=3, text="x = y", bbox=(10, 10, 20, 20))
    same_page_figure = SimpleNamespace(kind="figure", page=3, bbox=(0, 0, 100, 100))
    equations = [equation]
    removed = datablocks.filter_equations(
        equations, [passage], [same_page_figure], lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    assert removed == {5: "位于图表区域内"}
    assert equations == []
    assert passage.kind == "figure_text"


def test_filter_equations_removes_high_overlap_unnumbered_formula_fragment():
    main = SimpleNamespace(id=1, page=4, number="23", passage_ord=1, text="x = y", bbox=(10, 10, 100, 80))
    fragment = SimpleNamespace(id=2, page=4, number=None, passage_ord=2, text="z = y", bbox=(30, 35, 80, 60))
    p1 = SimpleNamespace(ord=1, kind="formula")
    p2 = SimpleNamespace(ord=2, kind="formula")
    equations = [main, fragment]
    removed = datablocks.filter_equations(
        equations, [p1, p2], [], lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    assert equations == [main]
    assert removed[2] == "带编号公式内部的重复片段"
    assert p2.kind == "figure_text"


def test_filter_equations_removes_overlapping_exact_duplicate_even_when_both_are_numbered():
    """同一个公式被文字层和版面层各吐一次时，两个带编号的实体也只能显示一次。"""
    first = SimpleNamespace(id=10, page=2, number="12", passage_ord=10, text="x = y", latex="x = y", bbox=(40, 100, 360, 150))
    duplicate = SimpleNamespace(id=11, page=2, number="12", passage_ord=11, text="x = y", latex="x=y", bbox=(42, 102, 358, 148))
    p1 = SimpleNamespace(ord=10, kind="formula")
    p2 = SimpleNamespace(ord=11, kind="formula")
    equations = [first, duplicate]
    removed = datablocks.filter_equations(
        equations, [p1, p2], [], lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    assert equations == [first]
    assert removed[11] == "同一版面公式重复"
    assert p2.kind == "figure_text"

