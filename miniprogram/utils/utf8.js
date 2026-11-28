// 增量 UTF-8 解码：分块到达的字节里，一个汉字可能被切成两半，
// 不完整的尾巴留到下一块再解。iOS 真机没有 TextDecoder，所以自己实现；有的话优先用它。

function codePointsToString(cps) {
  let out = ''
  const CHUNK = 4096
  for (let i = 0; i < cps.length; i += CHUNK) {
    out += String.fromCharCode.apply(null, cps.slice(i, i + CHUNK))
  }
  return out
}

function pushCodePoint(units, cp) {
  if (cp > 0xFFFF) {
    const v = cp - 0x10000
    units.push(0xD800 + (v >> 10), 0xDC00 + (v & 0x3FF))
  } else {
    units.push(cp)
  }
}

// 解码 bytes[0, end)，不合法的字节替换成 U+FFFD。
function decodeRange(bytes, end) {
  const units = []
  let i = 0
  while (i < end) {
    const b = bytes[i]
    let need = 0
    let cp = 0
    if (b < 0x80) {
      units.push(b)
      i += 1
      continue
    } else if (b >= 0xC2 && b < 0xE0) {
      need = 1; cp = b & 0x1F
    } else if (b >= 0xE0 && b < 0xF0) {
      need = 2; cp = b & 0x0F
    } else if (b >= 0xF0 && b < 0xF5) {
      need = 3; cp = b & 0x07
    } else {
      units.push(0xFFFD)
      i += 1
      continue
    }
    if (i + need >= end) {
      // 剩下的字节不够一个完整字符（flush 时的残尾，或坏数据）
      units.push(0xFFFD)
      i += 1
      continue
    }
    let ok = true
    for (let k = 1; k <= need; k++) {
      const c = bytes[i + k]
      if ((c & 0xC0) !== 0x80) { ok = false; break }
      cp = (cp << 6) | (c & 0x3F)
    }
    if (!ok) {
      units.push(0xFFFD)
      i += 1
      continue
    }
    pushCodePoint(units, cp)
    i += need + 1
  }
  return codePointsToString(units)
}

// 找到最后一个完整字符的结束位置，后面不完整的部分留给下一块。
function completeEnd(bytes) {
  const len = bytes.length
  const stop = Math.max(0, len - 4)
  for (let j = len - 1; j >= stop; j--) {
    const b = bytes[j]
    if ((b & 0xC0) === 0x80) continue
    let size = 1
    if (b >= 0xF0) size = 4
    else if (b >= 0xE0) size = 3
    else if (b >= 0xC0) size = 2
    return len - j < size ? j : len
  }
  return len
}

function concat(a, b) {
  if (!a.length) return b
  const out = new Uint8Array(a.length + b.length)
  out.set(a, 0)
  out.set(b, a.length)
  return out
}

function createDecoder() {
  if (typeof TextDecoder !== 'undefined') {
    try {
      const td = new TextDecoder('utf-8')
      return {
        decode: (buf) => td.decode(new Uint8Array(buf), { stream: true }),
        flush: () => td.decode()
      }
    } catch (e) {
      // 落到下面的手写实现
    }
  }
  let pending = new Uint8Array(0)
  return {
    decode(buf) {
      const bytes = concat(pending, new Uint8Array(buf))
      const end = completeEnd(bytes)
      pending = bytes.slice(end)
      return decodeRange(bytes, end)
    },
    flush() {
      const rest = pending
      pending = new Uint8Array(0)
      return rest.length ? decodeRange(rest, rest.length) : ''
    }
  }
}

module.exports = { createDecoder }
