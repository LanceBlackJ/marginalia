from types import SimpleNamespace as NS

from paperdesk.parsing.reflow import _merge_visual_continuations, caption_key, mentioned, reflow


def P(ord_, kind, text, page=1, box=(0, 0, 10, 10), sec=0):
    return NS(ord=ord_, kind=kind, text=text, page=page, bbox=box, section_ord=sec)


def test_caption_and_mention_parsing():
    assert caption_key("Figure 1: Overview of the model") == ("fig", "1")
    assert caption_key("Table 2. Results") == ("table", "2")
    assert caption_key("图 3 实验结果") == ("fig", "3")
    assert mentioned("As shown in Figures 1 and 3, and Table 2(a), 见图4。") == {("fig", "1"), ("fig", "3"), ("table", "2"), ("fig", "4")}
    # Tab. 缩写必须识别为表格而非图（见 LATS：正文用 "Tab. N" 引用表格）
    assert mentioned("We observe in Tab. 2 and Tab. 3 that internal reasoning helps.") == {("table", "2"), ("table", "3")}
    assert mentioned("In Tab. 4 and Tab. 5 we report Pass@1.") == {("table", "4"), ("table", "5")}
    assert caption_key("Tab.6 实验结论") == ("table", "6")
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


def test_figure_follows_first_mention_even_with_following_complete_paragraphs():
    """图同页有正文引用时，紧跟首次引用段落之后，即使后面还有完整段落。"""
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
    assert [p.kind for p in ps] == ["paragraph", "caption", "figure_text", "paragraph", "paragraph", "paragraph"]
    assert ps[0].text.startswith("As shown")


def test_figure_before_first_mention_moves_to_after_the_mention():
    """整宽图视觉上在首段前、首次引用在列表项中时，图要挪到引用列表项之后。"""
    ps = [
        P(0, "figure_text", "template labels", page=2, box=(0, 80, 400, 300)),
        P(1, "caption", "Figure 1: Template", page=2, box=(0, 310, 400, 330)),
        P(2, "paragraph", "Background paragraph ends here.", page=2, box=(0, 350, 400, 450)),
        P(3, "paragraph", "• We introduce the method, as shown in Fig. 1.", page=2, box=(0, 470, 400, 500)),
        P(4, "paragraph", "• We report the evaluation.", page=2, box=(0, 505, 400, 530)),
    ]
    figs = [NS(caption_ord=1, inner_ord=0, page=2, bbox=(0, 70, 400, 305), label="Figure 1", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "caption", "figure_text", "paragraph"]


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


def test_cross_page_mention_moves_figure_to_the_mention():
    """图在当前页已有坐标，但首次引用在后续页时，也要挪到引用之后（跨页）。"""
    ps = [
        P(0, "paragraph", "Body text below the figure.", page=5, box=(0, 300, 400, 340)),
        P(1, "caption", "Figure 2: Results", page=5, box=(250, 220, 500, 240)),
        P(2, "figure_text", "plot labels", page=5, box=(250, 80, 500, 210)),
        P(3, "paragraph", "The next page discusses Figure 2 in detail.", page=6, box=(0, 100, 400, 140)),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=5, bbox=(250, 70, 500, 215), label="Figure 2", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "caption", "figure_text"]


def test_teaser_figure_with_far_mention_keeps_visual_position():
    """首页摘要旁/正文深处才引用的 teaser 整幅图，不能硬拖到首次引用处破坏版面。"""
    ps = [
        P(0, "front", "Jason Wei, Xuezhi Wang", page=1, box=(40, 100, 360, 120)),
        P(1, "paragraph", "We explore chain-of-thought prompting. Abstract ends here.", page=1, box=(40, 135, 300, 190)),
        P(2, "caption", "Figure 1: Overview of the approach", page=1, box=(108, 430, 506, 490)),
        P(3, "figure_text", "Standard prompting chain-of-thought prompting", page=1, box=(113, 220, 498, 420)),
        P(4, "paragraph", "The NLP landscape has been revolutionized by language models.", page=2, box=(40, 100, 300, 200)),
        P(5, "paragraph", "We introduce related work and background.", page=2, box=(40, 210, 300, 300)),
        P(6, "paragraph", "Figure 1 shows an end-to-end example of the method.", page=4, box=(40, 100, 300, 200)),
        P(7, "paragraph", "Closing remarks and limitations.", page=4, box=(40, 210, 300, 300)),
    ]
    figs = [NS(caption_ord=2, inner_ord=3, page=1, bbox=(113, 220, 498, 420), label="Figure 1", kind="figure")]
    reflow(ps, figs, [])
    # teaser 图保留在摘要后（第 1 页），不被拖到第 4 页的首次引用（Figure 1 shows...）之后
    kinds = [p.kind for p in ps]
    assert kinds == ["front", "paragraph", "caption", "figure_text", "paragraph", "paragraph", "paragraph", "paragraph"], kinds


def test_near_mention_figure_still_follows_mention():
    """首次引用紧邻图（相差 1~2 段）时仍跟到引用段之后，不被误判成 teaser。"""
    ps = [
        P(0, "paragraph", "Intro paragraph before the results figure.", page=15, box=(0, 100, 300, 130)),
        P(1, "caption", "Figure 9: Results", page=15, box=(0, 380, 300, 400)),
        P(2, "figure_text", "plot labels", page=15, box=(0, 140, 300, 370)),
        P(3, "paragraph", "As shown in Figure 9, the model improves accuracy.", page=15, box=(0, 410, 300, 440)),
        P(4, "paragraph", "A following paragraph.", page=15, box=(0, 450, 300, 480)),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=15, bbox=(0, 135, 300, 375), label="Figure 9", kind="figure")]
    assert reflow(ps, figs, []) is True
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "caption", "figure_text", "paragraph"]


def test_top_of_later_page_float_does_not_move_before_the_document():
    """后续页顶部的无引用图表应落在上一页之后，而不是整篇正文最前面。"""
    ps = [
        P(0, "paragraph", "Abstract and introduction.", page=1, box=(40, 100, 260, 180)),
        P(1, "paragraph", "Methods begin on the next page.", page=2, box=(40, 260, 260, 320)),
        P(2, "caption", "Table 1: Results", page=3, box=(40, 60, 260, 80)),
        P(3, "figure_text", "rows and values", page=3, box=(40, 85, 260, 180)),
        P(4, "paragraph", "The results are discussed below.", page=3, box=(40, 220, 260, 280)),
    ]
    figs = [NS(caption_ord=2, inner_ord=3, page=3, bbox=(40, 55, 260, 185), label="Table 1", kind="table")]
    reflow(ps, figs, [])
    assert [p.kind for p in ps] == ["paragraph", "paragraph", "caption", "figure_text", "paragraph"]


def test_caption_note_below_float_is_not_a_body_paragraph():
    ps = [
        P(0, "caption", "Figure 2: Main result.", page=2, box=(300, 270, 500, 313)),
        P(1, "figure_text", "chart labels", page=2, box=(300, 90, 500, 258)),
        P(2, "paragraph", "Finetuned GPT-3 and prior best are from Cobbe et al. (2021).", page=2, box=(345, 314, 504, 335)),
        P(3, "paragraph", "The next body paragraph starts here.", page=2, box=(40, 340, 260, 380)),
    ]
    figs = [NS(caption_ord=0, inner_ord=1, page=2, bbox=(300, 85, 500, 260), label="Figure 2", kind="figure")]
    reflow(ps, figs, [])
    assert [p.kind for p in ps] == ["caption", "figure_text", "paragraph"]
    assert "Cobbe et al." in ps[0].text


def test_author_fragment_swallowed_by_figure_region_returns_to_front():
    ps = [
        P(0, "front", "Honghao Pan, Hang Wang, Farshad Arvin, Senior Member, IEEE", page=1, box=(50, 121, 357, 132)),
        P(1, "caption", "Fig. 1. The proposed method.", page=1, box=(301, 315, 552, 341)),
        P(2, "figure_text", ", and Junyan Hu, Senior Member, IEEE", page=1, box=(303, 121, 549, 304)),
    ]
    figs = [NS(caption_ord=1, inner_ord=2, page=1, bbox=(303, 165, 549, 304), label="Fig. 1", kind="figure")]
    reflow(ps, figs, [])
    assert [p.kind for p in ps] == ["front", "caption"]
    assert "Junyan Hu" in ps[0].text


def test_publication_metadata_split_from_affiliation_stays_out_of_body():
    ps = [
        P(0, "paragraph", "Received 4 February 2026; accepted 23 May 2026. The authors are with", page=1,
          box=(40, 620, 290, 690)),
        P(1, "front", "3LE Durham, U.K. (e-mail: author@example.edu).", page=1,
          box=(40, 620, 290, 690)),
        P(2, "paragraph", "The introduction starts here.", page=1, box=(40, 720, 290, 750)),
    ]
    reflow(ps, [], [])
    assert [p.kind for p in ps] == ["front", "paragraph"]
    assert "The authors are with 3LE Durham" in ps[0].text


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
