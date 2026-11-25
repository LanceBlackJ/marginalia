import { describe, expect, it } from 'vitest'
import type { CitationMarker, RefItem, RefResolution } from '@/lib/types.references'
import { bibtex, expandNumbers, inferAuthorYearMarkers, matchLabel, mergeParaRefs, placePopover, plainCitation, refHeadline, splitByMarkers, splitCjkSup, splitLooseBrackets, splitSegmentsByMarkers, splitSupDigits, type ParaRefs } from './refModel'

const ref = (over: Partial<RefItem> = {}): RefItem => ({
  index: 1, ord: 5, page: 7, ords: [5], raw: '1. Rivera, A. & Chen, L. Cascade failure in layered networks. Phys. Rev. E 80, 41 (2009).',
  authors: ['Rivera, A.', 'Chen, L.'], title: 'Cascade failure in layered networks', year: 2009, venue: 'Phys. Rev. E 80, 41', doi: '', arxiv: '', url: '',
  merged: false, messy: false, ...over
})

describe('expandNumbers', () => {
  it('expands lists and ranges, drops duplicates and absurd ranges', () => {
    expect(expandNumbers('1,2')).toEqual([1, 2])
    expect(expandNumbers('3, 5-7')).toEqual([3, 5, 6, 7])
    expect(expandNumbers('14–18')).toEqual([14, 15, 16, 17, 18])
    expect(expandNumbers('1,1,2')).toEqual([1, 2])
    expect(expandNumbers('1–200')).toEqual([])
    expect(expandNumbers('9–3')).toEqual([])
  })
})

describe('splitSupDigits', () => {
  const valid = new Set([1, 2, 3, 8, 14, 15, 16])
  it('makes each comma-separated number clickable and keeps ranges whole', () => {
    expect(splitSupDigits('1,2', valid)).toEqual([{ text: '1', refs: [1] }, { text: ',' }, { text: '2', refs: [2] }])
    expect(splitSupDigits('3,8,14–16', valid)).toEqual([
      { text: '3', refs: [3] }, { text: ',' }, { text: '8', refs: [8] }, { text: ',' }, { text: '14–16', refs: [14, 15, 16] }
    ])
  })
  it('leaves numbers the backend did not confirm as plain text', () => {
    expect(splitSupDigits('2,99', valid)).toEqual([{ text: '2', refs: [2] }, { text: ',' }, { text: '99' }])
    expect(splitSupDigits('50', valid)).toEqual([{ text: '50' }])
  })
})

describe('splitByMarkers', () => {
  const mk = (text: string, refs: number[]): CitationMarker => ({ kind: 'bracket', text, start: 0, end: 0, refs })
  it('splits text around markers in order', () => {
    expect(splitByMarkers('As shown [3] and later [4–5], yes.', [mk('[3]', [3]), mk('[4–5]', [4, 5])])).toEqual([
      { text: 'As shown ' }, { text: '[3]', refs: [3] }, { text: ' and later ' }, { text: '[4–5]', refs: [4, 5] }, { text: ', yes.' }
    ])
  })
  it('ignores markers that cannot be found in the display text and returns plain text when nothing matches', () => {
    expect(splitByMarkers('No citation here.', [mk('[3]', [3])])).toEqual([{ text: 'No citation here.' }])
    expect(splitByMarkers('plain', [])).toEqual([{ text: 'plain' }])
  })
  it('finds repeated markers one after another', () => {
    const out = splitByMarkers('[1] and [1] again', [mk('[1]', [1]), mk('[1]', [1])])
    expect(out.filter((p) => p.refs)).toHaveLength(2)
  })
  it('does not misplace nested citation markers from an old cache', () => {
    const text = '(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)'
    expect(splitByMarkers(text, [
      { kind: 'authoryear', text, start: 0, end: text.length, refs: [1, 2, 3] },
      { kind: 'authoryear', text: 'Li et al., 2023a', start: 21, end: 37, refs: [2] }
    ])).toEqual([{ text, refs: [1, 2, 3] }])
  })
  it('finds the same citation group in Chinese text with full-width punctuation', () => {
    const source = '(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)'
    const translated = '近年来，（Hong et al.，2023； Li et al.，2023a； Wu et al.，2023）。'
    expect(splitByMarkers(translated, [{ kind: 'authoryear', text: source, start: 0, end: source.length, refs: [1, 2, 3] }])).toEqual([
      { text: '近年来，' },
      { text: '（Hong et al.，2023； Li et al.，2023a； Wu et al.，2023）', refs: [1, 2, 3] },
      { text: '。' }
    ])
  })
  it('keeps one multi-paper citation clickable when formatting splits it', () => {
    const text = '已引起广泛关注(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)。'
    const pieces = splitSegmentsByMarkers(
      [{ text: '已引起广泛关注(Hong et al., 2023; Li et al., ' }, { text: '2023a; Wu et al., 2023)。', bold: true }],
      [{ kind: 'authoryear', text: '(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)', start: 7, end: 61, refs: [10, 15, 30] }]
    )
    expect(pieces?.filter((p) => p.refs).map((p) => [p.text, p.refs])).toEqual([
      ['(Hong et al., 2023; Li et al., ', [10, 15, 30]],
      ['2023a; Wu et al., 2023)', [10, 15, 30]]
    ])
    expect(pieces?.map((p) => p.text).join('')).toBe(text)
  })
})

describe('mergeParaRefs', () => {
  it('shifts marker coordinates when a displayed paragraph spans multiple extracted parts', () => {
    const first = 'Intro (Hong et al., 2023; Li et al., 2023a; Wu et al., 2023). These systems demon-'
    const second = 'strated potential in coding (Hong et al., 2023), scientific discovery (Ghafarollahi & Buehler, 2024).'
    const firstCitation = '(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)'
    const secondHong = 'Hong et al., 2023'
    const secondGhafarollahi = 'Ghafarollahi & Buehler, 2024'
    const map = new Map<number, ParaRefs>([
      [2, { sup: new Set(), text: [{ kind: 'authoryear', text: firstCitation, start: first.indexOf(firstCitation), end: first.indexOf(firstCitation) + firstCitation.length, refs: [10, 15, 30] }] }],
      [3, { sup: new Set(), text: [
        { kind: 'authoryear', text: secondHong, start: second.indexOf(secondHong), end: second.indexOf(secondHong) + secondHong.length, refs: [10] },
        { kind: 'authoryear', text: secondGhafarollahi, start: second.indexOf(secondGhafarollahi), end: second.indexOf(secondGhafarollahi) + secondGhafarollahi.length, refs: [8] }
      ] }]
    ])
    const refs = mergeParaRefs([2, 3], map, [first.length, second.length])
    expect(refs).not.toBeNull()
    const pieces = splitByMarkers(`${first} ${second}`, refs?.text ?? [])
    expect(pieces.filter((piece) => piece.refs).map((piece) => [piece.text, piece.refs])).toEqual([
      [firstCitation, [10, 15, 30]],
      [secondHong, [10]],
      [secondGhafarollahi, [8]]
    ])
  })
})

describe('citation formats', () => {
  const found: RefResolution = { index: 1, found: true, title: 'Cascade Failure in Layered Networks', authors: ['Alex Rivera', 'Li Chen'], year: 2009, venue: 'Physical Review E', doi: '10.1103/x' }
  it('prefers the looked-up record, falls back to parsed fields, then to the raw text', () => {
    expect(plainCitation(ref(), found)).toContain('Cascade Failure in Layered Networks')
    expect(plainCitation(ref(), found)).toContain('https://doi.org/10.1103/x')
    expect(plainCitation(ref(), null)).toContain('Rivera, A., Chen, L. (2009) Cascade failure')
    expect(plainCitation(ref({ title: '', authors: [] }), null)).toBe(ref().raw)
  })
  it('writes bibtex with only the fields that exist and escapes braces', () => {
    const b = bibtex(ref(), found)
    expect(b).toMatch(/^@article\{Rivera2009cascade,/)
    expect(b).toContain('author = {Alex Rivera and Li Chen}')
    expect(b).toContain('doi = {10.1103/x}')
    const plain = bibtex(ref({ title: 'A {braced} title', venue: '', year: null, authors: [] }), null)
    expect(plain).toContain('title = {A braced title}')
    expect(plain).not.toContain('journal')
    expect(plain).not.toContain('year')
  })
})

describe('inferAuthorYearMarkers', () => {
  it('recovers a whole multi-paper group from confirmed reference records', () => {
    const text = '已引起广泛关注(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)。'
    const markers = inferAuthorYearMarkers(text, [
      ref({ index: 10, authors: ['Hong, S.', 'et al.'], year: 2023, raw: 'Hong, S. et al. MetaGPT, 2023.' }),
      ref({ index: 15, authors: ['Li, G.'], year: 2023, raw: 'Li, G. CAMEL, 2023a.' }),
      ref({ index: 30, authors: ['Wu, Q.'], year: 2023, raw: 'Wu, Q. AutoGen, 2023.' })
    ])
    expect(markers).toEqual([{ kind: 'authoryear', text: '(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)', start: 7, end: 61, refs: [10, 15, 30] }])
  })

  it('matches full-width punctuation and initials-before-surname author records', () => {
    const text = '相关工作（Ghafarollahi ＆ Buehler，2024；Hong et al.，2023；Li et al.，2023a；Wu et al.，2023）。'
    const markers = inferAuthorYearMarkers(text, [
      ref({ index: 8, authors: ['M. Ghafarollahi', 'Buehler, M. J.'], year: 2024, raw: 'Ghafarollahi, A. and Buehler, M. J. Sciagents (2024).' }),
      ref({ index: 10, authors: ['Hong, S.'], year: 2023, raw: 'Hong, S. MetaGPT (2023).' }),
      ref({ index: 15, authors: ['Li, G.'], year: 2023, raw: 'Li, G. CAMEL (2023a).' }),
      ref({ index: 30, authors: ['Wu, Q.'], year: 2023, raw: 'Wu, Q. AutoGen (2023).' })
    ])
    expect(markers).toEqual([{ kind: 'authoryear', text: '（Ghafarollahi ＆ Buehler，2024；Hong et al.，2023；Li et al.，2023a；Wu et al.，2023）', start: 4, end: text.length - 1, refs: [8, 10, 15, 30] }])
  })
})

describe('placePopover', () => {
  const vp = { w: 1000, h: 700 }
  it('puts the card below the marker when there is room, above otherwise, and clamps horizontally', () => {
    expect(placePopover({ left: 100, right: 110, top: 100, bottom: 114 }, 360, vp)).toMatchObject({ top: 120 })
    const above = placePopover({ left: 100, right: 110, top: 600, bottom: 614 }, 360, vp)
    expect(above.top).toBeUndefined()
    expect(above.bottom).toBe(106)
    expect(placePopover({ left: 5, right: 15, top: 100, bottom: 114 }, 360, vp).left).toBe(8)
    expect(placePopover({ left: 990, right: 998, top: 100, bottom: 114 }, 360, vp).left).toBe(632)
  })
})

describe('labels', () => {
  it('describes match levels and headlines', () => {
    expect(matchLabel('low')).toContain('可能不是同一篇')
    expect(matchLabel('high')).toBe('匹配可信度高')
    expect(refHeadline(ref())).toBe('Cascade failure in layered networks')
    expect(refHeadline(ref({ title: '' }))).toMatch(/^Rivera, A\./)
  })
})

describe('splitLooseBrackets（译文里被改写的方括号引用）', () => {
  const valid = new Set([64, 65, 66, 70, 71])
  it('破折号、全角括号、方头括号都认；只认确实存在的编号', () => {
    const r = splitLooseBrackets('具有[64-66]卓越，［70］与【71】，[99]不存在', valid)
    expect(r.filter((p) => p.refs).map((p) => [p.text, p.refs])).toEqual([['[64-66]', [64, 65, 66]], ['［70］', [70]], ['【71】', [71]]])
    expect(r.map((p) => p.text).join('')).toBe('具有[64-66]卓越，［70］与【71】，[99]不存在')
  })
  it('原样的写法和中文逗号分隔也认', () => {
    expect(splitLooseBrackets('[64–66]具有', valid)[0]).toEqual({ text: '[64–66]', refs: [64, 65, 66] })
    expect(splitLooseBrackets('见[64，70]', valid).find((p) => p.refs)?.refs).toEqual([64, 70])
  })
  it('没有可认的就原样返回', () => {
    expect(splitLooseBrackets('没有引用 [Fig. 3]', valid)).toEqual([{ text: '没有引用 [Fig. 3]' }])
  })
})

describe('splitByMarkers 用前文定位短标记（PDF 链接识别的标记）', () => {
  it('“64”在前面的句子里也出现过：靠前文落在括号里的那一处', () => {
    const text = 'We use 64 layers [64, 66] in total.'
    const r = splitByMarkers(text, [{ kind: 'link', text: '64', start: 12, end: 14, refs: [64], pre: 'layers [' }])
    expect(r.filter((p) => p.refs).map((p) => p.text)).toEqual(['64'])
    expect(r.map((p) => p.text).join('')).toBe(text)
    expect(r[0].text).toBe('We use 64 layers [') // 不会把前面那个“64 layers”当成引用
  })
  it('没有前文时和以前一样按顺序找', () => {
    const r = splitByMarkers('see [3] and [4]', [{ kind: 'bracket', text: '[3]', start: 4, end: 7, refs: [3] }, { kind: 'bracket', text: '[4]', start: 12, end: 15, refs: [4] }])
    expect(r.filter((p) => p.refs).map((p) => p.refs)).toEqual([[3], [4]])
  })
})

describe('译文里的引用角标', () => {
  const valid = new Set([1, 2, 3, 4, 5, 6, 7, 9])
  it('贴在汉字或全角标点后面、编号确实存在的数字，认成引用', () => {
    const p = splitCjkSup('维持基本功能的能力1–3。韧性的丧失3–5。理解其整体系统韧性至关重要6。', valid)
    expect(p.filter((x) => x.refs).map((x) => [x.text, x.refs])).toEqual([
      ['1–3', [1, 2, 3]],
      ['3–5', [3, 4, 5]],
      ['6', [6]]
    ])
  })
  it('数字后直接接英文破折号时仍保持为引用上标', () => {
    expect(splitCjkSup('主要关注网络的拓扑结构的方法4,9——而非动力学。', valid)).toEqual([
      { text: '主要关注网络的拓扑结构的方法' },
      { text: '4,9', refs: [4, 9] },
      { text: '——而非动力学。' }
    ])
  })
  it('数字后接中文全角括号时仍保持为引用上标', () => {
    expect(splitCjkSup('包括度中心性3（DC：d_i）、集体影响力7（CI）。', valid).filter((x) => x.refs).map((x) => [x.text, x.refs])).toEqual([
      ['3', [3]],
      ['7', [7]]
    ])
  })
  it('“图 2”“第 3 节”“提高了 5 倍”“共 3 个”和不存在的编号都不是引用', () => {
    expect(splitCjkSup('如图2，结果见第3节，提高了5倍，共3个。', valid).some((x) => x.refs)).toBe(false)
    expect(splitCjkSup('这是一个结论99。', valid).some((x) => x.refs)).toBe(false)
  })
})
