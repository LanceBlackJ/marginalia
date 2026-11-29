import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactElement, type ReactNode } from 'react'
import { AlertCircle, Bookmark as BookmarkIcon, ChevronDown, ChevronRight, Compass, Languages, StickyNote } from 'lucide-react'
import { toast, useContextMenu, type MenuItem } from '@/components/ui'
import { Button, Dialog, EmptyState, ProgressBar, Skeleton } from '@/components/ui'
import { Lightbox } from '@/components/ui/Lightbox'
import { NotePeek } from '@/features/notes/NotePeek'
import { selectionCollapseIsFromPanel } from '@/features/reader/selectionKeep'
import { useNotePeek } from '@/features/notes/notePeekStore'
import { useNotesStore } from '@/features/notes/notesStore'
import { NOTE_MARK_PREFIX, noteMarksByPage, noteOrdMap } from '@/features/notes/noteMarks'
import { useBlobUrl } from '@/features/figures/useBlobUrl'
import { Tex } from '@/features/formula/Tex'
import { askFreeform, askQuick, explainEquation, noteSelection, translateSelection } from '@/features/reader/selectionActions'
import type { SelectionInfo } from '@/features/reader/pdf/selection'
import { useMarksStore } from '@/features/reader/marksStore'
import { useGlossaryStore } from '@/features/glossary/glossaryStore'
import { useReaderStore } from '@/features/reader/readerStore'
import { useSearchStore } from '@/features/reader/searchStore'
import { visionApi } from '@/lib/api.vision'
import type { Note } from '@/lib/types'
import { textApi, type FigureRegion, type TableAnalysisItem, type TableTranslation, type TextItem } from '@/lib/api.text'
import { isSafeInlineTex, normalizeInlineText } from './inlineMath'
import { misplacedCount, misplacedSet, numericColumns, tableToMarkdown, tableToTsv, unverifiedCount, unverifiedSet } from './tableModel'
import { useTextStore, type EquationInfo } from './textStore'
import { usePrefs } from '@/stores/prefsStore'
import { muteSync, syncMuted } from '@/features/reader/splitSync'
import { buildRegions, regionForOrd } from '@/features/reader/regions'
import { applyBold, applyItalic, applyMath, applyTerms, termRegExp, blockText, boldRanges, canonicalMathRanges, mathRanges, translatedMathRanges, stripDollarDelimiters, buildDoc, findPassageByBBox, pageAtLine, secKey, segmentsFor, stripTaggedFormat, type AnnMark, type Block, type Seg, type TextView } from './textModel'
import { buildVocab, cleanDisplay, parseCaption, parseCaptionZh, splitBulletText, splitCitations, splitTag, stripBroken, tidyTranslation, type Vocab } from './textClean'
import { FrontBlock } from './FrontBlock'
import { activeSectionOnScroll } from '@/features/reader/outlinePos'

/**
 * 元素相对阅读区顶部的位置。长文按块渲染（content-visibility:auto），远处没渲染的块里的元素，浏览器给出的位置是乱的
 * （和块外的元素前后矛盾）：这种情况改用它所在块的位置，误差只是“块内偏移”，目录高亮和跳转才不会被带偏。
 */
function topWithin(node: HTMLElement, rootTop: number): number {
  const chunk = node.closest<HTMLElement>('.pd-tchunk')
  if (chunk && typeof node.checkVisibility === 'function' && !node.checkVisibility({ contentVisibilityAuto: true })) {
    return chunk.getBoundingClientRect().top - rootTop
  }
  return node.getBoundingClientRect().top - rootTop
}
import { onCtrlWheel } from '@/features/reader/ctrlWheel'
import { FigureDataBlock } from './FigureDataBlock'
import { FigLabelMenu } from './FigLabelMenu'
import { bookmarkOnPassage, passageBookmark } from './bookmarkAt'
import { ParaInsightCard } from '@/features/paragraph/ParaInsightCard'
import { useParaStore } from '@/features/paragraph/paraStore'
import { ZoomImage } from '@/components/ZoomImage'
import { LinkAnchor, Linkified } from './Linkified'
import { splitLinks } from './links'
import { labelKey, splitFigRefs, splitPanelKey } from './figRefs'
import { splitSectionRefs } from './sectionRefs'
import { eqKey, splitEqRefs } from './eqRefs'
import { useFigViewer, type FigTarget } from './figViewerStore'
import { useTextPrefs } from './textPrefs'
import { readTextSelection } from './textSelection'
import { RefMarker, RefEntryHandlers } from './RefMarker'
import { RefLayer } from './RefLayer'
import { expandNumbers, inferAuthorYearMarkers, mergeParaRefs, splitByMarkers, splitCjkSup, splitLooseBrackets, splitSegmentsByMarkers, splitSupDigits, type ParaRefs } from './refModel'
import { tableDisplayReason, tablePrefersImage } from './tableDisplay'
import { useRefStore } from './refStore'
import './text.css'

const READ_LINE = 90 // 阅读线：块的顶部越过这条线（距容器顶部的像素）就算“读到这一页”
const CHUNK = 24 // 每 24 个块为一组，用 content-visibility 只渲染可见部分（不按页分块）
const EMPTY_MARKS: AnnMark[] = []

/** 进入视口附近后才为 true（一次性）：图片等重内容只在快要看到时才加载。 */
function useNearViewport(ref: React.RefObject<HTMLElement | null>): boolean {
  const [near, setNear] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el || near) return
    const io = new IntersectionObserver((e) => e.some((x) => x.isIntersecting) && setNear(true), { rootMargin: '900px' })
    io.observe(el)
    return () => io.disconnect()
  }, [ref, near])
  return near
}

/**
 * 这里只做链接识别。公式必须来自后端 canonical content/math 节点，不能
 * 在题注或无词表分支里再次用启发式正则猜测，否则同一段会出现两套结果。
 */
function withLinksAndMath(text: string): ReactElement {
  return <Linkified text={text} />
}

function withMath(text: string): ReactElement {
  return <Linkified text={text} />
}

/** 行内公式：点一下在页面中间放大显示（正在选中文字时不触发）。 */
function ClickTex({ tex }: { tex: string }) {
  const open = useFigViewer((s) => s.openFormula)
  return (
    <span
      className="pd-tp-imath-click"
      title="点击放大查看公式"
      onClick={() => {
        if (window.getSelection()?.toString()) return
        open(tex)
      }}
    >
      <Tex latex={tex} className="pd-tp-imath" />
    </span>
  )
}

/** 论文里存在的图、表：键 → 打开它所需的信息。按 Map 的身份缓存，不会每段文字都重算。 */
const targetCache = new WeakMap<object, Set<string>>()
function targetKeys(figs: Map<number, FigureRegion>, tables: Map<number, TableAnalysisItem>): Set<string> {
  let hit = targetCache.get(figs)
  if (hit && targetCache.get(tables) === hit) return hit
  const keys = new Set<string>()
  for (const f of figs.values()) {
    const k = f.kind === 'figure' ? labelKey(f.label) : null
    if (k) {
      keys.add(k)
      for (const panel of f.panels ?? []) keys.add(`${k}${panel.label.toLowerCase()}`)
    }
  }
  for (const t of tables.values()) {
    const k = t.kind === 'figure_data' ? null : labelKey(t.label)
    if (k) keys.add(k)
  }
  hit = keys
  targetCache.set(figs, hit)
  targetCache.set(tables, hit)
  return hit
}

/** 一段普通文字：里面的“Fig. 3”“Table 2”如果论文里真有这张图或表，就变成可点击的，点了打开它。 */
function FigText({ text, render }: { text: string; render: (t: string) => ReactNode }) {
  const figs = useTextStore((s) => s.figuresByCaption)
  const tables = useTextStore((s) => s.tablesByCaption)
  const equations = useTextStore((s) => s.equationsByOrd)
  const outline = useReaderStore((s) => s.outline)
  const keys = targetKeys(figs, tables)
  const eqs = equationTargets(equations)
  const sections = new Map<string, { page: number; title: string; id: string }>()
  for (const o of outline) {
    const m = /^\s*(\d+(?:\.\d+){0,5})\b/.exec(o.title)
    if (m && !sections.has(m[1])) sections.set(m[1], { page: o.page, title: o.title, id: o.id })
  }
  if (keys.size === 0 && eqs.size === 0 && sections.size === 0) return <>{render(text)}</>
  const pieces = keys.size > 0 ? splitFigRefs(text, (k) => keys.has(k)) : [{ text }]
  if (pieces.length === 1 && !('key' in pieces[0]) && eqs.size === 0 && sections.size === 0) return <>{render(text)}</>
  return (
    <>
      {pieces.map((p, i) =>
        'key' in p ? (
          <button
            key={i}
            type="button"
            className="pd-tp-figref"
            title="点击查看"
            onClick={() => useFigViewer.getState().open({ kind: p.key.includes('table') ? 'table' : 'fig', key: p.key })}
          >
            {p.text}
          </button>
        ) : (
          <EqText key={i} text={p.text} eqs={eqs} sections={sections} render={render} />
        )
      )}
    </>
  )
}

/** 论文里有编号的公式：规范化后的编号 → 公式（id 与它所在段落的序号）。按 Map 的身份缓存。 */
interface EqTarget {
  id: number
  ord: number
}
const eqCache = new WeakMap<object, Map<string, EqTarget>>()
function equationTargets(eqs: Map<number, { id: number; number: string | null }>): Map<string, EqTarget> {
  let hit = eqCache.get(eqs)
  if (hit) return hit
  hit = new Map()
  for (const [ord, e] of eqs) {
    const k = eqKey(e.number)
    if (k && !hit.has(k)) hit.set(k, { id: e.id, ord })
  }
  eqCache.set(eqs, hit)
  return hit
}

/** 一段普通文字里的“Eq. (3)”“constraint (5)”：论文里真有这个编号的公式就变成可点击的（看公式 / 跳到公式）。 */
function EqText({ text, eqs, sections, render }: { text: string; eqs: Map<string, EqTarget>; sections: Map<string, { page: number; title: string; id: string }>; render: (t: string) => ReactNode }) {
  if (eqs.size === 0 && sections.size === 0) return <span>{render(text)}</span>
  const pieces = splitEqRefs(text, (k) => eqs.has(k))
  if (pieces.length === 1 && !('key' in pieces[0])) return <SectionText text={text} sections={sections} render={render} />
  return (
    <>
      {pieces.map((p, i) =>
        'key' in p ? (
          <EqRefMenu key={i} target={eqs.get(p.key)!}>
            {p.text}
          </EqRefMenu>
        ) : (
          <SectionText key={i} text={p.text} sections={sections} render={render} />
        )
      )}
    </>
  )
}

function SectionText({ text, sections, render }: { text: string; sections: Map<string, { page: number; title: string; id: string }>; render: (t: string) => ReactNode }) {
  const pieces = splitSectionRefs(text, (n) => sections.has(n))
  if (pieces.length === 1 && !('number' in pieces[0])) return <span>{render(text)}</span>
  return (
    <>
      {pieces.map((p, i) =>
        'number' in p ? (
          <button
            key={i}
            type="button"
            className="pd-tp-figref"
            title="点击跳转到这一节"
            onClick={() => {
              const target = sections.get(p.number)
              if (target) useReaderStore.getState().jumpToSection(target.page, target.title, target.id)
            }}
          >
            {p.text}
          </button>
        ) : (
          <span key={i}>{render(p.text)}</span>
        )
      )}
    </>
  )
}

/** 点正文里的公式引用：直接打开这个公式（PDF 里的矢量图，放大不糊）。 */
function EqRefMenu({ target, children }: { target: EqTarget; children: ReactNode }) {
  const openEquation = useFigViewer((s) => s.openEquation)
  return (
    <button type="button" className="pd-tp-figref" title="点击查看这个公式" onClick={() => openEquation(target.id)}>
      {children}
    </button>
  )
}

/** 点了正文里的图表引用后弹出的查看器：图和表默认显示原图，识别结果作为可切换的辅助视图。 */
function FigViewer({ paperId }: { paperId: string }) {
  const target = useFigViewer((s) => s.target)
  const close = useFigViewer((s) => s.close)
  const formula = useFigViewer((s) => s.formula)
  const figs = useTextStore((s) => s.figuresByCaption)
  const tables = useTextStore((s) => s.tablesByCaption)
  const fig = target?.kind === 'fig'
    ? ([...figs.values()].find((f) => f.kind === 'figure' && labelKey(f.label) === splitPanelKey(target.key).base) ?? null)
    : null
  const panel = fig && target?.kind === 'fig' ? fig.panels?.find((p) => p.label.toLowerCase() === splitPanelKey(target.key).panel) : undefined
  const table = target?.kind === 'table' ? ([...tables.values()].find((t) => t.kind !== 'figure_data' && labelKey(t.label) === target.key) ?? null) : null
  const equationId = useFigViewer((s) => s.equationId)
  const eqImg = useBlobUrl(equationId === null ? null : () => textApi.equationVector(paperId, equationId), [paperId, equationId])
  const asImage = fig !== null || (table !== null && table.status !== 'ready')
  const img = useBlobUrl(
    !target ? null : fig ? () => textApi.regionVector(paperId, fig.page, panel?.bbox ?? fig.bbox, 220) : table && table.status !== 'ready' ? () => textApi.tableVector(paperId, table.caption_ord, 200) : null,
    [paperId, target?.key]
  )
  return (
    <>
      {formula && (
        <Dialog open onClose={close} title="公式" width={760}>
          <div style={{ overflowX: 'auto', fontSize: '1.5em', padding: '16px 0', textAlign: 'center' }}>
            <Tex latex={formula} display />
          </div>
        </Dialog>
      )}
      <Lightbox open={Boolean(target) && asImage} onClose={close} src={img.url} alt={`${fig?.label ?? table?.label ?? ''}${panel ? ` (${panel.label})` : ''}`} />
      <Lightbox open={equationId !== null} onClose={close} src={eqImg.url} alt="公式" />
      {table && table.status === 'ready' && (
        <Dialog open onClose={close} title={table.label} width={980}>
          <TableBlock paperId={paperId} t={table} running={false} runError={null} onRetry={() => undefined} />
        </Dialog>
      )}
    </>
  )
}

/** 普通文字片段：整理排版时把粘在词尾的引用数字渲染成上标，并把简单的行内数学渲染出来。 */
function plainPieces(text: string, vocab: Vocab | null, key: number, refs: ParaRefs | null = null): ReactElement {
  if (!vocab) {
    // “显示原始提取文字”也不能失去正文里的图/表、章节和公式引用链接。
    // 以前 raw 分支直接绕过 FigText/EqText，所以英文原文没有链接而译文有。
    const marked = refs && refs.text.length > 0 ? splitByMarkers(text, refs.text) : [{ text, refs: undefined as number[] | undefined }]
    return (
      <span key={key}>
        {marked.map((p, i) =>
          p.refs ? (
            <RefMarker key={i} refs={p.refs}>{p.text}</RefMarker>
          ) : (
            <FigText key={i} text={p.text} render={(t) => {
              return [withLinksAndMath(t)]
            }} />
          )
        )}
      </span>
    )
  }
  // 先按后端确认过的“按文字定位”的引用标记（[12]、refs 3、作者-年份）切开，其余再做上标与行内数学
  const exact = refs && refs.text.length > 0 ? splitByMarkers(text, refs.text) : [{ text, refs: undefined as number[] | undefined }]
  const loose = refs?.loose
  const parts = loose ? exact.flatMap((p) => (p.refs ? [p] : splitLooseBrackets(p.text, loose))) : exact
  // 链接要在引用角标和行内数学之前切出来：网址、DOI 里的数字不能被当成角标拆开
  const citePieces = (txt: string): ReactElement[] =>
    splitCitations(txt, vocab).map((p, i) => {
      if (!p.sup) {
        // 译文：贴在汉字后面的数字角标，也要和原文一样是上标、可点开
        const zh = refs?.zh ? splitCjkSup(p.text, refs.sup) : null
        if (zh && zh.some((z) => z.refs)) {
          return (
            <span key={i}>
              {zh.map((z, j) =>
                z.refs ? (
                  <sup key={j} className="pd-tp-cite">
                    <RefMarker refs={z.refs}>{z.text}</RefMarker>
                  </sup>
                ) : (
                  <span key={j}>
                    <FigText text={z.text} render={withMath} />
                  </span>
                )
              )}
            </span>
          )
        }
        return <span key={i}><FigText text={p.text} render={withMath} /></span>
      }
      const sup = refs && refs.sup.size > 0 ? splitSupDigits(p.text, refs.sup) : []
      return (
        <sup key={i} className="pd-tp-cite">
          {sup.some((s) => s.refs)
            ? sup.map((s, j) =>
                s.refs ? (
                  <RefMarker key={j} refs={s.refs}>
                    {s.text}
                  </RefMarker>
                ) : (
                  <span key={j}>{s.text}</span>
                )
              )
            : p.text}
        </sup>
      )
    })
  return (
    <span key={key}>
      {parts.map((part, pi) =>
        part.refs ? (
          <RefMarker key={pi} refs={part.refs}>
            {part.text}
          </RefMarker>
        ) : (
          <span key={pi}>
            {splitLinks(part.text).map((lp, li) =>
              'href' in lp ? (
                <LinkAnchor key={li} href={lp.href}>
                  {lp.text}
                </LinkAnchor>
              ) : (
                <span key={li}>{citePieces(lp.text)}</span>
              )
            )}
          </span>
        )
      )}
    </span>
  )
}

function renderStyledSeg(s: Seg, key: string | number, el: ReactElement): ReactElement {
  const styled = s.italic ? (
    <em key={key} className="pd-tp-i">
      {el}
    </em>
  ) : (
    el
  )
  return s.bold ? (
    <strong key={key} className="pd-tp-b">
      {styled}
    </strong>
  ) : (
    styled
  )
}

function renderSegs(segs: Seg[], vocab: Vocab | null, refs: ParaRefs | null = null): ReactElement[] {
  // 引用必须先在整段文字上定位，再映射回格式化片段。若先逐片段调用
  // plainPieces，一组作者-年份引用可能被加粗、公式、搜索命中或术语切成两段，
  // 任何一段都不再包含完整的“(A et al., 2023; B et al., 2024)”而无法点击。
  if (refs && refs.text.length > 0 && segs.length > 1) {
    const marked = splitSegmentsByMarkers(segs, refs.text)
    if (marked) {
      const out: ReactElement[] = []
      for (let i = 0; i < marked.length; i++) {
        const piece = marked[i]
        const part: Seg = { ...piece.segment, text: piece.text }
        const inner = renderSeg(part, i, vocab, null)
        const el = piece.refs ? <RefMarker refs={piece.refs}>{inner}</RefMarker> : inner
        out.push(renderStyledSeg(part, i, el))
      }
      return out
    }
  }
  return segs.map((s, i) => renderStyledSeg(s, i, renderSeg(s, i, vocab, refs)))
}

function renderSeg(s: Seg, i: number, vocab: Vocab | null, refs: ParaRefs | null): ReactElement {
  if (s.tex && isSafeInlineTex(s.tex)) {
    // 行内公式与相邻中文/英文之间留一个真实空格（不只是 CSS margin），
    // 保证译文里公式前后有清晰间隔，不依赖浏览器内联块 margin 的表现。
    return (
      <span key={i}>
        {' '}
        <ClickTex tex={s.tex} />
        {' '}
      </span>
    )
  }
  // Do not run a second, heuristic formula recognizer here. The backend's
  // canonical content is the authority; speculative splitting at render time
  // was the source of raw/partial TeX and source/translation mismatches.
  if (s.term) {
    const term = s.term
    const g = useGlossaryStore.getState().terms.find((t) => t.term === term)
    return (
      <span
        key={i}
        className="pd-tp-term"
        data-term={term}
        title={g ? `${g.zh ? `${g.zh} · ` : ''}${g.plain}（点开看详细解释）` : '术语表里的词'}
        onClick={() => {
          useGlossaryStore.getState().setFocus(term)
          useReaderStore.getState().setRight(true, 'glossary')
        }}
      >
        {s.text}
      </span>
    )
  }
  if (s.annId === 'sel:keep') {
    return (
      <span key={i} className="pd-tp-selkeep">
        {s.text}
      </span>
    )
  }
  if (s.annId?.startsWith(NOTE_MARK_PREFIX)) {
    return (
      <span key={i} className="pd-tp-notemark" data-note={s.annId.slice(NOTE_MARK_PREFIX.length)} title="点开看这条笔记">
        {s.text}
      </span>
    )
  }
  if (s.annId) {
    return (
      <span key={i} className="pd-tp-ann" data-ann={s.annId} style={{ background: `var(--hl-${s.color ?? 'yellow'})` }}>
        {s.text}
      </span>
    )
  }
  if (s.mark) {
    return (
      <mark key={i} className="pd-tp-hit">
        {s.text}
      </mark>
    )
  }
  return plainPieces(s.text, vocab, i, refs)
}

const CAPTION_LABEL_ZH = (label: string): string => label.replace(/^(?:Extended Data |Supplementary |Supp\. )?(?:Figure|Fig\.)\s*/i, '图 ').replace(/^(?:Table|Tab\.)\s*/i, '表 ')

interface FormulaProps {
  item: TextItem
  eq: EquationInfo | undefined
  paperId: string
  running: boolean
  runError: string | null
}

/**
 * 公式块：识别好的 LaTeX 用 KaTeX 渲染（居中，编号靠右）；识别中显示“正在识别公式…”，
 * 失败写明原因并可重试，只有失败或用户要对照时才显示截图。
 */
function FormulaBlock({ item, eq, paperId, running, runError }: FormulaProps) {
  const ref = useRef<HTMLDivElement>(null)
  const near = useNearViewport(ref)
  const refreshEquations = useTextStore((s) => s.refreshEquations)
  const startEquations = useTextStore((s) => s.startEquations)
  // 通过质量闸门的 LaTeX 默认直接渲染；原始 PDF 矢量公式仍保留为对照入口。
  const [showImg, setShowImg] = useState(false)
  const [retrying, setRetrying] = useState(false)
  // review 只是候选结果，不能直接排版；原图是不会伪造内容的兜底。
  const hasTex = !!eq?.latex && (eq.status === 'ok' || eq.status === 'review')
  const { tex, tag } = splitTag(eq?.latex ?? '')
  const shownNumber = eq?.number ?? tag
  const visuallyChecked = eq?.model?.endsWith('|formula-v2') === true
  const usableTex = hasTex && visuallyChecked && eq?.status === 'ok' && eq?.confidence === 'high' && (eq.warnings.length ?? 0) === 0 && tex.trim().length > 2 && !/^\\tag\s*\{[^}]*\}$/.test(tex.trim())
  const suspicious = hasTex && (!usableTex || eq?.status === 'review')
  const failed = !!eq && !hasTex && eq.status === 'failed'
  const showTex = !!usableTex && !showImg
  const wantImg = !!eq && !showTex
  const { url } = useBlobUrl(wantImg && near && eq ? () => textApi.equationVector(paperId, eq.id) : null, [paperId, eq?.id, wantImg, near])

  const explain = (): void => {
    if (!eq) return
    explainEquation({ text: item.text, page: item.page, rects: [], clientRect: { left: 0, top: 0, right: 0, bottom: 0 }, ord: item.ord, fromText: true }, eq.id)
  }
  const retry = async (): Promise<void> => {
    if (!eq) return
    setRetrying(true)
    try {
      await visionApi.transcribe(paperId, eq.id, true)
    } catch {
      /* 失败原因由随后的状态刷新显示 */
    } finally {
      await refreshEquations()
      setRetrying(false)
    }
  }

  if (!eq) {
    return (
      <div className="pd-tp-formula" ref={ref}>
        <code className="pd-tp-mono">{stripBroken(item.text)}</code>
      </div>
    )
  }
  return (
    <div className="pd-tp-formula" ref={ref}>
      {showTex ? (
        <div className="pd-tp-eqrow">
          <div className="pd-tp-eqmath">
            <Tex latex={tex} display />
          </div>
          {shownNumber && <span className="pd-tp-eqno">({shownNumber})</span>}
        </div>
      ) : usableTex ? (
        // 默认保留 PDF 的原始矢量公式作为可核对证据；它已经有可靠 LaTeX，不能再显示“等待识别”。
        <div className="pd-tp-eqwait pd-tp-eqverified-image">
          {url && <ZoomImage src={url} alt={`公式${eq.number ? ` (${eq.number})` : ''}`} className="pd-tp-eqimg pd-tp-eqimg--aligned" />}
        </div>
      ) : (
        <div className="pd-tp-eqwait">
          {suspicious ? (
            <p className="pd-tp-note">公式识别结果需要人工复核，已显示原始矢量公式作为准确对照。</p>
          ) : failed ? (
            <p className="pd-tp-note">
              公式识别失败：{eq.error ?? '模型没有返回可用的结果'}。
              <button type="button" className="pd-tp-link" disabled={retrying} onClick={() => void retry()}>
                {retrying ? '重试中…' : '重试'}
              </button>
            </p>
          ) : running ? (
            <p className="pd-tp-note">正在识别公式…</p>
          ) : runError ? (
            <p className="pd-tp-note">
              公式还没有识别：{runError}
              <button type="button" className="pd-tp-link" onClick={() => void startEquations(true)}>
                重试识别
              </button>
            </p>
          ) : (
            <p className="pd-tp-note">公式识别尚未完成，当前显示原始矢量公式作为准确对照。</p>
          )}
          {url && <ZoomImage src={url} alt={`公式${eq.number ? ` (${eq.number})` : ''}`} className="pd-tp-eqimg pd-tp-eqimg--aligned" />}
        </div>
      )}
      <div className="pd-tp-formula-tools">
        {usableTex && (
          <button type="button" className="pd-tp-link" onClick={() => setShowImg((v) => !v)}>
            {showImg ? '显示已校验的识别公式' : '显示原始矢量公式'}
          </button>
        )}
        <button type="button" className="pd-tp-link" onClick={explain}>
          解释公式
        </button>
      </div>
    </div>
  )
}

/**
 * 图：默认就内联显示在图注上方（整张图，子图已按图注合并），快要滚到时才加载；点击放大，Esc 或点空白处关闭。
 * 截图是本地从 PDF 渲染的，不调用模型。
 */
function FigureInline({ fig, paperId }: { fig: FigureRegion; paperId: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const near = useNearViewport(ref)
  const { url, error, type } = useBlobUrl(near ? () => textApi.regionVector(paperId, fig.page, fig.bbox, 130) : null, [paperId, fig.id, near])
  const vector = type.includes('svg') // 矢量图放大不会糊，不用再去取更清晰的版本
  const alt = fig.label ?? '图'
  return (
    <div className="pd-tp-fig" ref={ref}>
      {url ? (
        <ZoomImage
          src={url}
          alt={alt}
          className="pd-tp-figimg"
          loading="lazy"
          large={vector ? undefined : { key: `${paperId}:${fig.id}`, load: () => textApi.regionImage(paperId, fig.page, fig.bbox, 220) }}
        />
      ) : error ? (
        <p className="pd-tp-note">{alt} 的图片渲染失败。</p>
      ) : (
        <div className="pd-tp-figph" aria-hidden="true" />
      )}
    </div>
  )
}

/** 表格单元格：译文模式显示中文（没有译文的格子显示原文）；对照模式原文在上、中文在下。 */
// 表格单元格里的上标：^{3}、^{24}、^{1,2}。是参考文献编号的话渲染成可点开的引用，不是的（d^{2}）就是普通上标
const CELL_SUP = /\^\{?\s*(\d{1,3}(?:\s*[,，–-]\s*\d{1,3})*)\s*\}?/g
function CellRich({ text }: { text: string }) {
  const valid = useRefStore((s) => s.valid)
  if (!text.includes('^')) return <span className="pd-fd-cell-text">{text}</span>
  const out: ReactElement[] = []
  let cursor = 0
  let k = 0
  for (const m of text.matchAll(CELL_SUP)) {
    const at = m.index ?? 0
    if (at > cursor) out.push(<span key={k++}>{text.slice(cursor, at)}</span>)
    const nums = expandNumbers(m[1].replace(/，/g, ',')).filter((n) => valid.has(n))
    out.push(
      <sup key={k++} className="pd-tp-cite">
        {nums.length > 0 ? <RefMarker refs={nums}>{m[1]}</RefMarker> : m[1]}
      </sup>
    )
    cursor = at + m[0].length
  }
  if (cursor < text.length) out.push(<span key={k++}>{text.slice(cursor)}</span>)
  return <span className="pd-fd-cell-text">{out}</span>
}

function CellText({ v, zh, view }: { v: string; zh: string | null; view: TextView }) {
  const same = !!zh && zh.replace(/\s+/g, '').toLowerCase() === v.replace(/\s+/g, '').toLowerCase() // 数字、人名、模型名：译文和原文一样，不再重复显示一遍
  if (!zh || same || view === 'text') return <CellRich text={v} />
  if (view === 'target') return <span className="pd-fd-cell-text" title={`原文：${v}`}>{zh}</span>
  return (
    <>
      <CellRich text={v} />
      <span className="pd-tp-celltr pd-fd-cell-text">{zh}</span>
    </>
  )
}

interface TableBlockProps {
  paperId: string
  t: TableAnalysisItem
  /** 整批表格识别任务正在进行 */
  running: boolean
  /** 任务整体失败的原因（没有 API Key、没配置视觉模型…） */
  runError: string | null
  onRetry: () => void
  /** 文字视图的当前模式：译文/对照时表格里的文字也显示中文 */
  view?: TextView
  /** 这张表已翻译的单元格（没翻译的格子是 null，显示原文） */
  tr?: TableTranslation
}

/**
 * 表格：识别好的在表题处渲染成真正的表格（表头加粗黑线、数值列右对齐、可横向滚动、可复制为 TSV / Markdown）；
 * 与 PDF 文字层核对不上的单元格用虚线下划线标出；识别中显示“正在识别表格…”，失败写明原因并可重试；
 * “对照原图”折叠项显示表格区域的截图。识别结果由视觉模型转录，不能当作原文。
 */
function TableBlock({ paperId, t, running, runError, onRetry, view = 'text', tr }: TableBlockProps) {
  const defaultImage = tablePrefersImage(t)
  const [showImg, setShowImg] = useState(defaultImage)
  const tableWrap = useRef<HTMLDivElement>(null)
  useEffect(() => setShowImg(defaultImage), [defaultImage, t.caption_ord])
  const data = t.status === 'ready' ? t.data : null
  const imageVisible = showImg || !data
  const { url } = useBlobUrl(imageVisible ? () => textApi.tableVector(paperId, t.caption_ord) : null, [paperId, t.caption_ord, imageVisible])
  const tableLayoutKey = useMemo(
    () => JSON.stringify({ columns: data?.columns ?? [], head: data?.head ?? null, rowCount: data?.rows.length ?? 0 }),
    [data]
  )
  // 识别结果回来后，表格宽度可能变化；不能沿用旧 DOM 的横向滚动位置，否则会从中间列开始显示，造成“第一行缺列”的错觉。
  useLayoutEffect(() => {
    if (!showImg && tableWrap.current) tableWrap.current.scrollLeft = 0
  }, [showImg, t.caption_ord, tableLayoutKey])
  const bodyOrds = t.body_ords.join(' ')
  const copy = async (kind: 'tsv' | 'md'): Promise<void> => {
    if (!data) return
    try {
      await navigator.clipboard.writeText(kind === 'tsv' ? tableToTsv(data) : tableToMarkdown(data))
      toast.success(kind === 'tsv' ? '已复制，可粘贴进 Excel' : '已复制为 Markdown 表格')
    } catch {
      toast.error('复制失败', '没有剪贴板权限')
    }
  }
  const num = useMemo(() => (data ? numericColumns(data) : []), [data])
  // 正文里合并的单元格：origin 是左上角那格（带 rowSpan / colSpan），covered 是被它占着、不用再画的位置
  const { spanOrigin, coveredCells } = useMemo(() => {
    const origin = new Map<string, [number, number]>()
    const covered = new Set<string>()
    for (const [r, c, rs, cs] of data?.spans ?? []) {
      origin.set(`${r},${c}`, [rs, cs])
      for (let dr = 0; dr < rs; dr++) for (let dc = 0; dc < cs; dc++) if (dr || dc) covered.add(`${r + dr},${c + dc}`)
    }
    return { spanOrigin: origin, coveredCells: covered }
  }, [data])
  const bad = useMemo(() => (data ? unverifiedSet(data) : new Set<string>()), [data])
  const mis = useMemo(() => (data ? misplacedSet(data) : new Set<string>()), [data])
  const nBad = data ? unverifiedCount(data) : 0
  const nMis = data ? misplacedCount(data) : 0

  if (!data) {
    const active = t.status === 'pending' || t.status === 'running' || (running && t.status === 'none')
    return (
      <div className="pd-tp-table pd-tp-table--image" data-ords={bodyOrds}>
        {url ? <ZoomImage src={url} alt={`${t.label} 原图`} className="pd-tp-table-image" /> : <Skeleton height={120} />}
        {active ? (
          <p className="pd-tp-note">正在识别表格，当前先显示原图，避免错误识别覆盖原文。</p>
        ) : t.status === 'failed' ? (
          <p className="pd-tp-note">
            表格识别失败，当前显示原图：{t.error ?? '模型没有返回可用的结果'}。
            <button type="button" className="pd-tp-link" onClick={onRetry}>
              重试
            </button>
          </p>
        ) : runError ? (
          <p className="pd-tp-note">
            表格暂时没有结构化结果，当前显示原图：{runError}
            <button type="button" className="pd-tp-link" onClick={onRetry}>
              重试识别
            </button>
          </p>
        ) : (
          <p className="pd-tp-note">等待识别表格，当前显示原图…</p>
        )}
      </div>
    )
  }
  return (
    <div className="pd-tp-table" data-ords={bodyOrds}>
      {showImg ? (
        <div className="pd-tp-table-image-wrap">
          {url ? <ZoomImage src={url} alt={`${t.label} 原图`} className="pd-tp-table-image" /> : <Skeleton height={120} />}
          <p className="pd-tp-note">{tableDisplayReason(t)}。可切换到识别结果进行复制或检索。</p>
        </div>
      ) : (
        <div ref={tableWrap} className="pd-fd-wrap" tabIndex={0} aria-label={`${t.label} 表格`}>
        <table>
          <thead>
            {data.head && data.head.length > 0 ? (
              data.head.map((hr, hi) => (
                <tr key={hi}>
                  {hr.map((c, ci) =>
                    c === null ? null : (
                      <th key={ci} scope={c.cs > 1 ? 'colgroup' : 'col'} rowSpan={c.rs > 1 ? c.rs : undefined} colSpan={c.cs > 1 ? c.cs : undefined} className={num[ci] ? 'pd-num' : undefined}>
                        <CellRich text={c.t} />
                      </th>
                    )
                  )}
                </tr>
              ))
            ) : (
              <tr>
                {data.columns.map((c, ci) => (
                  <th key={ci} scope="col" className={num[ci] ? 'pd-num' : undefined}>
                    <CellText v={c} zh={tr?.columns[ci] ?? null} view={view} />
                  </th>
                ))}
              </tr>
            )}
          </thead>
          <tbody>
            {data.rows.map((r, ri) => (
              <tr key={ri}>
                {data.columns.map((_c, ci) => {
                  if (coveredCells.has(`${ri},${ci}`)) return null // 被合并单元格占着的位置
                  const span = spanOrigin.get(`${ri},${ci}`)
                  const v = r[ci] ?? ''
                  const flagged = bad.has(`${ri},${ci}`)
                  const misplaced = mis.has(`${ri},${ci}`)
                  return (
                    <td key={ci} className={num[ci] ? 'pd-num' : undefined} rowSpan={span && span[0] > 1 ? span[0] : undefined} colSpan={span && span[1] > 1 ? span[1] : undefined}>
                      {misplaced ? (
                        <span className="pd-tp-mis" title="位置存疑：这个值在 PDF 文字层里出现过，但不在这一行/列的位置，可能填错了格子，请对照原图">
                          {v}
                        </span>
                      ) : flagged ? (
                        <span className="pd-tp-unv" title="这个单元格没能与 PDF 文字层核对，可能识别有误，请对照原图">
                          {v}
                        </span>
                      ) : (
                        <CellText v={v} zh={tr?.rows[ri]?.[ci] ?? null} view={view} />
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
      {!showImg && data.notes && <p className="pd-tp-note">注：{data.notes}</p>}
      <div className="pd-fd-actions">
        {showImg ? <span>原图主视图，结构化识别结果仅供参考</span> : <span>
            {t.source === 'mineru'
              ? 'MinerU 表格结构（含合并单元格）'
              : t.source === 'text'
              ? '按文字层建表'
              : t.source === 'layout'
                ? `按文字层坐标还原${data.layout && data.layout.confidence < 0.9 ? `，可信度 ${Math.round(data.layout.confidence * 100)}%，可能有误，请对照原图` : ''}`
                : '视觉模型转录'}
            {nBad > 0 ? ` · ${nBad} 个单元格未能与文字层核对，已用虚线标出` : nMis === 0 && data.verified_ratio !== null ? ' · 已与文字层核对' : ''}
          </span>}
        {!showImg && <>
          <button type="button" className="pd-fd-act" onClick={() => void copy('tsv')}>
            复制为 TSV
          </button>
          <button type="button" className="pd-fd-act" onClick={() => void copy('md')}>
            复制为 Markdown
          </button>
        </>}
        <button type="button" className="pd-fd-act" onClick={() => setShowImg((v) => !v)} aria-expanded={showImg}>
          {showImg ? '查看识别结果' : '查看原图'}
        </button>
      </div>
      {!showImg && nMis > 0 && (
        <p className="pd-tp-note pd-tp-note--mis" role="status">
          {nMis} 个单元格位置存疑，已用点状下划线加问号标出，请对照原图。
        </p>
      )}
      {!showImg && (() => {
        // “N 个单元格位置存疑”界面上已经单独写了一句，后端告警里的同一条不再重复
        const rest = data.warnings.filter((w) => !/个单元格位置存疑/.test(w))
        return rest.length > 0 ? <p className="pd-tp-note">{rest.join(' ')}</p> : null
      })()}
    </div>
  )
}

interface PassageProps {
  parts: TextItem[]
  view: TextView
  tr: string | undefined
  marks: AnnMark[]
  query: string
  hit: 'none' | 'hit' | 'active'
  flash: number | null
  eq: EquationInfo | undefined
  fig: FigureRegion | undefined
  paperId: string
  /** 整理排版用的词表；显示原始文字时为 null */
  vocab: Vocab | null
  /** 术语表里第一次出现在这一段里的词：正文里标上虚线下划线 */
  glossTerms?: string[]
  /** 这个块是某一页的第一个块：边距页码（页码开关打开时才显示） */
  pageNo: number | null
  eqRunning: boolean
  eqError: string | null
  /** 这个段落是某个表格的表题：识别结果（有的话）渲染在表题下面 */
  table: TableAnalysisItem | undefined
  tblRunning: boolean
  tblError: string | null
  onRetryTables: () => void
  /** 这个表格已翻译的单元格 */
  tableTr?: TableTranslation
  /** 这个段落上的笔记：段落下面贴便签角标（原文、译文都有），原文里引用的文字另外标出来 */
  notes?: Note[]
  /** 这一段上有书签（右键添加的）：左边留一个书签标记 */
  bookmarked?: boolean
  /** 正在“重新翻译这一段” */
  retranslating: boolean
  onRetranslate: (ords: number[]) => void
}

// 这类文字位于摘要之后、正文之前：它们不是作者信息，但在 target/both 视图中
// 仍应和普通段落一样显示可用译文。解析器会把它们保留为 kind=front，以免
// 被 FrontBlock 误当成作者/单位；这里仅按内容标记它们的阅读行为。
const POST_ABSTRACT_META_RE = /^\s*(?:keywords?|key\s*words?|index terms|关键词|royal college of anaesthetists\s+cpd\s+matrix|cpd\s+matrix)\b/i
const POST_ABSTRACT_CONTINUATION_RE = /^\s*(?:[A-Z]?\d{1,3}|\d{1,3}[A-Z]\d{1,3})\s*$/
const isPostAbstractMeta = (item: TextItem): boolean =>
  item.kind === 'front' && (POST_ABSTRACT_META_RE.test(item.text) || POST_ABSTRACT_CONTINUATION_RE.test(item.text))

const PassageView = memo(function PassageView({ parts, view, tr, marks, query, hit, flash, eq, fig, paperId, vocab, glossTerms, pageNo, eqRunning, eqError, table, tblRunning, tblError, onRetryTables, tableTr, notes, bookmarked, retranslating, onRetranslate }: PassageProps) {
  const item = parts[0]
  const paraRefsMap = useRefStore((s) => s.paraRefs)
  const paraRefs = useMemo(
    () => mergeParaRefs(parts.map((p) => p.ord), paraRefsMap, parts.map((p) => p.text.length)),
    [parts, paraRefsMap]
  )
  const refItems = useRefStore((s) => s.refs)
  // 译文里的方括号编号常被改写（破折号、全角括号…），后端按原文记的标记文字对不上：译文再按“编号确实存在”认一遍
  const validRefs = useRefStore((s) => s.valid)
  const isCaption = item.kind === 'caption' || !!table
  // 这一段怎么读：选中它（或点左边的小按钮）后，在它下面显示；正文段落才有
  const paraOrd = useParaStore((s) => s.ord)
  const paraOn = paraOrd !== null && parts.some((p) => p.ord === paraOrd)
  const canRole = item.kind === 'paragraph' && item.text.trim().length >= 60
  const postAbstractMeta = isPostAbstractMeta(item)
  const translatable = item.kind === 'paragraph' || item.kind === 'aside' || item.kind === 'footnote' || item.kind === 'caption' || postAbstractMeta
  const showOrig = !translatable || view !== 'target' || tr === undefined
  const showTr = translatable && view !== 'text' && tr !== undefined
  const plain = marks.length === 0 && !query
  const raw = blockText(parts)
  const text = normalizeInlineText(vocab ? cleanDisplay(raw) : raw)
  const refs = useMemo(() => {
    const inferred = inferAuthorYearMarkers(text, refItems)
    if (!paraRefs && inferred.length === 0) return null
    if (!paraRefs) return { sup: new Set<number>(), text: inferred, loose: undefined, zh: false }
    if (inferred.length === 0) return paraRefs
    const existing = new Set(paraRefs.text.map((m) => `${m.start}:${m.end}:${m.text}`))
    return { ...paraRefs, text: [...paraRefs.text, ...inferred.filter((m) => !existing.has(`${m.start}:${m.end}:${m.text}`))] }
  }, [paraRefs, refItems, text])
  const trRefs = useMemo<ParaRefs | null>(() => ({ sup: refs?.sup ?? new Set<number>(), text: refs?.text ?? [], loose: validRefs.size > 0 ? validRefs : undefined, zh: true }), [refs, validRefs])
  const cap = vocab && isCaption && plain ? parseCaption(text) : null
  // 图注开头的“图 3 / 表 2”可点：查看，或让 AI 解析（只有论文里真有对应的图/表时）
  const capKey = labelKey(fig?.kind === 'figure' ? fig.label : table && table.kind !== 'figure_data' ? table.label : null)
  const capTarget: FigTarget | null = cap?.label && capKey ? { kind: fig?.kind === 'figure' ? 'fig' : 'table', key: capKey } : null
  const bold = useMemo(() => boldRanges(text, parts.flatMap((p) => p.bold ?? [])), [text, parts])
  const ital = useMemo(() => boldRanges(text, parts.flatMap((p) => p.italic ?? [])), [text, parts])
  const trustedMathRuns = useMemo(
    () => parts.length === 1 && parts[0].content
      ? parts[0].content.filter((node) => node.kind === 'math' && node.status === 'verified' && node.tex).map((node) => ({ src: node.text, tex: node.tex! }))
      : parts.flatMap((p) => p.math ?? []),
    [parts]
  )
  const maths = useMemo(() => {
    if (parts.length === 1 && parts[0].content) return canonicalMathRanges(text, parts[0].content)
    return mathRanges(text, trustedMathRuns)
  }, [text, parts, trustedMathRuns])
  // 源文视图也只对落在真实公式区间内的斜体保留斜体样式；PDF 里的普通
  // 斜体强调词（如 "(1) Generality" 的 "Generality"）不应看起来像公式。
  const italFiltered = useMemo(
    () => maths.length === 0 ? [] : ital.filter(([a, b]) => maths.some(([ma, mb]) => a < mb && b > ma)),
    [ital, maths]
  )
  const cls = [
    'pd-tp',
    isCaption ? 'pd-tp--caption' : '',
    item.kind === 'table' ? 'pd-tp--table' : '',
    item.kind === 'figure_text' ? 'pd-tp--figtext' : '',
    item.kind === 'aside' ? 'pd-tp--aside' : '',
    item.kind === 'footnote' ? 'pd-tp--footnote' : '',
    view === 'target' && translatable && tr === undefined ? 'pd-tp--untranslated' : '',
    view === 'both' && showTr ? 'pd-tp--pair' : ''
  ]
    .filter(Boolean)
    .join(' ')
  const trTagged = tr === undefined ? null : stripTaggedFormat(normalizeInlineText(tidyTranslation(stripBroken(tr))))
  // 译文里偶尔残留行内公式的 $…$ 定界符（翻译模型把公式连同定界符写回）。
  // 剥掉已被识别公式的定界符，避免译文显示多余 $、复制叠成 $$…$$。
  const trText = trTagged
    ? stripDollarDelimiters(trTagged.text, (trustedMathRuns ?? []).map((r) => r.src))
    : undefined
  const lineClass = text.includes('\n') ? ' pd-tp-p--lines' : ''
  const trLineClass = trText?.includes('\n') ? ' pd-tp-p--lines' : ''
  // 中文段落不做浏览器的字间拉伸；否则组合参考文献换行时会出现
  // 很大的空白。英文仍保持按词两端对齐。
  const cjkClass = /[\u3400-\u9fff]/u.test(text) ? ' pd-tp-p--cjk' : ''
  const trCjkClass = trText && /[\u3400-\u9fff]/u.test(trText) ? ' pd-tp-p--cjk' : ''
  // 译文和原文一样渲染：行内公式、原文加粗里保留下来的词、引用角标的悬浮卡片、链接和搜索命中；图注拆成“编号 + 加粗标题句”。
  const trCap = trText !== undefined && vocab && isCaption ? parseCaptionZh(trText) : null
  const trMaths = trText === undefined ? [] : translatedMathRanges(text, trText, trustedMathRuns)
  // PDF 里的斜体既可能是真公式（要渲染成公式样式），也可能是普通强调词
  // （如 self-generated / self-consistency这类被排成斜体的普通中文短语）。
  // 译文视图里只对落在真实公式区间内的斜体保留斜体样式，其余普通强调一律
  // 按正文显示，避免“非公式却像公式”被误读（用户反馈的 (1)/(2) 标序号处）。
  const intersectWithMath = (ranges: Array<[number, number]>): Array<[number, number]> =>
    ranges.filter(([a, b]) => trMaths.some(([ma, mb]) => a < mb && b > ma))
  const trBold = trTagged ? [...trTagged.bold, ...boldRanges(trText ?? '', parts.flatMap((p) => p.bold ?? []))] : []
  const trItalic = (!trTagged || trText === undefined)
    ? []
    : [...intersectWithMath(trTagged.italic), ...intersectWithMath(boldRanges(trText, parts.flatMap((p) => p.italic ?? [])))]
  const renderApprovedText = (value: string, translated = false): ReactNode => {
    const ranges = translated ? translatedMathRanges(text, value, trustedMathRuns) : mathRanges(value, trustedMathRuns)
    return renderSegs(applyMath(segmentsFor(value, [], ''), ranges), vocab, translated ? trRefs : refs)
  }
  const bulletPieces = useMemo(() => splitBulletText(text), [text])
  const trBulletPieces = useMemo(() => (trText === undefined ? [] : splitBulletText(trText)), [trText])
  // 旧缓存可能仍把列表项合在正文段落里。仅在没有区间标记、引用或公式
  // 时做显示层拆分；有这些范围数据时保留原段，避免把全段坐标误套到局部项目上。
  const splitSourceBullets = bulletPieces.length > 1 && plain && bold.length === 0 && ital.length === 0 && maths.length === 0 && !refs?.text.length && !cap
  const splitTrBullets = trBulletPieces.length > 1 && !query && trBold.length === 0 && trItalic.length === 0 && trMaths.length === 0 && !trRefs?.text.length && !trCap
  const sourceBulletSegs = useMemo(
    () => bulletPieces.map((piece) => applyTerms(segmentsFor(piece, [], ''), glossTerms ?? [])),
    [bulletPieces, glossTerms]
  )
  const trBulletSegs = useMemo(() => trBulletPieces.map((piece) => segmentsFor(piece, [], '')), [trBulletPieces])
  const trSegs = useMemo(
    () => (trText === undefined ? [] : applyMath(applyItalic(applyBold(segmentsFor(trText, [], query), trBold), trItalic), trMaths)),
    [trText, query, trBold, trItalic, trMaths]
  )
  const trClass = view === 'both' ? 'pd-tp-p pd-tp-trans pd-tp-tr' : 'pd-tp-p pd-tp-trans'
  return (
    <div
      className={cls}
      data-ord={item.ord}
      data-ords={parts.length > 1 ? parts.map((p) => p.ord).join(' ') : undefined}
      data-page={item.page}
      data-floating={item.kind === 'caption' || item.kind === 'figure_text' || item.kind === 'aside' || item.kind === 'footnote' || !!table ? '' : undefined}
      data-hit={hit}
      data-flash={flash === null ? undefined : flash % 2}
      data-paraon={paraOn || undefined}
    >
      {canRole && (
        <button
          type="button"
          className="pd-tp-parabtn"
          title="这一段怎么读：作用、该带走什么、读的时候留意什么"
          aria-label="这一段怎么读"
          onClick={() => void useParaStore.getState().open(paperId, item.ord)}
        >
          <Compass size={13} />
        </button>
      )}
      {bookmarked && (
        <button
          type="button"
          className="pd-tp-bmflag"
          title="这里有书签（点开看书签列表，右键这一段可以移除）"
          aria-label="这里有书签"
          onClick={() => useReaderStore.getState().setLeft(true, 'bookmarks')}
        >
          <BookmarkIcon size={14} fill="currentColor" />
        </button>
      )}
      {pageNo !== null && (
        <span className="pd-tp-pg" aria-hidden="true">
          {pageNo}
        </span>
      )}
      {item.kind === 'formula' ? (
        <FormulaBlock item={item} eq={eq} paperId={paperId} running={eqRunning} runError={eqError} />
      ) : (
        <>
          {isCaption && fig && <FigureInline fig={fig} paperId={paperId} />}
          {showOrig &&
            (cap && cap.label ? (
              <div className="pd-tp-cap">
                {capTarget ? (
                  <FigLabelMenu className="pd-tp-cap-label pd-tp-cap-label--btn" target={capTarget}>
                    {CAPTION_LABEL_ZH(cap.label)}
                  </FigLabelMenu>
                ) : (
                  <span className="pd-tp-cap-label">{CAPTION_LABEL_ZH(cap.label)}</span>
                )}
                <p className={`pd-tp-p${lineClass}${cjkClass}`}>
                  {cap.title && <strong className="pd-tp-cap-title">{renderApprovedText(cap.title)} </strong>}
                  {renderApprovedText(cap.rest)}
                </p>
              </div>
            ) : splitSourceBullets ? (
              <>
                {sourceBulletSegs.map((segs, i) => (
                  <p key={`bullet-${i}`} className={`pd-tp-p${cjkClass}`}>{renderSegs(segs, vocab, null)}</p>
                ))}
              </>
            ) : (
              <p className={`pd-tp-p${lineClass}${cjkClass}`}>{renderSegs(applyTerms(applyMath(applyItalic(applyBold(segmentsFor(text, marks, query), bold), italFiltered), maths), glossTerms ?? []), vocab, refs)}</p>
            ))}
          {showTr &&
            trText !== undefined &&
            (trCap && trCap.label ? (
              <div className="pd-tp-cap pd-tp-trans">
                <span className="pd-tp-cap-label">{CAPTION_LABEL_ZH(trCap.label)}</span>
                <p className={`${trClass}${trLineClass}${trCjkClass}`}>
                  {trCap.title && <strong className="pd-tp-cap-title">{renderApprovedText(trCap.title, true)} </strong>}
                  {renderApprovedText(trCap.rest, true)}
                </p>
              </div>
            ) : splitTrBullets ? (
              <>
                {trBulletSegs.map((segs, i) => (
                  <p key={`tr-bullet-${i}`} className={`${trClass}${trCjkClass}`}>{renderSegs(segs, vocab, null)}</p>
                ))}
              </>
            ) : (
              <p className={`${trClass}${trLineClass}${trCjkClass}`}>{renderSegs(trSegs, vocab, trRefs)}</p>
            ))}
          {showTr && (
            <button type="button" className="pd-tp-link pd-tp-retr" disabled={retranslating} onClick={() => onRetranslate(parts.map((p) => p.ord))}>
              {retranslating ? '重新翻译中…' : '重新翻译这一段'}
            </button>
          )}
        </>
      )}
      {paraOn && <ParaInsightCard variant="inline" />}
      {notes && notes.length > 0 && (
        <div className="pd-tp-notes">
          {notes.map((n) => (
            <button key={n.id} type="button" className="pd-tp-notetab" data-note={n.id} title="点开看这条笔记">
              <StickyNote size={12} />
              <span>{n.text ? n.text.replace(/\s+/g, ' ').slice(0, 24) : '引用'}</span>
            </button>
          ))}
        </div>
      )}
      {table &&
        (table.kind === 'figure_data' ? (
          <FigureDataBlock paperId={paperId} t={table} running={tblRunning} onRetry={onRetryTables} />
        ) : (
          <TableBlock paperId={paperId} t={table} running={tblRunning} runError={tblError} onRetry={onRetryTables} view={view} tr={tableTr} />
        ))}
    </div>
  )
})

export function TextReader() {
  const paperId = useReaderStore((s) => s.paperId) ?? ''
  const paperTitle = useReaderStore((s) => s.paper?.title) ?? ''
  const readViewState = useReaderStore((s) => s.readView)
  const showTranslation = usePrefs((s) => s.showTranslation)
  const view: TextView = readViewState === 'target' || readViewState === 'both' ? (readViewState as TextView) : showTranslation ? 'both' : 'text'
  const textSize = useReaderStore((s) => s.textSize)
  const wide = useReaderStore((s) => s.textWide)
  const outline = useReaderStore((s) => s.outline)
  const jump = useReaderStore((s) => s.jump)
  const flash = useReaderStore((s) => s.flash)
  const searchOpen = useReaderStore((s) => s.searchOpen)
  const annotations = useMarksStore((s) => s.annotations)
  const query = useSearchStore((s) => s.query)
  const hits = useSearchStore((s) => s.hits)
  const activeHit = useSearchStore((s) => s.active)
  const prefs = useTextPrefs()

  const { status, error, items, trans, tableTr, headingTr, equationsByOrd, figuresByCaption, trTotal, trDone, trFailed, trComplete, jobId, jobMsg, progress, eq, eqJobId, eqProgress, eqError } = useTextStore()
  const { tablesByCaption, tableHidden, tbl, tblJobId, tblProgress, tblError, retranslating } = useTextStore()

  // 术语表里的词只在第一次出现的那一段里标出来（论文自己定义的词就在定义它的那一段）
  const glossTerms = useGlossaryStore((s) => s.terms)
  const termsByOrd = useMemo(() => {
    const out = new Map<number, string[]>()
    const paras = items.filter((i) => i.kind === 'paragraph')
    for (const t of glossTerms) {
      const own = t.in_paper && t.ord !== null && paras.some((p) => p.ord === t.ord) ? t.ord : null
      const re = termRegExp(t.term)
      const ord = own ?? paras.find((p) => re.test(p.text))?.ord ?? null
      if (ord !== null) out.set(ord, [...(out.get(ord) ?? []), t.term])
    }
    return out
  }, [glossTerms, items])

  const eqList = useTextStore((s) => s.eqList)
  // 公式/图/表自己的区域框：并排视图里点它们，PDF 栏用这些框定位，而不是段落框
  const regions = useMemo(() => buildRegions(eqList, figuresByCaption, tablesByCaption), [eqList, figuresByCaption, tablesByCaption])
  const startTranslation = useTextStore((s) => s.startTranslation)
  // 正文已经翻完、只差标题（以前翻译的论文）：进入译文/对照时自动补译标题，很短的一次调用；每篇论文只自动试一次。
  // （这几个 hook 必须在下面任何提前 return 之前）
  const headingTried = useRef<string | null>(null)
  const headingsMissing = Object.keys(headingTr).length === 0
  const jobRunning = jobId !== null
  useEffect(() => {
    if (view === 'text' || !paperId || headingTried.current === paperId) return
    if (trDone > 0 && !jobRunning && headingsMissing) {
      headingTried.current = paperId
      void startTranslation()
    }
  }, [view, paperId, trDone, jobRunning, headingsMissing, startTranslation])
  const cancelTranslation = useTextStore((s) => s.cancelTranslation)
  const startEquations = useTextStore((s) => s.startEquations)
  const startTables = useTextStore((s) => s.startTables)
  const retranslate = useTextStore((s) => s.retranslate)
  const retryTables = useCallback(() => void startTables(true), [startTables])
  const retranslateParts = useCallback(
    async (ords: number[]): Promise<void> => {
      for (const o of ords) await retranslate(o)
    },
    [retranslate]
  )

  // 参考文献与正文引用标记：论文打开后在后台读取；读不到不影响阅读（正文里就没有可点击的引用标记）
  const refOrdToIndex = useRefStore((s) => s.ordToIndex)
  const loadRefs = useRefStore((s) => s.load)
  const textRevision = useTextStore((s) => s.revision)
  useEffect(() => {
    if (paperId) void loadRefs(paperId, true)
  }, [paperId, loadRefs, textRevision])

  const [showNoise, setShowNoise] = useState(false)
  const [refsOpen, setRefsOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const handledJump = useRef(0)
  const guardUntil = useRef(0)
  const jumpSec = useRef<string | null>(null) // 刚从目录点过来的章节：滚到最底部时，它的标题还看得见就优先高亮它
  const rafId = useRef(0)

  const raw = prefs.raw
  // 已经识别成表格的那些表：它们的行文字段落不再单独显示（显示原始提取文字时保留，方便对照）
  const shown = useMemo(() => (raw || tableHidden.size === 0 ? items : items.filter((i) => !tableHidden.has(i.ord))), [items, tableHidden, raw])
  const floatingCaptionOrds = useMemo(
    () => new Set<number>([...figuresByCaption.keys(), ...tablesByCaption.keys()]),
    [figuresByCaption, tablesByCaption],
  )
  const doc = useMemo(() => buildDoc(shown, outline, { showNoise, raw, floatingCaptionOrds }), [shown, outline, showNoise, raw, floatingCaptionOrds])
  const vocab = useMemo(() => (raw ? null : buildVocab(items)), [items, raw])

  const notes = useNotesStore((s) => s.notes)
  const bookmarks = useMarksStore((s) => s.bookmarks)
  const cm = useContextMenu()
  const marksByPage = useMemo(() => {
    const m = new Map<number, AnnMark[]>()
    for (const a of annotations) if (a.text) m.set(a.page, [...(m.get(a.page) ?? []), { id: a.id, text: a.text, color: a.color }])
    // 去右边面板提问时浏览器会取消选区：保留的那段话在正文里继续标出来，知道提问针对的是哪里
    // 笔记引用的原文也标在正文里（点开就是那张便签）
    for (const [page, ms] of noteMarksByPage(notes)) m.set(page, [...(m.get(page) ?? []), ...ms])
    return m
  }, [annotations, notes])
  const notesByOrd = useMemo(() => noteOrdMap(notes, items), [notes, items])

  const hitState = useMemo(() => {
    const m = new Map<number, 'hit' | 'active'>()
    hits.forEach((h, i) => {
      if (m.get(h.ord) !== 'active') m.set(h.ord, i === activeHit ? 'active' : 'hit')
    })
    return m
  }, [hits, activeHit])

  const flashOrd = useMemo(() => (flash ? (flash.ord ?? findPassageByBBox(items, flash.page, flash.bbox)) : null), [flash, items])

  // ---------- 跳转（目录 / 书签 / 页码 / 证据 / 搜索） ----------
  const scrollToJump = useCallback((): boolean => {
    const el = containerRef.current
    const j = useReaderStore.getState().jump
    if (!el || !j) return true
    if (j.from === 'text') return true // 这次跳转就是文字栏自己发起的（并排视图）：不再滚动自己
    jumpSec.current = j.ord === undefined || j.ord === null ? (j.sectionKey ?? j.section ?? null) : null
    if (j.from === 'pdf') muteSync()
    const ord = j.ord ?? (j.bbox || j.flash ? findPassageByBBox(items, j.page, j.bbox) : null)
    let target: HTMLElement | null = ord !== null && ord !== undefined ? el.querySelector<HTMLElement>(`[data-ord="${ord}"], [data-ords~="${ord}"]`) : null
    // 先按章节键（同名小节靠它区分），旧数据没有键时再按标题
    const secEls = j.sectionKey || j.section ? Array.from(el.querySelectorAll<HTMLElement>('[data-sec]')) : []
    if (!target && j.sectionKey) target = secEls.find((h) => h.dataset.secKey === j.sectionKey) ?? null
    if (!target && j.section) target = secEls.find((h) => h.dataset.sec === j.section) ?? null
    if (!target && ord !== null && ord !== undefined && doc.references.some((r) => r.ord === ord)) {
      setRefsOpen(true) // 引用的是参考文献：先展开再定位
      return false
    }
    if (!target) {
      // 这一页没有可显示的文字：顺延到下一个有文字的块
      const blocks = Array.from(el.querySelectorAll<HTMLElement>('[data-page]'))
      target = blocks.find((p) => Number(p.dataset.page) >= j.page) ?? blocks[blocks.length - 1] ?? null
    }
    if (!target) return true
    guardUntil.current = performance.now() + 900
    const go = (): void => {
      const top = topWithin(target!, el.getBoundingClientRect().top) + el.scrollTop - (ord !== null && ord !== undefined ? READ_LINE + 20 : 12)
      el.scrollTo({ top: Math.max(0, top) })
    }
    go()
    // content-visibility 的分组在滚动后才渲染出真实高度：下一帧再校正一次位置
    requestAnimationFrame(() => {
      go()
      window.setTimeout(go, 120)
    })
    // 重开论文恢复阅读位置：长文档里上方分组的真实高度要更久才稳定，稍后再校正几次；用户已经自己滚动了就不再动
    if (!j.flash && !j.bbox) {
      let last = -1
      for (const ms of [250, 500, 900, 1500, 2400]) { // 按标题跳转同样：远处的块渲染出来后高度变了，位置要再校正
        window.setTimeout(() => {
          if (last >= 0 && Math.abs(el.scrollTop - last) > 60) return
          go()
          last = el.scrollTop
        }, ms)
      }
    }
    const landed = Number(target.closest<HTMLElement>('[data-page]')?.dataset.page)
    useReaderStore.getState().setCurrentPage(Number.isFinite(landed) && landed > 0 ? landed : j.page)
    return true
  }, [items, doc.references])

  useEffect(() => {
    if (status !== 'ready' || !jump || jump.id === handledJump.current) return
    if (scrollToJump()) handledJump.current = jump.id
  }, [jump, status, scrollToJump, refsOpen])

  // Ctrl+鼠标滚轮：调正文字号（和“阅读外观”里的字号是同一个设置，每格 1px）
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    return onCtrlWheel(el, (dir) => useReaderStore.getState().setTextSize(useReaderStore.getState().textSize + dir))
  }, [status])

  // 离开文字阅读器（切到 PDF 视图等）后，这里算出的当前小节就不作数了：目录退回按阅读位置判断
  useEffect(() => () => useReaderStore.getState().setActiveSectionTitle(null), [])

  // ---------- 当前页与当前章节跟踪 + 选区工具条位置 ----------
  const onScroll = useCallback(() => {
    if (rafId.current) return
    rafId.current = requestAnimationFrame(() => {
      rafId.current = 0
      const el = containerRef.current
      if (!el) return
      const top = el.getBoundingClientRect().top
      if (performance.now() >= guardUntil.current) {
        jumpSec.current = null // 用户自己在滚：不再偏向刚点过的章节
        const tops = Array.from(el.querySelectorAll<HTMLElement>('[data-page]:not([data-floating])')).map((p) => ({ page: Number(p.dataset.page), top: topWithin(p, top) }))
        if (tops.length) {
          const st0 = useReaderStore.getState()
          const pg = pageAtLine(tops, READ_LINE)
          const changed = pg !== st0.currentPage
          st0.setCurrentPage(pg)
          // 并排视图的同步滚动：文字栏翻到新的一页，PDF 栏跟到同一页
          if (changed && st0.readView === 'split' && usePrefs.getState().syncScroll && !syncMuted()) st0.jumpToPage(pg, 'text')
        }
      }
      // 当前小节：按正文里标题的实际位置算（阅读线上方最近的标题），左边目录据此高亮——小节在大章节标题之后，所以停在小节里就是小节
      const secs = Array.from(el.querySelectorAll<HTMLElement>('[data-sec]')).map((h) => ({ title: h.dataset.secKey ?? h.dataset.sec ?? '', top: topWithin(h, top) }))
      // 滚到最底部时，最后一节（参考文献等）的标题不可能再顶到阅读线上：直接算最后一节，不然点“参考文献”高亮会停在上一节
      const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight <= 4 && el.scrollTop > 0
      useReaderStore.getState().setActiveSectionTitle(activeSectionOnScroll(secs, READ_LINE + 40, atBottom, jumpSec.current, el.clientHeight))
      // 阅读位置记忆：记下阅读线上方最近的段落（重开论文回到这里）
      if (performance.now() >= guardUntil.current) {
        const line = top + READ_LINE
        for (const p of el.querySelectorAll<HTMLElement>('[data-ord]')) {
          if (p.getBoundingClientRect().bottom > line) {
            const ord = Number(p.dataset.ord)
            if (Number.isFinite(ord)) useReaderStore.getState().setTextAnchor(ord)
            break
          }
        }
      }
      const st = useReaderStore.getState()
      if (st.selection) st.setSelection(readTextSelection(el))
    })
  }, [])

  // 刚进入论文、内容变高（译文到了、图片撑开）时并没有滚动事件：目录高亮要主动重算，否则会停在旧位置直到用户滚一下
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    onScroll()
    const timers = [60, 250, 800, 2000].map((ms) => window.setTimeout(onScroll, ms))
    const inner = el.firstElementChild
    const ro = inner ? new ResizeObserver(() => onScroll()) : null
    if (inner && ro) ro.observe(inner)
    return () => {
      timers.forEach((t) => window.clearTimeout(t))
      ro?.disconnect()
    }
  }, [doc, onScroll])

  // ---------- 选区 ----------
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    let timer = 0
    const refresh = (): void => {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => useReaderStore.getState().setSelection(readTextSelection(el)), 10)
    }
    const onSelChange = (): void => {
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed) {
        window.clearTimeout(timer)
        timer = window.setTimeout(() => {
          const s = window.getSelection()
          if ((!s || s.isCollapsed) && !selectionCollapseIsFromPanel()) useReaderStore.getState().setSelection(null)
        }, 120)
      }
    }
    el.addEventListener('mouseup', refresh)
    el.addEventListener('keyup', refresh)
    document.addEventListener('selectionchange', onSelChange)
    return () => {
      window.clearTimeout(timer)
      el.removeEventListener('mouseup', refresh)
      el.removeEventListener('keyup', refresh)
      document.removeEventListener('selectionchange', onSelChange)
    }
  }, [status])

  // 右键正文的某一段：在这里添加书签（这一段已经有书签就改成移除）。别处已经处理过的右键（引用标记、参考文献、链接）不管
  const onContextMenu = (e: React.MouseEvent): void => {
    if (e.defaultPrevented) return
    const el = (e.target as HTMLElement).closest<HTMLElement>('[data-ord]')
    if (!el || el.closest('.pd-tp--ref')) return
    const ords = (el.dataset.ords ?? el.dataset.ord ?? '').split(' ').map(Number).filter(Number.isFinite)
    const parts = items.filter((i) => ords.includes(i.ord))
    const at = passageBookmark(parts)
    if (!at) return
    const marks = useMarksStore.getState()
    const picked = window.getSelection()?.toString().trim() ?? ''
    const whole = parts.map((p) => p.text).join('\n\n').trim()
    const text = picked || whole
    // 文字阅读器里没有 PDF 选区对象：用文字和页码拼一个，足够让 AI / 笔记 / 翻译使用
    const sel = { text, page: at.page, rects: [], clientRect: { left: e.clientX, top: e.clientY, right: e.clientX, bottom: e.clientY, width: 0, height: 0 } } as unknown as SelectionInfo
    const existing = bookmarkOnPassage(marks.bookmarks, ords)
    const what = picked ? '所选文字' : '这一段'
    const menu: MenuItem[] = [
      { key: 'copy', label: `复制${what}`, onSelect: () => void navigator.clipboard.writeText(text).then(() => toast.success(`已复制${what}`)) },
      { key: 'sep1', separator: true },
      { key: 'explain', label: `AI 解释${what}`, onSelect: () => askQuick(sel, 'explain') },
      { key: 'summarize', label: `AI 总结${what}`, onSelect: () => askQuick(sel, 'summarize') },
      { key: 'ask', label: `就${what}提问…`, onSelect: () => askFreeform(sel) },
      { key: 'translate', label: `翻译${what}`, onSelect: () => translateSelection(sel) },
      { key: 'sep2', separator: true },
      { key: 'note', label: `把${what}写进笔记`, onSelect: () => noteSelection(sel) },
      existing
        ? { key: 'bm', label: '移除这里的书签', onSelect: () => void marks.removeBookmark(existing.id) }
        : { key: 'bm', label: '在这里添加书签', onSelect: () => void marks.addBookmark(at.page, at.label, { passage_ord: at.passage_ord, quote: at.quote }) }
    ]
    cm.open(e, menu)
  }

  const onClick = (e: React.MouseEvent): void => {
    const sel = window.getSelection()
    if (sel && !sel.isCollapsed) return
    // 并排视图：点一个段落，PDF 栏滚动到它所在的页并框出它
    if (useReaderStore.getState().readView === 'split') {
      const p = (e.target as HTMLElement).closest<HTMLElement>('[data-ord]')
      const ord = p ? Number(p.dataset.ord) : NaN
      const it = Number.isFinite(ord) ? items.find((i) => i.ord === ord) : undefined
      if (it) {
        muteSync()
        // 公式/图/表：用它们自己的区域框（整块公式、整张图/表），不是某个段落的框
        const region = regionForOrd(regions, ord)
        if (region) useReaderStore.getState().jumpToEvidence({ page: region.page, bbox: region.bbox, ord, from: 'text' })
        // 老版本后端的文字接口没有位置框：只能让 PDF 栏翻到这一页，不画框
        else if (it.bbox) useReaderStore.getState().jumpToEvidence({ page: it.page, bbox: it.bbox, ord, from: 'text' })
        else useReaderStore.getState().jumpToPage(it.page, 'text')
      }
    }
    const noteEl = (e.target as HTMLElement).closest<HTMLElement>('[data-note]')
    if (noteEl?.dataset.note) {
      useNotePeek.getState().open(noteEl.dataset.note, e.clientX, e.clientY)
      return
    }
    const marks = useMarksStore.getState()
    const ann = (e.target as HTMLElement).closest<HTMLElement>('[data-ann]')
    marks.setActiveAnnotation(ann?.dataset.ann ? { id: ann.dataset.ann, x: e.clientX, y: e.clientY } : null)
  }

  if (status === 'loading' || status === 'idle') {
    return (
      <div className="pd-textreader pd-textreader--state">
        <div style={{ width: 'min(720px, 80%)' }}>
          <Skeleton height={18} />
          <Skeleton height={18} />
          <Skeleton height={18} />
        </div>
      </div>
    )
  }
  if (status === 'error') {
    return (
      <div className="pd-textreader pd-textreader--state">
        <EmptyState tone="danger" icon={<AlertCircle size={22} />} title="无法读取论文文字" description={error ?? undefined} />
      </div>
    )
  }

  const translating = jobId !== null
  const needTr = (view === 'both' || view === 'target') && !trComplete
  const searchQuery = searchOpen ? query : ''
  const eqRunning = eqJobId !== null
  const eqPending = eq.total > 0 && (eq.pending > 0 || !eq.complete)
  const tblRunning = tblJobId !== null
  const tblPending = tbl.total > 0 && !tbl.complete
  const showBanner = translating || needTr || eqRunning || eqPending || !!eqError || tblRunning || tblPending || !!tblError
  const abstractText = doc.abstract
  // 目录里“首部信息 / Abstract / References”这几节在正文里没有标题节点：给它们各打一个同名的标记，
  // 目录高亮（阅读线上方最近的标记）和点目录跳转才对得上
  const frontItem = doc.front ? items.find((i) => doc.front?.ords.has(i.ord)) : undefined
  const frontSec = frontItem?.section_title ?? null
  const abstractSec = abstractText[0]?.section_title ?? null
  const refsSec = doc.references[0]?.section_title ?? null
  const frontKey = secKey(frontItem?.section_id)
  const abstractKey = secKey(abstractText[0]?.section_id)
  const refsKey = secKey(doc.references[0]?.section_id)

  const renderPassage = (parts: TextItem[], pageNo: number | null): ReactElement => {
    const it = parts[0]
    const ords = parts.map((p) => p.ord)
    const trs = parts.map((p) => trans.get(p.ord)).filter((t): t is string => t !== undefined)
    const hs = ords.map((o) => hitState.get(o))
    return (
      <PassageView
        key={it.ord}
        parts={parts}
        view={view}
        tr={trs.length ? trs.join(' ') : undefined}
        marks={marksByPage.get(it.page) ?? EMPTY_MARKS}
        query={searchQuery}
        hit={hs.includes('active') ? 'active' : hs.includes('hit') ? 'hit' : 'none'}
        flash={flash && flashOrd !== null && ords.includes(flashOrd) ? flash.key : null}
        eq={equationsByOrd.get(it.ord)}
        fig={figuresByCaption.get(it.ord)}
        paperId={paperId}
        vocab={vocab}
        glossTerms={termsByOrd.get(it.ord)}
        pageNo={prefs.pages ? pageNo : null}
        eqRunning={eqRunning}
        eqError={eqError}
        table={raw ? undefined : tablesByCaption.get(it.ord)}
        tblRunning={tblRunning}
        tblError={tblError}
        onRetryTables={retryTables}
        tableTr={tablesByCaption.get(it.ord) ? tableTr[String(it.ord)] : undefined}
        notes={parts.flatMap((p) => notesByOrd.get(p.ord) ?? [])}
        bookmarked={bookmarkOnPassage(bookmarks, ords) !== undefined}
        retranslating={ords.some((o) => retranslating.has(o))}
        onRetranslate={retranslateParts}
      />
    )
  }
  const postAbstractMeta = doc.front?.postAbstract
    .map((m) => items.find((it) => it.ord === m.ord))
    .filter((it): it is TextItem => !!it) ?? []

  const renderBlock = (b: Block): ReactElement => {
    if (b.type === 'heading') {
      const H = b.level <= 1 ? 'h2' : b.level === 2 ? 'h3' : 'h4'
      return (
        <H key={b.key} className={`pd-tp-h pd-tp-h${Math.min(b.level, 3)}`} data-sec={b.title} data-sec-key={b.secKey} data-page={b.page}>
          {prefs.pages && (
            <span className="pd-tp-pg" aria-hidden="true">
              {b.page}
            </span>
          )}
          {view === 'target' && headingTr[b.title] ? (
            <span title={`原文：${b.title}`}>{headingTr[b.title]}</span>
          ) : (
            <>
              {b.title}
              {view === 'both' && headingTr[b.title] && <span className="pd-tp-h-zh">{headingTr[b.title]}</span>}
            </>
          )}
        </H>
      )
    }
    return renderPassage(b.parts, b.pageStart ? b.item.page : null)
  }

  const chunks: Block[][] = []
  for (let i = 0; i < doc.blocks.length; i += CHUNK) chunks.push(doc.blocks.slice(i, i + CHUNK))

  const eqText = eqRunning
    ? `公式识别 ${eq.done}/${eq.total || '…'}${eq.review ? ` · 待复核 ${eq.review}` : ''}${eq.failed ? ` · 失败 ${eq.failed}` : ''}${eq.pending ? ` · 待处理 ${eq.pending}` : ''}`
    : eqError
      ? `公式识别失败：${eqError}`
      : eqPending
        ? `公式 ${eq.done}/${eq.total} 已识别${eq.review ? ` · 待复核 ${eq.review}` : ''}${eq.failed ? ` · 失败 ${eq.failed}` : ''}${eq.pending ? ` · 待处理 ${eq.pending}` : ''}`
        : ''

  const tblText = tblRunning
    ? `表格识别 ${tbl.ready}/${tbl.total || '…'}${tbl.failed ? ` · 失败 ${tbl.failed}` : ''}`
    : tblError
      ? `表格识别失败：${tblError}`
      : tblPending
        ? `表格 ${tbl.ready}/${tbl.total} 已识别${tbl.failed ? ` · 失败 ${tbl.failed}` : ''}`
        : ''

  return (
    <div className="pd-textreader" ref={containerRef} tabIndex={0} onScroll={onScroll} onClick={onClick} onContextMenu={onContextMenu} aria-label="论文文字阅读区域" style={{ ['--tp-size' as string]: `${textSize}px` }}>
      <FigViewer paperId={paperId} />
      {showBanner && (
        <div className="pd-tp-banner" role="status">
          {eqText && (
            <span className="pd-tp-bstat">
              {eqText}
              {!eqRunning && (eqError || eqPending) && (
                <button type="button" className="pd-tp-link" onClick={() => void startEquations(true)}>
                  {eqError ? '重试' : '开始识别'}
                </button>
              )}
            </span>
          )}
          {tblText && (
            <span className="pd-tp-bstat">
              {tblText}
              {!tblRunning && (tblError || tblPending) && (
                <button type="button" className="pd-tp-link" onClick={() => void startTables(true)}>
                  {tblError || tbl.failed ? '重试' : '开始识别'}
                </button>
              )}
            </span>
          )}
          {(translating || needTr) && (
            <span className="pd-tp-bstat">
              <Languages size={14} />
              {translating ? (
                <>
                  正在翻译 · 已译 {trDone}/{trTotal || '…'} 段{jobMsg && !/已翻译/.test(jobMsg) ? ` · ${jobMsg}` : ''}
                </>
              ) : trDone > 0 ? (
                `只翻译了 ${trDone}/${trTotal} 段${trFailed ? `，${trFailed} 段需要重试` : ''}，没有译文的段落显示原文`
              ) : (
                '这篇论文还没有翻译'
              )}
            </span>
          )}
          <span className="pd-spacer" />
          {translating ? (
            <Button size="sm" onClick={() => void cancelTranslation()}>
              取消翻译
            </Button>
          ) : needTr ? (
            <Button size="sm" variant="primary" onClick={() => void startTranslation()}>
              {trDone > 0 ? '继续翻译' : '翻译全文'}
            </Button>
          ) : null}
        </div>
      )}
      {(translating || eqRunning || tblRunning) && (
        <ProgressBar
          value={
            translating
              ? progress !== undefined ? Math.max(0.03, progress) : undefined
              : eqRunning
                ? eqProgress !== undefined ? Math.max(0.03, eqProgress) : undefined
                : tblProgress !== undefined ? Math.max(0.03, tblProgress) : undefined
          }
        />
      )}
      <div className="pd-textlayout">
        <article className="pd-textdoc" data-wide={wide} data-pages={prefs.pages}>
          <div className="pd-tp-opts" role="group" aria-label="显示选项">
            <label>
              <input type="checkbox" checked={prefs.raw} onChange={(e) => prefs.setRaw(e.target.checked)} />
              显示原始提取文字
            </label>
            <label>
              <input type="checkbox" checked={prefs.pages} onChange={(e) => prefs.setPages(e.target.checked)} />
              显示页码
            </label>
          </div>
          {doc.front && frontSec && <span data-sec={frontSec} data-sec-key={frontKey} aria-hidden="true" style={{ display: 'block', height: 0 }} />}
          {doc.front && <FrontBlock title={paperTitle} front={doc.front} titleZh={headingTr[paperTitle]} view={view} />}
          {abstractText.length > 0 && (
            <section className="pd-abstract" data-page={abstractText[0].page} data-sec={abstractSec ?? undefined} data-sec-key={abstractKey}>
              <div className="pd-abstract-label">摘要</div>
              {abstractText.map((it) => renderPassage([it], null))}
            </section>
          )}
          {postAbstractMeta.map((it) => renderPassage([it], null))}
          {chunks.map((c, i) => (
            <div key={i} className="pd-tchunk">
              {c.map(renderBlock)}
            </div>
          ))}
          {doc.references.length > 0 && (
            <section className="pd-tpage--refs" data-page={doc.references[0].page} data-sec={refsSec ?? undefined} data-sec-key={refsKey}>
              <button type="button" className="pd-tp-refhead" onClick={() => setRefsOpen((v) => !v)} aria-expanded={refsOpen}>
                {refsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                参考文献 {doc.references.length}
              </button>
              {refsOpen &&
                doc.references.map((r) => (
                  <div
                    key={r.ord}
                    className="pd-tp pd-tp--ref"
                    data-ord={r.ord}
                    data-flash={flashOrd === r.ord && flash ? flash.key % 2 : undefined}
                    {...RefEntryHandlers(refOrdToIndex.get(r.ord))}
                  >
                    <p className="pd-tp-p">
                      <Linkified text={r.text} />
                    </p>
                  </div>
                ))}
            </section>
          )}
          <label className="pd-tp-noise">
            <input type="checkbox" checked={showNoise} onChange={(e) => setShowNoise(e.target.checked)} />
            显示图内文字{!showNoise && doc.hidden > 0 ? ` · 已隐藏 ${doc.hidden} 段` : ''}
          </label>
        </article>
      </div>
      <RefLayer />
      <NotePeek />
      {cm.element}
    </div>
  )
}
