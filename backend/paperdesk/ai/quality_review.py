"""解析结果的第二道质量复核。

MinerU/文字层/规则解析先产出候选结果；本模块再让模型对原始页面（能提供时）和候选
结果逐项核对。模型不能确定时只记录问题，不覆盖原结果；只有满足置信度和结构校验的
修正才会写回。每一项都保存原始值、修正值和问题，便于追溯及回退。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

from ..context import AppContext
from ..db import register_schema
from ..jobs import JobContext, JobManager
from ..llmjson import extract_json, repair_truncated_json
from ..parsing import inline_math
from ..parsing.render import render_clip
from ..util import ApiError, dumps, loads, utcnow
from . import citeguard, formatguard, usage as usage_log
from .fulltranslate import translation_usable
from .providers import LLMError, image_part
from .router import TaskType, choose_model
from .service import AIService

register_schema("quality_review", """
CREATE TABLE IF NOT EXISTS paper_quality_reviews (
  paper_id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  job_id TEXT,
  model TEXT,
  kinds_json TEXT NOT NULL DEFAULT '[]',
  summary_json TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quality_review_items (
  paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  item_key TEXT NOT NULL,
  source_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  original_json TEXT NOT NULL,
  corrected_json TEXT,
  issues_json TEXT NOT NULL DEFAULT '[]',
  confidence REAL,
  model TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (paper_id, kind, item_key)
);
CREATE INDEX IF NOT EXISTS idx_quality_items_paper ON quality_review_items(paper_id, kind, status);
""")

JOB_TYPE = "quality_review"
ALL_KINDS = ("passages", "references", "equations", "translations")
_CITE = re.compile(r"(?:\([^()]{1,160}?(?:19|20)\d{2}[a-z]?[^()]*\)|\[[0-9,;\- ]+\])")

PASSAGE_SYSTEM = """你是论文 PDF 解析质量审核员。你必须以图片中的原始页面为准，检查给出的文字层候选块。
检查：文字是否漏字/错字/粘连、候选块是否跨栏或跨段、顺序是否正确、是否把图表/公式/编号误当普通段落。
如果候选文字中包含明确的裸 TeX（如 \\beta_{1}、i_{f}、\\mathrm{Ca^{2+}}），要把它当作行内公式片段核对，不能把它后面的自然语言一起视为公式，也不能把正文空格删掉。
不要因为换行不同就报错；只有视觉上确实缺失、错位、串栏或错误合并才报错。
逐个 id 返回 JSON，不要输出解释性文字：
{"items":[{"id":"p:12","status":"ok|corrected|review","confidence":0.0,"issues":["text|boundary|order|role"],"corrected_text":null}]}
corrected_text 只在你能从图片高置信度恢复完整文字时填写；结构问题不能靠改文字解决时填写 null、status=review。不要编造图片看不清的内容。"""

REFERENCE_SYSTEM = """你是论文参考文献质量审核员。给你的是 PDF 参考文献原文和程序解析候选。
按 raw 原文核对 index、作者、年份、标题、期刊/会议、DOI、arXiv；尤其要正确处理同一处的多个作者年份引用会对应多条文献，但这里每个条目必须单独返回。
只输出 JSON：{"items":[{"id":"r:15","status":"ok|corrected|review","confidence":0.0,"issues":[],"fields":{"authors":[],"title":"","year":null,"venue":"","doi":"","arxiv":"","url":""}}]}
不确定的字段保留候选值并 status=review；绝不凭常识补写原文没有的内容。"""

FORMULA_SYSTEM = r"""你是数学公式校对员。请逐个符号对照图片核对当前 LaTeX：普通英文冠词、序号、作者年份、正文中的 at/a 等不是公式，不能被改成公式。
优先判断数学结构和语义是否一致：积分/求和上下限、分式、上下标、矩阵行列、运算符、负号、不等式方向、向量/标量是否改变含义必须严格核对。
不要仅因为字体粗细、\mathbf/普通斜体、\bigl 括号与普通括号、\quad 空格或换行方式不同就判错；这些属于排版差异，除非它改变了向量、集合或运算的数学含义。公式编号以输入的“公式编号”为准，不要凭空新增或修改编号。
只输出 JSON：{"is_formula":true,"status":"ok|corrected|review","confidence":0.0,"issues":[],"corrected_latex":null}
如果图片中只是序号或普通文字，is_formula=false、status=review，不能编造 LaTeX。只有能确认每个运算符、上下标、分式、括号和编号时才填写 corrected_latex。"""

TRANSLATION_SYSTEM = """你是论文翻译质量审核员。逐段对照原文和中文译文，检查是否翻错段、漏译、串段、丢失公式/参考文献、丢失加粗/斜体/换行标记，或把模板中的花括号变量当成指令执行。
参考文献、公式和占位符应保留，不要把正文里的普通英文单词误当公式。只输出 JSON：
{"items":[{"id":"t:12","status":"ok|corrected|review","confidence":0.0,"issues":[],"corrected_translation":null}]}
corrected_translation 只有在你能完整修正且保留原格式时填写；一旦发现漏译、串段、内部标记泄漏、公式/引用错误或格式错误，必须返回包含整段内容的完整修正版，而不是只写修改片段。原文如果本身在句中截断，译文也保持截断，不要擅自补完。不要为了润色改动正确译文。"""

TRANSLATION_REVIEW_VERSION = "2026-11-24-v2"


def _hash(value: Any) -> str:
    return hashlib.sha256(dumps(value).encode("utf-8")).hexdigest()[:32]


def _json_text(value: Any) -> str:
    return dumps(value if value is not None else {})


def _confidence(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _text_safe(source: str, corrected: str, *, math: list[dict] | None = None) -> bool:
    """只允许不会破坏段落指纹的 OCR 修正写回。"""
    source, corrected = str(source or "").strip(), str(corrected or "").strip()
    if not source or not corrected or len(corrected) > max(12000, len(source) * 5):
        return False
    for marker in _CITE.findall(source):
        if re.sub(r"\s+", "", marker) not in re.sub(r"\s+", "", corrected):
            return False
    for run in math or []:
        src = str(run.get("src") or "").strip()
        if src and src in corrected:
            continue
        tex = str(run.get("tex") or "").strip()
        if tex and tex in corrected:
            continue
        # 没有可靠 src/tex 时不阻止 OCR 修正；公式任务会另行给出 review。
    return True


def _save_item(app: AppContext, paper_id: str, kind: str, item_key: str, source: Any, status: str,
               corrected: Any, issues: list[str], confidence: float, model: str,
               source_hash_override: str | None = None) -> None:
    with app.db.session() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO quality_review_items "
            "(paper_id,kind,item_key,source_hash,status,original_json,corrected_json,issues_json,confidence,model,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (paper_id, kind, item_key, source_hash_override or _hash(source), status, _json_text(source),
             _json_text(corrected) if corrected is not None else None, dumps(issues), confidence, model, utcnow()),
        )


def _update_review(app: AppContext, paper_id: str, status: str, job_id: str | None, model: str | None,
                   kinds: list[str], summary: dict, error: str | None = None) -> None:
    with app.db.session() as conn:
        conn.execute(
            "INSERT INTO paper_quality_reviews(paper_id,status,job_id,model,kinds_json,summary_json,error,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET status=excluded.status,job_id=excluded.job_id,"
            "model=excluded.model,kinds_json=excluded.kinds_json,summary_json=excluded.summary_json,error=excluded.error,updated_at=excluded.updated_at",
            (paper_id, status, job_id, model, dumps(kinds), dumps(summary), error, utcnow()),
        )


async def _ask(provider, model: str, service: AIService, system: str, content: list[dict] | str,
               paper_id: str, job_id: str | None, max_tokens: int = 2200) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    for attempt in range(2):
        try:
            # 质量复核必须返回机器可采纳的 JSON；只在提示词里要求 JSON 不够。
            result = await provider.complete(model, messages, temperature=0, max_tokens=max_tokens, json_mode=True)
            service._log_usage(TaskType.QUALITY, model, result.usage, messages, result.text, paper_id, job_id)
            try:
                data = extract_json(result.text)
            except ValueError:
                # 输出刚好被额度截断时，保留已经闭合的条目；调用方仍会逐条核验。
                data = repair_truncated_json(result.text)
            if isinstance(data, dict):
                return data
        except (LLMError, ValueError):
            if attempt:
                raise
            messages = [*messages, {"role": "user", "content": "上一次输出不是合法 JSON。请只输出符合要求的 JSON。"}]
    raise LLMError("provider_error", "质量复核模型没有返回合法 JSON。")


def _passage_pages(app: AppContext, paper_id: str) -> dict[int, list[dict]]:
    with app.db.session() as conn:
        rows = conn.execute(
            "SELECT ord,page,kind,text,x0,y0,x1,y1,math_json FROM passages WHERE paper_id=? "
            "AND kind IN ('paragraph','heading','caption','formula','reference','footnote') ORDER BY page,ord", (paper_id,)
        ).fetchall()
    out: dict[int, list[dict]] = {}
    for r in rows:
        stored_math = loads(r["math_json"], []) if r["math_json"] else []
        out.setdefault(r["page"], []).append({"id": f"p:{r['ord']}", "ord": r["ord"], "kind": r["kind"],
            "text": r["text"], "bbox": [r["x0"], r["y0"], r["x1"], r["y1"]],
            "math": inline_math.math_runs_for_text(r["text"], stored_math)})
    return out


async def _review_passages(app: AppContext, ctx: JobContext, provider, model: str, paper_id: str, *, with_image: bool = True) -> dict:
    from ..vision.images import paper_pdf_path

    pages = _passage_pages(app, paper_id)
    total = sum(len(v) for v in pages.values())
    result = {"checked": 0, "corrected": 0, "review": 0, "errors": 0}
    if not total:
        return result
    for page, page_candidates in pages.items():
        # 整页候选可能有几十个块，要求模型一次返回全部 JSON 会频繁触发截断。
        # 每批只核对少量块，但仍附同一页原图，保证边界/栏位判断有视觉依据。
        # 页面截图复核的返回必须逐项覆盖候选块；批次过大时模型容易
        # 截断 JSON 或漏回最后几项，导致本来只是“未返回”的条目被标成错误。
        for start in range(0, len(page_candidates), 4):
            ctx.check_cancelled()
            candidates = page_candidates[start:start + 4]
            content = [{"type": "text", "text": "页面 %s 的文字候选：\n%s" % (page, json.dumps(candidates, ensure_ascii=False))}]
            if with_image:
                try:
                    png = await asyncio.to_thread(render_clip, paper_pdf_path(app, paper_id), page, None, 130, 0)
                    content.append(image_part(png))
                except Exception as exc:  # 纯文字复核仍可继续
                    ctx.log(f"第 {page} 页无法渲染质量复核图：{exc}")
            by_id = {x["id"]: x for x in candidates}
            try:
                data = await _ask(provider, model, AIService(app), PASSAGE_SYSTEM, content, paper_id, ctx.job_id, 2600)
            except (LLMError, ValueError) as exc:
                ctx.log(f"第 {page} 页段落批次 {start + 1}-{start + len(candidates)} 复核失败：{exc}")
                for original in candidates:
                    _save_item(app, paper_id, "passages", str(original["ord"]), original, "review", None, ["model_error"], 0, model)
                    result["checked"] += 1
                    result["review"] += 1
                    result["errors"] += 1
                continue
            # 视觉/文本模型偶尔会漏掉批次末尾的一个候选。不要直接把它
            # 留在“待复核”：把漏回项单独发送，最多重试两次；只有单条
            # 请求也没有返回时，才记录为真正的模型错误。
            items = data.get("items", []) if isinstance(data.get("items"), list) else []
            returned_ids = {item.get("id") for item in items if isinstance(item, dict)}
            for original in candidates:
                if original["id"] in returned_ids:
                    continue
                retry_content = [{"type": "text", "text": (
                    "只复核下面这一条候选，必须返回一个 items 数组，且 id 必须完全保留为 "
                    f"{original['id']}：\n{json.dumps([original], ensure_ascii=False)}"
                )}]
                if len(content) > 1:
                    retry_content.append(content[-1])
                for _ in range(2):
                    try:
                        retry_data = await _ask(provider, model, AIService(app), PASSAGE_SYSTEM,
                                                 retry_content, paper_id, ctx.job_id, 1600)
                    except (LLMError, ValueError) as exc:
                        ctx.log(f"段落 {original['ord']} 单条补核失败：{exc}")
                        continue
                    retry_items = retry_data.get("items", []) if isinstance(retry_data.get("items"), list) else []
                    matched = next((item for item in retry_items if isinstance(item, dict) and item.get("id") == original["id"]), None)
                    if matched is not None:
                        items.append(matched)
                        returned_ids.add(original["id"])
                        break
            data["items"] = items
            seen: set[str] = set()
            for item in data["items"]:
                if not isinstance(item, dict) or item.get("id") not in by_id:
                    continue
                original = by_id[item["id"]]
                seen.add(item["id"])
                status = str(item.get("status") or "review")
                conf = _confidence(item.get("confidence"))
                corrected = str(item.get("corrected_text") or "").strip()
                issues = [str(x) for x in item.get("issues", []) if str(x)] if isinstance(item.get("issues"), list) else []
                if status == "corrected" and conf >= 0.92 and _text_safe(original["text"], corrected, math=original.get("math")):
                    with app.db.session() as conn:
                        conn.execute("UPDATE passages SET text=? WHERE paper_id=? AND ord=?", (corrected, paper_id, original["ord"]))
                    result["corrected"] += 1
                elif status != "ok" or issues:
                    result["review"] += 1
                    status = "review"
                else:
                    status = "ok"
                _save_item(app, paper_id, "passages", str(original["ord"]), original, status,
                           {"text": corrected} if corrected else None, issues, conf, model)
                result["checked"] += 1
            # 模型漏回的块不能被当作“已通过”，明确记录为待复核。
            for item_id, original in by_id.items():
                if item_id in seen:
                    continue
                _save_item(app, paper_id, "passages", str(original["ord"]), original, "review", None, ["model_omitted"], 0, model)
                result["checked"] += 1
                result["review"] += 1
                result["errors"] += 1
            ctx.progress(min(0.45, result["checked"] / max(1, total) * 0.45), f"已复核段落 {result['checked']}/{total}")
    return result


async def _review_references(app: AppContext, ctx: JobContext, provider, model: str, paper_id: str) -> dict:
    from ..references.store import load_references

    refs = load_references(app, paper_id)["items"]
    result = {"checked": 0, "corrected": 0, "review": 0, "errors": 0}
    # 引用字段较长，使用小批次避免多条文献合并或漏回。
    for start in range(0, len(refs), 4):
        batch = refs[start:start + 4]
        payload = [{"id": f"r:{r['index']}", "raw": r.get("raw", ""), "candidate": r} for r in batch]
        try:
            data = await _ask(provider, model, AIService(app), REFERENCE_SYSTEM, json.dumps(payload, ensure_ascii=False), paper_id, ctx.job_id, 3000)
        except (LLMError, ValueError) as exc:
            ctx.log(f"参考文献批次 {start + 1}-{start + len(batch)} 复核失败：{exc}")
            for old in batch:
                _save_item(app, paper_id, "references", str(old["index"]), old, "review", None, ["model_error"], 0, model)
                result["checked"] += 1
                result["review"] += 1
                result["errors"] += 1
            continue
        by_id = {f"r:{r['index']}": r for r in batch}
        for item in data.get("items", []) if isinstance(data.get("items"), list) else []:
            if not isinstance(item, dict) or item.get("id") not in by_id:
                continue
            old = by_id[item["id"]]
            fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
            conf = _confidence(item.get("confidence"))
            issues = [str(x) for x in item.get("issues", []) if str(x)] if isinstance(item.get("issues"), list) else []
            corrected = None
            if str(item.get("status")) == "corrected" and conf >= 0.90:
                corrected = dict(old)
                for key in ("authors", "title", "year", "venue", "doi", "arxiv", "url"):
                    if (key in fields and key != "year") or (key == "year" and (fields.get(key) is None or isinstance(fields.get(key), int))):
                        corrected[key] = fields[key]
                if corrected.get("title") or corrected.get("authors"):
                    with app.db.session() as conn:
                        conn.execute("UPDATE paper_references SET data_json=? WHERE paper_id=? AND idx=?", (dumps(corrected), paper_id, old["index"]))
                    result["corrected"] += 1
            status = "review" if issues or str(item.get("status")) == "review" else ("corrected" if corrected else "ok")
            if status == "review":
                result["review"] += 1
            _save_item(app, paper_id, "references", str(old["index"]), old, status, corrected, issues, conf, model)
            result["checked"] += 1
        returned = {item.get("id") for item in data.get("items", []) if isinstance(item, dict)} if isinstance(data.get("items"), list) else set()
        for old in batch:
            if f"r:{old['index']}" not in returned:
                _save_item(app, paper_id, "references", str(old["index"]), old, "review", None, ["model_omitted"], 0, model)
                result["checked"] += 1
                result["review"] += 1
                result["errors"] += 1
        ctx.progress(0.45 + min(0.2, (start + len(batch)) / max(1, len(refs)) * 0.2), f"已复核参考文献 {result['checked']}/{len(refs)}")
    return result


async def _review_equations(app: AppContext, ctx: JobContext, provider, model: str, paper_id: str, *, with_image: bool = True) -> dict:
    from ..vision import formula
    from ..vision.images import paper_pdf_path

    with app.db.session() as conn:
        equations = [dict(r) for r in conn.execute("SELECT id,page,x0,y0,x1,y1,number,text FROM equations WHERE paper_id=? ORDER BY page,id", (paper_id,))]
    result = {"checked": 0, "corrected": 0, "review": 0, "errors": 0}
    for eq in equations:
        ctx.check_cancelled()
        if not with_image:
            _save_item(app, paper_id, "equations", str(eq["id"]), eq, "review", None, ["vision_not_configured"], 0, model)
            result["review"] += 1
            result["checked"] += 1
            continue
        hit = formula.get_cached(app, eq["id"])
        # 没有 LaTeX 不是跳过复核的理由：这正是质量复核应该尝试补救的情况。
        # 仍然把原始裁剪图发给视觉模型；模型无法确认时再保留矢量公式并标记复核。
        latex = (hit.get("latex") if hit else None) or ""
        try:
            content = [{"type": "text", "text": f"当前 LaTeX：\n{latex or '（尚未识别）'}\n公式编号：{eq.get('number') or ''}"}]
            if with_image:
                png = await asyncio.to_thread(render_clip, paper_pdf_path(app, paper_id), eq["page"], (eq["x0"], eq["y0"], eq["x1"], eq["y1"]), 220, 6)
                content.append(image_part(png))
            data = await _ask(provider, model, AIService(app), FORMULA_SYSTEM, content, paper_id, ctx.job_id, 1300)
        except (LLMError, Exception) as exc:  # noqa: BLE001
            ctx.log(f"公式 {eq['id']} 复核失败：{exc}")
            _save_item(app, paper_id, "equations", str(eq["id"]), {**eq, "latex": latex or None}, "review", None, ["model_error"], 0, model)
            result["review"] += 1
            result["checked"] += 1
            result["errors"] += 1
            continue
        corrected = str(data.get("corrected_latex") or "").strip()
        conf = _confidence(data.get("confidence"))
        issues = [str(x) for x in data.get("issues", []) if str(x)] if isinstance(data.get("issues"), list) else []
        if data.get("is_formula") is False:
            issues.append("可能不是公式")
        if not latex and not corrected:
            issues.append("没有可用 LaTeX")
        changed = corrected and conf >= 0.93 and not issues and formula.clean_latex(corrected)[0]
        if changed and formula.tex_key(corrected) != formula.tex_key(latex):
            with app.db.session() as conn:
                conn.execute(
                    "INSERT INTO equation_latex(equation_id,paper_id,latex,confidence,status,warnings_json,error,model,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(equation_id) DO UPDATE SET latex=excluded.latex, "
                    "confidence=excluded.confidence,status=excluded.status,warnings_json=excluded.warnings_json, "
                    "error=excluded.error,model=excluded.model,created_at=excluded.created_at",
                    (eq["id"], paper_id, corrected, "high", "ok", "[]", None, model + formula.FORMULA_MODEL_TAG, utcnow()),
                )
            result["corrected"] += 1
        status = "review" if issues or str(data.get("status")) == "review" else ("corrected" if changed else "ok")
        if status == "review":
            result["review"] += 1
        _save_item(app, paper_id, "equations", str(eq["id"]), {**eq, "latex": latex or None}, status,
                   {"latex": corrected} if changed else None, issues, conf, model)
        result["checked"] += 1
        ctx.progress(0.65 + min(0.2, result["checked"] / max(1, len(equations)) * 0.2), f"已复核公式 {result['checked']}/{len(equations)}")
    return result


async def _review_translations(app: AppContext, ctx: JobContext, provider, model: str, paper_id: str) -> dict:
    with app.db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT text_hash,source_text,translation,model FROM translations WHERE paper_id=? AND target='zh' ORDER BY rowid", (paper_id,))]
    result = {"checked": 0, "corrected": 0, "review": 0, "errors": 0}
    # 质量复核可能因进程重启/网络中断停在半路。已经有同一 source_hash
    # 的结果说明该译文已经被核对过，直接复用；只把未核对或原文已变化的
    # 条目重新发给模型。这样所有论文都能断点续跑，不会重复复核整篇。
    with app.db.session() as conn:
        reviewed = {
            str(r["item_key"]): (str(r["source_hash"]), str(r["status"]))
            for r in conn.execute(
                "SELECT item_key,source_hash,status FROM quality_review_items WHERE paper_id=? AND kind='translations'",
                (paper_id,),
            )
        }
    pending: list[tuple[int, dict]] = []
    for index, row in enumerate(rows):
        old = reviewed.get(str(index))
        review_hash = _hash({"row": row, "version": TRANSLATION_REVIEW_VERSION})
        if old and old[0] == review_hash:
            result["checked"] += 1
            if old[1] == "review":
                result["review"] += 1
        else:
            pending.append((index, row))
    for start in range(0, len(pending), 8):
        batch = pending[start:start + 8]
        payload = [{"id": f"t:{index}", "source": r["source_text"], "translation": r["translation"]} for index, r in batch]
        try:
            data = await _ask(provider, model, AIService(app), TRANSLATION_SYSTEM, json.dumps(payload, ensure_ascii=False), paper_id, ctx.job_id, 5000)
        except (LLMError, ValueError) as exc:
            ctx.log(f"翻译质量复核失败：{getattr(exc, 'message', str(exc))}")
            for index, r in batch:
                _save_item(app, paper_id, "translations", str(index), r, "review", None, ["model_error"], 0, model,
                           _hash({"row": r, "version": TRANSLATION_REVIEW_VERSION}))
                result["review"] += 1
                result["checked"] += 1
                result["errors"] += 1
            continue
        by_id = {str(item.get("id")): item for item in (data.get("items", []) if isinstance(data.get("items"), list) else []) if isinstance(item, dict)}
        for index, old in batch:
            item = by_id.get(f"t:{index}")
            if item is None:
                _save_item(app, paper_id, "translations", str(index), old, "review", None, ["model_omitted"], 0, model,
                           _hash({"row": old, "version": TRANSLATION_REVIEW_VERSION}))
                result["review"] += 1
                result["checked"] += 1
                result["errors"] += 1
                continue
            corrected = str(item.get("corrected_translation") or "").strip()
            conf = _confidence(item.get("confidence"))
            issues = [str(x) for x in item.get("issues", []) if str(x)] if isinstance(item.get("issues"), list) else []
            usable = corrected and translation_usable(old["source_text"], corrected)
            # issues 是模型对“为什么需要修正”的说明；只要模型同时给出完整、可验证
            # 的修正版，就允许高置信度修正写回。不能因为模型保留了 issue 说明而丢掉
            # 已经完成的修正，但 unusable/低置信度仍绝不覆盖原文。
            changed = bool(usable and conf >= 0.92 and corrected != old["translation"])
            if changed:
                with app.db.session() as conn:
                    conn.execute("UPDATE translations SET translation=?, model=?, created_at=? WHERE paper_id=? AND text_hash=? AND target='zh'", (corrected, model, utcnow(), paper_id, old["text_hash"]))
                result["corrected"] += 1
            # 模型可能会同时保留“发现过问题”的说明和一份完整修正版。
            # 修正版已通过段落完整性校验并写回时，最终状态应反映当前可用结果；
            # 原问题仍保存在 issues_json 中，便于追溯，但不能让已修好的段落
            # 在全文复核结果里继续伪装成未处理。
            status = "corrected" if changed else ("review" if issues or str(item.get("status")) == "review" or (corrected and not usable) else "ok")
            if status == "review":
                result["review"] += 1
            _save_item(app, paper_id, "translations", str(index), old, status,
                       {"translation": corrected} if changed else None, issues, conf, model,
                       _hash({"row": old, "version": TRANSLATION_REVIEW_VERSION}))
            result["checked"] += 1
        ctx.progress(0.85 + min(0.15, result["checked"] / max(1, len(rows)) * 0.15), f"已复核翻译 {result['checked']}/{len(rows)}")
    return result


async def _run(app: AppContext, ctx: JobContext, paper_id: str, kinds: list[str]) -> dict:
    service = AIService(app)
    provider, cfg = service.provider()
    text_choice = choose_model(TaskType.QUALITY, cfg, escalate=True)
    vision_model = (cfg.get("vision_model") or "").strip()
    _update_review(app, paper_id, "running", ctx.job_id, text_choice.model, kinds, {})
    summary: dict[str, dict] = {}
    funcs = {"passages": _review_passages, "references": _review_references, "equations": _review_equations, "translations": _review_translations}
    had_errors = False
    try:
        for kind in kinds:
            ctx.check_cancelled()
            # 质量复核必须在会改变候选数据的基础任务之后进行：否则公式缓存尚未写入时，
            # “没有 LaTeX”会被永久记成结论，后续就不会再复核这一条。
            dependencies = {
                "passages": ("reparse_paper",),
                "references": ("reparse_paper",),
                "equations": ("equations_latex", "reparse_paper"),
                "translations": ("translate_paper",),
            }.get(kind, ())
            while dependencies:
                with app.db.session() as conn:
                    active = conn.execute(
                        f"SELECT 1 FROM jobs WHERE paper_id=? AND type IN ({','.join('?' * len(dependencies))}) "
                        "AND status IN ('pending','running') LIMIT 1", (paper_id, *dependencies)
                    ).fetchone()
                if not active:
                    break
                ctx.progress(None, f"等待基础任务完成后复核{kind}")
                await asyncio.sleep(0.25)
                ctx.check_cancelled()
            # 公式和页面段落带截图，已配置视觉模型时必须交给视觉模型；引用与译文使用强文本模型。
            model = vision_model if kind in ("passages", "equations") and vision_model else text_choice.model
            try:
                if kind in ("passages", "equations"):
                    summary[kind] = await funcs[kind](app, ctx, provider, model, paper_id, with_image=bool(vision_model))
                else:
                    summary[kind] = await funcs[kind](app, ctx, provider, model, paper_id)
            except (LLMError, ValueError) as exc:
                had_errors = True
                if isinstance(exc, LLMError) and exc.code in ("auth_failed", "no_api_key", "not_configured"):
                    raise
                ctx.log(f"{kind} 质量复核失败，原结果保留：{exc}")
                summary[kind] = {"checked": 0, "corrected": 0, "review": 1, "errors": 1, "error": str(exc)[:300]}
            else:
                # 子函数会隔离单批错误以保证后续批次继续执行；这些错误仍然必须
                # 传回任务层，否则整篇会被错误地标记为 completed，下一次也不会重试。
                if summary[kind].get("errors", 0):
                    had_errors = True
        # 有批次失败不能标成 completed，否则处理页会认为已经核对过而不再重试。
        _update_review(app, paper_id, "failed" if had_errors else "completed", ctx.job_id, text_choice.model, kinds, summary)
        return summary
    except Exception as exc:
        _update_review(app, paper_id, "failed", ctx.job_id, text_choice.model, kinds, summary, str(exc)[:1000])
        raise


def status(app: AppContext, paper_id: str) -> dict:
    with app.db.session() as conn:
        review = conn.execute("SELECT * FROM paper_quality_reviews WHERE paper_id=?", (paper_id,)).fetchone()
        rows = conn.execute("SELECT kind,status,COUNT(*) n FROM quality_review_items WHERE paper_id=? GROUP BY kind,status", (paper_id,)).fetchall()
    counts: dict[str, dict[str, int]] = {}
    for r in rows:
        counts.setdefault(r["kind"], {})[r["status"]] = r["n"]
    return {"status": review["status"] if review else "none", "job_id": review["job_id"] if review else None,
            "model": review["model"] if review else None, "kinds": loads(review["kinds_json"], []) if review else [],
            "summary": loads(review["summary_json"], {}) if review else {}, "error": review["error"] if review else None,
            "counts": counts, "updated_at": review["updated_at"] if review else None}


def enqueue(app: AppContext, paper_id: str, *, kinds: list[str] | None = None, force: bool = False) -> str | None:
    kinds = [k for k in (kinds or list(ALL_KINDS)) if k in ALL_KINDS]
    if not kinds:
        return None
    with app.db.session() as conn:
        row = conn.execute("SELECT title FROM papers WHERE id=?", (paper_id,)).fetchone()
        if row is None:
            raise ApiError("not_found", "论文不存在", 404)
        active = conn.execute("SELECT id FROM jobs WHERE paper_id=? AND type=? AND status IN ('pending','running') LIMIT 1", (paper_id, JOB_TYPE)).fetchone()
        if active:
            return active["id"]
        old = conn.execute("SELECT status,kinds_json,summary_json FROM paper_quality_reviews WHERE paper_id=?", (paper_id,)).fetchone()
        old_summary = loads(old["summary_json"], {}) if old and "summary_json" in old.keys() and old["summary_json"] else {}
        old_has_errors = isinstance(old_summary, dict) and any(
            isinstance(v, dict) and (v.get("error") or v.get("errors", 0)) for v in old_summary.values()
        )
        if old and old["status"] == "completed" and not old_has_errors and not force and set(kinds).issubset(set(loads(old["kinds_json"], []))):
            # 解析完成时译文可能还不存在；只有当前各类数据数量与已复核项数量一致时，
            # 才能认为这一类确实复核过，避免“先解析、后翻译”把翻译审核永久跳过。
            counts = {
                "passages": conn.execute("SELECT COUNT(*) n FROM passages WHERE paper_id=? AND kind IN ('paragraph','heading','caption','formula','reference','footnote')", (paper_id,)).fetchone()["n"],
                "references": conn.execute("SELECT COUNT(*) n FROM paper_references WHERE paper_id=?", (paper_id,)).fetchone()["n"],
                "equations": conn.execute("SELECT COUNT(*) n FROM equations WHERE paper_id=?", (paper_id,)).fetchone()["n"],
                "translations": conn.execute("SELECT COUNT(*) n FROM translations WHERE paper_id=? AND target='zh'", (paper_id,)).fetchone()["n"],
            }
            reviewed = {k: conn.execute("SELECT COUNT(*) n FROM quality_review_items WHERE paper_id=? AND kind=?", (paper_id, k)).fetchone()["n"] for k in kinds}
            if all(counts[k] == reviewed[k] for k in kinds):
                return None
    return app.jobs.submit(JOB_TYPE, f"LLM 复核解析结果：{row['title']}", {"paper_id": paper_id, "kinds": kinds}, paper_id)


def handle(ctx: JobContext) -> dict:
    kinds = [k for k in (ctx.payload.get("kinds") or ALL_KINDS) if k in ALL_KINDS]
    return ctx.run_async(_run(ctx.app, ctx, ctx.payload["paper_id"], kinds))


def register(manager: JobManager) -> None:
    manager.register(JOB_TYPE, handle)
