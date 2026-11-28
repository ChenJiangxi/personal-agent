// 文档正文的简单 Markdown：# / ## / ### 标题、- 或 * 列表、1. 编号、**加粗**、空行分段、--- 分隔线。
// 解析成块，页面用 WXML 渲染，不用 rich-text，也不引第三方库。
//
// 块：{ type: 'h1'|'h2'|'h3'|'p', spans } | { type: 'ul', items: [spans] } | { type: 'ol', items: [{ num, spans }] } | { type: 'hr' }
// spans：[{ text, bold }]

const HEADING = /^(#{1,3})\s+(.*)$/
const BULLET = /^[-*•]\s+(.*)$/
// 「1. 」「2、」「3）」算编号；「3.5 公里」这种小数不算
const NUMBERED = /^(\d{1,3})(?:[.)]\s+|[、）]\s*)(.*)$/
const RULE = /^(-{3,}|\*{3,}|_{3,})$/

function spans(text) {
  const parts = String(text || '').split('**')
  // 奇数段是加粗；** 个数是单数时，最后一个没配对，原样当普通文字
  const unmatched = parts.length % 2 === 0
  const out = []
  parts.forEach((t, i) => {
    if (unmatched && i === parts.length - 1) {
      out.push({ text: '**' + t, bold: false })
      return
    }
    if (t) out.push({ text: t, bold: i % 2 === 1 })
  })
  return out.length ? out : [{ text: '', bold: false }]
}

function parse(content) {
  const lines = String(content || '').replace(/\r\n?/g, '\n').split('\n')
  const blocks = []
  let para = null
  let list = null

  const endPara = () => {
    if (para) blocks.push({ type: 'p', spans: spans(para.join('\n')) })
    para = null
  }
  const endList = () => {
    if (list) blocks.push(list)
    list = null
  }

  lines.forEach((raw) => {
    const line = raw.trim()
    if (!line) {
      endPara()
      endList()
      return
    }
    if (RULE.test(line)) {
      endPara()
      endList()
      blocks.push({ type: 'hr' })
      return
    }
    let m = HEADING.exec(line)
    if (m) {
      endPara()
      endList()
      blocks.push({ type: 'h' + m[1].length, spans: spans(m[2]) })
      return
    }
    m = BULLET.exec(line)
    if (m) {
      endPara()
      if (!list || list.type !== 'ul') {
        endList()
        list = { type: 'ul', items: [] }
      }
      list.items.push(spans(m[1]))
      return
    }
    m = NUMBERED.exec(line)
    if (m && m[2]) {
      endPara()
      if (!list || list.type !== 'ol') {
        endList()
        list = { type: 'ol', items: [] }
      }
      list.items.push({ num: m[1], spans: spans(m[2]) })
      return
    }
    endList()
    para = para || []
    para.push(line)
  })
  endPara()
  endList()
  return blocks
}

// 复制用的纯文字：去掉 # 和 **，列表换成「· 」，编号保留
function toPlain(content) {
  return String(content || '').replace(/\r\n?/g, '\n').split('\n').map((raw) => {
    const line = raw.replace(/\*\*/g, '')
    const t = line.trim()
    if (RULE.test(t)) return ''
    const h = HEADING.exec(t)
    if (h) return h[2]
    const b = BULLET.exec(t)
    if (b) return '· ' + b[1]
    return line.replace(/\s+$/, '')
  }).join('\n').replace(/\n{3,}/g, '\n\n').trim()
}

module.exports = { parse, toPlain }
