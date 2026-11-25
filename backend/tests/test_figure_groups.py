from paperdesk.vision.groups import _panel_specs


def test_figure_group_does_not_absorb_neighbouring_table_or_figure_text(tmp_path):
    """同页有多个独立表格/图片时，图外框不能把邻居的整块文字吸收进来。"""
    from paperdesk.config import Paths
    from paperdesk.context import AppContext
    from paperdesk.db import Database
    from paperdesk.library import importer as _importer_schema  # noqa: F401
    from paperdesk.vision import groups

    paths = Paths(tmp_path / "data")
    paths.ensure()
    db = Database(paths.db_path)
    db.migrate()
    ctx = AppContext(paths=paths, db=db)
    with db.session() as conn:
        conn.execute("INSERT INTO papers(id, title, status, imported_at) VALUES ('four-up','t','ready','2026-01-01T00:00:00Z')")
        for ord_, kind, text, box in [
            (0, "caption", "TABLE I Comparison", (90, 10, 250, 20)),
            (1, "figure_text", "table body", (90, 24, 250, 50)),
            (2, "caption", "Fig. 4 Comparison", (90, 300, 250, 312)),
            (3, "figure_text", "(a)", (92, 60, 105, 70)),
            (4, "caption", "Fig. 5 Speed", (300, 380, 500, 392)),
            (5, "figure_text", "second figure body", (300, 230, 500, 350)),
            # 图左侧紧邻的一整行公式不是图内标签，不能因为距离很近被裁进图图像。
            (6, "figure_text", r"a_j(ŝ,c_a^(j)) = Σ c_k^(j) ϕ_k(ŝ),", (100, 245, 295, 263)),
        ]:
            conn.execute(
                "INSERT INTO passages(paper_id, ord, page, kind, text, x0, y0, x1, y1) VALUES ('four-up',?,?,?,?,?,?,?,?)",
                (ord_, 1, kind, text, *box),
            )
        conn.execute("INSERT INTO figures(paper_id, page, x0, y0, x1, y1, kind, label, caption_ord) VALUES ('four-up',1,90,25,250,290,'table','TABLE I',0)")
        conn.execute("INSERT INTO figures(paper_id, page, x0, y0, x1, y1, kind, label, caption_ord) VALUES ('four-up',1,90,70,250,290,'figure','Fig. 4',2)")
        conn.execute("INSERT INTO figures(paper_id, page, x0, y0, x1, y1, kind, label, caption_ord) VALUES ('four-up',1,300,210,500,370,'figure','Fig. 5',4)")

    got = groups.figure_groups(ctx, "four-up")
    assert [(g["kind"], g["label"]) for g in got] == [("table", "TABLE I"), ("figure", "Fig. 4"), ("figure", "Fig. 5")]
    fig4 = next(g for g in got if g["label"] == "Fig. 4")
    assert fig4["bbox"][1] >= 60  # 不把上面的 Table I 正文吸进 Fig. 4
    fig5 = next(g for g in got if g["label"] == "Fig. 5")
    assert fig5["bbox"][1] >= 210 and fig5["bbox"][3] <= 370
    assert fig5["bbox"][0] == 300  # 不吸收左侧长公式


def test_panel_specs_builds_horizontal_subfigure_crops():
    got = _panel_specs([0, 0, 300, 100], [
        {"text": "(a)", "x0": 10, "y0": 4, "x1": 20, "y1": 14},
        {"text": "(b)", "x0": 145, "y0": 4, "x1": 155, "y1": 14},
        {"text": "(c)", "x0": 275, "y0": 4, "x1": 285, "y1": 14},
    ])
    assert [p["label"] for p in got] == ["a", "b", "c"]
    assert got[0]["bbox"][2] == got[1]["bbox"][0]
    assert got[1]["bbox"][2] == got[2]["bbox"][0]


def test_panel_specs_builds_two_by_two_grid_and_rejects_one_label():
    got = _panel_specs([0, 0, 400, 240], [
        {"text": "A", "x0": 10, "y0": 4, "x1": 20, "y1": 14},
        {"text": "B", "x0": 210, "y0": 4, "x1": 220, "y1": 14},
        {"text": "C", "x0": 10, "y0": 124, "x1": 20, "y1": 134},
        {"text": "D", "x0": 210, "y0": 124, "x1": 220, "y1": 134},
    ])
    assert [p["label"] for p in got] == ["a", "b", "c", "d"]
    assert got[0]["bbox"][3] == got[2]["bbox"][1]
    assert _panel_specs([0, 0, 100, 100], [{"text": "(a)", "x0": 10, "y0": 10, "x1": 20, "y1": 20}]) == []


def test_far_horizontal_region_is_not_merged_into_captioned_figure(tmp_path):
    """横向相隔很远的公式/正文区域不能仅凭同一纵向带被并进右侧图片。"""
    from paperdesk.config import Paths
    from paperdesk.context import AppContext
    from paperdesk.db import Database
    from paperdesk.library import importer as _importer_schema  # noqa: F401
    from paperdesk.vision import groups

    paths = Paths(tmp_path / "data")
    paths.ensure()
    db = Database(paths.db_path)
    db.migrate()
    ctx = AppContext(paths=paths, db=db)
    with db.session() as conn:
        conn.execute("INSERT INTO papers(id, title, status, imported_at) VALUES ('side','t','ready','2026-01-01T00:00:00Z')")
        conn.execute(
            "INSERT INTO passages(paper_id, ord, page, kind, text, x0, y0, x1, y1) VALUES ('side',?,?,?,?,?,?,?,?)",
            (0, 1, "caption", "Fig. 3 Planner", 300, 400, 500, 412),
        )
        conn.execute("INSERT INTO figures(paper_id, page, x0, y0, x1, y1, kind, label, caption_ord) VALUES ('side',1,300,250,500,390,'figure','Fig. 3',0)")
        conn.execute("INSERT INTO figures(paper_id, page, x0, y0, x1, y1, kind, label, caption_ord) VALUES ('side',1,20,250,130,390,'figure',NULL,NULL)")

    got = groups.figure_groups(ctx, "side")
    assert len(got) == 2
    labelled = next(g for g in got if g["label"] == "Fig. 3")
    assert labelled["bbox"] == [300, 250, 500, 390]
