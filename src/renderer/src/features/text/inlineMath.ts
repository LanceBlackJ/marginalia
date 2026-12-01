/**
 * 正文里夹着的行内数学：只处理几种高置信度的写法，拿不准的一律不动（原样显示提取出的文字）。
 *  1. 单个希腊字母（σ、γ、ε…），前后不是字母：渲染成数学斜体；
 *  2. 带下划线的下标变量（v_i、x_{ij}、G_t）；
 *  3. 复杂度记号 O(…)，括号里只有变量、|·|、log 和运算符，并且至少含 | 、log 或 ^ 之一。
 * “显示原始提取文字”打开时不调用本函数。
 */

export type MathPiece = { text: string } | { tex: string; src: string }

const GREEK_COMMAND_RE = /\\(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\s+[A-Za-z]{2,}\b/

/** 通用公式安全闸门：字体映射异常形成“希腊命令 + 裸英文单词”时不渲染伪公式。 */
export function isSafeInlineTex(tex: string): boolean {
  const t = tex.trim()
  // 题目编号、列表编号和图注里的“(3)”不是数学表达式。解析器有时会把
  // 这类短片段和真正公式一起写进 math_json，统一在最后一道闸门丢弃。
  if (/^[\(\[（【]?\s*\d+(?:\.\d+)?\s*[\)\]）】]?$/.test(t)) return false
  // 单个拉丁字母在单词中不应渲染为公式（如 states 中 s、parent 中 r），但独立使用的字母变量应该渲染
  // 仅在从更广泛的上下文无法判断时，才过滤单个字母。这里先保持渲染，避免误过滤重要变量
  // 位置判断将在 canonical 渲染阶段处理
  return !GREEK_COMMAND_RE.test(t)
}

const GREEK: Record<string, string> = {
  α: '\\alpha', β: '\\beta', γ: '\\gamma', δ: '\\delta', ε: '\\epsilon', ϵ: '\\epsilon', ζ: '\\zeta', η: '\\eta', θ: '\\theta',
  λ: '\\lambda', μ: '\\mu', ν: '\\nu', ξ: '\\xi', π: '\\pi', ρ: '\\rho', σ: '\\sigma', τ: '\\tau', φ: '\\phi', χ: '\\chi', ψ: '\\psi', ω: '\\omega',
  Γ: '\\Gamma', Δ: '\\Delta', Θ: '\\Theta', Λ: '\\Lambda', Ξ: '\\Xi', Π: '\\Pi', Σ: '\\Sigma', Φ: '\\Phi', Ψ: '\\Psi', Ω: '\\Omega'
}

// 以“不是字母数字”开头（或开头）、以“不是字母数字”结尾（或结尾）的单个希腊字母：用前瞻/后顾，不消耗边界字符
const GREEK_RE = new RegExp(`(?<![A-Za-z0-9_])([${Object.keys(GREEK).join('')}])(?![A-Za-z0-9_])`, 'gu')
const SUBSCRIPT_RE = /(?<![A-Za-z0-9_\\])([A-Za-z])_(?:\{([A-Za-z0-9,]{1,4})\}|([A-Za-z0-9]{1,3}))(?![A-Za-z0-9_])/gu
const POWER_RE = /(?<![A-Za-z0-9_\\])((?:\d+(?:\.\d+)?|[A-Za-z]))\^(\{[A-Za-z0-9,*+\-]{1,12}\}|[A-Za-z0-9*]{1,12})(?![A-Za-z0-9_])/gu
const DELIMITED_LATEX_RE = /(?:\$([^$\n]+)\$|\\\(([\s\S]*?)\\\))/gu
// 翻译或 MinerU 有时保留完整的裸 TeX 分组，例如
// `\left[p_k^{\{2\}}\quad p_k^{\{3\}}\right]^{T}`。它不是普通单个下标命中，
// 必须整体交给 KaTeX，否则命令会直接作为正文显示。
const RAW_DELIMITED_TEX_RE = /\\left\s*(?:\(|\[|\{)[\s\S]{1,480}?\\right\s*(?:\)|\]|\})(?:\s*\^\s*\{[^\n]{1,24}\})?/gu
// 翻译模型还会输出没有定界符的短公式，例如 “d\\cdot s” 或 “d · s”。
// 只允许少量数学原子和运算符，并要求至少出现 LaTeX 运算符、Unicode 运算符或上下标，避免把英文连字符误判成公式。
const RAW_MATH_GROUP = String.raw`(?:\([A-Za-z0-9,+\-−–·∙⋅=<>≤≥≠≈∈∉≡ ]{1,32}\)|\[[A-Za-z0-9,+\-−–·∙⋅=<>≤≥≠≈∈∉≡ ]{1,32}\])`
const RAW_MATH_ATOM = String.raw`(?:[A-Za-z](?:_(?:\{[A-Za-z0-9,]{1,8}\}|[A-Za-z0-9]{1,4})|\^(?:\{[A-Za-z0-9,+\-]{1,12}\}|[A-Za-z0-9]{1,12}))?|\d+(?:\.\d+)?|${RAW_MATH_GROUP}|\\(?:alpha|beta|gamma|delta|epsilon|theta|lambda|mu|nu|pi|rho|sigma|tau|phi|chi|psi|omega))`
const RAW_MATH_OPERATOR = String.raw`(?:\\(?:cdot|times|pm|mp|leq?|geq?|neq|approx|sim|in|notin|mid)|[·∙⋅×±≤≥≠≈∈∉≡−–=+\-*/])`
const RAW_SYMBOL_MATH_RE = new RegExp(`(?<![A-Za-z0-9_])(${RAW_MATH_ATOM}(?:\\s*${RAW_MATH_OPERATOR}\\s*${RAW_MATH_ATOM}){1,4})(?![A-Za-z0-9_])`, 'gu')
// 论文正文常把“函数名(数学参数)”写成无定界符文本。函数名不固定，
// 因此只按结构识别：参数中必须出现逗号、下标、幂或 TeX/数学运算符，
// 避免把普通的“method(x)”误判成公式，同时覆盖 Ball、GCC、corr 等任意函数名。
const RAW_FUNCTION_MATH_RE = /(?<![\p{L}\p{N}_])([A-Za-z]{2,})\(([A-Za-z0-9_{} ,\\^+\-*/=<>≤≥≠≈∈∉]{1,80})\)(?![\p{L}\p{N}_])/gu
// O( … )：内部只允许字母数字、| + - * / ^ , . 空格和一层括号
const BIGO_RE = /(?<![\p{L}\p{N}])O\(((?:[A-Za-z0-9|+\-*/^,. ]|\([A-Za-z0-9|+\-*/^,. ]*\))+)\)/gu

// Unicode 上下标字符 → ASCII 等价。PDF 文字层常把 ``p_k`` 线性化成 ``pₖ``（下标 Unicode），
// 把 ``x^2`` 线性化成 ``x²``。这些在正文里与普通文字相邻时不应被误判，但紧跟在
// 单个字母/希腊字母后面时几乎必然是数学上下标。
const UNICODE_SUBSCRIPT: Record<string, string> = {
  '₀': '0', '₁': '1', '₂': '2', '₃': '3', '₄': '4',
  '₅': '5', '₆': '6', '₇': '7', '₈': '8', '₉': '9',
  'ₐ': 'a', 'ₑ': 'e', 'ₒ': 'o', 'ₓ': 'x', 'ₔ': 'e',
  'ᵢ': 'i', 'ᵣ': 'r', 'ᵤ': 'u', 'ᵥ': 'v',
  'ₛ': 's', 'ₜ': 't',
  'ᵦ': 'β', 'ᵧ': 'γ', 'ᵨ': 'ρ', 'ᵩ': 'φ', 'ᵪ': 'χ',
}
const UNICODE_SUPERSCRIPT: Record<string, string> = {
  '⁰': '0', '¹': '1', '²': '2', '³': '3', '⁴': '4',
  '⁵': '5', '⁶': '6', '⁷': '7', '⁸': '8', '⁹': '9',
  '⁺': '+', '⁻': '-', '⁼': '=', '⁽': '(', '⁾': ')',
  'ᵃ': 'a', 'ᵇ': 'b', 'ᶜ': 'c', 'ᵈ': 'd', 'ᵉ': 'e',
  'ᶠ': 'f', 'ᵍ': 'g', 'ʰ': 'h', 'ⁱ': 'i', 'ʲ': 'j',
  'ᵏ': 'k', 'ˡ': 'l', 'ᵐ': 'm', 'ⁿ': 'n', 'ᵒ': 'o',
  'ᵖ': 'p', 'ʳ': 'r', 'ˢ': 's', 'ᵗ': 't', 'ᵘ': 'u',
  'ᵛ': 'v', 'ʷ': 'w', 'ʸ': 'y', 'ᶻ': 'z',
}

function normalizeUnicodeMathChar(ch: string): string {
  if (ch in UNICODE_SUBSCRIPT) return UNICODE_SUBSCRIPT[ch]
  if (ch in UNICODE_SUPERSCRIPT) return UNICODE_SUPERSCRIPT[ch]
  return ch
}

// 单个字母/希腊字母紧跟一个或多个 Unicode 上下标：``pₖ``、``τ₁``、``x²``。
// 只在前面是单个基字符时触发，避免把普通的单词缩写误判。
const UNICODE_SCRIPT_RE = new RegExp(
  `(?<![A-Za-z0-9_])([A-Za-z${Object.keys(GREEK).join('')}])([${Object.keys(UNICODE_SUBSCRIPT).join('')}${Object.keys(UNICODE_SUPERSCRIPT).join('')}]{1,8})(?![A-Za-z0-9_])`,
  'gu'
)

// 某些 PDF 的文字层会把 `p_k^1` 线性化成 `p1k`。仅在向量方括号
// 或明确的变量语境中恢复上下标，避免把普通的单词/编号误判成公式。
const COMPACT_VECTOR_RE = /(?<![A-Za-z0-9_])\[((?:[A-Za-z])\d{1,2}(?:[A-Za-z])(?:[*∗])?)(?:\s+((?:[A-Za-z])\d{1,2}(?:[A-Za-z])(?:[*∗])?))+\]\s*(?:\^\s*)?T\b/gu
const COMPACT_COMPONENT_RE = /^(?<base>[A-Za-z])(?<power>\d{1,2})(?<index>[A-Za-z])(?<star>[*∗])?$/
const COMPACT_INDEX_RE = /(?<![A-Za-z0-9_])([A-Za-z])([A-Za-z])[*∗](?![A-Za-z0-9_])/gu

function compactComponentTex(raw: string): string | null {
  const m = COMPACT_COMPONENT_RE.exec(raw)
  if (!m?.groups) return null
  const index = `${m.groups.index}${m.groups.star ? '^*' : ''}`
  return `${m.groups.base}_{${index}}^{${m.groups.power}}`
}

function compactIndexTex(raw: string): string | null {
  const match = raw.match(/^([A-Za-z])([A-Za-z])[*∗]$/)
  if (!match) return null
  return `${match[1]}_{${match[2]}^*}`
}

function compactVectorTex(raw: string): string | null {
  const match = raw.match(/^\[([^\]]+)\]\s*(?:\^\s*)?T$/)
  if (!match) return null
  const entries = match[1].trim().split(/\s+/).map(compactComponentTex)
  if (entries.length < 2 || entries.some((entry): entry is null => entry == null)) return null
  return `\\left[${entries.join('\\;')}\\right]^{T}`
}

function compactMathHits(text: string): Hit[] {
  const out: Hit[] = []
  const occupied: Array<[number, number]> = []
  for (const m of text.matchAll(COMPACT_VECTOR_RE)) {
    const tex = compactVectorTex(m[0])
    if (!tex) continue
    out.push({ start: m.index!, end: m.index! + m[0].length, tex })
    occupied.push([m.index!, m.index! + m[0].length])
  }
  for (const m of text.matchAll(COMPACT_INDEX_RE)) {
    const tex = compactIndexTex(m[0])
    if (!tex) continue
    out.push({ start: m.index!, end: m.index! + m[0].length, tex })
    occupied.push([m.index!, m.index! + m[0].length])
  }
  for (const m of text.matchAll(/(?<![A-Za-z0-9_])([A-Za-z]\d{1,2}[A-Za-z][*∗]?)(?![A-Za-z0-9_])/gu)) {
    const start = m.index!
    const end = start + m[0].length
    if (occupied.some(([a, b]) => start < b && end > a)) continue
    const before = text.slice(Math.max(0, start - 36), start)
    const after = text.slice(end, Math.min(text.length, end + 36))
    // 典型的“the p1k for tracking”/“component p1k”语境；不对任意
    // 三字符标识符开启全局公式化。
    if (!/(?:\b(?:the|a|an|component|components|coordinate|variable|denote|denotes|where|vector)\s*)$/i.test(before)
      && !/[=[,]\s*$/.test(before)
      && !/(?:\b(?:for|as|is|to|of)\s+(?:tracking|control|safety|avoidance|constraints?|the\s+(?:tangential|transverse|coordinate|component))\b|为(?:切向|横向|坐标|分量)|(?:以|用于|为)\s*(?:实现|完成|跟踪|控制|确保|安全|约束))/i.test(after)) continue
    const tex = compactComponentTex(m[0])
    if (tex) out.push({ start, end, tex })
  }
  return out
}

/** 与后端保持一致：清掉不改变数学含义的 PDF/模型转写噪声。 */
export function normalizeInlineTex(tex: string): string {
  let t = tex.normalize('NFKC').trim()
  // OCR/翻译偶尔把 \mathrm 截成 \mathr；这是明确的 TeX 命令截断，
  // 统一修复后再交给 KaTeX，避免公式以反斜杠文本显示。
  t = t.replace(/\\mathr(?=\s*\{)/g, '\\mathrm')
  t = t.replace(/[\u0001\u0003]\s*([A-Za-z])/g, '\\bar{$1}')
  t = t.replace(/([A-Za-z])[¯ˉ‾]/g, '\\bar{$1}')
  t = t.replace(/'+(?=\s*})/g, '')
  t = t.replace(/\\partial\s+\\([A-Za-z]+)\s+([A-Za-z]{2,})(?=\s*[([{|])/g, (_all, command: string, tail: string) => `\\partial ${command[0].toUpperCase()}${tail}`)
  return t.replace(/\s+/g, ' ')
}

export function normalizeInlineText(text: string): string {
  let t = text.replace(/\\mathr(?=\s*\{)/g, '\\mathrm').replace(/[\u0001\u0003]\s*([A-Za-z])/g, '\\bar{$1}').replace(/([A-Za-z])[¯ˉ‾]/g, '\\bar{$1}')
  t = t.replace(/'+(?=\s*})/g, '')
  return t.replace(/\\partial\s+\\([A-Za-z]+)\s+([A-Za-z]{2,})(?=\s*[([{|])/g, (_all, command: string, tail: string) => `\\partial ${command[0].toUpperCase()}${tail}`)
}

interface Hit {
  start: number
  end: number
  tex: string
}

function bigOTex(inner: string): string | null {
  if (!/[|^]|log/.test(inner)) return null // 没有 |·|、^、log：可能只是 O(1) 之类普通文字，不动
  if (inner.length > 60) return null
  const body = inner.replace(/log/g, '\\log ').replace(/\*/g, '\\cdot ').replace(/\s+/g, ' ').trim()
  return `O(${body})`
}

function normalizeRawMathTex(tex: string): string {
  return normalizeInlineTex(tex)
    .replace(/\s*[·∙⋅]\s*/g, ' \\cdot ')
    .replace(/\s*×\s*/g, ' \\times ')
    .replace(/\s*±\s*/g, ' \\pm ')
    .replace(/\s*[−–]\s*/g, ' - ')
    .replace(/\s*≤\s*/g, ' \\le ')
    .replace(/\s*≥\s*/g, ' \\ge ')
    .replace(/\s*≠\s*/g, ' \\ne ')
    .replace(/\s*≈\s*/g, ' \\approx ')
    .replace(/\s*∈\s*/g, ' \\in ')
    .replace(/\s*∉\s*/g, ' \\notin ')
    .replace(/\s*≡\s*/g, ' \\equiv ')
}

const RAW_TEX_COMMANDS = new Set([
  'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta', 'theta', 'lambda', 'mu', 'nu', 'xi', 'pi', 'rho',
  'sigma', 'tau', 'phi', 'chi', 'psi', 'omega', 'mathrm', 'mathit', 'mathbf', 'mathbb', 'mathcal', 'operatorname',
  'text', 'bar', 'overline', 'hat', 'tilde', 'vec', 'dot', 'ddot', 'frac', 'dfrac', 'tfrac', 'sqrt', 'sum', 'prod',
  'int', 'partial', 'nabla', 'cdot', 'times', 'pm', 'mp', 'le', 'leq', 'ge', 'geq', 'neq', 'approx', 'sim', 'in',
  'notin', 'mid', 'vert', 'Vert', 'left', 'right', 'log', 'ln', 'exp', 'sin', 'cos', 'tan', 'max', 'min'
])

function consumeGroup(text: string, start: number): number {
  if (text[start] !== '{') return start
  let depth = 0
  let escaped = false
  for (let i = start; i < text.length; i++) {
    const ch = text[i]
    if (escaped) {
      escaped = false
      continue
    }
    if (ch === '\\') {
      escaped = true
    } else if (ch === '{') {
      depth++
    } else if (ch === '}' && --depth === 0) {
      return i + 1
    }
  }
  return start
}

function consumeScript(text: string, start: number): number {
  if (text[start] !== '_' && text[start] !== '^') return start
  let i = start + 1
  while (/\s/.test(text[i] ?? '')) i++
  if (text[i] === '{') return consumeGroup(text, i)
  return i < text.length && /[A-Za-z0-9+*()\-]/.test(text[i]) ? i + 1 : start
}

/** 只提取 TeX 命令自己的参数/上下标，不能把命令后面的整句英文吞成一个公式。 */
function rawLatexHits(text: string): Hit[] {
  const out: Hit[] = []
  const occupied: Array<[number, number]> = []
  const commandRe = /\\([A-Za-z]+)/g
  const bareAllowed = new Set(['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'theta', 'lambda', 'mu', 'nu', 'xi', 'pi', 'rho', 'sigma', 'tau', 'phi', 'chi', 'psi', 'omega', 'partial', 'nabla', 'sum', 'prod', 'int'])
  for (const m of text.matchAll(commandRe)) {
    const command = m[1]
    if (!RAW_TEX_COMMANDS.has(command)) continue
    let end = m.index! + m[0].length
    let cursor = end
    let hasArgument = false
    while (cursor < text.length) {
      let probe = cursor
      while (/\s/.test(text[probe] ?? '')) probe++
      if (text[probe] === '{') {
        const after = consumeGroup(text, probe)
        if (after === probe) break
        end = after
        cursor = after
        hasArgument = true
        continue
      }
      if (text[probe] === '_' || text[probe] === '^') {
        const after = consumeScript(text, probe)
        if (after === probe) break
        end = after
        cursor = after
        hasArgument = true
        continue
      }
      break
    }
    if (!hasArgument && !bareAllowed.has(command)) continue
    if (occupied.some(([a, b]) => m.index! < b && end > a)) continue
    const tex = normalizeInlineTex(text.slice(m.index!, end))
    if (tex && isSafeInlineTex(tex)) {
      out.push({ start: m.index!, end, tex })
      occupied.push([m.index!, end])
    }
  }
  return out
}

/** 把一段普通文字切成“文字 / 行内公式”交替的片段。没有可处理的写法时返回单个文字片段。 */
export function splitInlineMath(text: string): MathPiece[] {
  text = normalizeInlineText(text)
  const hits: Hit[] = []
  for (const m of text.matchAll(DELIMITED_LATEX_RE)) {
    const tex = normalizeInlineTex((m[1] ?? m[2]).trim())
    if (tex) hits.push({ start: m.index!, end: m.index! + m[0].length, tex })
  }
  for (const m of text.matchAll(RAW_DELIMITED_TEX_RE)) {
    const tex = normalizeInlineTex(m[0])
    if (tex && isSafeInlineTex(tex)) hits.push({ start: m.index!, end: m.index! + m[0].length, tex })
  }
  hits.push(...rawLatexHits(text))
  for (const m of text.matchAll(RAW_SYMBOL_MATH_RE)) {
    const src = m[1].trim()
    if (!/[\\·∙⋅×±≤≥≠≈∈∉≡−–]|[_^]/.test(src)) continue
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: normalizeRawMathTex(src) })
  }
  for (const m of text.matchAll(RAW_FUNCTION_MATH_RE)) {
    const args = m[2].trim()
    if (!/[,_^\\*/=<>≤≥≠≈∈∉]/.test(args)) continue
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: `\\mathrm{${m[1]}}(${args})` })
  }
  for (const m of text.matchAll(BIGO_RE)) {
    const tex = bigOTex(m[1])
    if (tex) hits.push({ start: m.index!, end: m.index! + m[0].length, tex })
  }
  hits.push(...compactMathHits(text))
  for (const m of text.matchAll(SUBSCRIPT_RE)) {
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: `${m[1]}_{${m[2] ?? m[3]}}` })
  }
  for (const m of text.matchAll(POWER_RE)) {
    const exponent = m[2].startsWith('{') ? m[2] : `{${m[2]}}`
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: `${m[1]}^${exponent}` })
  }
  for (const m of text.matchAll(GREEK_RE)) {
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: GREEK[m[1]] })
  }
  for (const m of text.matchAll(UNICODE_SCRIPT_RE)) {
    const base = m[1]
    const scripts = m[2]
    const baseTex = GREEK[base] ?? base
    const scriptTex = [...scripts].map(ch => normalizeUnicodeMathChar(ch)).join('')
    hits.push({ start: m.index!, end: m.index! + m[0].length, tex: `${baseTex}_{${scriptTex}}` })
  }
  if (hits.length === 0) return [{ text }]
  hits.sort((a, b) => a.start - b.start || b.end - a.end)
  const out: MathPiece[] = []
  let pos = 0
  for (const h of hits) {
    if (h.start < pos) continue // 与前一个命中重叠（例如 O(…) 里的希腊字母）：只保留先出现的
    if (h.start > pos) out.push({ text: text.slice(pos, h.start) })
    out.push({ tex: h.tex, src: text.slice(h.start, h.end) })
    pos = h.end
  }
  if (pos < text.length) out.push({ text: text.slice(pos) })
  return out
}
