/** 文字阅读器的纯函数：把解析出的段落整理成“连续的章节与段落”结构，并提供定位、高亮与导出。 */
import type { TextItem } from '@/lib/api.text'
import type { BBox, OutlineItem } from '@/lib/types'
import { isAbstractSection, isFrontSection, splitFront, type FrontInfo } from './frontMatter'
import { joinParts } from './textClean'
import { isSafeInlineTex, normalizeInlineText, normalizeInlineTex, splitInlineMath } from './inlineMath'

export type ReadView = 'text' | 'both' | 'target' | 'pdf' | 'split'
export const READ_VIEWS: ReadView[] = ['text', 'both', 'target', 'pdf', 'split']
/** 文字界面本身的三种呈现（并排视图里文字栏也用其中一种） */
export type TextView = Exclude<ReadView, 'pdf' | 'split'>

export type Block =
  | { type: 'heading'; key: string; title: string; level: number; page: number; /** 对应目录项的章节键（见 secKey），同名小节靠它区分 */ secKey?: string }
  /** parts：被页边界切开的同一个段落的各段（至少一段）；显示时接成一段，复制/定位仍按各段序号 */
  | { type: 'passage'; item: TextItem; parts: TextItem[]; pageStart: boolean }

export interface TextDoc {
  /** 开头的前置信息（DOI、作者、单位、日期…），已从正文里拿出来；没有“首部信息”章节时为 null */
  front: FrontInfo | null
  /** 摘要段落，单独成块显示 */
  abstract: TextItem[]
  /** 连续的正文：不按页分块，页码只作为每个块的属性 */
  blocks: Block[]
  /** 参考文献单独成节，默认折叠 */
  references: TextItem[]
  /** 因“图内文字”默认隐藏而没显示的段落数 */
  hidden: number
}

/** 解析器给“第一个标题之前的正文”起的占位章节名：不当作标题显示。 */
export const IMPLICIT_BODY = '正文'

/** 章节键：目录项和正文标题共用，用章节 id（带 # 前缀，不会和标题文字撞）。同名小节（两个 “Results”）只有 id 能区分。 */
export function secKey(id: string | null | undefined): string | undefined {
  return id === null || id === undefined || id === '' ? undefined : `#${id}`
}

/** 章节标题 → 标题级别（1 为最高层）。同名标题取第一次出现。 */
export function headingLevels(outline: OutlineItem[]): Map<string, number> {
  const out = new Map<string, number>()
  if (outline.length === 0) return out
  const min = Math.min(...outline.map((o) => o.level))
  for (const o of outline) if (!out.has(o.title)) out.set(o.title, Math.min(4, Math.max(1, o.level - min + 1)))
  return out
}

// 句末：. ? ! 之后可以再跟右括号或引号；括号、引号本身不算（“…as shown (Fig. 2)” 后面还可能接小写的下半句）
const SENTENCE_END = /(?:[.?!][)\]”"’]*|[:;])\s*$/

/** 下一段确实换了页，或换了栏（同一页里跑到右边那一栏的上方）。 */
function crossesPageOrColumn(prev: TextItem, next: TextItem): boolean {
  if (next.page > prev.page) return true
  return next.bbox[1] < prev.bbox[1] - 50 && next.bbox[0] > prev.bbox[0] + 80
}

/**
 * 上一段在页尾或栏尾被切断：末尾没有句末标点，下一段（下一页，或同一页换栏后）接着写。
 * - 下一段以小写字母开头：一定是接着的。
 * - 以大写开头（“…from the Hugging | Face community…”，专有名词被栏尾切开）：只有确实换了页/栏、上一段够长时才接。
 * 同一页内只在上一段足够长（不是一行小标题）时才接，避免把短行、列表项误接。
 */
const DANGLING_END = /\b(?:in|of|the|a|an|and|or|to|for|with|on|by|as|at|from|that|which|is|are|be|its|their|this|these|than|into|between)\s*$/i

// PDF 文字层经常把行内公式的上标单独落成一个极短文本块，例如
// “1 2 3 T”或“(o)”。这些块不是正文，真正的公式/句子会在相邻公式块或
// where 开头的说明里出现。阅读器不应把它们再打印一遍。
const ORPHAN_MATH_FRAGMENT = /^(?:\(\s*[A-Za-z]\s*\)|\d(?:\s+\d){1,3}\s*T?)$/

function repairOrphanMathItems(items: TextItem[]): TextItem[] {
  const out = items.map((it) => ({ ...it, math: it.math ? it.math.map((m) => ({ ...m })) : it.math }))
  for (let i = 0; i < out.length; i++) {
    const cur = out[i]
    const token = cur.text.trim()
    if (cur.kind !== 'paragraph' || !ORPHAN_MATH_FRAGMENT.test(token)) continue
    const prev = out[i - 1]
    const next = out[i + 1]
    // “1 2 3 T”通常是 p_k=[p_k^1 p_k^2 p_k^3]^T 的上下标，
    // 只在下一个块确实是 where + 三个相同变量时恢复，避免误改普通编号。
    const vector = token.match(/^(\d)\s+(\d)\s+(\d)\s+T$/)
    if (vector && next?.kind === 'paragraph' && /^(?:\s*)where\b/i.test(next.text) && prev?.kind === 'formula') {
      const m = next.text.match(/^(\s*where\s+)([A-Za-z])\s*k?\s*=\s*\[\s*\2\s*k?\s+\2\s*k?\s+\2\s*k?\s*\]\s*,/i)
      if (m) {
        const v = m[2]
        const replacement = `${m[1]}${v}_k = [${v}_k^${vector[1]} ${v}_k^${vector[2]} ${v}_k^${vector[3]}]^T,`
        next.text = replacement + next.text.slice(m[0].length)
        // PDF 文字层把上下标单独排成了前一个块，原有 math_json 因而只
        // 能覆盖后半个向量。把恢复出的完整向量登记为行内公式；同时保留
        // 一份“翻译模型常见的无上下标写法”别名，使已有译文也能用同一
        // 公式渲染路径，而不是把 pk、^1 直接打印出来。
        const tex = `${v}_{k} = [${v}_{k}^{${vector[1]}} ${v}_{k}^{${vector[2]}} ${v}_{k}^{${vector[3]}}]^{T}`
        const math = next.math ?? []
        const add = (src: string): void => {
          if (!math.some((r) => r.src === src)) math.push({ src, tex })
        }
        add(replacement.slice(0, -1))
        add(`${v}k = [${v}k ${v}k ${v}k]`)
        next.math = math
      }
    }
  }
  return out
}

function isOrphanMathItem(items: TextItem[], index: number): boolean {
  const it = items[index]
  if (it.kind !== 'paragraph' || !ORPHAN_MATH_FRAGMENT.test(it.text.trim())) return false
  const prev = items[index - 1]
  const next = items[index + 1]
  return prev?.kind === 'formula' || next?.kind === 'formula'
}

/**
 * MinerU/PDF text extraction can split a multi-line figure/table caption into
 * `caption` + `paragraph`.  The second line is not body text: it sits directly
 * under the caption, in the same column, and the real body starts lower down.
 * Keep it as a second part of the caption passage so its translation remains
 * attached to the same figure/table and so it cannot be inserted into a
 * paragraph that is continuing around the float.
 */
function isCaptionContinuation(prev: TextItem, next: TextItem, floatingCaptionOrds?: Set<number>): boolean {
  if (prev.kind !== 'caption' || next.kind !== 'paragraph') return false
  // Do not infer this from geometry alone: an ordinary paragraph can start
  // close under a one-line caption.  The caller supplies the captions that
  // have a real figure/table entity, which makes this rule safe for old PDFs.
  if (!floatingCaptionOrds?.has(prev.ord)) return false
  if (prev.page !== next.page) return false
  if (prev.section_id && next.section_id && prev.section_id !== next.section_id) return false
  const gap = next.bbox[1] - prev.bbox[3]
  if (gap < -3 || gap > 18) return false
  const overlap = Math.min(prev.bbox[2], next.bbox[2]) - Math.max(prev.bbox[0], next.bbox[0])
  const minWidth = Math.min(prev.bbox[2] - prev.bbox[0], next.bbox[2] - next.bbox[0])
  return overlap > 0 && minWidth > 0 && overlap / minWidth >= 0.45
}

export function continuesAcrossPage(prev: TextItem, next: TextItem): boolean {
  if (prev.kind !== 'paragraph' || next.kind !== 'paragraph') return false
  if (next.page < prev.page) return false
  if (next.page === prev.page && prev.text.trim().length < 80) return false
  if (SENTENCE_END.test(prev.text)) return false
  // 同一页/同一栏也可能被 PDF 的字体或上下标对象拆成两个正文块。
  // 只要前段是未完句、足够长，后段以小写、左括号或数字开头，就接回同一段。
  if (prev.text.trim().length >= 40 && /^\s*[\p{Ll}(\d]/u.test(next.text)) return true
  if (/^\s*\p{Ll}/u.test(next.text)) return true
  // 上一段停在介词、冠词、连词上（“…Interaction scenarios in”）：句子肯定没写完，下一段哪怕以大写缩写（MAS、LLM）开头也是它的后半句
  if (prev.text.trim().length >= 40 && DANGLING_END.test(prev.text) && /^\s*[\p{Lu}\d]/u.test(next.text)) return true
  return prev.text.trim().length >= 80 && crossesPageOrColumn(prev, next) && /^\s*\p{Lu}\p{Ll}+[\s,]/u.test(next.text)
}

export function buildDoc(items: TextItem[], outline: OutlineItem[], opts: { showNoise: boolean; raw?: boolean; floatingCaptionOrds?: Set<number> }): TextDoc {
  const levels = headingLevels(outline)
  const repairedItems = repairOrphanMathItems(items)
  const split = opts.raw ? { front: null, abstract: [] as TextItem[], rest: repairedItems } : splitFront(repairedItems)
  const blocks: Block[] = []
  const references: TextItem[] = []
  let hidden = 0
  let lastSection: string | null = null
  let lastPage = 0
  let hiddenFloatingSinceParagraph = false
  // 目录里每个标题的位置，以及哪些标题下面有正文（没有的是“空父标题”，要补上）
  // 章节一律按 id 认（旧后端没给 section_id 时退回标题）：同名小节不能互相顶替
  const keyOf = (i: { section_id?: string | null; section_title: string | null }): string | null => secKey(i.section_id) ?? i.section_title
  const outlineIdx = new Map<string, number>()
  outline.forEach((o, i) => {
    for (const k of [secKey(o.id), o.title]) if (k && !outlineIdx.has(k)) outlineIdx.set(k, i)
  })
  const hasText = new Set(items.map(keyOf).filter((t): t is string => !!t))
  const outlineHasText = (o: OutlineItem): boolean => hasText.has(secKey(o.id) ?? '') || hasText.has(o.title)
  let lastIdx: number | null = null
  // 正常模式不能只按 passage.ord 排序。解析器为了给图表建立独立实体，
  // 可能先写入后续页面的浮动题注，再写入首页之后的正文；这会把“2. Related
  // Work”挪到“1. Introduction”前面。章节键是跨章节时比数据库写入序号
  // 更可靠的阅读顺序锚点；同一章节内必须继续保留解析器顺序，因为它已经
  // 记录了图注、脚注被挪到引用位置后的阅读顺序。原始提取模式仍保留 ord
  // 顺序，方便排查 PDF 文字层本身的问题。
  const sectionOrder = new Map<string, number>()
  outline.forEach((o, index) => {
    // 新旧数据格式都要支持：新数据带 section_id，旧数据只有 section_title。
    // 同时登记两种键，避免旧文章退回 ord 顺序。
    for (const key of [secKey(o.id), o.title]) {
      if (key && !sectionOrder.has(key)) sectionOrder.set(key, index)
    }
  })
  const sorted = [...split.rest].sort((a, b) => {
    if (opts.raw) return a.ord - b.ord
    const ar = sectionOrder.get(keyOf(a) ?? '')
    const br = sectionOrder.get(keyOf(b) ?? '')
    // 只有两个项目都能映射到目录且确实跨章节时才改变顺序；否则保留
    // parser ord，避免把同一章节的双栏文本、浮动题注或脚注按 bbox 重排。
    if (ar !== undefined && br !== undefined && ar !== br) return ar - br
    return a.ord - b.ord
  })
  for (let index = 0; index < sorted.length; index++) {
    const it = sorted[index]
    if (!opts.raw && isOrphanMathItem(sorted, index)) {
      hidden += 1
      continue
    }
    if (it.kind === 'reference') {
      references.push(it)
      continue
    }
    // A caption can wrap into a second extracted paragraph.  Attach that
    // line to the existing caption passage before ordinary paragraph joining
    // sees it.  Keeping the original item as a part preserves its translation,
    // notes, citation coordinates, and re-translation action.
    const previousItem = sorted[index - 1]
    if (!opts.raw && previousItem && isCaptionContinuation(previousItem, it, opts.floatingCaptionOrds)) {
      const previousBlock = blocks[blocks.length - 1]
      if (previousBlock?.type === 'passage' && previousBlock.parts[0]?.ord === previousItem.ord && previousBlock.parts[0].kind === 'caption') {
        previousBlock.parts.push(it)
        hiddenFloatingSinceParagraph = true
        continue
      }
    }
    if (it.kind === 'figure_text' && !opts.showNoise) {
      hidden += 1
      hiddenFloatingSinceParagraph = true
      continue
    }
    // 挪过位置的图/表注不标页码，也不改变“当前页”（否则正文里会冒出一个回头的页码）
    const floating = it.kind === 'caption' || it.kind === 'figure_text' || it.kind === 'footnote'
    let pageStart = !floating && it.page !== lastPage
    if (!floating) lastPage = it.page
    const curKey = keyOf(it)
    // 首页的图/表题注有时仍带着解析器生成的“首部信息”章节键。它们
    // 属于正文中的浮动对象，不能因为这个旧章节键又补出一个“首部信息”
    // 标题，否则阅读器会看起来像把图片放进了首部信息下面。
    if (it.section_title && curKey && curKey !== lastSection && !(floating && isFrontSection(it.section_title))) {
      lastSection = curKey
      // Abstract 在阅读器中由专门的摘要区域渲染；首页摘要旁的图/表题注
      // 仍属于摘要后的浮动对象，但不能再为它额外生成一个英文“Abstract”
      // 章节标题，否则页面会变成“Abstract → 大图”，摘要正文被挤到别处。
      if (it.section_title !== IMPLICIT_BODY && !(isAbstractSection(it.section_title) && !opts.raw)) {
        // 补上夹在上一个标题和这个标题之间、自己下面没有任何正文的标题（“2 Background”下面直接就是“2.1 …”）：
        // 标题只在遇到某一节的第一段正文时才会出现，这类父标题不补的话，右边的“本文结构”就会比左边的目录少。
        const k = outlineIdx.get(curKey)
        const from = lastIdx === null ? 0 : lastIdx + 1 // 第一个出现的标题之前也要补（“Results”夹在无标题的引言和第一个小节之间）
        if (k !== undefined && k > from) {
          for (let j = from; j < k; j++) {
            const o = outline[j]
            if (!outlineHasText(o) && o.title !== IMPLICIT_BODY && !isFrontSection(o.title)) {
              blocks.push({ type: 'heading', key: `o${o.id}`, title: o.title, level: levels.get(o.title) ?? 2, page: o.page, secKey: secKey(o.id) })
            }
          }
        }
        if (k !== undefined) lastIdx = k
        blocks.push({ type: 'heading', key: `h${it.ord}`, title: it.section_title, level: levels.get(it.section_title) ?? 2, page: it.page, secKey: secKey(it.section_id) })
        pageStart = false // 页码标在标题上，不重复标在紧随其后的段落
      }
    }
    // 图、表注会被挪到首次提到它的段落后面，正好夹在“页尾的半句”和“下一页的后半句”中间：续接时跳过这些浮动块，接回前面的正文段
    let prev = blocks[blocks.length - 1]
    let crossedFloating = hiddenFloatingSinceParagraph
    if (it.kind === 'paragraph') {
      for (let k = blocks.length - 1; k >= 0; k--) {
        const b = blocks[k]
        if (b.type === 'passage' && (b.parts[0].kind === 'caption' || b.parts[0].kind === 'figure_text' || b.parts[0].kind === 'aside' || b.parts[0].kind === 'footnote' || b.parts[b.parts.length - 1].kind === 'caption' || b.parts[b.parts.length - 1].kind === 'figure_text' || b.parts[b.parts.length - 1].kind === 'aside' || b.parts[b.parts.length - 1].kind === 'footnote')) {
          crossedFloating = true
          continue
        }
        prev = b
        break
      }
    }
    if (!opts.raw && prev?.type === 'passage' && (continuesAcrossPage(prev.parts[prev.parts.length - 1], it) || (crossedFloating && continuesAfterFloating(prev.parts[prev.parts.length - 1], it)))) {
      prev.parts.push(it)
      hiddenFloatingSinceParagraph = false
      continue
    }
    blocks.push({ type: 'passage', item: it, parts: [it], pageStart })
    hiddenFloatingSinceParagraph = false
  }
  return { front: split.front, abstract: split.abstract, blocks, references, hidden }
}

/** 浮动图/表被从正文流移走后，前后两段很可能仍是同一个句子；此时不要求换页或换栏。 */
export function continuesAfterFloating(prev: TextItem, next: TextItem): boolean {
  if (prev.kind !== 'paragraph' || next.kind !== 'paragraph' || SENTENCE_END.test(prev.text)) return false
  if (/^\s*[\p{Ll}]/u.test(next.text)) return true
  if (/-\s*$/.test(prev.text) || DANGLING_END.test(prev.text)) return true
  return prev.text.trim().length >= 48 && /^\s*[\p{Lu}\d]/u.test(next.text)
}

/** 一个块的显示文字：被页边界切开的段落接成一段（行末连字符一并处理）。 */
export function blockText(parts: TextItem[]): string {
  return parts.length === 1 ? parts[0].text : joinParts(parts.map((p) => p.text))
}

/** 第一个页码不小于 page 的段落（页上没有正文时顺延到后面）。 */
export function firstOrdOnPage(items: TextItem[], page: number): number | null {
  const hit = items.find((i) => i.page === page && i.kind !== 'reference') ?? items.find((i) => i.page >= page)
  return hit ? hit.ord : null
}

function overlap(a: BBox, b: BBox): number {
  const w = Math.min(a[2], b[2]) - Math.max(a[0], b[0])
  const h = Math.min(a[3], b[3]) - Math.max(a[1], b[1])
  return w > 0 && h > 0 ? w * h : 0
}

/** 证据只带“页码 + 位置框”时，找出文字里对应的段落：重叠面积最大者；都不重叠则取垂直方向最近者。 */
export function findPassageByBBox(items: TextItem[], page: number, bbox: BBox | null | undefined): number | null {
  const onPage = items.filter((i) => i.page === page)
  if (onPage.length === 0) return firstOrdOnPage(items, page)
  if (!bbox) return onPage[0].ord
  let best: { ord: number; score: number } | null = null
  for (const it of onPage) {
    const s = overlap(it.bbox, bbox)
    if (s > 0 && (!best || s > best.score)) best = { ord: it.ord, score: s }
  }
  if (best) return best.ord
  const cy = (bbox[1] + bbox[3]) / 2
  let near = onPage[0]
  let dist = Infinity
  for (const it of onPage) {
    const d = Math.abs((it.bbox[1] + it.bbox[3]) / 2 - cy)
    if (d < dist) {
      dist = d
      near = it
    }
  }
  return near.ord
}

export interface Seg {
  text: string
  /** 原文里加粗的文字 */
  bold?: boolean
  /** 原文里斜体的文字 */
  italic?: boolean
  /** 这段文字是一个行内公式：text 是提取出的原文，tex 是还原出的 LaTeX，渲染时用公式代替 */
  tex?: string
  /** 搜索词命中 */
  mark?: boolean
  /** 术语表里的词（第一次出现的位置）：值是术语原文 */
  term?: string
  /** 用户高亮（来自批注） */
  annId?: string
  color?: string
}

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function findFormulaText(text: string, src: string, from: number): [number, number] | null {
  const exact = text.indexOf(src, from)
  if (exact >= 0) return [exact, exact + src.length]
  // 省略号写法兼容：原文公式里是 LaTeX 命令（\ldots/\cdots/\dots），译文或
  // PDF 文字层可能是排版省略号（···/…）或普通 ...，且空格有无不定。把它们当
  // 同一类“省略号”互相匹配，空隙按空白容忍处理；直接返回原文坐标，不改变
  // 位置映射。
  if (/(?:\\(?:ldots|cdots|dots))|\u2026|\u00b7|\u2022|\u2219|\u22c5|\.\.\./u.test(src)) {
    const ell = '(?:\u2026+|\u00b7+|\u2022+|\u2219+|\u22c5+|\.\.\.)'
    const p = src.split(/(\s+)/).map((tok) => {
      if (/\s/.test(tok)) return '\\s*'
      return escapeRe(
        tok
          .replace(/\\(?:ldots|cdots|dots)/g, '\u0001')
          .replace(/\u2026+|\u00b7+|\u2022+|\u2219+|\u22c5+/g, '\u0001')
          .replace(/\.\.\./g, '\u0001'),
      ).replace(/\u0001/g, ell)
    }).join('')
    if (p) {
      const re = new RegExp(p, 'g')
      re.lastIndex = from
      const em = re.exec(text)
      if (em) return [em.index, em.index + em[0].length]
    }
  }
  // 翻译模型或 PDF 文字层可能只在公式符号之间补了空格（a_{t} → a _{t}）。
  // 只对含数学结构的片段放宽为空白，普通词不会被这种规则吞掉。
  if (!/[\\_{}^=+\-*/()[\]·∙⋅×±≤≥≠≈∈∉≡−–]/.test(src) || src.length > 180) return null
  const re = new RegExp([...src].map((ch) => /\s/.test(ch) ? '\\s*' : escapeRe(ch)).join('\\s*'), 'g')
  re.lastIndex = from
  const m = re.exec(text)
  if (m) return [m.index, m.index + m[0].length]

  // PDF extraction sometimes drops the subscript separator before a Greek
  // letter: the stored run is ``pθ(x)`` while the displayed text is
  // ``p_θ(x)``.  Match that one structural variant so the verified complete
  // formula wins over a separately detected ``θ`` fragment.
  const greek = 'αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΠΡΣΤΥΦΧΨΩ'
  if (!([...src].some((ch) => greek.includes(ch)))) return null
  const pieces: string[] = []
  let previous = ''
  for (const ch of src) {
    if (/\s/.test(ch)) {
      pieces.push('\\s*')
      continue
    }
    if (greek.includes(ch) && previous && /[A-Za-z0-9]/.test(previous)) pieces.push('_?\\s*')
    pieces.push(escapeRe(ch))
    previous = ch
  }
  const relaxed = new RegExp(pieces.join(''), 'gu')
  relaxed.lastIndex = from
  const relaxedHit = relaxed.exec(text)
  return relaxedHit ? [relaxedHit.index, relaxedHit.index + relaxedHit[0].length] : null
}

/** 把查询拆成词（忽略过短的词），用于在文字里高亮。 */
export function queryTerms(query: string): string[] {
  return query
    .trim()
    .split(/\s+/)
    .filter((t) => t.length >= 2 || /[一-鿿]/.test(t))
}

export function highlightTerms(text: string, query: string): Seg[] {
  const terms = queryTerms(query)
  if (terms.length === 0) return [{ text }]
  const re = new RegExp(terms.map(escapeRe).join('|'), 'gi')
  const out: Seg[] = []
  let last = 0
  for (const m of text.matchAll(re)) {
    const s = m.index ?? 0
    if (m[0].length === 0) continue
    if (s > last) out.push({ text: text.slice(last, s) })
    out.push({ text: m[0], mark: true })
    last = s + m[0].length
  }
  if (last < text.length) out.push({ text: text.slice(last) })
  return out.length ? out : [{ text }]
}

export interface AnnMark {
  id: string
  text: string
  color: string
}

/** 把用户的高亮按“原文逐字匹配”标到段落文字上；匹配不到的（跨段、连字符差异）不标，如实不显示。 */
export function markAnnotations(text: string, marks: AnnMark[]): Seg[] {
  const found: Array<{ s: number; e: number; m: AnnMark }> = []
  for (const m of marks) {
    const needle = m.text.trim()
    if (needle.length < 2) continue
    const s = text.indexOf(needle)
    if (s >= 0) found.push({ s, e: s + needle.length, m })
  }
  if (found.length === 0) return [{ text }]
  found.sort((a, b) => a.s - b.s)
  const out: Seg[] = []
  let last = 0
  for (const f of found) {
    if (f.s < last) continue
    if (f.s > last) out.push({ text: text.slice(last, f.s) })
    out.push({ text: text.slice(f.s, f.e), annId: f.m.id, color: f.m.color })
    last = f.e
  }
  if (last < text.length) out.push({ text: text.slice(last) })
  return out
}

/** 一段文字的最终分段：先标用户高亮，再在其余部分标搜索词。 */
export function segmentsFor(text: string, marks: AnnMark[], query: string): Seg[] {
  const base = markAnnotations(text, marks)
  if (!queryTerms(query).length) return base
  return base.flatMap((seg) => (seg.annId ? [seg] : highlightTerms(seg.text, query)))
}

/** 把解析时记下的“原文加粗片段”按顺序定位到显示文字里；找不到的片段直接跳过（宁可少加粗，不加错）。 */
export function boldRanges(text: string, runs: string[] | undefined): Array<[number, number]> {
  const out: Array<[number, number]> = []
  let cur = 0
  for (const r of runs ?? []) {
    if (!r) continue
    const exact = text.indexOf(r, cur)
    if (exact >= 0) {
      out.push([exact, exact + r.length])
      cur = exact + r.length
      continue
    }
    // 解析层和显示层可能只在词间空白上不同（尤其是 PDF 行内文字拼接）。
    // 只放宽空白，不用近似文本猜测加粗范围，避免把相邻普通词误加粗。
    const pattern = new RegExp([...r].map(escapeRe).join('\\s*'), 'g')
    pattern.lastIndex = cur
    const hit = pattern.exec(text)
    if (!hit) continue
    out.push([hit.index, hit.index + hit[0].length])
    cur = hit.index + hit[0].length
  }
  return out
}

export interface TaggedFormat {
  text: string
  bold: Array<[number, number]>
  italic: Array<[number, number]>
}

/** 翻译后由后端保留的样式边界：去掉不可见标记，同时把译文位置转换成 CSS 范围。 */
// 新版使用 ⟪…⟫；旧缓存和部分模型会把同一组标记输出成 《…》、<…>。
// 显示层统一兼容，避免已有正确译文因为内部标记变体直接露给读者。
const FORMAT_TAG = /(?:⟪|《|<|⟦)(\/?)PD([BI])(\d+)(?:⟫|》|>|⟧)/g
const LINE_TAG = /(?:⟪|《|<|⟦)PDNL(?:⟫|》|>|⟧)/g
// 旧缓存偶尔只保留了样式标签的结束端（例如 ``⟫/PDB1⟫``）。
// 这种残片不是正文，必须在解析样式范围前安全丢弃。
const ORPHAN_FORMAT_TAG = /(?:⟫|》|>|⟧)\s*\/?PD[BI]\d+(?:⟫|》|>|⟧)/g
export function stripTaggedFormat(text: string): TaggedFormat {
  const bold: Array<[number, number]> = []
  const italic: Array<[number, number]> = []
  const stack: Array<{ name: string; kind: 'B' | 'I'; start: number }> = []
  // PDNL 是翻译保护链路使用的硬换行标记，不是正文字符。
  // 先还原成真正换行，再解析样式边界；否则旧缓存会把它显示成一串尖括号。
  const normalized = String(text || '').replace(ORPHAN_FORMAT_TAG, '').replace(LINE_TAG, '\n')
  let plain = ''
  let cursor = 0
  for (const m of normalized.matchAll(FORMAT_TAG)) {
    plain += normalized.slice(cursor, m.index ?? cursor)
    const kind = m[2] as 'B' | 'I'
    const name = `${kind}${m[3]}`
    if (m[1]) {
      const at = [...stack].reverse().findIndex((s) => s.name === name)
      if (at >= 0) {
        const index = stack.length - 1 - at
        const item = stack[index]
        stack.splice(index, 1)
        ;(kind === 'B' ? bold : italic).push([item.start, plain.length])
      }
    } else {
      stack.push({ name, kind, start: plain.length })
    }
    cursor = (m.index ?? cursor) + m[0].length
  }
  plain += normalized.slice(cursor)
  return { text: plain, bold, italic }
}

/** 在已有的分段（搜索命中、批注高亮）上叠加加粗：只切开，不改变文字内容。 */
export function applyBold(segs: Seg[], ranges: Array<[number, number]>): Seg[] {
  return applyFlag(segs, ranges, 'bold')
}

/** 同 applyBold，叠加斜体。 */
export function applyItalic(segs: Seg[], ranges: Array<[number, number]>): Seg[] {
  return applyFlag(segs, ranges, 'italic')
}

function applyFlag(segs: Seg[], ranges: Array<[number, number]>, key: 'bold' | 'italic'): Seg[] {
  if (ranges.length === 0) return segs
  const out: Seg[] = []
  let pos = 0
  for (const s of segs) {
    const end = pos + s.text.length
    const cuts = new Set<number>([0, s.text.length])
    for (const [a, b] of ranges) {
      if (a > pos && a < end) cuts.add(a - pos)
      if (b > pos && b < end) cuts.add(b - pos)
    }
    const pts = [...cuts].sort((x, y) => x - y)
    for (let i = 0; i + 1 < pts.length; i++) {
      const from = pts[i]
      const to = pts[i + 1]
      const mid = pos + from
      const on = ranges.some(([a, b]) => mid >= a && mid < b)
      out.push(on ? { ...s, text: s.text.slice(from, to), [key]: true } : { ...s, text: s.text.slice(from, to) })
    }
    pos = end
  }
  return out
}

/** 行内公式：把解析时还原的 {src, tex} 按顺序定位到显示文字里。很短的片段（单个变量）要求前后不是字母数字，避免命中词中间的字母；找不到的跳过。 */
function likelyArticle(text: string, start: number, end: number): boolean {
  if (text.slice(start, end).trim() !== 'a') return false
  const left = text.slice(0, start).match(/([A-Za-z]{2,})\s*$/)?.[1]?.toLowerCase() ?? ''
  const right = text.slice(end).match(/^\s*([A-Za-z]{2,}|[\u3400-\u9fff])/)?.[1] ?? ''
  // ``where a``、``let a``、``agent a`` 等是定义变量的语境；``a function``
  // 则是正文，不能把冠词渲染成独立公式。
  if (new Set(['where', 'let', 'variable', 'parameter', 'constant', 'coefficient', 'action', 'agent']).has(left)) return false
  const nextWord = right.toLowerCase()
  if (new Set(['is', 'are', 'was', 'be', 'as', 'to', 'denote', 'denotes', 'represents', 'representing']).has(nextWord)) return false
  return right.length > 0
}

export function mathRanges(text: string, runs: Array<{ src: string; tex: string }> | undefined): Array<[number, number, string]> {
  const candidates: Array<[number, number, string]> = []
  // 公式可以紧贴中文（“节点级d\\cdot s公式”）。边界只需要防止嵌进
  // 英文标识符/数字，不应把中文当成英文变量的一部分而跳过公式。
  const wordChar = /[A-Za-z0-9_]/
  // 解析器偶尔会把普通英文短词登记成公式（例如 `at` → `a_{t}`）。
  // 这些词即使在正文中出现，也不能改成数学排版；单字母变量和含数学符号的公式不受影响。
  const shortWords = new Set(['an', 'as', 'at', 'be', 'by', 'do', 'he', 'if', 'in', 'is', 'it', 'me', 'my', 'no', 'of', 'on', 'or', 'so', 'to', 'up', 'us', 'we', 'am', 'go', 'oh', 'ok'])
  for (const r of runs ?? []) {
    const src = normalizeInlineText(r.src ?? '')
    const tex = normalizeInlineTex(r.tex ?? '')
    if (!src || !tex || !isSafeInlineTex(tex)) continue
    if (/^[A-Za-z]{2,}$/.test(src) && shortWords.has(src.toLowerCase())) continue
    let from = 0
    for (;;) {
      const hit = findFormulaText(text, src, from) ?? formulaInsensitiveSpan(text, src, from)
      if (!hit) break
      const [i, end] = hit
      const before = i > 0 ? text[i - 1] : ''
      const after = text[end] ?? ''
      const head = wordChar.test(src[0])
      const tail = wordChar.test(src[src.length - 1])
      if ((head && wordChar.test(before)) || (tail && wordChar.test(after))) {
        from = i + 1
        continue
      }
      if (src === 'a' && likelyArticle(text, i, end)) {
        from = i + 1
        continue
      }
      candidates.push([i, end, tex])
      from = i + 1
    }
  }
  // 后端 math_json 的 src 与正文文字层可能来自两套不同的提取流程：
  // 例如正文里是 ``$s_f$``、``x ∈ ℝ¹⁰``、``pₖ``，而后端 src 记的是
  // ``s_f``、``x ∈ R 10``、``p k``。上面的精确/结构化匹配会漏掉这些。
  // 作为兜底，对正文再跑一次基于字符模式的识别（$…$、希腊字母、
  // Unicode 上下标等），把后端没覆盖到的真公式补回来。只取与已有
  // 候选不重叠的片段，避免重复渲染。
  const inlineHits = splitInlineMath(text)
  let inlinePos = 0
  for (const piece of inlineHits) {
    if (!('tex' in piece)) continue
    const src = piece.src
    if (!src) continue
      // 在原文里定位这个 src（splitInlineMath 在归一化后的文本上运行，
      // 但归一化只修复 TeX 命令，不改普通文字，所以 src 应能在原文找到）
      let at = text.indexOf(src, inlinePos)
      if (at < 0) continue
      const end = at + src.length
      // 边界检查：前后不能是字母数字（避免把单词中间的字母当公式）
      const before = at > 0 ? text[at - 1] : ''
      const after = text[end] ?? ''
      if (/[A-Za-z0-9_]/.test(before) || /[A-Za-z0-9_]/.test(after)) {
        inlinePos = end
        continue
      }
      if (!candidates.some(([a, b]) => at < b && end > a)) {
        candidates.push([at, end, piece.tex])
      }
      inlinePos = end
  }
  // 同一位置常同时有“a”“at”和“a_{t}”。先取最长的完整片段，避免
  // 短片段把完整公式切碎；不同位置仍按原文顺序保留。
  const out: Array<[number, number, string]> = []
  for (const candidate of candidates.sort((a, b) => a[0] - b[0] || (b[1] - b[0]) - (a[1] - a[0]))) {
    if (out.some(([a, b]) => candidate[0] < b && candidate[1] > a)) continue
    out.push(candidate)
  }
  out.sort((a, b) => a[0] - b[0])
  return out
}

/** 判断 $X$ 内部是不是“高置信数学内容”：含数学结构符号（下标/花括号/
 * LaTeX 命令/运算符），或者是孤立单字母 / 希腊字母。翻译模型会把公式连同
 * `$…$` 定界符写回译文，而这些符号未必在正文里被识别成公式节点（比如
 * ``where $r$ is the reward`` 里的 ``r``）。只要内容本身像公式就剥掉定界符，
 * 避免正文出现多余的 ``$``、复制时叠成 ``$$…$$``。价格（``$10.99``）、
 * 纯数字串、普通单词都不会被误判。
 */
export function looksLikeMath(value: string): boolean {
  const v = value.replace(/\s+/g, '')
  if (!v) return false
  // 数学结构符号：下标记号、花括号、LaTeX 命令
  if (/[_{}\\]/.test(v)) return true
  // 数学运算符与关系符（排除普通句点/逗号，价格中的 . 不在其中）
  if (/[+\-=·×∙⋅±≤≥≠≈]/.test(v)) return true
  // 孤立单字母变量（小写 / 大写）或希腊字母：闭合 $X$ 几乎总是变量而非普通文字
  if (/^[A-Za-z]$/u.test(v)) return true
  if (/^[α-ωΑ-Ω]$/u.test(v)) return true
  return false
}

/**
 * 剥掉正文/译文里残留的行内公式定界符 ``$…$``（含 ``$$…$$``）。
 * 翻译模型偶尔把公式连同 ``$…$`` �定界符一起写回译文（如 `` $p_{\theta}$ ``），
 * 而同一公式又被识别成行内公式节点。保留这些 ``$`` 会让译文里出现多余的
 * 美元符、且复制时叠成 ``$$…$$``。这里两种情况都剥：① 内部命中已识别公式；
 * ② 内容是高置信数学（符号或孤立变量字母）。货币（``$10.99``）、普通词不碰。
 */
export function stripDollarDelimiters(text: string, mathKeys?: Iterable<string>): string {
  if (!text) return text
  const strip = (v: string) => v.replace(/\s+/g, '')
  const keys = new Set<string>()
  for (const k of mathKeys ?? []) {
    const c = strip(k)
    if (c) keys.add(c)
  }
  const stripIf = (m: string, inner: string): string =>
    keys.has(strip(inner)) || looksLikeMath(inner) ? inner : m
  return text
    .replace(/\$\$([^$\n]+)\$\$/g, stripIf)
    .replace(/\$([^$\n]+)\$/g, stripIf)
}

/** Map the backend's canonical inline nodes without re-running recognition. */
export function canonicalMathRanges(
  text: string,
  nodes: Array<{ kind: 'text' | 'math'; text: string; tex?: string; status: 'plain' | 'verified'; start?: number; end?: number }> | undefined,
): Array<[number, number, string]> {
  if (!nodes?.length) return []
  const out: Array<[number, number, string]> = []
  let from = 0
  for (const node of nodes) {
    if (node.kind !== 'math' || node.status !== 'verified' || !node.tex || !node.text) continue
    // 优先用后端给出的精确位置（可避免内容相同的单字母靠 indexOf 顺序错位，
    // 把 ``is`` 里的 ``s`` 误当成公式）；没有位置时才退回按序查找。
    let at: number
    let end: number
    if (typeof node.start === 'number' && typeof node.end === 'number') {
      at = node.start
      end = node.end
      if (text.slice(at, end) !== node.text) {
        at = text.indexOf(node.text, from)
        if (at < 0) continue
        end = at + node.text.length
      }
    } else {
      at = text.indexOf(node.text, from)
      if (at < 0) continue
      end = at + node.text.length
    }
    if (!out.some(([a, b]) => at < b && end > a)) out.push([at, end, node.tex])
    from = end
  }
  return out
}

/**
 * 翻译后的文字不一定保留原文公式周围的空格：例如 PDF 文字层是
 * ``Y = {y(0)r , . . . , y(rM)}``，翻译模型常会输出
 * ``Y = {y(0)r,..., y(rM)}``。直接用原片段查找会漏掉整条公式，随后
 * 公式就会以普通文字显示。这里只忽略空白做二次定位，仍然使用原文
 * 已确认的 math_json，不凭普通中文/英文内容猜公式。
 */
function compactWithPositions(value: string): { compact: string; positions: Array<[number, number]> } {
  const chars: string[] = []
  const positions: Array<[number, number]> = []
  let offset = 0
  for (const ch of value) {
    const start = offset
    offset += ch.length
    if (/\s/u.test(ch)) continue
    chars.push(ch)
    positions.push([start, offset])
  }
  return { compact: chars.join(''), positions }
}

function compactMathKey(value: string): string {
  return compactWithPositions(normalizeInlineText(value)).compact
}

/**
 * PDF 文字层和翻译模型会用不同方式写同一条行内公式：例如
 * ``s_i``/``si``、``s_{i-1}``/``si−1``，或把 ``\\frac{a}{b}`` 改写成
 * ``(a)/(b)``。只为已经由解析器确认的公式做这种结构化匹配，
 * 不从普通中文/英文内容猜公式。
 */
function formulaMatchKey(value: string): string {
  let t = normalizeInlineText(value).replace(/−/g, '-')
  for (let i = 0; i < 4; i++) {
    const next = t
      .replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, '($1)/($2)')
      .replace(/\\(?:mathrm|text|operatorname)\s*\{([^{}]*)\}/g, '$1')
    if (next === t) break
    t = next
  }
  return t
    .replace(/\\(?:left|right|cdot|times|,|;|!)/g, '')
    .replace(/\\frac/g, '')
    .replace(/\\/g, '')
    // Parentheses and slash only express grouping in this fallback key; the
    // full confirmed formula still supplies the actual TeX used to render it.
    .replace(/[\s_{}\/(\)]/g, '')
}

/** 和 whitespaceInsensitiveSpan 一样返回原文坐标，但同时忽略公式排版符号。 */
function formulaInsensitiveSpan(text: string, source: string, from: number): [number, number] | null {
  const needle = formulaMatchKey(source)
  if (!needle) return null
  // A two-character key such as ``a_t`` -> ``at`` is too ambiguous: it could
  // be the ordinary word "at" in translated prose. Exact/whitespace matching
  // still handles the genuine occurrence.
  if (needle.length <= 2 && /[_{}]/.test(source)) return null
  const raw = normalizeInlineText(text)
  const chars: string[] = []
  const positions: Array<[number, number]> = []
  let offset = 0
  for (const ch of raw) {
    const start = offset
    offset += ch.length
    if (/\s|[_{}\/()]/u.test(ch)) continue
    chars.push(ch === '−' ? '-' : ch)
    positions.push([start, offset])
  }
  const compact = chars.join('')
  let at = compact.indexOf(needle)
  while (at >= 0) {
    const endAt = at + needle.length
    const start = positions[at]?.[0]
    let end = positions[endAt - 1]?.[1]
    // Delimiters are omitted from the compact comparison key, but must stay
    // inside the rendered span so the displayed formula is not visibly cut
    // at ``N(si`` or a closing brace/parenthesis.
    while (end !== undefined && /[)\]}]/u.test(raw[end] ?? '')) end += 1
    if (start !== undefined && end !== undefined && start >= from) return [start, end]
    at = compact.indexOf(needle, at + 1)
  }
  return null
}

function whitespaceInsensitiveSpan(text: string, source: string, from: number): [number, number] | null {
  const needle = compactMathKey(source)
  if (!needle) return null
  const hay = compactWithPositions(normalizeInlineText(text))
  let at = hay.compact.indexOf(needle)
  while (at >= 0) {
    const endAt = at + needle.length
    const start = hay.positions[at]?.[0]
    const end = hay.positions[endAt - 1]?.[1]
    if (start !== undefined && end !== undefined && start >= from) return [start, end]
    at = hay.compact.indexOf(needle, at + 1)
  }
  return null
}

/** 用原文公式片段在译文中做空白无关的安全定位，见 mathRanges 的说明。 */
export function translatedMathRanges(
  sourceText: string,
  targetText: string,
  runs: Array<{ src: string; tex: string | null }> | undefined,
): Array<[number, number, string]> {
  const direct = mathRanges(targetText, runs as Array<{ src: string; tex: string }> | undefined)
  const out = [...direct]
  let from = 0
  for (const r of runs ?? []) {
    const src = normalizeInlineText(r.src ?? '')
    const tex = normalizeInlineTex(r.tex ?? '')
    if (!src || !tex || !isSafeInlineTex(tex)) continue
    const sourceAt = sourceText.indexOf(src, 0)
    if (sourceAt < 0) continue
    const span = whitespaceInsensitiveSpan(targetText, src, from) ?? formulaInsensitiveSpan(targetText, src, from)
    if (!span) continue
    const [a, b] = span
    if (out.some(([x, y]) => a < y && b > x)) {
      from = b
      continue
    }
    const before = targetText[a - 1] ?? ''
    const after = targetText[b] ?? ''
    const wordChar = /[A-Za-z0-9_]/
    if ((wordChar.test(src[0]) && wordChar.test(before)) || (wordChar.test(src[src.length - 1]) && wordChar.test(after))) {
      from = b
      continue
    }
    if (src === 'a' && likelyArticle(targetText, a, b)) {
      from = b
      continue
    }
    out.push([a, b, tex])
    from = b
  }
  out.sort((a, b) => a[0] - b[0])
  return out
}

/** 把行内公式叠加到分段上：只替换完整落在同一个分段里的公式（搜索命中、批注高亮把公式切开的那种不处理，保持原文字）。 */
export function applyMath(segs: Seg[], ranges: Array<[number, number, string]>): Seg[] {
  if (ranges.length === 0) return segs
  const out: Seg[] = []
  let pos = 0
  for (const s of segs) {
    const end = pos + s.text.length
    let at = 0
    for (const [a, b, tex] of ranges) {
      if (a < pos || b > end || s.tex) continue
      if (a - pos > at) out.push({ ...s, text: s.text.slice(at, a - pos) })
      out.push({ ...s, text: s.text.slice(a - pos, b - pos), tex })
      at = b - pos
    }
    if (at === 0) out.push(s)
    else if (at < s.text.length) out.push({ ...s, text: s.text.slice(at) })
    pos = end
  }
  return out
}

/** 术语在正文里的匹配：英文词按词边界，全大写的缩写区分大小写，其余忽略大小写；符号之类的按原样。 */
export function termRegExp(t: string): RegExp {
  const word = /^[A-Za-z0-9][A-Za-z0-9 \-]*$/.test(t)
  const flags = t === t.toUpperCase() && /[A-Z]{2,}/.test(t) ? '' : 'i'
  return new RegExp(word ? `(?<![A-Za-z0-9])${escapeRe(t)}(?![A-Za-z0-9])` : escapeRe(t), flags)
}

/**
 * 在显示文字里标出术语表里的词（只标每个词在这一段里的第一次出现）：不改变文字内容，只把它切成单独的分段。
 * 英文词按词边界匹配（缩写区分大小写，其余忽略大小写）；已经是公式、批注、搜索命中的分段不动。
 */
export function applyTerms(segs: Seg[], terms: string[]): Seg[] {
  if (terms.length === 0) return segs
  const done = new Set<string>()
  const out: Seg[] = []
  for (const s of segs) {
    if (s.tex || s.annId || s.mark || s.term) {
      out.push(s)
      continue
    }
    let rest = s
    let guard = 0
    while (rest.text && guard++ < 40) {
      let best: { i: number; len: number; term: string } | null = null
      for (const t of terms) {
        if (done.has(t)) continue
        const m = termRegExp(t).exec(rest.text)
        if (m && (best === null || m.index < best.i || (m.index === best.i && t.length > best.len))) best = { i: m.index, len: t.length, term: t }
      }
      if (!best) break
      if (best.i > 0) out.push({ ...rest, text: rest.text.slice(0, best.i) })
      out.push({ ...rest, text: rest.text.slice(best.i, best.i + best.len), term: best.term })
      done.add(best.term)
      rest = { ...rest, text: rest.text.slice(best.i + best.len) }
    }
    if (rest.text) out.push(rest)
  }
  return out
}

/** 导出当前视图的纯文本：页与页之间用“—— 第 N 页 ——”分隔；参考文献放最后。 */
export function buildPlain(items: TextItem[], trans: Map<number, string>, view: TextView, opts: { showNoise: boolean }): string {
  const body = items.filter((i) => i.kind !== 'reference' && (opts.showNoise || i.kind !== 'figure_text'))
  const refs = items.filter((i) => i.kind === 'reference')
  const out: string[] = []
  let page = 0
  const emit = (it: TextItem): void => {
    if (it.page !== page) {
      page = it.page
      out.push(`—— 第 ${page} 页 ——`)
    }
    // 导出/复制是纯文本路径，不经过 TextReader 的样式标记清洗；旧缓存中的
    // PDB/PDI/PDNL 保护标记不能泄漏到导出的正文里。
    const rawT = trans.get(it.ord)
    const t = rawT === undefined ? undefined : stripTaggedFormat(rawT).text
    if (view === 'text') out.push(it.text)
    else if (view === 'target') out.push(t ?? it.text)
    else out.push(t ? `${it.text}\n${t}` : it.text)
  }
  body.forEach(emit)
  if (refs.length) {
    out.push('—— 参考文献 ——')
    for (const r of refs) out.push(r.text)
  }
  return out.join('\n\n')
}

/** 当前页：最后一个“顶部已经越过阅读线”的页（tops 为各页分节相对容器顶部的位置，按页码升序）。 */
export function pageAtLine(tops: Array<{ page: number; top: number }>, line: number): number {
  if (tops.length === 0) return 1
  // 不依赖顺序：阅读线上方最近的那个（位置相同取后面的）；都在线下面就取最靠上的
  let best: { page: number; top: number } | null = null
  for (const t of tops) if (t.top <= line && (!best || t.top >= best.top)) best = t
  return (best ?? tops.reduce((m, t) => (t.top < m.top ? t : m))).page
}

export const TEXT_SIZES = [14, 15, 16, 17, 18, 20, 22]
export function stepTextSize(size: number, dir: 1 | -1): number {
  const i = TEXT_SIZES.findIndex((s) => s >= size)
  const idx = Math.max(0, Math.min(TEXT_SIZES.length - 1, (i < 0 ? TEXT_SIZES.length - 1 : i) + dir))
  return TEXT_SIZES[idx]
}


/** PDF 页面上的一点（PDF 坐标）落在哪个段落里：先找包含这个点的段落，找不到就取这一页里离它最近的。 */
export function passageAtPoint(items: TextItem[], page: number, x: number, y: number, maxDist = Infinity): TextItem | null {
  let best: TextItem | null = null
  let bestD = Infinity
  for (const it of items) {
    if (it.page !== page || !it.bbox) continue
    const [x0, y0, x1, y1] = it.bbox
    if (x >= x0 && x <= x1 && y >= y0 && y <= y1) return it
    const dx = x < x0 ? x0 - x : x > x1 ? x - x1 : 0
    const dy = y < y0 ? y0 - y : y > y1 ? y - y1 : 0
    const d = Math.hypot(dx, dy)
    if (d < bestD && d <= maxDist) {
      bestD = d
      best = it
    }
  }
  return best
}
