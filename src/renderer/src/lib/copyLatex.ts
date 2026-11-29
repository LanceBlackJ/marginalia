/**
 * 复制公式：在文字里选中一段包含公式的内容再复制，得到的是 LaTeX 源码，而不是 KaTeX 渲染出来的重复乱码。
 *  · 只选中了一个公式：复制它的 LaTeX 代码，不带 $ 符号，可以直接粘贴到 LaTeX、Word 公式框、Markdown 公式里；
 *  · 选中的文字里夹着公式：公式换成 $…$（独占一行的公式用 $$…$$），其余文字照旧，粘贴到 Markdown 或 LaTeX 里仍然是合法的。
 * 选区只落在公式的一部分里时，按整个公式处理。没有公式时返回 null，浏览器照常复制。
 *
 * 实现按“文档顺序遍历选区节点”重建文本：公式从 KaTeX 的 annotation 里取原始 LaTeX，
 * 不依赖渲染出的字形（textContent）定位，因此公式与文字、行内公式与块级公式之间不会错乱。
 */

const TEX = 'annotation[encoding="application/x-tex"]'

function texOf(el: Element): string | null {
  const t = el.querySelector(TEX)?.textContent
  return t && t.trim() ? t.trim() : null
}

function formulaAround(node: Node | null): Element | null {
  const el = node instanceof Element ? node : (node?.parentElement ?? null)
  // .katex-display 里包含着 .katex；从任意子节点向上找，优先取到 display 容器
  const display = el?.closest('.katex-display')
  return display ?? el?.closest('.katex') ?? null
}

/**
 * 按文档顺序把一个节点（及其子树）序列化成 “普通文本 + $公式$ / $$公式$$”。
 * 遇到 .katex 就整体替换为它的 LaTeX 源码，不深入其内部（避免输出渲染字形）。
 */
function serialize(node: Node, out: string[]): void {
  if (node.nodeType === Node.TEXT_NODE) {
    const v = node.textContent ?? ''
    if (v) out.push(v)
    return
  }
  if (node instanceof HTMLElement) {
    if (node.classList.contains('katex')) {
      const tex = texOf(node)
      if (tex) {
        const block = node.closest('.katex-display') != null
        // 用字符串拼接，避免模板字符串里 $${…} 的插值歧义（$${tex}$$ 会被解析成 $ + tex + $$）
        out.push((block ? '$$' : '$') + tex + (block ? '$$' : '$'))
      }
      return
    }
    // .katex-display 里的子 .katex 会由上面的分支处理；这里继续递归以便处理
    // display 容器与公式之间的空白文本节点。
  }
  const children = [...node.childNodes]
  for (const child of children) serialize(child, out)
}

export function latexFromRange(range: Range): string | null {
  if (range.collapsed) return null
  const r = range.cloneRange()
  // 选区的起点或终点落在某个公式里：把整个公式（或整个块级公式）包进来
  const a = formulaAround(r.startContainer)
  const b = formulaAround(r.endContainer)
  if (a) r.setStartBefore(a)
  if (b) r.setEndAfter(b)

  const frag = r.cloneContents()
  if (!frag.querySelector('.katex')) return null

  // 只选中了一个公式（选区里没有其他文本/公式）：直接给不带 $ 的 LaTeX 代码。
  const formulas = Array.from(frag.querySelectorAll('.katex'))
  if (formulas.length === 1) {
    const only = formulas[0]
    const tex = texOf(only)
    // 选区扩展后刚好就是这个公式本身，而不是周围还夹着普通文字
    if (tex) {
      const rest = frag.textContent ?? ''
      const own = only.textContent ?? ''
      // 只保留公式自身节点（含 display 容器）时，frag.textContent 应等于公式的 textContent
      if (normalizeWs(rest) === normalizeWs(own)) return tex
    }
  }

  const out: string[] = []
  serialize(frag, out)
  const joined = out.join('')
  return joined
}

function normalizeWs(s: string): string {
  return s.replace(/\s+/g, '').trim()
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
