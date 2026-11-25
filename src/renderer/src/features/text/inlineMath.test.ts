import { describe, expect, it } from 'vitest'
import { isSafeInlineTex, normalizeInlineTex, normalizeInlineText, splitInlineMath } from './inlineMath'

const texOf = (s: string): string[] => splitInlineMath(s).flatMap((p) => ('tex' in p ? [p.tex] : []))
const rejoin = (s: string): string => splitInlineMath(s).map((p) => ('tex' in p ? p.src : p.text)).join('')

describe('splitInlineMath', () => {
  it('repairs truncated mathrm commands in translated text', () => {
    const parts = splitInlineMath('激活 \\mathr{Ca^{2+}} 通道')
    expect(parts.flatMap((p) => ('tex' in p ? [p.tex] : []))).toContain('\\mathrm{Ca^{2+}}')
  })
  it('normalizes shared PDF and translation noise before rendering', () => {
    expect(normalizeInlineTex(String.raw`(d_i - 1)\sum_{j\in \partial \beta all(i,b)}`)).toBe(String.raw`(d_i - 1)\sum_{j\in \partial Ball(i,b)}`)
    expect(normalizeInlineTex(String.raw`\frac{N!}{K!(N-K)!''}`)).toBe(String.raw`\frac{N!}{K!(N-K)!}`)
    expect(normalizeInlineText('x\u0001d')).toBe(String.raw`x\bar{d}`)
    expect(normalizeInlineText('d¯i')).toBe(String.raw`\bar{d}i`)
    expect(normalizeInlineText(String.raw`\partial \beta all(i,b) \frac{N!}{K!(N-K)!''}`)).toBe(String.raw`\partial Ball(i,b) \frac{N!}{K!(N-K)!}`)
  })

  it('renders lone Greek letters', () => {
    expect(texOf('the connectivity measure σ is monotone')).toEqual(['\\sigma'])
    expect(texOf('discount factor γ and (ε) greedy')).toEqual(['\\gamma', '\\epsilon'])
  })
  it('does not touch Greek letters inside words or identifiers', () => {
    expect(texOf('the σcore value')).toEqual([])
    expect(texOf('x_σ and βeta')).toEqual([])
  })
  it('renders explicit subscripts', () => {
    expect(texOf('nodes v_i and v_{ij} in G_t')).toEqual(['v_{i}', 'v_{ij}', 'G_{t}'])
  })
  it('renders explicit powers, including a numeric power in a translated sentence', () => {
    expect(texOf('more than 10^{133} possible combinations')).toEqual(['10^{133}'])
    expect(texOf('a^2 and x_{i}')).toEqual(['a^{2}', 'x_{i}'])
    expect(texOf(String.raw`more than $10^{133}$ possible combinations`)).toEqual(['10^{133}'])
    expect(texOf(String.raw`more than \(10^{133}\) possible combinations`)).toEqual(['10^{133}'])
  })
  it('renders bare LaTeX emitted by the translation model inside Chinese text', () => {
    const parts = splitInlineMath(String.raw`集体影响力为：(d_i - 1)\sum _{j\in \partial \beta all(i,b)}(d_j - 1)) 和韧性中心性。`)
    const tex = parts.flatMap((p) => ('tex' in p ? [p.tex] : []))
    expect(tex.some((t) => t.includes(String.raw`\sum`))).toBe(true)
    expect(tex.some((t) => t.includes(String.raw`\partial`))).toBe(true)
    expect(tex.some((t) => t.includes(String.raw`\partial Ball`))).toBe(true)
  })
  it('renders translated subscript and tilde variables without delimiters', () => {
    expect(texOf(String.raw`我们将 a_{t} 替换为 \tilde{a}_{t}。`)).toEqual(['a_{t}', '\\tilde{a}_{t}'])
  })
  it('does not swallow the prose after a raw TeX command', () => {
    const parts = splitInlineMath(String.raw`Norepinephrine activates \beta_{1} -receptors, which stimulate the enzyme adenylate cyclase, increasing cyclic adenosine monophosphate (cAMP) levels.`)
    expect(texOf(String.raw`Norepinephrine activates \beta_{1} -receptors, which stimulate the enzyme adenylate cyclase, increasing cyclic adenosine monophosphate (cAMP) levels.`)).toEqual(['\\beta_{1}'])
    expect(rejoin(String.raw`Norepinephrine activates \beta_{1} -receptors, which stimulate the enzyme adenylate cyclase, increasing cyclic adenosine monophosphate (cAMP) levels.`)).toBe(String.raw`Norepinephrine activates \beta_{1} -receptors, which stimulate the enzyme adenylate cyclase, increasing cyclic adenosine monophosphate (cAMP) levels.`)
    expect(parts.some((p) => 'text' in p && p.text.includes('which stimulate the enzyme'))).toBe(true)
  })
  it('recognizes raw TeX and subscripts adjacent to Chinese text', () => {
    expect(texOf(String.raw`激活 \beta_{1} 受体，导致 i_{f} 通道开放，更多 \mathrm{Ca^{2 + }} 通道被激活。`)).toEqual(['\\beta_{1}', 'i_{f}', '\\mathrm{Ca^{2 + }}'])
  })
  it('renders a raw left-right TeX group in a figure caption or translation', () => {
    const source = String.raw`An NMPC constrains the \left[p_k^{\{2\}}\quad p_k^{\{3\}}\right]^{T} quad for safety.`
    expect(texOf(source)).toContain(String.raw`\left[p_k^{\{2\}}\quad p_k^{\{3\}}\right]^{T}`)
    expect(rejoin(source)).toBe(source)
  })
  it('repairs compact vector subscripts flattened by a PDF text layer', () => {
    const source = 'An NMPC minimises the p1k for tracking and constrains the [p2k p3k]T for safety.'
    expect(texOf(source)).toEqual(['p_{k}^{1}', '\\left[p_{k}^{2}\\;p_{k}^{3}\\right]^{T}'])
    expect(rejoin(source)).toBe(source)
  })

  it('repairs compact variables whose PDF text layer moves a star into the index', () => {
    const source = 'where ps∗ = [p1s∗ p2s∗ p3s∗]T, p1s∗ is the tangential component.'
    expect(texOf(source)).toEqual([
      'p_{s^*}',
      '\\left[p_{s^*}^{1}\\;p_{s^*}^{2}\\;p_{s^*}^{3}\\right]^{T}',
      'p_{s^*}^{1}',
    ])
    expect(rejoin(source)).toBe(source)
  })

  it('repairs compact variables in translated figure captions', () => {
    const source = 'NMPC最小化p1k以实现跟踪，并约束[p2k p3k]T以确保安全。'
    expect(texOf(source)).toEqual(['p_{k}^{1}', '\\left[p_{k}^{2}\\;p_{k}^{3}\\right]^{T}'])
    expect(rejoin(source)).toBe(source)
  })
  it('renders short undelimited multiplication formulas emitted by translation', () => {
    expect(texOf(String.raw`节点级d\cdot s公式扩展为网络级量`)).toEqual([String.raw`d\cdot s`])
    expect(texOf('节点级d · s公式扩展为网络级量')).toEqual([String.raw`d \cdot s`])
  })
  it('keeps a function name and its mathematical arguments together', () => {
    expect(texOf('节点集合 Ball(i, l)、GCC(A_t) 以及 corr(d,s)')).toEqual(['\\mathrm{Ball}(i, l)', '\\mathrm{GCC}(A_t)', '\\mathrm{corr}(d,s)'])
    expect(texOf('ordinary method(x) text')).toEqual([])
  })
  it('renders common undelimited operator formulas from translated prose', () => {
    expect(texOf('超过 N − 1 个区间')).toEqual(['N - 1'])
    expect(texOf('其中 h = (sf)/(N−1)')).toEqual(['h = (sf)/(N - 1)'])
    expect(texOf('满足 A ∈ B 且 x ≡ y')).toEqual(['A \\in B', 'x \\equiv y'])
  })
  it('rejects a generic Greek-command plus bare-word font-mapping error', () => {
    expect(isSafeInlineTex(String.raw`(d_i - 1)\sum_{j\in \partial \beta all(i,b)}`)).toBe(false)
    expect(isSafeInlineTex(String.raw`\partial \beta x`)).toBe(true)
  })
  it('leaves snake_case identifiers and file names alone', () => {
    expect(texOf('call get_value() or open train_data.py')).toEqual([])
    expect(texOf('use_cuda flag')).toEqual([])
  })
  it('renders complexity expressions only when they look like math', () => {
    expect(texOf('time complexity O(|E|+|V|+|V|log|V|) in total')).toEqual(['O(|E|+|V|+|V|\\log |V|)'])
    expect(texOf('runs in O(n^2) time')).toEqual(['O(n^2)'])
    expect(texOf('constant O(1) memory')).toEqual([]) // 没有 | ^ log：不动
  })
  it('keeps the original text exactly when concatenated back', () => {
    for (const s of ['plain text only.', 'σ and γ, v_i, O(|E|+|V|)', 'Table S1 (ANC) 29 ε-greedy']) expect(rejoin(s)).toBe(s)
  })
  it('does not double-render a Greek letter that sits inside a complexity expression', () => {
    const t = texOf('cost O(σ^2) here')
    expect(t.length).toBeLessThanOrEqual(1)
  })
})
