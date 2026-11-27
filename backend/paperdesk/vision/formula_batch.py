"""整篇论文的公式批量识别：打开文字阅读器时在后台把所有公式转成 LaTeX，供界面直接渲染。

逐个调用 `formula.transcribe_equation`（每个公式最多发 3 张截图给视觉模型，结果缓存；发送内容进隐私日志、用量计入统计）。
单个公式失败只计入失败数，不影响其它公式；密钥无效这类整体性错误才中止任务。
"""
from __future__ import annotations

from ..context import AppContext
from ..jobs import JobContext, JobManager
from ..ai.providers import LLMError
from ..util import ApiError
from .. import reader
from . import formula

JOB_TYPE = "equations_latex"


def _vision_ready(app: AppContext) -> bool:
    """是否有可用视觉模型；没有时只允许沿用本地安全结果，不启动联网复核。"""
    from ..ai import settings as ai_settings

    cfg = ai_settings.public_settings(app)
    return bool(cfg.get("has_api_key") and cfg.get("vision_model"))


def _verified(hit: dict | None) -> bool:
    """公式必须经过当前版本的视觉复核；MinerU/本地解析结果不算最终完成。"""
    return bool(
        hit
        and hit.get("latex")
        and hit.get("status") in ("ok", "review")
        and str(hit.get("model") or "").endswith(formula.FORMULA_MODEL_TAG)
    )


def _equation_ids(app: AppContext, paper_id: str) -> list[int]:
    bad_ids, _bad_ords = reader.legacy_non_formula_equations(app, paper_id)
    with app.db.session() as conn:
        return [r["id"] for r in conn.execute("SELECT id FROM equations WHERE paper_id = ? ORDER BY page, id", (paper_id,)) if r["id"] not in bad_ids]


def status(app: AppContext, paper_id: str) -> dict:
    """返回公式任务状态；“待复核”不再冒充“失败”。（只读缓存，不调用模型。）"""
    ids = _equation_ids(app, paper_id)
    items, failed, review = [], 0, 0
    for eid in ids:
        hit = formula.get_cached(app, eid)
        if hit is None:
            continue
        if _verified(hit):
            items.append({"equation_id": eid, "latex": hit["latex"], "confidence": hit["confidence"], "status": hit["status"],
                          "warnings": hit["warnings"], "error": hit["error"], "model": hit.get("model")})
            if hit["status"] == "review":
                review += 1
        elif hit["status"] == "failed":
            failed += 1
        else:
            # 已有 MinerU/本地 LaTeX 但尚未经过视觉复核，仍然算待处理。
            pass
    pending = max(0, len(ids) - len(items) - failed)
    return {"total": len(ids), "done": len(items) - review, "review": review, "failed": failed, "pending": pending,
            "complete": bool(ids) and pending == 0,
            "items": items}


def enqueue(app: AppContext, paper_id: str) -> str | None:
    """还有没识别或识别失败的公式时创建后台任务；已有同类任务时直接复用它。"""
    st = status(app, paper_id)
    if not st["total"]:
        return None
    with app.db.session() as conn:
        active = conn.execute(
            "SELECT id FROM jobs WHERE paper_id = ? AND type = ? AND status IN ('pending','running') LIMIT 1",
            (paper_id, JOB_TYPE),
        ).fetchone()
        if active:
            return active["id"]
        # review 是有 LaTeX 但需要对照原图的结果，不当作失败重复消耗；真正失败/未完成的才自动重试。
        if st["complete"] and not st["failed"]:
            return None
        title = conn.execute("SELECT title FROM papers WHERE id = ?", (paper_id,)).fetchone()["title"]
    return app.jobs.submit(JOB_TYPE, f"识别公式：{title}", {"paper_id": paper_id}, paper_id)


async def _run(app: AppContext, ctx: JobContext, paper_id: str) -> dict:
    todo = []
    for eid in _equation_ids(app, paper_id):
        hit = formula.get_cached(app, eid)
        if not _verified(hit):
            todo.append(eid)
    vision_ready = _vision_ready(app)
    done = failed = 0
    for i, eid in enumerate(todo, 1):
        ctx.check_cancelled()
        eq = formula.load_equation(app, paper_id, eid)
        local_latex = formula.local_latex_from_text(eq["text"], eq["number"])
        if local_latex and not vision_ready:
            formula.store_latex(app, equation_id=eid, paper_id=paper_id, latex=local_latex)
            done += 1
            ctx.progress(i / len(todo), f"已识别 {done}/{len(todo)} 个公式" + (f"，{failed} 个失败" if failed else ""))
            continue
        res = None
        # 单个网关抖动或一次视觉转写异常不能让它永久停在失败；最多重试一次，
        # 每次仍由 formula.transcribe_equation 做两种分辨率交叉核对。
        for attempt in range(2):
            try:
                res = await formula.transcribe_equation(app, paper_id, eid, force=attempt > 0)
                if res.get("status") in ("ok", "review") and res.get("latex"):
                    break
            except LLMError as err:
                if err.code in ("auth_failed", "no_api_key", "not_configured"):
                    raise ApiError(err.code, err.message) from err
                if attempt == 1:
                    res = None
        if res and res.get("status") in ("ok", "review") and res.get("latex"):
            done += 1
        else:
            failed += 1
        ctx.progress(i / len(todo), f"已识别 {done}/{len(todo)} 个公式" + (f"，{failed} 个失败" if failed else ""))
    return {"recognized": done, "failed": failed}


def handle(ctx: JobContext) -> dict:
    return ctx.run_async(_run(ctx.app, ctx, ctx.payload["paper_id"]))


def register(manager: JobManager) -> None:
    manager.register(JOB_TYPE, handle)
