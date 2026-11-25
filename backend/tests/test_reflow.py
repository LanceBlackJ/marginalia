from types import SimpleNamespace as NS

from paperdesk.parsing.reflow import _merge_visual_continuations, caption_key, mentioned, reflow


def P(ord_, kind, text, page=1, box=(0, 0, 10, 10), sec=0):
    return NS(ord=ord_, kind=kind, text=text, page=page, bbox=box, section_ord=sec)


def test_caption_and_mention_parsing():
    assert caption_key("Figure 1: Overview of the model") == ("fig", "1")
    assert caption_key("Table 2. Results") == ("table", "2")
    assert caption_key("图 3 实验结果") == ("fig", "3")
    assert mentioned("As shown in Figures 1 and 3, and Table 2(a), 见图4。") == {("fig", "1"), ("fig", "3"), ("table", "2"), ("fig", "4")}
    assert caption_key("Some ordinary sentence.") is None


def test_visual_continuation_does_not_merge_a_numbered_list_item():
    """图表重排后的续句合并不能吞掉独立的编号列表项。"""
    ps = [
        P(0, "paragraph", "The contributions are as follows,", page=1, box=(0, 100, 300, 120)),
        P(1, "paragraph", "1) A corridor-driven planner.", page=1, box=(0, 123, 300, 143)),
    ]
    _merge_visual_continuations(ps)
    assert len(ps) == 2
    assert ps[0].text.endswith("as follows,")
    assert ps[1].text.startswith("1)")


def test_figure_does_not_cut_a_sentence_and_follows_its_first_mention():
    ps = [
        P(0, "paragraph", "We build on equivalent methods that use", page=1),  # 被图切成两半的句子（前半）
        P(1, "caption", "Figure 1: Different schemes", page=1, box=(0, 100, 50, 110)),
        P(2, "figure_text", "scheme labels", page=1, box=(0, 60, 50, 90)),
        P(3, "paragraph", "pyramids of images (Figure 1, a) or filters.", page=2),  # 后半，里面第一次提到图 1
        P(4, "paragraph", "A later paragraph without any figure.", page=2),
        P(5, "caption", "Table 1: Results", page=2, box=(0, 300, 50, 310)),
        P(6, "paragraph", "As Table 1 shows, we win.", page=3),
        P(7, "paragraph", "Closing remarks.", page=3),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=1, bbox=(0, 50, 50, 95), label="Figure 1", kind="figure"),
            NS(caption_ord=5, inner_ord=None, page=2, bbox=(0, 200, 50, 295), label="Table 1", kind="table")]
    eqs = [NS(passage_ord=7)]
    assert reflow(ps, figs, eqs) is True
    texts = [(p.kind, p.text[:12]) for p in ps]
    # 句子的两半相邻；图 1（图注+图内文字）紧跟在提到它的后半段后面；表 1 跟在提到它的段落后面
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "caption", "figure_text", "paragraph", "paragraph", "caption", "paragraph"], texts
    assert ps[0].text.endswith("that use") and ps[1].text.startswith("pyramids")
    assert [p.ord for p in ps] == list(range(8))  # ord 就是新的阅读顺序
    assert ps[figs[0].caption_ord].text.startswith("Figure 1") and ps[figs[0].inner_ord].kind == "figure_text"
    assert ps[figs[1].caption_ord].text.startswith("Table 1")
    assert ps[eqs[0].passage_ord].text == "Closing remarks."  # 引用 ord 的实体同步更新


def test_unmentioned_figure_stays_where_it_was_and_noop_when_already_in_place():
    ps = [P(0, "paragraph", "Intro text."), P(1, "caption", "Figure 9: Unreferenced"), P(2, "paragraph", "Next text.")]
    assert reflow(ps, [], []) is False
    assert [p.kind for p in ps] == ["paragraph", "caption", "paragraph"]


def test_same_page_figure_does_not_jump_ahead_of_complete_following_paragraphs():
    """图在同页后面时，首次引用不能把题注插进后续完整段落中。"""
    ps = [
        P(0, "paragraph", "As shown in Figure 11, the first experiment is discussed here.", page=18, box=(0, 240, 400, 270)),
        P(1, "paragraph", "Moreover, the second experiment is discussed in the next paragraph.", page=18, box=(0, 280, 400, 310)),
        P(2, "paragraph", "Overall, the results support the same conclusion.", page=18, box=(0, 320, 400, 340)),
        P(3, "figure_text", "plot labels", page=18, box=(0, 360, 400, 500)),
        P(4, "caption", "Figure 11: Results", page=18, box=(0, 510, 400, 530)),
        P(5, "paragraph", "The next section starts here.", page=18, box=(0, 560, 400, 580)),
    ]
    figs = [NS(caption_ord=4, inner_ord=3, page=18, bbox=(0, 350, 400, 505), label="Figure 11", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "paragraph", "caption", "figure_text", "paragraph"]
    assert ps[0].text.startswith("As shown")
    assert ps[2].text.startswith("Overall")


def test_same_page_figure_before_first_mention_stays_before_following_body():
    """整宽图在首段前、首次引用在列表项中时，图不能被挪到列表后。"""
    ps = [
        P(0, "figure_text", "template labels", page=2, box=(0, 80, 400, 300)),
        P(1, "caption", "Figure 1: Template", page=2, box=(0, 310, 400, 330)),
        P(2, "paragraph", "Background paragraph ends here.", page=2, box=(0, 350, 400, 450)),
        P(3, "paragraph", "• We introduce the method, as shown in Fig. 1.", page=2, box=(0, 470, 400, 500)),
        P(4, "paragraph", "• We report the evaluation.", page=2, box=(0, 505, 400, 530)),
    ]
    figs = [NS(caption_ord=1, inner_ord=0, page=2, bbox=(0, 70, 400, 305), label="Figure 1", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["caption", "figure_text", "paragraph", "paragraph", "paragraph"]


def test_homepage_abstract_float_comes_after_front_and_abstract():
    """首页摘要右栏的图不能排在作者/摘要之前。"""
    ps = [
        P(0, "caption", "Figure 1: Overview", page=1, box=(300, 190, 520, 210), sec=3),
        P(1, "front", "Andy Zhou 1 Kai Yan 1", page=1, box=(40, 100, 260, 120), sec=1),
        P(2, "paragraph", "Abstract text with enough detail.", page=1, box=(40, 130, 260, 180), sec=2),
        P(3, "paragraph", "Introduction starts here.", page=1, box=(40, 230, 260, 260), sec=3),
    ]
    figs = [NS(caption_ord=0, inner_ord=None, page=1, bbox=(300, 80, 520, 185), label="Figure 1", kind="figure")]
    reflow(ps, figs, [])
    assert [p.kind for p in ps] == ["front", "paragraph", "caption", "paragraph"]


def test_unmentioned_same_page_figure_uses_visual_position():
    """没有正文引用的图也不能因 PDF 对象流顺序错误而落到页面末尾。"""
    ps = [
        P(0, "paragraph", "Body text below the figure.", page=5, box=(0, 300, 400, 340)),
        P(1, "caption", "Figure 2: Results", page=5, box=(250, 220, 500, 240)),
        P(2, "figure_text", "plot labels", page=5, box=(250, 80, 500, 210)),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=5, bbox=(250, 70, 500, 215), label="Figure 2", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["caption", "figure_text", "paragraph"]


def test_same_page_visual_position_wins_over_a_later_cross_page_mention():
    """图在当前页已有可靠坐标时，不能被后续页面的首次引用拖走。"""
    ps = [
        P(0, "paragraph", "Body text below the figure.", page=5, box=(0, 300, 400, 340)),
        P(1, "caption", "Figure 2: Results", page=5, box=(250, 220, 500, 240)),
        P(2, "figure_text", "plot labels", page=5, box=(250, 80, 500, 210)),
        P(3, "paragraph", "The next page discusses Figure 2 in detail.", page=6, box=(0, 100, 400, 140)),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=5, bbox=(250, 70, 500, 215), label="Figure 2", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["caption", "figure_text", "paragraph", "paragraph"]


def test_same_row_visual_groups_are_sorted_left_to_right():
    """同一横排的左表/右图不能因 y 坐标相差几像素而左右颠倒。"""
    ps = [
        P(0, "paragraph", "Body text below the figures.", page=7, box=(0, 420, 500, 450)),
        P(1, "caption", "Figure 7: Right column", page=7, box=(300, 220, 500, 240)),
        P(2, "figure_text", "right plot", page=7, box=(300, 70, 500, 210)),
        P(3, "caption", "Table 3: Left column", page=7, box=(40, 225, 260, 245)),
        P(4, "figure_text", "left table", page=7, box=(40, 75, 260, 215)),
    ]
    figs = [
        NS(caption_ord=1, inner_ord=2, page=7, bbox=(300, 65, 500, 215), label="Figure 7", kind="figure"),
        NS(caption_ord=3, inner_ord=4, page=7, bbox=(40, 70, 260, 220), label="Table 3", kind="table"),
    ]
    assert reflow(ps, figs, []) is True
    assert [p.text for p in ps[:4]] == [
        "Table 3: Left column", "left table", "Figure 7: Right column", "right plot"
    ]


def test_same_page_two_column_paragraphs_are_read_columnwise():
    """双栏页按左栏自上而下、再右栏自上而下，而不是沿用错误对象流。"""
    ps = [
        P(0, "paragraph", "Left paragraph two.", page=7, box=(40, 220, 260, 250)),
        P(1, "paragraph", "Left paragraph one.", page=7, box=(40, 120, 260, 150)),
        P(2, "paragraph", "Right paragraph one.", page=7, box=(300, 135, 520, 165)),
        P(3, "paragraph", "Right paragraph two.", page=7, box=(300, 235, 520, 265)),
        P(4, "caption", "Figure 9: Later figure", page=7, box=(0, 500, 520, 520)),
    ]
    assert reflow(ps, [], []) is True
    assert [p.text for p in ps] == [
        "Left paragraph one.", "Left paragraph two.",
        "Right paragraph one.", "Right paragraph two.",
        "Figure 9: Later figure",
    ]


def test_cross_block_figure_number_is_not_a_new_paragraph():
    ps = [
        P(0, "paragraph", "The framework is illustrated in Fig.", page=1, box=(300, 200, 500, 220)),
        P(1, "paragraph", "1. The main contributions are listed below.", page=1, box=(300, 220, 500, 240)),
        P(2, "caption", "Figure 1: Overview", page=1, box=(0, 400, 500, 420)),
    ]
    reflow(ps, [], [])
    assert len(ps) == 2
    assert "Fig. 1." in ps[0].text
