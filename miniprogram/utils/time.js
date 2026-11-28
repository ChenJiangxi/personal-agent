// 服务端给的时间已按用户时区带偏移（如 2026-11-29T08:55:00+08:00）。
// 显示时直接用字符串里的年月日时分；判断「今天 / 明天」用同一个偏移算出的当前日期，不看手机时区。

const RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/

function pad(n) {
  return n < 10 ? '0' + n : '' + n
}

function parse(iso) {
  if (!iso || typeof iso !== 'string') return null
  const m = RE.exec(iso)
  if (!m) return null
  let offsetMin = null
  if (m[7]) {
    if (m[7] === 'Z') {
      offsetMin = 0
    } else {
      const sign = m[7].charAt(0) === '-' ? -1 : 1
      const digits = m[7].slice(1).replace(':', '')
      offsetMin = sign * (parseInt(digits.slice(0, 2), 10) * 60 + parseInt(digits.slice(2, 4), 10))
    }
  }
  return {
    y: +m[1], mo: +m[2], d: +m[3], h: +m[4], mi: +m[5],
    offsetMin
  }
}

function dayNumber(y, mo, d) {
  return Math.floor(Date.UTC(y, mo - 1, d) / 86400000)
}

function todayNumber(offsetMin) {
  const offset = offsetMin === null ? -new Date().getTimezoneOffset() : offsetMin
  const shifted = new Date(Date.now() + offset * 60000)
  return dayNumber(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate())
}

// 今天 08:55 / 明天 08:55 / 昨天 08:55 / 11月30日 08:55 / 2027年1月3日 08:55
function formatTime(iso) {
  const p = parse(iso)
  if (!p) return ''
  const hm = pad(p.h) + ':' + pad(p.mi)
  const diff = dayNumber(p.y, p.mo, p.d) - todayNumber(p.offsetMin)
  if (diff === 0) return '今天 ' + hm
  if (diff === 1) return '明天 ' + hm
  if (diff === -1) return '昨天 ' + hm
  const offset = p.offsetMin === null ? -new Date().getTimezoneOffset() : p.offsetMin
  const nowYear = new Date(Date.now() + offset * 60000).getUTCFullYear()
  const md = p.mo + '月' + p.d + '日 '
  return (p.y === nowYear ? md : p.y + '年' + md) + hm
}

// 只要时分：08:55
function formatClock(iso) {
  const p = parse(iso)
  return p ? pad(p.h) + ':' + pad(p.mi) : ''
}

// 只要日期：今天 / 明天 / 11月30日
function formatDay(iso) {
  const p = parse(iso)
  if (!p) return ''
  const diff = dayNumber(p.y, p.mo, p.d) - todayNumber(p.offsetMin)
  if (diff === 0) return '今天'
  if (diff === 1) return '明天'
  if (diff === -1) return '昨天'
  return p.mo + '月' + p.d + '日'
}

module.exports = { formatTime, formatClock, formatDay, parse }
