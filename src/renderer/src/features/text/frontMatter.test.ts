import { describe, expect, it } from 'vitest'
import type { TextItem } from '@/lib/api.text'
import { parseAffiliations, parseAuthorEntries, parseAuthors, splitFront } from './frontMatter'

const it_ = (ord: number, section: string | null, text: string, kind: TextItem['kind'] = 'paragraph'): TextItem => ({
  ord,
  page: 1,
  kind,
  section_title: section,
  text,
  bbox: [0, 0, 1, 1]
})

describe('parseAuthors', () => {
  it('drops affiliation digits, the email glyph and broken characters', () => {
    expect(parseAuthors('Changjun Fan1,2, Li Zeng1, Yizhou Sun 2 \ud889 and Yang-Yu Liu 3,4 \ud889')).toEqual(['Changjun Fan', 'Li Zeng', 'Yizhou Sun', 'Yang-Yu Liu'])
    expect(parseAuthors('Ann Lee* and Bo Chen✉')).toEqual(['Ann Lee', 'Bo Chen'])
  })

  it('splits a multi-line conference author row without separators', () => {
    expect(parseAuthors('Chi Wang 6 Huazheng Wang 7 8 Yiran Chen 2 Qingyun Wu 1 8')).toEqual([
      'Chi Wang', 'Huazheng Wang', 'Yiran Chen', 'Qingyun Wu'
    ])
  })

  it('does not treat professional society grades as author names', () => {
    expect(parseAuthors('Honghao Pan, Hang Wang, Farshad Arvin, Senior Member, IEEE, and Junyan Hu, Senior Member, IEEE')).toEqual([
      'Honghao Pan', 'Hang Wang', 'Farshad Arvin', 'Junyan Hu'
    ])
  })

  it('keeps affiliation and contribution markers attached to each author', () => {
    expect(parseAuthorEntries('Shaokun Zhang * † 1 Ming Yin * 2 Jieyu Zhang 3 Jiale Liu 1 Chi Wang 6')).toEqual([
      { name: 'Shaokun Zhang', markers: ['*', '†', '1'] },
      { name: 'Ming Yin', markers: ['*', '2'] },
      { name: 'Jieyu Zhang', markers: ['3'] },
      { name: 'Jiale Liu', markers: ['1'] },
      { name: 'Chi Wang', markers: ['6'] }
    ])
  })
})

describe('parseAffiliations', () => {
  it('splits numbered affiliations into lines', () => {
    const lines = parseAffiliations('1College of Systems Engineering, NUDT, Changsha, China. 2Department of Computer Science, UCLA, USA. 3Center for Complex Networks, Northeastern University, USA.')
    expect(lines).toHaveLength(3)
    expect(lines[0].startsWith('1College of Systems')).toBe(true)
    expect(lines[2].startsWith('3Center for Complex')).toBe(true)
  })

  it('recognizes Chinese institution lines and numbered affiliations', () => {
    expect(parseAffiliations('1北京大学物理学院 2清华大学计算机系')).toEqual(['1北京大学物理学院', '2清华大学计算机系'])
  })

  it('keeps a postal-code line break in one affiliation and leaves email for the email list', () => {
    const { front } = splitFront([
      it_(0, '首部信息', 'Honghao Pan, Hang Wang, Farshad Arvin, Junyan Hu'),
      it_(1, '首部信息', 'The authors are with the Department of Computer Science, Durham University, DH1'),
      it_(2, '首部信息', '3LE Durham, U.K. (e-mail: honghao.pan@durham.ac.uk; junyan.hu@durham.ac.uk).'),
    ])
    expect(front?.affiliations?.lines).toEqual([
      'The authors are with the Department of Computer Science, Durham University, DH1 3LE Durham, U.K.',
    ])
    expect(front?.emails.map((email) => email.text)).toEqual([
      'honghao.pan@durham.ac.uk',
      'junyan.hu@durham.ac.uk',
    ])
  })

  it('removes contribution or correspondence prefixes before numbered institutions', () => {
    expect(parseAffiliations('Equal contribution 1Pennsylvania State University 2Duke University')).toEqual([
      '1Pennsylvania State University', '2Duke University'
    ])
    expect(parseAffiliations('Correspondence: Yu Wu yu@example.org 1School of Computer Science')).toEqual([
      '1School of Computer Science'
    ])
  })

  it('separates an unnumbered research-team affiliation from brace-wrapped emails', () => {
    const { front } = splitFront([
      it_(0, '首部信息', 'Jason Wei Xuezhi Wang Dale Schuurmans Maarten Bosma'),
      it_(1, '首部信息', 'Brian Ichter Fei Xia Ed H. Chi Quoc V. Le Denny Zhou'),
      it_(2, '首部信息', 'Google Research, Brain Team {jasonwei, dennyzhou}@google.com'),
    ])
    expect(front?.authors?.names).toEqual([
      'Jason Wei', 'Xuezhi Wang', 'Dale Schuurmans', 'Maarten Bosma',
      'Brian Ichter', 'Fei Xia', 'Ed H. Chi', 'Quoc V. Le', 'Denny Zhou',
    ])
    expect(front?.affiliations?.lines).toEqual(['Google Research, Brain Team'])
    expect(front?.emails.map((e) => e.text)).toEqual(['{jasonwei, dennyzhou}@google.com'])
  })

  it('separates authors from a numbered affiliation merged into the same PDF text block', () => {
    const { front } = splitFront([
      it_(0, '首部信息', 'Iman Mirzadeh1 Keivan Alizadeh1 Hooman Shahrokhi2∗ Oncel Tuzel1 Samy Bengio1 Mehrdad Farajtabar1† 1Apple 2Washington State University')
    ])
    expect(front?.authors?.names).toEqual([
      'Iman Mirzadeh', 'Keivan Alizadeh', 'Hooman Shahrokhi',
      'Oncel Tuzel', 'Samy Bengio', 'Mehrdad Farajtabar',
    ])
    expect(front?.affiliations?.lines).toEqual(['1Apple', '2Washington State University'])
  })
})

describe('splitFront', () => {
  const items = [
    it_(0, '首部信息', 'https://doi.org/10.1038/s42256-020-0177-2'),
    it_(1, '首部信息', 'Changjun Fan1,2, Li Zeng1 and Yang-Yu Liu 3,4 \ud889'),
    it_(2, 'Abstract', 'Finding an optimal set of nodes, called key players, is a fundamental problem.'),
    it_(3, '正文', 'The network is a common data structure.'),
    it_(4, '首部信息', '1College of Systems Engineering, Changsha, China. 2Department of Computer Science, UCLA. e-mail: yyl@neu.edu'),
    it_(5, '首部信息', 'Received: 6 October 2019; Accepted: 14 April 2020;'),
    it_(6, '正文', 'caption', 'caption')
  ]

  it('sorts the front section into DOI, authors, affiliations, dates and emails', () => {
    const { front, abstract, rest } = splitFront(items)
    expect(front?.doi?.text).toContain('10.1038')
    expect(front?.authors?.names).toEqual(['Changjun Fan', 'Li Zeng', 'Yang-Yu Liu'])
    expect(front?.authors?.entries.map((a) => a.markers)).toEqual([['1', '2'], ['1'], ['3', '4']])
    expect(front?.affiliations?.lines.length).toBe(2)
    expect(front?.dates.map((d) => d.ord)).toEqual([5])
    expect(front?.emails.map((e) => e.text)).toEqual(['yyl@neu.edu'])
    expect(abstract.map((a) => a.ord)).toEqual([2])
    expect(rest.map((r) => r.ord)).toEqual([3, 6]) // 信息块和摘要里的段落不再在正文里重复
  })

  it('accumulates authors that were split into multiple front paragraphs', () => {
    const { front, rest } = splitFront([
      it_(0, '首部信息', 'Ann Lee 1 Bo Chen 2'),
      it_(1, '首部信息', 'Cara Diaz 3 Dan Wu 4'),
      it_(2, '正文', 'A real paragraph.')
    ])
    expect(front?.authors?.names).toEqual(['Ann Lee', 'Bo Chen', 'Cara Diaz', 'Dan Wu'])
    expect(rest.map((r) => r.ord)).toEqual([2])
  })

  it('does not append conference publication metadata to the author list', () => {
    const { front } = splitFront([
      it_(0, '首部信息', 'Shaokun Zhang 1 Ming Yin 2 Chi Wang 6 Huazheng Wang 7 8'),
      it_(1, '首部信息', 'Proceedings of the 42nd International Conference on Machine Learning, Vancouver, Canada. PMLR 267, 2025. Copyright by the author(s).'),
    ])
    expect(front?.authors?.names).toEqual(['Shaokun Zhang', 'Ming Yin', 'Chi Wang', 'Huazheng Wang'])
    expect(front?.other.map((o) => o.text)).toHaveLength(1)
  })

  it('keeps keywords and journal metadata after the abstract, outside the author block', () => {
    const { front, rest } = splitFront([
      it_(0, '首部信息', 'Andrew Chaytor'),
      it_(1, '首部信息', 'Keywords Cardiac output; heart rate; stroke volume'),
      it_(2, '首部信息', 'Royal College of Anaesthetists CPD matrix:'),
      it_(3, '首部信息', '1A01'),
      it_(4, 'Abstract', 'Cardiac output is the volume of blood ejected per ventricle per minute.'),
      it_(5, '正文', 'The cardiovascular system is a closed hydraulic network.')
    ])
    expect(front?.authors?.names).toEqual(['Andrew Chaytor'])
    expect(front?.other).toEqual([])
    expect(front?.postAbstract).toEqual([
      { ord: 1, text: 'Keywords Cardiac output; heart rate; stroke volume' },
      { ord: 2, text: 'Royal College of Anaesthetists CPD matrix:' },
      { ord: 3, text: '1A01' }
    ])
    expect(rest.map((r) => r.ord)).toEqual([5])
  })

  it('repairs old cached parses that left keywords inside the abstract section', () => {
    const { front, abstract, rest } = splitFront([
      it_(0, '首部信息', 'Andrew Chaytor'),
      it_(1, 'Abstract', 'Cardiac output is the volume of blood ejected per ventricle per minute.'),
      it_(2, 'Abstract', 'Keywords Cardiac output; heart rate; stroke volume'),
      it_(3, 'Abstract', 'Royal College of Anaesthetists CPD matrix:'),
      it_(4, 'Abstract', '1A01'),
      it_(5, 'Abstract', 'The cardiovascular system comprises a dual pumping mechanism.')
    ])
    expect(front?.postAbstract.map((m) => m.ord)).toEqual([2, 3, 4])
    expect(abstract.map((a) => a.ord)).toEqual([1])
    expect(rest.map((r) => r.ord)).toEqual([5])
    expect(rest[0].section_title).toBe('正文')
  })

  it('keeps a long author biography footnote in the original reading flow', () => {
    const biography = 'Andrew Chaytor PhD is a Lecturer at the School of Medicine and Health, Durham University, UK. Conflicts of interest: none declared.'
    const { front, rest } = splitFront([
      it_(0, '首部信息', 'Andrew Chaytor'),
      it_(1, 'Abstract', 'Cardiac output is the volume of blood ejected per ventricle per minute.'),
      it_(2, '正文', 'The cardiovascular system comprises a dual pumping mechanism.'),
      it_(3, 'Cardiac output', 'Figure 1', 'caption'),
      it_(4, '首部信息', biography, 'front'),
      it_(5, 'Learning objectives', 'After reading this article, you should appreciate these mechanisms.', 'aside')
    ])
    expect(front?.affiliations).toBeNull()
    expect(front?.other).toEqual([])
    expect(rest.find((r) => r.ord === 4)?.section_title).toBeNull()
  })

  it('repairs old caches that stored numbered institutions as body text', () => {
    const { front, abstract, rest } = splitFront([
      it_(0, '正文', 'Shaokun Zhang, Ming Yin, Jieyu Zhang'),
      it_(1, '正文', '1Google Research, Seattle, WA, USA. 2Massachusetts Institute of Technology, Cambridge, MA, USA. 3Google DeepMind, Mountain View, CA, USA.'),
      it_(2, 'Abstract', 'We study a general problem and present a method for solving it.')
    ])
    expect(front?.affiliations?.lines).toEqual([
      '1Google Research, Seattle, WA, USA.',
      '2Massachusetts Institute of Technology, Cambridge, MA, USA.',
      '3Google DeepMind, Mountain View, CA, USA.'
    ])
    expect(rest.map((r) => r.ord)).toEqual([0])
    expect(abstract.map((r) => r.ord)).toEqual([2])
  })

  it('leaves everything in place when there is no front section', () => {
    const plain = [it_(0, 'Introduction', 'text one'), it_(1, 'Methods', 'text two')]
    const { front, abstract, rest } = splitFront(plain)
    expect(front).toBeNull()
    expect(abstract).toEqual([])
    expect(rest).toHaveLength(2)
  })
})

describe('splitFront: 首页底部的作者信息（kind=front）', () => {
  it('不管落在哪个章节，都从正文里拿出来放进信息块', () => {
    const items = [
      it_(0, 'Introduction', 'Enhancing the reliability of agents has long been promising.'),
      it_(1, 'Introduction', '*Correspondence: Yu Wu wuyucs@whu.edu.cn 1 School of Computer Science, Wuhan University, China', 'front'),
      it_(2, 'Introduction', '© The Author(s) 2024. Open Access This article is licensed under a Creative Commons license.', 'front'),
      it_(3, 'Introduction', 'Large language models have demonstrated exceptional potential.')
    ]
    const { front, rest } = splitFront(items)
    expect(rest.map((r) => r.ord)).toEqual([0, 3])
    expect(front?.emails.map((e) => e.text)).toContain('wuyucs@whu.edu.cn')
    expect(front?.other.some((o) => o.text.includes('licensed'))).toBe(true)
  })
})
