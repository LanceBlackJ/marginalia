import { describe, expect, it } from 'vitest'
import type { TextItem } from '@/lib/api.text'
import type { OutlineItem } from '@/lib/types'
import {
  applyBold,
  blockText,
  boldRanges,
  canonicalMathRanges,
  mathRanges,
  translatedMathRanges,
  applyMath,
  buildDoc,
  buildPlain,
  continuesAcrossPage,
  findPassageByBBox,
  firstOrdOnPage,
  headingLevels,
  highlightTerms,
  markAnnotations,
  pageAtLine,
  segmentsFor,
  stepTextSize,
  stripDollarDelimiters,
  stripTaggedFormat
} from './textModel'

const item = (ord: number, page: number, kind: TextItem['kind'], section: string | null, text = `t${ord}`, bbox: [number, number, number, number] = [0, ord * 10, 100, ord * 10 + 8]): TextItem => ({
  ord,
  page,
  kind,
  section_title: section,
  text,
  bbox
})

const outline: OutlineItem[] = [
  { id: '1', title: 'Introduction', level: 1, page: 1 },
  { id: '2', title: 'Methods', level: 1, page: 2 },
  { id: '3', title: 'Encoder', level: 2, page: 2 }
]

describe('buildDoc', () => {
  const items = [
    item(0, 1, 'paragraph', 'Introduction'),
    item(1, 1, 'paragraph', 'Introduction'),
    item(2, 2, 'paragraph', 'Methods'),
    item(3, 2, 'figure_text', 'Methods'),
    item(4, 2, 'paragraph', 'Encoder'),
    item(5, 3, 'reference', 'References'),
    item(6, 3, 'paragraph', 'Encoder', 'Six sentence.')
  ]

  const label = (b: ReturnType<typeof buildDoc>['blocks'][number]): string => (b.type === 'heading' ? `H:${b.title}` : `P:${b.parts.map((x) => x.ord).join('+')}`)

  it('builds one continuous block list and inserts a heading when the section changes', () => {
    const doc = buildDoc(items, outline, { showNoise: false })
    expect(doc.blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'P:1', 'H:Methods', 'P:2', 'H:Encoder', 'P:4', 'P:6'])
  })

  it('marks the first block of each page but not the paragraph right after its heading', () => {
    const doc = buildDoc(items, outline, { showNoise: false })
    const starts = doc.blocks.filter((b) => b.type === 'passage' && b.pageStart).map((b) => (b.type === 'passage' ? b.item.ord : -1))
    expect(starts).toEqual([6]) // 第 1、2 页的页码标在各自的章节标题上，只有第 3 页以段落开头
  })

  it('keeps the parser reading order: a figure moved after the paragraph that mentions it stays there', () => {
    // 第 2 页的图注被挪到第 1 页提到它的段落后面：不能按页码把它排回去，也不冒出回头的页码
    const moved = [item(0, 1, 'paragraph', null, 'One sentence.'), item(1, 2, 'caption', null), item(2, 1, 'paragraph', null, 'Two sentence.'), item(3, 2, 'paragraph', null, 'Three sentence.')]
    const doc = buildDoc(moved, outline, { showNoise: false })
    const blocks = doc.blocks.filter((b) => b.type === 'passage')
    expect(blocks.map((b) => (b.type === 'passage' ? b.item.ord : -1))).toEqual([0, 1, 2, 3])
    expect(blocks.filter((b) => b.type === 'passage' && b.pageStart).map((b) => (b.type === 'passage' ? b.item.ord : -1))).toEqual([0, 3])
  })

  it('uses the outline to give nested headings a lower level', () => {
    const lv = headingLevels(outline)
    expect(lv.get('Introduction')).toBe(1)
    expect(lv.get('Encoder')).toBe(2)
  })

  it('moves references to their own list and hides figure text by default', () => {
    const doc = buildDoc(items, outline, { showNoise: false })
    expect(doc.references.map((r) => r.ord)).toEqual([5])
    expect(doc.hidden).toBe(1)
    const shown = buildDoc(items, outline, { showNoise: true })
    expect(shown.hidden).toBe(0)
    expect(shown.blocks.some((b) => b.type === 'passage' && b.item.ord === 3)).toBe(true)
  })

  it('does not render the parser placeholder section as a heading', () => {
    const doc = buildDoc([item(0, 1, 'paragraph', '正文'), item(1, 1, 'paragraph', '正文')], outline, { showNoise: false })
    expect(doc.blocks.map(label)).toEqual(['P:0', 'P:1'])
  })

  it('does not put a front-matter heading before a floating first-page figure', () => {
    const frontOutline: OutlineItem[] = [
      { id: 'front', title: '首部信息', level: 1, page: 1 },
      { id: 'intro', title: 'Introduction', level: 1, page: 1 },
    ]
    const doc = buildDoc(
      [item(0, 1, 'caption', '首部信息', 'Fig. 1. The proposed method.'), item(1, 1, 'paragraph', 'Introduction', 'Body text.')],
      frontOutline,
      { showNoise: false },
    )
    expect(doc.blocks.filter((b) => b.type === 'heading').map((b) => (b.type === 'heading' ? b.title : ''))).toEqual(['Introduction'])
    expect(doc.blocks.some((b) => b.type === 'passage' && b.item.kind === 'caption')).toBe(true)
  })

  it('uses section order when floating captions have earlier database ordinals', () => {
    const ordered: OutlineItem[] = [
      { id: 'intro', title: '1. Introduction', level: 1, page: 1 },
      { id: 'related', title: '2. Related Work', level: 1, page: 2 },
    ]
    const doc = buildDoc([
      item(0, 2, 'caption', '2. Related Work', 'Table 1. Related work.'),
      item(1, 1, 'paragraph', '1. Introduction', 'Introduction body.'),
      item(2, 2, 'paragraph', '2. Related Work', 'Related work body.'),
    ], ordered, { showNoise: false })
    expect(doc.blocks.filter((b) => b.type === 'heading').map((b) => (b.type === 'heading' ? b.title : ''))).toEqual([
      '1. Introduction',
      '2. Related Work',
    ])
    expect(doc.blocks.filter((b) => b.type === 'passage').map((b) => (b.type === 'passage' ? b.item.text : ''))).toEqual([
      'Introduction body.',
      'Table 1. Related work.',
      'Related work body.',
    ])
  })

  it('keeps a figure beside the abstract from creating a duplicate Abstract heading', () => {
    const ordered: OutlineItem[] = [
      { id: 'abs', title: 'Abstract', level: 1, page: 1 },
      { id: 'intro', title: '1. Introduction', level: 1, page: 1 },
    ]
    const doc = buildDoc([
      item(0, 1, 'paragraph', 'Abstract', 'This is the abstract text.'),
      item(1, 1, 'caption', 'Abstract', 'Figure 1. Overview.'),
      item(2, 1, 'paragraph', '1. Introduction', 'This is the introduction.'),
    ], ordered, { showNoise: false })
    expect(doc.abstract.map((p) => p.text)).toEqual(['This is the abstract text.'])
    expect(doc.blocks.filter((b) => b.type === 'heading').map((b) => (b.type === 'heading' ? b.title : ''))).toEqual(['1. Introduction'])
    expect(doc.blocks.filter((b) => b.type === 'passage').map((b) => (b.type === 'passage' ? b.item.text : ''))).toEqual([
      'Figure 1. Overview.',
      'This is the introduction.',
    ])
  })

  it('hides isolated formula scripts and restores a vector explanation before rendering', () => {
    const formula = item(0, 1, 'formula', 'Introduction', 'p = R(s)(x), (1)')
    const scripts = item(1, 1, 'paragraph', 'Introduction', '1 2 3 T')
    const explanation = item(2, 1, 'paragraph', 'Introduction', 'where pk = [pk pk pk] , we minimise the first component.')
    const doc = buildDoc([formula, scripts, explanation], [], { showNoise: false })
    const parts = doc.blocks.filter((b) => b.type === 'passage').flatMap((b) => b.parts)
    expect(parts.map((p) => p.ord)).toEqual([0, 2])
    expect(parts.find((p) => p.ord === 2)?.text).toContain('p_k = [p_k^1 p_k^2 p_k^3]^T')
    expect(doc.hidden).toBe(1)
  })
})

describe('canonicalMathRanges', () => {
  it('uses only verified backend nodes', () => {
    expect(canonicalMathRanges('A p_{theta}(x), then \\beta.', [
      { kind: 'text', text: 'A ', status: 'plain' },
      { kind: 'math', text: 'p_{theta}(x)', tex: 'p_{\\theta}(x)', status: 'verified' },
      { kind: 'text', text: ', then \\beta.', status: 'plain' },
    ])).toEqual([[2, 14, 'p_{\\theta}(x)']])
  })

  it('does not infer a formula from ordinary text nodes', () => {
    expect(canonicalMathRanges('a is a variable.', [{ kind: 'text', text: 'a is a variable.', status: 'plain' }])).toEqual([])
  })
})

describe('translatedMathRanges', () => {
  it('keeps formulas when translation changes only formula whitespace', () => {
    const source = 'denoted as Y = {y(0)r , . . . , y(rM)}.'
    const target = '记为Y = {y(0)r,..., y(rM)}。'
    const ranges = translatedMathRanges(source, target, [
      { src: 'Y = {y(0)r , . . . , y(rM)}', tex: 'Y=\\{y_{r}^{(0)}, . . . , y_{r}^{(M)}\\}' },
    ])
    expect(ranges).toEqual([[2, target.length - 1, 'Y=\\{y_{r}^{(0)}, . . . , y_{r}^{(M)}\\}']])
  })

  it('matches ellipsis written with different symbols in the translation', () => {
    const source = 'where each node s = [x, z_{1\\ldots i}] represents a state'
    const target = '其中每个节点 s = [x, z_{1···i}] 代表一个状态'
    const ranges = translatedMathRanges(source, target, [
      { src: 's = [x, z_{1\\ldots i}]', tex: 's=[x,z_{1\\ldots i}]' },
    ])
    expect(ranges.map(([a, b, t]) => target.slice(a, b) + '=>' + t)).toEqual([
      's = [x, z_{1···i}]=>s=[x,z_{1\\ldots i}]',
    ])
  })

  it('matches ellipsis commands against literal dots in the translation', () => {
    const source = 'thought z_i ~ p_\\theta(x, z_{1\\ldots i-1})'
    const target = '思维 z_i ~ p_\\theta(x, z_{1...i-1})'
    const ranges = translatedMathRanges(source, target, [
      { src: 'z_i ~ p_\\theta(x, z_{1\\ldots i-1})', tex: 'z_i \\sim p_\\theta(x,z_{1\\ldots i-1})' },
    ])
    expect(ranges.map(([a, b, t]) => target.slice(a, b) + '=>' + t)).toEqual([
      'z_i ~ p_\\theta(x, z_{1...i-1})=>z_i \\sim p_\\theta(x,z_{1\\ldots i-1})',
    ])
  })

  it('strips $…$/$$…$$ delimiters around recognized formulas but keeps prices', () => {
    const text = '受ToT启发，我们将 $p_{\\theta}$ 重新改造为价值函数，价格 $10.99 不受影响。'
    expect(stripDollarDelimiters(text, ['p_{\\theta}'])).toBe('受ToT启发，我们将 p_{\\theta} 重新改造为价值函数，价格 $10.99 不受影响。')
    const double = '我们将 $$p_{\\theta}$$ 改造为函数'
    expect(stripDollarDelimiters(double, ['p_{\\theta}'])).toBe('我们将 p_{\\theta} 改造为函数')
    // 不认识的公式内容（价格/普通词）不剥
    expect(stripDollarDelimiters('价格 $10.99 与 $d \\cdot s', ['p_{\\theta}'])).toBe('价格 $10.99 与 $d \\cdot s')
  })

  it('strips delimiters around isolated variables even when not recognized as math runs', () => {
    // where $r$ is the reward：r 未被识别为公式节点，但内容像数学（孤立字母），应剥
    expect(stripDollarDelimiters('where $r$ is the reward', [])).toBe('where r is the reward')
    expect(stripDollarDelimiters('θ $θ$ 的比较', [])).toBe('θ θ 的比较')
    expect(stripDollarDelimiters('$N!(N-K)!$', [])).toBe('N!(N-K)!')
    // 希腊字母大写也剥
    expect(stripDollarDelimiters('$\\Gamma$ 值', [])).toBe('\\Gamma 值')
  })

  it('hides legacy bracketed style markers and restores protected hard breaks', () => {
    expect(stripTaggedFormat('前 ⟦PDB1⟧加粗⟦/PDB1⟧⟪PDNL⟫后')).toEqual({
      text: '前 加粗\n后',
      bold: [[2, 4]],
      italic: []
    })
  })
})

describe('paragraphs cut by a page boundary', () => {
  const mk = (a: string, b: string, kindB: TextItem['kind'] = 'paragraph', secB: string | null = 'Introduction') => [
    item(0, 1, 'paragraph', 'Introduction', a),
    item(1, 2, kindB, secB, b)
  ]
  const label = (b: ReturnType<typeof buildDoc>['blocks'][number]): string => (b.type === 'heading' ? `H:${b.title}` : `P:${b.parts.map((x) => x.ord).join('+')}`)

  it('joins a paragraph that stops without end punctuation with a lower-case continuation on the next page', () => {
    const doc = buildDoc(mk('The model learns a function of', 'the graph structure and more.'), outline, { showNoise: false })
    expect(doc.blocks.map(label)).toEqual(['H:Introduction', 'P:0+1'])
    const b = doc.blocks[1]
    expect(b.type === 'passage' && blockText(b.parts)).toBe('The model learns a function of the graph structure and more.')
  })

  it('does not join after a sentence end, before an upper-case start, or across headings and captions', () => {
    expect(buildDoc(mk('It ends here.', 'and continues'), outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'P:1'])
    expect(buildDoc(mk('It does not end', 'Next sentence starts'), outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'P:1'])
    expect(buildDoc(mk('It does not end', 'new section text', 'paragraph', 'Methods'), outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'H:Methods', 'P:1'])
    expect(buildDoc(mk('It does not end', 'a caption text', 'caption'), outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'P:1'])
  })

  it('keeps the page-end hyphen decision for the joined text', () => {
    const doc = buildDoc(mk('increases the connectiv-', 'ity of the network.'), outline, { showNoise: false })
    const b = doc.blocks[1]
    expect(b.type === 'passage' && blockText(b.parts)).toBe('increases the connectiv- ity of the network.')
  })

  it('also joins a paragraph cut by a column break on the same page, but not short lines', () => {
    const long = 'Depending on the specific application scenario, we need to define the corresponding measure to quantify the network functionality, such as the connectivity'
    const sameLong = [item(0, 1, 'paragraph', 'Introduction', long), item(1, 1, 'paragraph', 'Introduction', 'measure, because it is relevant.')]
    expect(buildDoc(sameLong, outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0+1'])
    const sameShort = [item(0, 1, 'paragraph', 'Introduction', 'Short line'), item(1, 1, 'paragraph', 'Introduction', 'lower start here.')]
    expect(buildDoc(sameShort, outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0', 'P:1'])
  })

  it('joins paragraphs split by a hidden floating table when the sentence continues', () => {
    const split = [
      item(0, 1, 'paragraph', 'Introduction', 'The result depends on the context and the model'),
      item(1, 1, 'figure_text', 'Introduction', 'table rows'),
      item(2, 1, 'paragraph', 'Introduction', 'configuration used in the experiment.')
    ]
    expect(buildDoc(split, outline, { showNoise: false }).blocks.map(label)).toEqual(['H:Introduction', 'P:0+2'])
  })

  it('keeps a wrapped table caption together instead of inserting its second line into body text', () => {
    const items = [
      item(0, 1, 'paragraph', 'Introduction', 'The sentence continues to'),
      item(1, 1, 'caption', 'Introduction', 'Table 4. Results.', [0, 100, 100, 112]),
      item(2, 1, 'paragraph', 'Introduction', 'Prompting with LATS achieves the best performance.', [1, 114, 99, 126]),
      item(3, 1, 'paragraph', 'Introduction', 'external observations.', [0, 160, 100, 172]),
    ]
    const doc = buildDoc(items, outline, { showNoise: false, floatingCaptionOrds: new Set([1]) })
    expect(doc.blocks.map(label)).toEqual(['H:Introduction', 'P:0+3', 'P:1+2'])
    const caption = doc.blocks[2]
    expect(caption.type === 'passage' && blockText(caption.parts)).toBe('Table 4. Results. Prompting with LATS achieves the best performance.')
  })

  it('joins across multiple hidden floats without exposing their text', () => {
    const split = [
      item(0, 1, 'paragraph', 'Introduction', 'The method performs better when the tolerance is set to'),
      item(1, 1, 'caption', 'Introduction', 'Table 2. Results'),
      item(2, 1, 'figure_text', 'Introduction', 'step-by-step 0.91 all-at-once 0.88'),
      item(3, 1, 'figure_text', 'Introduction', 'axis label'),
      item(4, 1, 'paragraph', 'Introduction', 'zero or one.')
    ]
    const doc = buildDoc(split, outline, { showNoise: false })
    // caption 保留显示，但正文段落在它前面已经合并完整；图内文字本身不进入 blocks。
    expect(doc.blocks.map(label)).toEqual(['H:Introduction', 'P:0+4', 'P:1'])
    expect(blockText((doc.blocks[1] as Extract<typeof doc.blocks[number], { type: 'passage' }>).parts)).toBe(
      'The method performs better when the tolerance is set to zero or one.'
    )
    expect(doc.hidden).toBe(2)
  })

  it('never joins in raw mode', () => {
    const doc = buildDoc(mk('The model learns a function of', 'the graph structure.'), outline, { showNoise: false, raw: true })
    expect(doc.blocks.filter((b) => b.type === 'passage')).toHaveLength(2)
  })
})

describe('locating passages', () => {
  const items = [item(0, 1, 'paragraph', null, 'a', [0, 0, 100, 50]), item(1, 1, 'paragraph', null, 'b', [0, 60, 100, 110]), item(2, 3, 'paragraph', null, 'c')]

  it('finds the passage with the largest overlap', () => {
    expect(findPassageByBBox(items, 1, [10, 70, 90, 100])).toBe(1)
    expect(findPassageByBBox(items, 1, [10, 5, 90, 40])).toBe(0)
  })

  it('falls back to the nearest passage when nothing overlaps, and to the next text page', () => {
    expect(findPassageByBBox(items, 1, [200, 62, 300, 70])).toBe(1)
    expect(findPassageByBBox(items, 2, [0, 0, 1, 1])).toBe(2)
    expect(firstOrdOnPage(items, 2)).toBe(2)
    expect(firstOrdOnPage(items, 9)).toBeNull()
  })
})

describe('highlighting', () => {
  it('marks search terms case-insensitively and ignores single letters', () => {
    expect(highlightTerms('Graph neural network', 'neural a')).toEqual([{ text: 'Graph ' }, { text: 'neural', mark: true }, { text: ' network' }])
    expect(highlightTerms('abc', '')).toEqual([{ text: 'abc' }])
  })

  it('marks user highlights only where the text matches verbatim', () => {
    const marks = [
      { id: 'a1', text: 'key players', color: 'yellow' },
      { id: 'a2', text: 'not in this paragraph', color: 'blue' }
    ]
    const segs = markAnnotations('Finding key players in graphs', marks)
    expect(segs).toEqual([{ text: 'Finding ' }, { text: 'key players', annId: 'a1', color: 'yellow' }, { text: ' in graphs' }])
  })

  it('does not search-highlight inside a user highlight', () => {
    const segs = segmentsFor('key players and players', [{ id: 'a', text: 'key players', color: 'pink' }], 'players')
    expect(segs.filter((s) => s.mark).length).toBe(1)
    expect(segs[0].annId).toBe('a')
  })
})

describe('format and math mapping', () => {
  it('renders a set formula whose PDF subscript order is preserved in src', () => {
    const text = 'denoted as Y = {y(0)r , . . . , y(rM)}. For each trajectory y(ri).'
    const src = 'Y = {y(0)r , . . . , y(rM)}'
    const ranges = mathRanges(text, [{ src, tex: String.raw`Y=\{y_{r}^{(0)}, . . . , y_{r}^{(M)}\}` }])
    expect(ranges).toHaveLength(1)
    expect(text.slice(ranges[0][0], ranges[0][1])).toBe(src)
  })

  it('keeps the longest overlapping formula and rejects serial numbers', () => {
    expect(mathRanges('replace a_{t} in item (3)', [
      { src: 'a', tex: 'a' },
      { src: 'at', tex: 'a_{t}' },
      { src: 'a_{t}', tex: 'a_{t}' },
      { src: '(3)', tex: '(3)' }
    ])).toEqual([[8, 13, 'a_{t}']])
  })

  it('does not turn common short words into formulas', () => {
    expect(mathRanges('the agent acts at time t', [
      { src: 'at', tex: 'a_{t}' },
      { src: 't', tex: 't' }
    ])).toEqual([[23, 24, 't']])
  })

  it('does not turn the article a into a formula while keeping a real subscript', () => {
    const text = 'the agent takes an action a_{t} at time t'
    expect(mathRanges(text, [
      { src: 'a', tex: 'a' },
      { src: 'a_{t}', tex: 'a_{t}' },
      { src: 'at', tex: 'a_{t}' },
      { src: 't', tex: 't' }
    ]).map(([a, b, tex]) => [text.slice(a, b), tex])).toEqual([
      ['a_{t}', 'a_{t}'],
      ['t', 't']
    ])
  })

  it('keeps articles in the decisive-error sentence but preserves the action subscript', () => {
    const text = 'We use a tuple (i, t) to denote a mistake in a trajectory, which means agent i is active at time t, and its action a_{t} is deemed a mistake.'
    const ranges = mathRanges(text, [
      { src: 'a', tex: 'a' },
      { src: 'i', tex: 'i' },
      { src: 't', tex: 't' },
      { src: 'at', tex: 'a_{t}' },
      { src: 'a_{t}', tex: 'a_{t}' }
    ])
    expect(ranges.map(([a, b, tex]) => [text.slice(a, b), tex])).toEqual([
      ['i', 'i'],
      ['t', 't'],
      ['i', 'i'],
      ['t', 't'],
      ['a_{t}', 'a_{t}']
    ])
  })

  it('finds formulas when PDF spacing changes and supports starred powers', () => {
    expect(mathRanges('replace a _{t} and i^{*}', [
      { src: 'a_{t}', tex: 'a_{t}' },
      { src: 'i^{*}', tex: 'i^{*}' }
    ])).toEqual([[8, 14, 'a_{t}'], [19, 24, 'i^{*}']])
  })

  it('maps translated style tags without relying on the English text', () => {
    expect(stripTaggedFormat('前 ⟪PDB1⟫加粗⟪/PDB1⟫ 后')).toEqual({ text: '前 加粗 后', bold: [[2, 4]], italic: [] })
    expect(stripTaggedFormat('前 《PDB1》加粗《/PDB1》 后')).toEqual({ text: '前 加粗 后', bold: [[2, 4]], italic: [] })
    expect(stripTaggedFormat('前 ⟫/PDB1⟫ 后')).toEqual({ text: '前  后', bold: [], italic: [] })
  })
})

describe('buildPlain', () => {
  const items = [item(0, 1, 'paragraph', null, 'Hello'), item(1, 2, 'paragraph', null, 'World'), item(2, 2, 'reference', null, 'Ref one'), item(3, 2, 'figure_text', null, 'axis')]
  const tr = new Map([[0, '你好']])

  it('exports per view with page separators and references last', () => {
    expect(buildPlain(items, tr, 'text', { showNoise: false })).toBe('—— 第 1 页 ——\n\nHello\n\n—— 第 2 页 ——\n\nWorld\n\n—— 参考文献 ——\n\nRef one')
    expect(buildPlain(items, tr, 'both', { showNoise: false })).toContain('Hello\n你好')
    expect(buildPlain(items, tr, 'target', { showNoise: false })).toContain('你好')
    expect(buildPlain(items, tr, 'target', { showNoise: false })).toContain('World') // 没有译文的段落保留原文
  })

  it('does not export protected translation markers as visible text', () => {
    const marked = new Map([[0, '⟦PDB1⟧加粗⟦/PDB1⟧⟪PDNL⟫下一行']])
    const out = buildPlain(items, marked, 'target', { showNoise: false })
    expect(out).toContain('加粗\n下一行')
    expect(out).not.toContain('PDB1')
    expect(out).not.toContain('PDNL')
  })
})

describe('page tracking and text size', () => {
  it('picks the last page whose top has passed the reading line', () => {
    const tops = [
      { page: 1, top: -400 },
      { page: 2, top: -20 },
      { page: 3, top: 500 }
    ]
    expect(pageAtLine(tops, 80)).toBe(2)
    expect(pageAtLine(tops, -1000)).toBe(1)
  })

  it('steps through the allowed sizes and stops at the ends', () => {
    expect(stepTextSize(16, 1)).toBe(17)
    expect(stepTextSize(16, -1)).toBe(15)
    expect(stepTextSize(22, 1)).toBe(22)
    expect(stepTextSize(14, -1)).toBe(14)
  })
})

describe('原文加粗', () => {
  it('按顺序定位加粗片段，找不到的跳过', () => {
    const text = 'We call it Graph Rewiring Network and key finding here'
    expect(boldRanges(text, ['Graph Rewiring Network', '不存在', 'key finding'])).toEqual([
      [11, 33],
      [38, 49]
    ])
    expect(boldRanges(text, undefined)).toEqual([])
  })

  it('在搜索命中和批注高亮的分段上叠加加粗，文字内容不变', () => {
    const segs = [{ text: 'We call it ' }, { text: 'Graph', mark: true }, { text: ' Rewiring Network ok' }]
    const out = applyBold(segs, [[11, 33]])
    expect(out.map((s) => s.text).join('')).toBe('We call it Graph Rewiring Network ok')
    expect(out.filter((s) => s.bold).map((s) => s.text).join('')).toBe('Graph Rewiring Network')
    expect(out.find((s) => s.text === 'Graph')).toMatchObject({ mark: true, bold: true })
    expect(applyBold(segs, [])).toBe(segs)
  })
})

describe('行内公式', () => {
  const runs = [
    { src: 'N', tex: 'N' },
    { src: 'vi 2 V', tex: 'v_{i}\in \mathcal{V}' },
    { src: 'σ', tex: '\sigma' }
  ]

  it('按顺序定位；单个字母不会命中词中间', () => {
    const text = 'Network size N is large, and vi 2 V denotes σ here'
    const r = mathRanges(text, runs)
    expect(r.map(([a, b]) => text.slice(a, b))).toEqual(['N', 'vi 2 V', 'σ'])
    expect(r[0][0]).toBe(13) // 不是 Network 里的 N
  })

  it('找不到的公式跳过，不影响其余', () => {
    expect(mathRanges('only σ here', runs).map(([, , t]) => t)).toEqual(['\sigma'])
    expect(mathRanges('nothing', undefined)).toEqual([])
  })

  it('normalizes legacy font markers and repairs a verified lost bar before locating', () => {
    const text = String.raw`公式 \frac{d^2}{d} 与节点级d\cdot s`
    const r = mathRanges(text, [
      { src: String.raw`\frac{d^2}{d}`, tex: String.raw`\frac{d^2}{\bar{d}}` },
      { src: String.raw`d\cdot s`, tex: String.raw`d\cdot s` }
    ])
    expect(r.map(([, , t]) => t)).toEqual([String.raw`\frac{d^2}{\bar{d}}`, String.raw`d\cdot s`])
  })

  it('renders translated formulas when subscripts and fractions lose PDF/TeX notation', () => {
    const source = String.raw`... N(s_i) = N(s_{i-1})+1 and V(s_i) = \frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}.`
    const target = '……N(si) = N(si−1)+1，并且V(si) = (V(si−1)N(si−1)+r)/(N(si))。'
    const runs = [
      { src: 'N(s_i) = N(s_{i-1})+1', tex: String.raw`N(s_i) = N(s_{i-1})+1` },
      { src: String.raw`V(s_i) = \frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}`, tex: String.raw`V(s_i) = \frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}` }
    ]
    expect(translatedMathRanges(source, target, runs).map(([a, b]) => target.slice(a, b))).toEqual([
      'N(si) = N(si−1)+1',
      'V(si) = (V(si−1)N(si−1)+r)/(N(si))'
    ])
  })

  it('替换成公式分段，文字总长不变；被高亮切开的公式保持原样', () => {
    const text = 'a vi 2 V b'
    const out = applyMath([{ text }], mathRanges(text, runs))
    expect(out.map((s) => s.text).join('')).toBe(text)
    expect(out.find((s) => s.tex)).toMatchObject({ text: 'vi 2 V', tex: 'v_{i}\in \mathcal{V}' })
    const split = applyMath([{ text: 'a vi' }, { text: ' 2 V b', mark: true }], mathRanges(text, runs))
    expect(split.some((s) => s.tex)).toBe(false)
  })
})

describe('被栏尾/页尾切断的段落', () => {
  const long = 'Similarly, HuggingGPT operates as an agent that synergizes ChatGPT’s linguistic capabilities with a diverse array of AI models from the Hugging'
  const left = item(1, 10, 'paragraph', 'S', long, [57, 530, 300, 640])

  it('下一段以大写专有名词开头、并且换了栏：接上（“…the Hugging | Face community…”）', () => {
    const right = item(2, 10, 'paragraph', 'S', 'Face community, thereby enhancing its proficiency in understanding audio content.', [333, 86, 540, 110])
    const doc = buildDoc([left, right], [], { showNoise: false })
    const passages = doc.blocks.filter((b) => b.type === 'passage')
    expect(passages).toHaveLength(1)
    expect(blockText((passages[0] as { parts: TextItem[] }).parts)).toContain('Hugging Face community')
  })

  it('换了页同样接上；小写开头不管换没换栏都接', () => {
    expect(continuesAcrossPage(left, item(2, 11, 'paragraph', 'S', 'Face community, thereby', [57, 86, 300, 110]))).toBe(true)
    expect(continuesAcrossPage(left, item(2, 10, 'paragraph', 'S', 'and then the next step', [57, 660, 300, 700]))).toBe(true)
  })

  it('脚注块保持独立，并显示在前后正文之间的引用段落之后', () => {
    const interruptedLeft = item(1, 10, 'paragraph', 'S', 'We compare three corridor construction approaches in random environments. The computation', [57, 530, 300, 640])
    const footnote = item(2, 10, 'footnote', 'S', '1 https://github.com/example/project', [57, 660, 300, 680])
    const tail = item(3, 10, 'paragraph', 'S', 'time. Vol quantifies the usable space.', [57, 690, 300, 720])
    const doc = buildDoc([interruptedLeft, footnote, tail], [], { showNoise: false })
    const passages = doc.blocks.filter((b) => b.type === 'passage') as Array<{ parts: TextItem[] }>
    expect(passages).toHaveLength(2)
    expect(passages[0].parts).toHaveLength(2)
    expect(blockText(passages[0].parts)).toContain('computation time. Vol quantifies')
    expect(passages[1].parts[0].kind).toBe('footnote')
  })

  it('页尾的半句和下页的后半句中间夹着被挪来的图/表注：跳过它们接回正文；括号结尾也算没写完', () => {
    const para = item(1, 3, 'paragraph', 'S', long + ' as shown (Fig. 2)', [57, 530, 300, 700])
    const cap = item(2, 4, 'caption', 'S', 'Fig. 2 | A caption', [57, 90, 300, 160])
    const rest = item(3, 4, 'paragraph', 'S', 'and the results are stable across settings.', [57, 170, 300, 200])
    const doc = buildDoc([para, cap, rest], [], { showNoise: false })
    const passages = doc.blocks.filter((b) => b.type === 'passage') as Array<{ parts: TextItem[] }>
    expect(passages).toHaveLength(2) // 接上的正文 + 图注
    expect(passages[0].parts).toHaveLength(2)
    expect(blockText(passages[0].parts)).toContain('(Fig. 2) and the results')
  })

  it('不该接的不接：上一段已经句末收尾、同栏里紧跟着的新段落、上一段太短', () => {
    const right = item(2, 10, 'paragraph', 'S', 'Face community, thereby enhancing its proficiency.', [333, 86, 540, 110])
    expect(continuesAcrossPage(item(1, 10, 'paragraph', 'S', long + ' models.', [57, 530, 300, 640]), right)).toBe(false)
    expect(continuesAcrossPage(left, item(2, 10, 'paragraph', 'S', 'Face community, thereby', [57, 660, 300, 700]))).toBe(false) // 同一栏往下：新段落
    expect(continuesAcrossPage(item(1, 10, 'paragraph', 'S', 'Short heading line', [57, 530, 300, 540]), right)).toBe(false)
  })
})

describe('自己下面没有正文的父标题', () => {
  const ol: OutlineItem[] = [
    { id: 'a', title: '1 Introduction', level: 1, page: 1 },
    { id: 'b', title: '2 Background', level: 1, page: 2 },
    { id: 'c', title: '2.1 Single agent', level: 2, page: 2 },
    { id: 'd', title: '2.2 Multi agents', level: 2, page: 3 },
    { id: 'e', title: '3 Method', level: 1, page: 4 }
  ]
  const its = [
    item(0, 1, 'paragraph', '1 Introduction'),
    item(1, 2, 'paragraph', '2.1 Single agent'), // “2 Background”下面没有自己的正文，直接是子小节
    item(2, 3, 'paragraph', '2.2 Multi agents'),
    item(3, 4, 'paragraph', '3 Method')
  ]
  const heads = (doc: ReturnType<typeof buildDoc>) => doc.blocks.filter((b) => b.type === 'heading').map((b) => (b.type === 'heading' ? `${b.title}@${b.level}` : ''))

  it('补上这个标题，和左边的目录一致（级别、顺序都对）', () => {
    const doc = buildDoc(its, ol, { showNoise: false })
    expect(heads(doc)).toEqual(['1 Introduction@1', '2 Background@1', '2.1 Single agent@2', '2.2 Multi agents@2', '3 Method@1'])
  })

  it('有正文的标题不会重复；没有目录时照旧只按正文里的章节', () => {
    const doc = buildDoc(its, ol, { showNoise: false })
    expect(heads(doc).filter((h) => h.startsWith('3 Method'))).toHaveLength(1)
    expect(heads(buildDoc(its, [], { showNoise: false }))).toEqual(['1 Introduction@2', '2.1 Single agent@2', '2.2 Multi agents@2', '3 Method@2'])
  })
})
