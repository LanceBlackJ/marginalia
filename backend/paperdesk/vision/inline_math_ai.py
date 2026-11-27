"""行内公式的视觉模型兜底。

解析时（parsing.inline_math）按字体、字号、基线能完整还原的行内公式已经直接转成 LaTeX；还原不了、但看起来是真公式的
（带分式、根号、集合这类规则做不了的结构）只记下页码和位置，tex 为空。这里把这些少量候选裁成小图，
一次几张地发给视觉模型转写，再核对：转写出的字母和数字必须和 PDF 文字层提取出的原文对得上、不能凭空多出内容，
对不上就丢掉，正文仍显示原文字——模型自报的把握不能当依据。

结果缓存在数据库里（重新解析后位置和原文没变的候选直接沿用，不再调用模型）；
发送的截图进隐私日志（includes.images=true）并计入用量。
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import re
from collections import Counter

from ..ai import usage as usage_log
from ..ai.providers import LLMError, image_part
from ..ai.router import TaskType, choose_model
from ..ai.service import AIService
from ..context import AppContext
from ..db import register_schema
from ..jobs import JobContext, JobManager
from ..llmjson import extract_json
from ..parsing import inline_math
from ..util import ApiError, dumps, loads, utcnow
from . import formula, math_local
from .images import crop_png

JOB_TYPE = "inline_math_ai"
LOCAL_MODEL = "texify"
INLINE_CHECK_VERSION = 3
INLINE_MODEL_TAG = f"|inline-v{INLINE_CHECK_VERSION}"
log = logging.getLogger(__name__)
BATCH = 6
DPI = 220
LOCAL_DPI = 216  # 整行图：本地模型用 3 倍放大的整行（实测最准）
LOCAL_LINES_PER_STEP = 12  # 每处理这么多行更新一次进度、检查一次取消

register_schema("inline_math_ai", """
CREATE TABLE IF NOT EXISTS inline_math_ai (
  paper_id TEXT NOT NULL,
  key TEXT NOT NULL,
  tex TEXT,
  status TEXT NOT NULL,
  model TEXT,
  created_at TEXT NOT NULL,
  PRIMARY KEY (paper_id, key)
);
""")

SYSTEM = (
    "你是严谨的数学公式转写器。下面有若干张编号的小图，每张是论文正文行内的一小段公式（可能带上下标、重音点、范数、集合、分式、根号）。图像可能包含公式所在的整行或一小段上下文；只核对目标公式，不要把旁边的英文正文转成公式。\n"
    "要求：\n"
    "1. 只转写图里的内容，不要补充图里没有的符号，不要解释。\n"
    "2. 每张图输出一项；latex 里不要加 $ 符号。\n"
    "3. 看不清、或图里只有半截公式时，不要猜：该项的 latex 写成空字符串。\n"
    "4. 如果题目附带了当前 TeX，它只是待核对的旧结果；必须以图片为准，发现错误就改正。\n"
    "5. 只输出 JSON：{\"items\":[{\"n\":1,\"latex\":\"...\"}]}。"
)


def cand_key(page: int, bbox: list[float], src: str) -> str:
    raw = f"{page}|{','.join(str(round(float(v))) for v in bbox)}|{src}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


_CMD = re.compile(r"\\[A-Za-z]+")
_FUNC_CMD = re.compile(r"\\(max|min|log|ln|exp|sin|cos|tan|sup|inf|lim|det|arg|dim|sinh|cosh|tanh)(?![A-Za-z])")
_ASCII_ALNUM = re.compile(r"[A-Za-z0-9]")
_INLINE_MATH_MARKER = re.compile(r"[\\_^=+\-−≤≥≠≈∈∉∀∃∂∇√∞×÷±*/{}()[\]|]|[α-ωΑ-Ω]")


def _bare(tex: str) -> str:
    """去掉 LaTeX 命令，只留字母数字（\\max 这类函数名在 PDF 文字层里是 max 三个字母，要留下来才对得上原文）。"""
    return _CMD.sub("", _FUNC_CMD.sub(r"\1", tex))


def plausible(src: str, tex: str) -> tuple[bool, str]:
    """转写结果和 PDF 文字层提取出的原文对得上吗：原文里的字母数字要都出现（至多缺 1 个），也不能多出一堆原文里没有的。"""
    if not tex.strip():
        return False, "模型没有给出公式"
    if len(tex) > 300:
        return False, "结果异常地长"
    issues = formula._balanced(tex)
    if issues:
        return False, "；".join(issues)
    skeleton = _ASCII_ALNUM.findall(_bare(tex))
    want = Counter(_ASCII_ALNUM.findall(src))
    have = Counter(skeleton)
    missing = sum((want - have).values())
    extra = sum((have - want).values())
    n = sum(want.values())
    if missing > (1 if n >= 4 else 0):
        return False, f"原文里的 {missing} 个字母数字在转写结果里找不到"
    # A visual transcription must not invent even one ASCII letter/digit.
    # The old tolerance accepted results such as
    # ``y ~ p_theta(\\mathrm{p}`` for a source ending at ``p_theta(``.
    # Missing one glyph can still be caused by PDF extraction; invented glyphs
    # are never safe to put into the reader.
    if extra > 0:
        return False, f"转写结果里多出 {extra} 个原文里没有的字母数字"
    return True, ""


def tidy(tex: str, src: str) -> str:
    """模型常把句末的逗号、句号也抄进公式；正文里它们在公式之外，留着会重复显示。原文自己以标点结尾（“η(α,”）时保留。"""
    t = tex.strip()
    while t and t[-1] in ".,;" and not src.rstrip().endswith(t[-1]):
        t = t[:-1].rstrip()
    return t


def _is_formula_candidate(src: str, tex: str = "") -> bool:
    """Reject obvious text fragments before spending a vision request.

    The PDF font pass intentionally errs on the side of recall, so a prose
    article (``a``), a lone variable (``G``/``k``), or a brace fragment can
    arrive in ``math_json``.  Those must stay ordinary text: asking a vision
    model to render them creates false equations and makes the article look
    corrupted.  Expressions with an operator, script, Greek symbol, or TeX
    command remain candidates even when their text layer is imperfect.
    """
    value = " ".join(str(src or "").split()).strip()
    if not value:
        return False
    if re.fullmatch(r"[A-Za-z]", value):
        return False
    if not re.search(r"[A-Za-z0-9α-ωΑ-Ω]", value):
        return False
    if not _INLINE_MATH_MARKER.search(value) and not _INLINE_MATH_MARKER.search(str(tex or "")):
        return False
    # A clipped text-layer run is not a formula candidate. For example,
    # ``y ∼ pθ(`` is only the first half of an expression continued later.
    if re.search(r"(?:[=+\-−×÷*/∼~<>≤≥]|[([{])\s*$", value):
        return False
    # Display equations are sometimes copied into the text layer with a
    # space inserted between a symbol and its argument/name (``V (s)``,
    # ``V old(s)``). These are layout fragments, not standalone formulas.
    if re.search(r"\b[A-Za-z]\s+\(", value) or re.search(r"\b[A-Za-z]\s+[A-Za-z]+\s*\(", value):
        return False
    # A simple function-like run that already has identical TeX is complete;
    # do not send ordinary variable descriptions such as ``N(s)`` to vision.
    if tex and tex.strip() == value and re.fullmatch(r"[A-Za-z]{1,3}\s*\([^)]{1,8}\)", value):
        return False
    # Angle-bracket prose labels such as ``<head entity, relation, tail
    # entity>`` are data notation, not a compact mathematical expression.
    if value.startswith("<") and value.endswith(">") and re.search(r"[A-Za-z]{2,}\s+[A-Za-z]{2,}", value):
        return False
    return True


def _candidates(app: AppContext, paper_id: str) -> list[dict]:
    """[{ord, idx, page, bbox, src, current}]：解析器公式和文字层裸 TeX 都必须复核。

    有些 PDF 把 ``p_\\theta(x)`` 留在正文文字层，却没有写入 math_json；这类公式没有独立
    字符坐标，只能先使用所属段落框作为视觉上下文，复核通过后再持久化为正式 math_json。
    """
    out: list[dict] = []
    with app.db.session() as conn:
        rows = conn.execute(
            "SELECT ord, page, x0, y0, x1, y1, text, math_json, kind FROM passages "
            "WHERE paper_id = ? AND text IS NOT NULL ORDER BY ord", (paper_id,)
        ).fetchall()
    for r in rows:
        # Figure/table text and bibliography entries often contain broken
        # font-encoded TeX (for example every letter in a figure screenshot
        # becomes ``\\bar{W}``).  They are not body inline mathematics and
        # must never enter the formula queue.
        # Display equations have their own visual-recognition pipeline.  The
        # text layer often exposes their numerator/denominator fragments as
        # fake inline runs (``N(s)``, ``V(s)``, etc.); sending those fragments
        # to the inline queue creates misleading failures and can duplicate a
        # block equation in the reader.  Only paragraph/caption/front text is
        # eligible here.
        if r["kind"] in ("figure_text", "reference", "formula"):
            continue
        stored = loads(r["math_json"], []) if r["math_json"] else []
        runs = inline_math.math_runs_for_text(r["text"], stored)
        for i, m in enumerate(runs):
            src = str(m.get("src") or "").strip()
            if not _is_formula_candidate(src, str(m.get("tex") or "")):
                continue
            bbox = m.get("bbox") or [r["x0"], r["y0"], r["x1"], r["y1"]]
            page = int(m.get("page") or r["page"])
            stored_idx = next((j for j, old in enumerate(stored) if old.get("src") == src), -1)
            out.append({"ord": r["ord"], "idx": stored_idx, "key": cand_key(page, bbox, src), "page": page, "bbox": bbox, "src": src,
                        "line": m.get("line") or bbox, "current": m.get("tex") or ""})
    return out


def _cache(app: AppContext, paper_id: str) -> dict[str, dict]:
    with app.db.session() as conn:
        return {r["key"]: {"tex": r["tex"], "status": r["status"], "model": r["model"]}
                for r in conn.execute("SELECT key, tex, status, model FROM inline_math_ai WHERE paper_id = ?", (paper_id,))}


def _vlm_ready(app: AppContext) -> bool:
    """视觉模型和 Key 都配好了（和 processing._vision_ready 一致）。"""
    from ..ai import settings as ai_settings

    cfg = ai_settings.public_settings(app)
    return bool(cfg.get("has_api_key") and cfg.get("vision_model"))


def _needs_work(hit: dict | None, vlm_ready: bool) -> bool:
    """已有本地/旧版本结果也要交给当前视觉模型复核；视觉复核通过后才算完成。"""
    if hit is None:
        return True
    if not vlm_ready:
        return False
    model = str(hit.get("model") or "")
    if INLINE_MODEL_TAG in model:
        # A current-model failure is a completed decision to leave the
        # original text visible.  Do not enqueue it forever on every article
        # open; an explicit re-run can still replace the cache.
        return False
    return hit.get("status") != "ok" or INLINE_MODEL_TAG not in model


def _apply(app: AppContext, paper_id: str, cands: list[dict], cache: dict[str, dict]) -> int:
    """把缓存里成功的结果写回各段落的 math_json；返回写回的条数。"""
    by_ord: dict[int, list[dict]] = {}
    for c in cands:
        hit = cache.get(c["key"])
        if hit and hit["status"] == "ok" and hit["tex"] and INLINE_MODEL_TAG in str(hit.get("model") or ""):
            by_ord.setdefault(c["ord"], []).append({**c, "tex": hit["tex"]})
    n = 0
    with app.db.session() as conn:
        for ord_, items in by_ord.items():
            row = conn.execute("SELECT math_json FROM passages WHERE paper_id = ? AND ord = ?", (paper_id, ord_)).fetchone()
            if row is None:
                continue
            arr = loads(row["math_json"], [])
            for it in items:
                if it["idx"] >= 0 and it["idx"] < len(arr) and arr[it["idx"]].get("src") == it["src"]:
                    old = arr[it["idx"]].get("tex") or ""
                    if old != it["tex"]:
                        arr[it["idx"]]["tex"] = it["tex"]
                        arr[it["idx"]].pop("parts", None)  # 整条公式识别出来了，不再需要小簇兜底
                    arr[it["idx"]]["ai"] = True
                    arr[it["idx"]]["ai_checked"] = True
                    arr[it["idx"]]["ai_model"] = INLINE_MODEL_TAG
                    n += 1
                elif it["idx"] < 0 and it["tex"] and not any(x.get("src") == it["src"] for x in arr):
                    # 文字层裸 TeX 没有原始 math_json 条目；视觉核对后补成可追踪的行内公式。
                    arr.append({"src": it["src"], "tex": it["tex"], "page": it["page"], "bbox": it["bbox"],
                                "line": it.get("line") or it["bbox"], "ai": True,
                                "ai_checked": INLINE_MODEL_TAG in str(hit.get("model") or ""),
                                "ai_model": INLINE_MODEL_TAG})
                    n += 1
            conn.execute("UPDATE passages SET math_json = ? WHERE paper_id = ? AND ord = ?", (dumps(arr), paper_id, ord_))
    return n


def pending(app: AppContext, paper_id: str) -> int:
    """还需要问模型的候选数（缓存里已有结论的不算）。"""
    cache, ready = _cache(app, paper_id), _vlm_ready(app)
    return sum(1 for c in _candidates(app, paper_id) if _needs_work(cache.get(c["key"]), ready))


def enqueue(app: AppContext, paper_id: str) -> str | None:
    """有候选就创建后台任务；已有同类任务时直接复用它。缓存里已有结果的先直接写回。"""
    cands = _candidates(app, paper_id)
    if not cands:
        return None
    cache = _cache(app, paper_id)
    _apply(app, paper_id, cands, cache)
    ready = _vlm_ready(app)
    if not (math_local.available() or ready):
        return None  # 既没有本地公式模型、视觉模型也没配好：没有能识别的引擎
    if not any(_needs_work(cache.get(c["key"]), ready) for c in cands):
        return None
    with app.db.session() as conn:
        active = conn.execute(
            "SELECT id FROM jobs WHERE paper_id = ? AND type = ? AND status IN ('pending','running') LIMIT 1",
            (paper_id, JOB_TYPE),
        ).fetchone()
        if active:
            return active["id"]
        title = conn.execute("SELECT title FROM papers WHERE id = ?", (paper_id,)).fetchone()["title"]
    return app.jobs.submit(JOB_TYPE, f"识别行内公式：{title[:40]}", {"paper_id": paper_id}, paper_id)


_PAIR_RE = re.compile(r'"n"\s*:\s*(\d+)\s*,\s*"latex"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _parse_items(text: str) -> dict[int, str]:
    """{编号: LaTeX}。不能只靠 json.loads：模型常把几项写进同一个对象（真实网关上出现过 {"n":1,"latex":…,"n":2,"latex":…}，
    重复的键会让第一项悄悄丢掉），所以直接按“n + latex”成对地取。"""
    out: dict[int, str] = {}
    for m in _PAIR_RE.finditer(text):
        try:
            latex = json.loads('"' + m.group(2) + '"')
        except ValueError:
            latex = m.group(2).replace("\\\\", "\\")
        latex = latex.strip()
        out[int(m.group(1))] = formula.clean_latex(latex)[0] if latex else ""
    if out:
        return out
    try:
        data = extract_json(text)
    except ValueError:
        return {}
    items = data.get("items") if isinstance(data, dict) else data
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict):
                try:
                    n = int(it.get("n"))
                except (TypeError, ValueError):
                    continue
                latex = str(it.get("latex") or "").strip()
                out[n] = formula.clean_latex(latex)[0] if latex else ""
    return out


def _skeleton(tex: str) -> str:
    return "".join(_ASCII_ALNUM.findall(_bare(tex)))


def match_segment(src: str, segs: list[str]) -> str | None:
    """整行转写里的哪个公式片段就是这个候选：字母数字骨架与 PDF 文字层原文最像、并且通过 plausible 核对的那个。"""
    want = _skeleton(src)
    best: tuple[float, str] | None = None
    for seg in segs:
        if r"\begin{array}" in seg or r"\\" in seg:
            continue  # 多行数组：整行里夹着算法框、矩阵之类，不是一个行内公式
        cleaned = formula.clean_latex(seg)[0]
        tex = tidy(cleaned, src) if cleaned else ""
        if not tex or not plausible(src, tex)[0]:
            continue
        score = difflib.SequenceMatcher(None, want, _skeleton(tex)).ratio()
        if best is None or score > best[0]:
            best = (score, tex)
    return best[1] if best else None


def _context_bbox(c: dict) -> tuple[float, float, float, float]:
    """候选所在的整行位置；旧数据没有记录整行时，把公式的框向左右各放宽一截、上下留一点（同一行的上下文）。"""
    if c.get("line"):
        return tuple(c["line"])  # type: ignore[return-value]
    x0, y0, x1, y1 = c["bbox"]
    return (max(0.0, x0 - 180.0), y0 - 2.0, x1 + 180.0, y1 + 2.0)


def local_pass(app: AppContext, ctx: JobContext, paper_id: str, todo: list[dict]) -> dict[str, str | None]:
    """用本地模型（整行图）识别这些候选：{key: LaTeX 或 None}。同一行上的多个候选只识别一次。"""
    lines: dict[tuple, list[dict]] = {}
    for c in todo:
        b = _context_bbox(c)
        lines.setdefault((c["page"], tuple(round(v, 1) for v in b)), []).append(c)
    keys = list(lines)
    out: dict[str, str | None] = {}
    for start in range(0, len(keys), LOCAL_LINES_PER_STEP):
        ctx.check_cancelled()
        chunk = keys[start:start + LOCAL_LINES_PER_STEP]
        pngs = [crop_png(app, paper_id, page, bbox, LOCAL_DPI, pad=6.0) for page, bbox in chunk]
        texts = math_local.recognize(pngs, app.paths.data_dir)
        for k, text in zip(chunk, texts):
            segs = math_local.segments(text)
            for c in lines[k]:
                out[c["key"]] = match_segment(c["src"], segs)
        ctx.progress(min(0.95, (start + len(chunk)) / max(1, len(keys))), f"本地识别行内公式 {min(start + len(chunk), len(keys))}/{len(keys)} 行")
    return out


def _models(cfg: dict, primary: str) -> list[str]:
    """参与识别的视觉模型：主视觉模型 + 设置里的“第二视觉模型”（留空或与主模型相同就只用一个）。"""
    second = (cfg.get("vision_model_2") or "").strip()
    return [primary] + ([second] if second and second != primary else [])


async def _ask(service: AIService, provider, model: str, messages: list[dict], paper_id: str) -> dict[int, str] | None:
    """一个模型对一批小图的转写 {编号: LaTeX}；这个模型临时不可用返回 None（不影响另一个模型）。密钥类错误照常上抛。"""
    try:
        res = await provider.complete(model, messages, temperature=0, max_tokens=1500)
    except LLMError as err:
        if err.code in ("auth_failed", "no_api_key", "not_configured"):
            raise ApiError(err.code, err.message) from err
        return None
    service._log_usage(TaskType.VISION, model, res.usage, messages, res.text, paper_id)
    return _parse_items(res.text)


async def decide(service: AIService, provider, arbiter_model: str, paper_id: str, png: bytes, src: str,
                 answers: list[tuple[str, str]]) -> tuple[str | None, str]:
    """把几个模型对同一张图的转写合成一个结论。answers: [(模型名, 已 tidy 的 LaTeX)]（空字符串表示没答）。
    返回 (采用的 LaTeX 或 None, 说明)。
    - 只有一个模型有可用答案：核对通过就用它（没有对照，和只用一个模型时一样）；
    - 两个都可用且一致：直接采用，这是最可靠的一类；
    - 两个都可用但不一致：不能少数服从多数（真实例子里多数把 s_f 写成了 sf），让模型对着原图逐个符号裁决；裁决不出就不采用。"""
    good = [(m, t) for m, t in answers if t and plausible(src, t)[0]]
    if not good:
        return None, "没有模型给出能与原文对上的转写"
    if len(good) == 1:
        return good[0][1], ""
    (m1, a), (m2, b) = good[0], good[1]
    if formula.tex_key(a) == formula.tex_key(b):
        return a, ""
    better, diff = await formula._arbitrate(service, provider, arbiter_model, paper_id, png, a, b)
    if better == "A":
        return a, "两个模型不一致，裁决采用了前者"
    if better == "B":
        return b, "两个模型不一致，裁决采用了后者"
    return None, "两个模型的转写不一致，也没能裁决" + (f"（差异：{diff}）" if diff else "")


def _save_rows(app: AppContext, rows: list[tuple]) -> None:
    with app.db.session() as conn:
        conn.executemany(
            "INSERT INTO inline_math_ai(paper_id, key, tex, status, model, created_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(paper_id, key) DO UPDATE SET tex=excluded.tex, status=excluded.status, model=excluded.model, created_at=excluded.created_at",
            rows,
        )


async def _recognize(app: AppContext, ctx: JobContext, paper_id: str) -> dict:
    """先用本地模型（整行图，不联网、不花钱）；本地没装、或没认出来的候选，再交给视觉模型（配好了才用）。"""
    service = AIService(app)
    provider = cfg = None
    models: list[str] = []
    try:
        provider, cfg = service.provider()
        models = _models(cfg, choose_model(TaskType.VISION, cfg).model)
    except LLMError as err:
        if not math_local.available():
            raise ApiError(err.code, err.message) from err  # 没有任何引擎可用：如实报错
    ready = bool(models)
    cache = _cache(app, paper_id)
    todo = [c for c in _candidates(app, paper_id) if _needs_work(cache.get(c["key"]), ready)]
    ok = bad = disagreed = local_ok = 0
    if math_local.available():
        # 已有解析结果的候选不能再走本地模型，否则它会绕过视觉复核；
        # 只有完全没有缓存且没有现成 TeX 的项目才用本地模型预识别。
        fresh = [c for c in todo if c["key"] not in cache and not c.get("current")]  # 本地模型没试过的
        if fresh:
            try:
                got = await asyncio.to_thread(local_pass, app, ctx, paper_id, fresh)
            except Exception as exc:  # noqa: BLE001  本地模型出任何问题都退回视觉模型，不让整个任务失败
                if exc.__class__.__name__ == "JobCancelled":
                    raise
                log.warning("本地公式识别失败，改用视觉模型：%s", exc)
                got = {}
            rows = [(paper_id, c["key"], got.get(c["key"]), "ok" if got.get(c["key"]) else "failed", LOCAL_MODEL, utcnow()) for c in fresh if c["key"] in got]
            _save_rows(app, rows)
            local_ok = sum(1 for r in rows if r[3] == "ok")
        cache = _cache(app, paper_id)
        # 本地结果只是候选，视觉模型可用时仍然要复核；只有没有视觉模型时才在下面停止。
    if not ready:
        todo = []  # 没有视觉模型：本地没认出来的保持原文字，不缓存成最终失败（以后配好视觉模型会再试一次）
    for start in range(0, len(todo), BATCH):
        ctx.check_cancelled()
        group = todo[start:start + BATCH]
        pngs = [crop_png(app, paper_id, c["page"], tuple(c["bbox"]), DPI, pad=3.0) for c in group]
        content: list[dict] = [{"type": "text", "text": f"共 {len(group)} 张图。每张图后面附有 PDF 文字层提取出的文字和当前 TeX，仅供参考，可能错乱，以图为准。"}]
        for k, (c, png) in enumerate(zip(group, pngs), 1):
            content.append({"type": "text", "text": f"图 {k}（提取出的文字：{c['src']}；当前 TeX：{c.get('current') or '无'}）"})
            content.append(image_part(png))
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]
        for m in models:
            usage_log.record_request(
                app, task_type="vision_inline_math", model=m, paper_id=paper_id, passage_ords=[], chars_sent=0,
                includes={"question": False, "selection": False, "notes": False, "supplements": False, "code": False, "images": True},
                summary=f"发送了 {len(group)} 张行内公式小截图（第 {group[0]['page']} 页起）用于转写 LaTeX；转写结果会与 PDF 文字层核对，"
                        f"{'并与另一个视觉模型的结果互相对照，' if len(models) > 1 else ''}对不上的不采用",
            )
        replies = await asyncio.gather(*(_ask(service, provider, m, messages, paper_id) for m in models))  # 几个模型并行
        if all(r is None for r in replies):
            got_any = False
        else:
            got_any = True
        rows = []
        for k, (c, png) in enumerate(zip(group, pngs), 1):
            answers = [(m, tidy(r.get(k, ""), c["src"])) for m, r in zip(models, replies) if r is not None]
            tex, why = await decide(service, provider, models[0], paper_id, png, c["src"], answers) if got_any else (None, "")
            disagreed += bool(why and "不一致" in why)
            rows.append((paper_id, c["key"], tex, "ok" if tex else "failed", "+".join(models) + INLINE_MODEL_TAG, utcnow()))
            ok += bool(tex)
            bad += not tex
        _save_rows(app, rows)
        ctx.progress(min(1.0, (start + len(group)) / max(1, len(todo))), f"已处理 {start + len(group)}/{len(todo)} 个行内公式")
    applied = _apply(app, paper_id, _candidates(app, paper_id), _cache(app, paper_id))
    return {"recognized": ok + local_ok, "local": local_ok, "rejected": bad, "applied": applied, "models": models, "disagreed": disagreed}


def handle(ctx: JobContext) -> dict:
    return ctx.run_async(_recognize(ctx.app, ctx, ctx.payload["paper_id"]))


def register(manager: JobManager) -> None:
    manager.register(JOB_TYPE, handle)
