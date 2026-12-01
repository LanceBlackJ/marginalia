function wrapEnglish(t: string): ReactNode[] {
  // 仅把纯英文单词/缩写包进 span，防止 inter-character 拉开字母间距
  // 空格/括号保持在外面，允许在空格处自然断行；不把整段锁死在一行
  const parts = t.split(/([A-Za-z]+)/)
  return parts.map((part, i) => {
    if (part && /^[A-Za-z]+$/.test(part)) {
      return <span key={i} className="pd-tp-en">{part}</span>
    }
    return part
  })
}