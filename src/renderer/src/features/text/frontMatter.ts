/** 论文开头的“前置信息”（DOI、作者、单位、邮箱、收稿日期…）整理：显示层分类，不改数据库里的文字。 */
import type { TextItem } from '@/lib/api.text'
import { stripBroken, tidySpaces } from './textClean'

export interface FrontInfo {
  doi: { ord: number; text: string } | null
  dates: Array<{ ord: number; text: string }>
  /** 作者（已去掉单位角标与损坏符号） */
  authors: { ord: number; names: string[]; entries: AuthorEntry[] } | null
  /** 单位，一条一行；原文里“1College…. 2Department…”会被拆开 */
  affiliations: { ord: number; lines: string[] } | null
  emails: Array<{ ord: number; text: string }>
  other: Array<{ ord: number; text: string }>
  /** 摘要之后、正文之前的关键词/期刊元信息；不应挤进作者信息顶部 */
  postAbstract: Array<{ ord: number; text: string }>
  /** 被收进信息块的段落序号（正文里不再重复显示） */
  ords: Set<number>
}

export interface AuthorEntry {
  name: string
  /** 原文作者名后的单位编号、共同贡献/通讯作者符号，例如 ["*", "†", "1"]。 */
  markers: string[]
}

const FRONT_SECTIONS = new Set(['首部信息', 'front matter', 'frontmatter'])
const ABSTRACT_SECTIONS = new Set(['abstract', '摘要', 'summary'])

export function isFrontSection(title: string | null): boolean {
  return !!title && FRONT_SECTIONS.has(title.trim().toLowerCase())
}

export function isAbstractSection(title: string | null): boolean {
  return !!title && ABSTRACT_SECTIONS.has(title.trim().toLowerCase())
}

const DOI_RE = /^\s*(?:https?:\/\/(?:dx\.)?doi\.org\/\S+|doi:\s*\S+)\s*$/i
const DATE_RE = /^\s*(?:Received|Accepted|Published|Revised|Available online)\b/i
const EMAIL_RE = /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/
// 会议论文常把同一域名下的多个用户名写成 `{alice, bob}@example.com`。
// 它不是单个标准邮箱，但从读者角度仍是一个完整的联系方式，不能和机构名混在一起。
const CONTACT_RE = /\{[^{}]+\}@[\w-]+(?:\.[\w-]+)+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+/
// 机构行不一定包含 University/Institute：会议论文和工业研究论文常写成
// “Google Research, Brain Team”“FAIR at Meta”“AI Lab”或“Research Group”。
// 这些词只在首部信息分类中使用；作者拆分本身仍以姓名结构为准，避免把正文里的
// “research group”误识别成机构。
const AFFIL_RE = /\b(?:University|College|Institute|Department|Laborator(?:y|ies)|School|Academy|Hospital|Center|Centre|Faculty|Corporation|Inc\.|Ltd\.|Research|Researchers?|Laborator(?:y|ies)|Labs?|Team|Group|Foundation|Company|DeepMind|FAIR|Meta|Google|Microsoft|OpenAI|Amazon|NVIDIA|IBM)\b|大学|学院|研究所|研究院|实验室|学校|医院|中心|公司|科技|部门|系/i
const NUMBERED_AFFIL_RE = /(?:^|[\s.;])\d{1,2}\s*(?=[A-Z\u4e00-\u9fff])/g
const AFFIL_LOCATION_RE = /\b(?:USA|US|United States|UK|Canada|Australia|Seattle|Cambridge|Mountain View|[A-Z]{2})\b/i
const FRONT_BODY_PROSE_RE = /\b(?:conflicts?\s+of\s+interest|corresponding\s+author|is\s+(?:a|an)\s+(?:lecturer|professor|researcher|doctor|consultant|fellow|student|director|editor)|author\s+biograph)/i
// 会议论文的出版信息经常和作者/单位一起落在“首部信息”里；它们不是作者，
// 即使包含很多大写词、城市和年份，也不能交给 parseAuthors 猜姓名。
const PUBLICATION_RE = /\b(?:proceedings|conference|copyright|pmlr|journal|volume|issue|published\s+by|vancouver)\b|\b(?:19|20)\d{2}\b/i
const POST_ABSTRACT_META_RE = /^\s*(?:keywords?|key\s*words?|index terms|关键词|royal college of anaesthetists\s+cpd\s+matrix|cpd\s+matrix)\b/i
const POST_ABSTRACT_CONTINUATION_RE = /^\s*(?:[A-Z]?\d{1,3}|\d{1,3}[A-Z]\d{1,3})\s*$/

function looksLikeNumberedAffiliation(text: string): boolean {
  const clean = tidySpaces(stripBroken(text))
  if (!clean || FRONT_BODY_PROSE_RE.test(clean)) return false
  const marks = clean.match(NUMBERED_AFFIL_RE)?.length ?? 0
  if (marks >= 2) return AFFIL_RE.test(clean) || AFFIL_LOCATION_RE.test(clean)
  return marks === 1 && AFFIL_RE.test(clean)
}

const NAME_TOKEN_RE = /^(?:[A-ZÀ-ÖØ-Þ][\p{L}'’.-]*|[A-Z]\.)$/u

/**
 * 首页文字层有时把作者名单和编号单位合成一个块：
 * “... Farajtabar1† 1Apple 2Washington State University”。
 * 先按结构拆开，避免单位词把整块误归为单位。
 */
function splitAuthorAffiliation(text: string): { authorText: string; affiliationText: string } | null {
  const clean = stripBroken(text)
  const marker = /(?<![A-Za-z0-9])\d{1,2}(?=\s*[A-Za-z\u4e00-\u9fff])/gu
  for (const match of clean.matchAll(marker)) {
    const start = match.index ?? -1
    if (start <= 0) continue
    const suffix = clean.slice(start)
    if (!AFFIL_RE.test(suffix)) continue
    const authorText = clean.slice(0, start).trim()
    if (AFFIL_RE.test(authorText)) continue
    // 这里只做结构门槛，不用机构名称白名单；作者前缀至少能解析出两位
    // 姓名，才允许把后半截判为单位。parseAuthorsCore 不会再次调用本函数。
    if (parseAuthorsCore(authorText).length < 2) continue
    return { authorText, affiliationText: suffix.trim() }
  }
  return null
}

/** 作者行：去掉单位角标数字、“✉”及提取损坏的符号，用逗号/“and”拆成名字。 */
function parseAuthorsCore(line: string): string[] {
  const clean = stripBroken(line)
    // 作者行常把 IEEE/ACM 职级写在作者之间（例如“Farshad Arvin,
    // Senior Member, IEEE, and Junyan Hu”）；这些是作者资历，不是作者名。
    .replace(/,?\s*(?:Senior\s+Member|Life\s+Fellow|Fellow|Member)(?:\s*,\s*(?:IEEE|ACM))?/gi, ' ')
    .replace(/[✉*∗†‡§¶]/g, ' ')
    // 单位角标既可能独立出现，也可能紧贴姓氏；它不是作者名的一部分。
    .replace(/(?<![A-Za-z])\d{1,2}(?![A-Za-z])/g, ' ')
    .replace(/(?<=[A-Za-z])\d{1,2}(?=\s|$)/g, ' ')
    .replace(/\s+/g, ' ')
  const pieces = clean.split(/\s*(?:,|;|\band\b|&)\s*/i).map((s) => s.trim()).filter(Boolean)
  const out: string[] = []
  for (const piece of pieces) {
    const tokens = piece.split(/\s+/).filter(Boolean)
    // 没有逗号/and 的作者行（常见于会议论文）：连续的“名 姓 名 姓”
    // 仍然按姓名拆开；带中间缩写时保留三词姓名。
    if (pieces.length === 1 && tokens.length >= 4 && tokens.every((token) => NAME_TOKEN_RE.test(token))) {
      for (let i = 0; i < tokens.length;) {
        const take = i + 2 < tokens.length && /^[A-Z]\.$/.test(tokens[i + 1]) ? 3 : 2
        out.push(tokens.slice(i, i + take).join(' '))
        i += take
      }
    } else {
      out.push(piece.replace(/^[\d\s,]+|[\d\s,]+$/g, '').trim())
    }
  }
  return out.filter((s) => /\p{L}{2,}/u.test(s) && s.length <= 60)
}

export function parseAuthors(line: string): string[] {
  return parseAuthorsCore(splitAuthorAffiliation(line)?.authorText ?? line)
}

function authorMarkers(text: string): string[] {
  const out: string[] = []
  const tokens = text.match(/[\p{L}]+|[∗*†‡§¶♯#⋆★☯✉+]|\d{1,2}/gu) ?? []
  for (const token of tokens) {
    if (/^[\p{L}]+$/u.test(token)) break
    out.push(token)
  }
  return [...new Set(out)]
}

/** 解析作者名及其后的单位/贡献角标；姓名拆分仍复用 parseAuthors 的通用规则。 */
export function parseAuthorEntries(line: string): AuthorEntry[] {
  const mixed = splitAuthorAffiliation(line)
  const source = mixed?.authorText ?? line
  const names = parseAuthorsCore(source)
  const clean = stripBroken(source)
  const out: AuthorEntry[] = []
  let cursor = 0
  for (const name of names) {
    const at = clean.toLocaleLowerCase().indexOf(name.toLocaleLowerCase(), cursor)
    if (at < 0) {
      out.push({ name, markers: [] })
      continue
    }
    const after = at + name.length
    const next = names.slice(out.length + 1).map((n) => clean.toLocaleLowerCase().indexOf(n.toLocaleLowerCase(), after)).find((p) => p >= 0)
    const gap = clean.slice(after, next ?? clean.length)
    out.push({ name, markers: authorMarkers(gap) })
    cursor = after
  }
  return out
}

/** “1College of A. 2Department of B.” → 逐条单位。 */
export function parseAffiliations(text: string): string[] {
  let clean = tidySpaces(stripBroken(text).replace(/\s+/g, ' '))
  // 首页常把贡献说明/通讯作者和第一条单位粘在同一行；这些说明不是单位，
  // 但后面的“1University…”或“1北京大学…”仍要保留。
  const firstNumbered = clean.search(/(?:^|\s)\d{1,2}(?=[A-Z\u4e00-\u9fff])/)
  if (firstNumbered > 0) {
    const prefix = clean.slice(0, firstNumbered).trim()
    if (/(?:equal contribution|contributed equally|correspondence|通讯|贡献|邮箱)/i.test(prefix) || EMAIL_RE.test(prefix)) {
      clean = clean.slice(firstNumbered).trim()
    }
  }
  const parts = clean.split(/(?:(?<=\.)\s+|\s+)(?=\d{1,2}(?=[A-Z\u4e00-\u9fff]))/).map((s) => s.trim())
  const lines = parts.filter(Boolean)
  return lines.length > 0 ? lines : [clean]
}

function cleanAffiliationLineForDisplay(line: string): string {
  return line
    // 裸邮箱、花括号邮箱和“e-mail:”都属于联系方式，不应留在机构文字里。
    .replace(/\{[^{}]+\}@[\w.-]+\.[A-Za-z]{2,}/g, '')
    .replace(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, '')
    .replace(/\s*\(\s*(?:e-?mail|email)\s*:[\s\S]*$/i, '')
    .replace(/\s*\b(?:e-?mail|email)\s*:\s*[\w.+-]+@[\w-]+(?:\.[\w-]+)+[\s\S]*$/i, '')
    .replace(/\s+/g, ' ')
    .replace(/\s*[,;,:]\s*$/, '')
    .trim()
}

function hasAffiliationPrefix(text: string): boolean {
  const firstEmail = text.search(CONTACT_RE)
  const prefix = firstEmail >= 0 ? text.slice(0, firstEmail) : text
  const cleanPrefix = prefix.replace(/[{}(),;:]+/g, ' ').replace(/\s+/g, ' ').trim()
  return cleanPrefix.length >= 2 && AFFIL_RE.test(cleanPrefix)
}

function mergeAffiliationContinuations(lines: string[]): string[] {
  const merged: string[] = []
  for (const raw of lines) {
    const line = cleanAffiliationLineForDisplay(raw)
    if (!line) continue
    const previous = merged.at(-1)
    // PDF 两栏/换行经常把 `DH1 3LE` 拆成两条；只有在上一条以数字结尾、
    // 下一条是邮编样式的数字+大写字母时合并，避免吞掉真正的“2Department …”。
    const postcodeContinuation = previous != null && /\d$/.test(previous) && /^\d{1,2}[A-Z]{2,3}\b/.test(line)
    if (postcodeContinuation) merged[merged.length - 1] = `${previous} ${line}`
    else merged.push(line)
  }
  return merged
}

export interface Split {
  front: FrontInfo | null
  /** 摘要段落（按原顺序） */
  abstract: TextItem[]
  /** 摘要与信息块之外的所有段落（含它们之间的正文） */
  rest: TextItem[]
}

/**
 * 把“首部信息”章节的段落整理成信息块，把“Abstract”章节的段落单独拿出来。
 * 没有这两个章节（扫描、版式特殊）时原样返回，不做猜测。
 */
export function splitFront(items: TextItem[]): Split {
  // kind 为 front 的是解析时认出的首页作者信息（通讯作者、单位、版权许可），不管落在哪个章节都归进信息块
  // 但首页底部的作者简介/利益冲突脚注不是作者单位；把它留在原来的阅读流里，
  // 否则会被 FrontBlock 提前显示成“单位”或作者元信息。
  // 首页底部的作者简介/利益冲突脚注（含 "corresponding author/conflict…"）不是作者单位，
  // 留在阅读流里；但 IEEE/期刊的收稿信息（"Received … accepted …"）也是 front 且常带
  // "corresponding author" 尾注，它是论文元信息而非正文，应归进首部信息块的日期行。
  const lateFrontOrds = new Set(items.filter((i) => i.kind === 'front' && i.text.trim().length >= 100 && FRONT_BODY_PROSE_RE.test(i.text) && !DATE_RE.test(tidySpaces(stripBroken(i.text)))).map((i) => i.ord))
  // 旧缓存兼容：部分解析器把“1Google Research … 2MIT … 3Google DeepMind …”
  // 存成正文段落，因为第一家机构名没有 University/Institute 等固定关键词。
  // 只在摘要/首个长正文之前、首页的编号机构行上启用，避免把正文里的编号列表搬到首部。
  const abstractOrd = items.find((i) => isAbstractSection(i.section_title))?.ord ?? null
  const firstBodyOrd = items.find((i) =>
    i.kind === 'paragraph' && i.page <= 1 && !isFrontSection(i.section_title) &&
    !looksLikeNumberedAffiliation(i.text) && i.text.trim().length >= 160
  )?.ord ?? null
  const frontBoundary = abstractOrd ?? firstBodyOrd ?? Number.POSITIVE_INFINITY
  const legacyAffiliationOrds = new Set(items.filter((i) =>
    i.kind === 'paragraph' && i.page <= 1 && i.ord < frontBoundary && looksLikeNumberedAffiliation(i.text)
  ).map((i) => i.ord))
  const baseFrontItems = items.filter((i) =>
    !lateFrontOrds.has(i.ord) && (i.kind === 'front' || (i.kind === 'paragraph' && isFrontSection(i.section_title)) || legacyAffiliationOrds.has(i.ord))
  )
  // 兼容旧缓存：旧版本可能把摘要后的 Keywords/CPD 留在 Abstract 章节，
  // 不能要求用户先重新解析才能恢复正确的首屏顺序。
  const postAbstractOrds = new Set<number>()
  let postAbstractContinuation = false
  for (const it of items) {
    const text = tidySpaces(stripBroken(it.text))
    const eligibleSection = isFrontSection(it.section_title) || isAbstractSection(it.section_title) || it.kind === 'front'
    if (!eligibleSection) {
      postAbstractContinuation = false
      continue
    }
    if (POST_ABSTRACT_META_RE.test(text)) {
      postAbstractOrds.add(it.ord)
      postAbstractContinuation = true
    } else if (postAbstractContinuation && POST_ABSTRACT_CONTINUATION_RE.test(text)) {
      postAbstractOrds.add(it.ord)
      postAbstractContinuation = false
    } else if (!isFrontSection(it.section_title) && it.kind !== 'front') {
      postAbstractContinuation = false
    }
  }
  const frontItems = items.filter((i) => baseFrontItems.includes(i) || postAbstractOrds.has(i.ord))
  const cachedAbstractTailOrd = items.find((i) => postAbstractOrds.has(i.ord) && isAbstractSection(i.section_title))?.ord ?? null
  const abstract = items.filter((i) =>
    i.kind === 'paragraph' && isAbstractSection(i.section_title) && !postAbstractOrds.has(i.ord) &&
    (cachedAbstractTailOrd === null || i.ord < cachedAbstractTailOrd)
  )
  let front: FrontInfo | null = null
  if (frontItems.length > 0) {
    front = { doi: null, dates: [], authors: null, affiliations: null, emails: [], other: [], postAbstract: [], ords: new Set() }
    postAbstractContinuation = false
    for (const it of frontItems) {
      const text = tidySpaces(stripBroken(it.text))
      front.ords.add(it.ord)
      if (POST_ABSTRACT_META_RE.test(text)) {
        front.postAbstract.push({ ord: it.ord, text })
        postAbstractContinuation = true
      } else if (postAbstractContinuation && POST_ABSTRACT_CONTINUATION_RE.test(text)) {
        front.postAbstract.push({ ord: it.ord, text })
        postAbstractContinuation = false
      } else if (DOI_RE.test(text)) {
        postAbstractContinuation = false
        front.doi ??= { ord: it.ord, text }
      }
      else if (DATE_RE.test(text)) front.dates.push({ ord: it.ord, text })
      else if (PUBLICATION_RE.test(text)) {
        postAbstractContinuation = false
        front.other.push({ ord: it.ord, text })
      } else if (splitAuthorAffiliation(text)) {
        // 作者和单位被 PDF 合并成一个文本块时，先分别入账；否则下面的
        // AFFIL_RE 分支会把整块（包括作者）都显示成“单位”。
        postAbstractContinuation = false
        const mixed = splitAuthorAffiliation(text)!
        const entries = parseAuthorEntries(mixed.authorText)
        if (entries.length > 0) {
          const current = front.authors?.entries ?? []
          const merged = [...current.map((entry) => ({ name: entry.name, markers: [...entry.markers] }))]
          for (const entry of entries) {
            const old = merged.find((item) => item.name.toLocaleLowerCase() === entry.name.toLocaleLowerCase())
            if (old) old.markers = [...new Set([...old.markers, ...entry.markers])]
            else merged.push({ name: entry.name, markers: [...entry.markers] })
          }
          front.authors = { ord: front.authors?.ord ?? it.ord, names: merged.map((entry) => entry.name), entries: merged }
        }
        front.affiliations ??= { ord: it.ord, lines: [] }
        front.affiliations.lines = mergeAffiliationContinuations([
          ...front.affiliations.lines,
          ...parseAffiliations(mixed.affiliationText),
        ])
        const mails = mixed.affiliationText.match(new RegExp(CONTACT_RE.source, 'g'))
        if (mails) for (const e of mails) front.emails.push({ ord: it.ord, text: e })
      } else if (/^\d{1,2}\s*[A-Z]/.test(text) || AFFIL_RE.test(text) || (CONTACT_RE.test(text) && hasAffiliationPrefix(text))) {
        postAbstractContinuation = false
        front.affiliations ??= { ord: it.ord, lines: [] }
        front.affiliations.lines = mergeAffiliationContinuations([
          ...front.affiliations.lines,
          ...parseAffiliations(text),
        ])
        const mails = text.match(new RegExp(CONTACT_RE.source, 'g'))
        if (mails) for (const e of mails) front.emails.push({ ord: it.ord, text: e })
      } else if (CONTACT_RE.test(text) && text.length < 200) {
        postAbstractContinuation = false
        const mails = text.match(new RegExp(CONTACT_RE.source, 'g'))
        for (const e of mails ?? []) front.emails.push({ ord: it.ord, text: e })
      }
      else if (text.length <= 400) {
        postAbstractContinuation = false
        const entries = parseAuthorEntries(it.text)
        if (entries.length > 0) {
          const current = front.authors?.entries ?? []
          const merged = [...current.map((entry) => ({ name: entry.name, markers: [...entry.markers] }))]
          for (const entry of entries) {
            const old = merged.find((item) => item.name.toLocaleLowerCase() === entry.name.toLocaleLowerCase())
            if (old) old.markers = [...new Set([...old.markers, ...entry.markers])]
            else merged.push({ name: entry.name, markers: [...entry.markers] })
          }
          front.authors = { ord: front.authors?.ord ?? it.ord, names: merged.map((entry) => entry.name), entries: merged }
        } else front.other.push({ ord: it.ord, text })
      } else {
        postAbstractContinuation = false
        front.other.push({ ord: it.ord, text })
      }
    }
  }
  const taken = new Set<number>([...(front ? front.ords : []), ...abstract.map((a) => a.ord)])
  const rest = items.filter((i) => !taken.has(i.ord)).map((i) => {
    // 旧缓存的摘要后引言仍可能带着 Abstract 章节名；它已经不是摘要，
    // 显示层把它归回隐式正文，避免正文开头再次出现一个假的 Abstract 标题。
    if (lateFrontOrds.has(i.ord)) {
      // 不设置新的章节键：这样它会紧跟图注显示，但不会把后面的正文
      // 错误地切到“正文”再触发一次 Cardiac output 标题。
      return { ...i, section_title: null, section_id: null }
    }
    if (cachedAbstractTailOrd !== null && i.ord > cachedAbstractTailOrd && isAbstractSection(i.section_title)) {
      return { ...i, section_title: '正文', section_id: null }
    }
    return i
  })
  return { front, abstract, rest }
}
