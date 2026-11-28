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

const WEEK = ['日', '一', '二', '三', '四', '五', '六']

function deviceOffset() {
  return -new Date().getTimezoneOffset()
}

// 毫秒时间戳（用于比较先后、算间隔）
function toEpoch(iso) {
  const p = parse(iso)
  if (!p) return 0
  const off = p.offsetMin === null ? deviceOffset() : p.offsetMin
  return Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi) - off * 60000
}

// 字符串里的时区偏移（分钟）；没有就用手机时区
function offsetOf(iso) {
  const p = parse(iso)
  return p && p.offsetMin !== null ? p.offsetMin : deviceOffset()
}

// 时间戳 → 带偏移的 ISO 字符串，给本地刚发出的消息用
function isoFromEpoch(ms, offsetMin) {
  const off = offsetMin === null || offsetMin === undefined ? deviceOffset() : offsetMin
  const d = new Date(ms + off * 60000)
  const a = Math.abs(off)
  return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) +
    'T' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':00' +
    (off < 0 ? '-' : '+') + pad(Math.floor(a / 60)) + ':' + pad(a % 60)
}

// 同一天的分组键
function dayKey(iso) {
  const p = parse(iso)
  return p ? dayNumber(p.y, p.mo, p.d) : 0
}

function isToday(iso) {
  const p = parse(iso)
  return !!p && dayNumber(p.y, p.mo, p.d) === todayNumber(p.offsetMin)
}

// 今天 / 明天 / 昨天 / 周三 12月2日 / 2027年1月3日 周日
function formatDayLong(iso) {
  const p = parse(iso)
  if (!p) return ''
  const diff = dayNumber(p.y, p.mo, p.d) - todayNumber(p.offsetMin)
  if (diff === 0) return '今天'
  if (diff === 1) return '明天'
  if (diff === -1) return '昨天'
  const w = '周' + WEEK[new Date(Date.UTC(p.y, p.mo - 1, p.d)).getUTCDay()]
  const offset = p.offsetMin === null ? deviceOffset() : p.offsetMin
  const nowYear = new Date(Date.now() + offset * 60000).getUTCFullYear()
  return p.y === nowYear ? w + ' ' + p.mo + '月' + p.d + '日' : p.y + '年' + p.mo + '月' + p.d + '日 ' + w
}

// 今天的日期：11月28日 周六（按给定偏移，默认手机时区）
function todayText(offsetMin) {
  const off = offsetMin === null || offsetMin === undefined ? deviceOffset() : offsetMin
  const d = new Date(Date.now() + off * 60000)
  return (d.getUTCMonth() + 1) + '月' + d.getUTCDate() + '日 周' + WEEK[d.getUTCDay()]
}

// 只有日期的「2026-12-06」→ 今天 / 明天 / 12月6日 / 2027年1月3日（目标的截止日期用）
function formatDate(ymd) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || '')
  if (!m) return ''
  const y = +m[1]
  const mo = +m[2]
  const d = +m[3]
  const diff = dayNumber(y, mo, d) - todayNumber(null)
  if (diff === 0) return '今天'
  if (diff === 1) return '明天'
  const nowYear = new Date(Date.now() + deviceOffset() * 60000).getUTCFullYear()
  return y === nowYear ? mo + '月' + d + '日' : y + '年' + mo + '月' + d + '日'
}

module.exports = {
  formatTime, formatClock, formatDay, formatDayLong, formatDate, parse,
  toEpoch, offsetOf, isoFromEpoch, dayKey, isToday, todayText
}
