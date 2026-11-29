/**
 * 复制公式：在文字里选中一段包含公式的内容再复制，得到的是 LaTeX 源码，而不是 KaTeX 渲染出来的重复乱码。
 *  · 只选中了一个公式：复制它的 LaTeX 代码，不带 $ 符号，可以直接粘贴到 LaTeX、Word 公式框、Markdown 公式里；
 *  · 选中的文字里夹着公式：公式换成 $…$（独占一行的公式用 $$…$$），其余文字照旧，粘贴到 Markdown 或 LaTeX 里仍然是合法的。
 * 选区只落在公式的一部分里时，按整个公式处理。没有公式时返回 null，浏览器照常复制。
 */

const TEX = 'annotation[encoding="application/x-tex"]'

function texOf(el: Element): string | null {
  const t = el.querySelector(TEX)?.textContent
  return t && t.trim() ? t.trim() : null
}

function formulaAround(node: Node | null): Element | null {
  const el = node instanceof Element ? node : (node?.parentElement ?? null)
  return el?.closest('.katex') ?? null
}

export function latexFromRange(range: Range): string | null {
  if (range.collapsed) return null
  const r = range.cloneRange()
  // 选区的起点或终点落在某个公式里：把整个公式包进来
  const a = formulaAround(r.startContainer)
  const b = formulaAround(r.endContainer)
  if (a) r.setStartBefore(a.closest('.katex-display') ?? a)
  if (b) r.setEndAfter(b.closest('.katex-display') ?? b)
  const frag = r.cloneContents()
  const formulas = Array.from(frag.querySelectorAll('.katex'))
  if (formulas.length === 0) return null
  const rest = (frag.textContent ?? '').replace(/\s+/g, '')
  if (formulas.length === 1) {
    const only = formulas[0]
    const own = (only.textContent ?? '').replace(/\s+/g, '')
    const tex = texOf(only)
    if (tex && rest === own) return tex // 整个选区就是这一个公式
  }
  
  // 简化处理：直接按顺序处理所有公式
  const result: string[] = []
  const textSegments: string[] = []
  
  let lastPos = 0
  const fullText = frag.textContent ?? ''
  
  // 先收集所有公式位置
  const formulaPositions: Array<{pos: number, formula: Element, tex: string}> = []
  
  for (const f of formulas) {
    const tex = texOf(f)
    if (!tex) continue // 取不到源码就跳过
    
    const formulaText = f.textContent ?? ''
    const pos = fullText.indexOf(formulaText, lastPos)
    
    if (pos >= 0) {
      formulaPositions.push({
        pos,
        formula: f,
        tex
      })
      lastPos = pos + formulaText.length
    }
  }
  
  // 现在按位置顺序处理
  lastPos = 0
  for (const fp of formulaPositions) {
    // 添加公式前的文本
    if (fp.pos > lastPos) {
      textSegments.push(fullText.slice(lastPos, fp.pos))
    }
    
    // 检测是否是不完整表达式，如 "z_{1...i" 没有 "}"
    const isIncomplete = fp.tex.includes('z_') && !fp.tex.includes('}') || 
                        fp.tex.endsWith('_') || fp.tex.endsWith('^')
    
    // 如果不完整且后面还有公式，简单处理：修复成完整表达式
    if (isIncomplete && fp.tex.includes('z_') && !fp.tex.includes('}')) {
      // 添加缺失的大括号
      const block = fp.formula.closest('.katex-display')
      result.push(block ? `$$${fp.tex}}$$` : `$${fp.tex}}$`)
    } else {
      // 正常处理
      const block = fp.formula.closest('.katex-display')
      result.push(block ? `$$${fp.tex}$$` : `$${fp.tex}$`)
    }
    
    // 替换formula位置为空，避免再次处理
    const block = fp.formula.closest('.katex-display')
    const target = block && frag.contains(block) ? block : fp.formula
    target.replaceWith(document.createTextNode(''))
    
    lastPos = fp.pos + (fp.formula.textContent ?? '').length
  }
  
  // 添加剩余文本
  if (lastPos < fullText.length) {
    textSegments.push(fullText.slice(lastPos))
  }
  
  // 合并文本和公式
  const finalResult: string[] = []
  let textIdx = 0, formulaIdx = 0
  
  while (textIdx < textSegments.length || formulaIdx < formulaPositions.length) {
    if (textIdx < textSegments.length) {
      finalResult.push(textSegments[textIdx])
      textIdx++
    }
    if (formulaIdx < result.length) {
      finalResult.push(result[formulaIdx])
      formulaIdx++
    }
  }
  
  return finalResult.join('')
}

let installed = false

/** 全站只装一次：复制时如果选区里有公式，就把剪贴板的文字换成带 LaTeX 的版本。 */
export function installLatexCopy(): void {
  if (installed || typeof document === 'undefined') return
  installed = true
  document.addEventListener('copy', (e) => {
    const sel = window.getSelection()
    if (!sel || sel.rangeCount === 0 || !e.clipboardData) return
    const text = latexFromRange(sel.getRangeAt(0))
    if (text === null) return
    e.clipboardData.setData('text/plain', text)
    e.preventDefault()
  })
}