// 直接改提醒时间：聊天卡片和「今天」页用同一套。
// 一次性的提醒用三列选择器（哪天 / 几点 / 几分，分钟按 5 分钟一档）；重复的只改每次几点（时间选择器）。
// 提醒的时间按它自己带的时区读（用户时区），不按手机时区换算。
const { parse } = require('./time')

const DAYS = 60
const WEEK = '日一二三四五六'
const pad = (n) => (n < 10 ? '0' : '') + n

let cache = null

function ymd(d) {
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}

// { range: [日期文字, 小时, 分钟], days: ['YYYY-MM-DD', …] }；同一天里算一次
function range() {
  const today = new Date()
  const key = ymd(today)
  if (cache && cache.key === key) return cache
  const labels = []
  const days = []
  for (let i = 0; i < DAYS; i++) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + i)
    days.push(ymd(d))
    labels.push(i === 0 ? '今天' : i === 1 ? '明天' : i === 2 ? '后天'
      : (d.getMonth() + 1) + '月' + d.getDate() + '日 周' + WEEK[d.getDay()])
  }
  const hours = []
  const mins = []
  for (let h = 0; h < 24; h++) hours.push(pad(h))
  for (let m = 0; m < 60; m += 5) mins.push(pad(m))
  cache = { key, range: [labels, hours, mins], days }
  return cache
}

// 提醒 → 选择器要的字段：retime（'at' 一次性 / 'time' 重复 / '' 不能改）和初始位置
function fields(r) {
  if (!r || !r.id || r.kind === 'watch') return { retime: '' }
  if (r.repeat) {
    if (r.repeat.freq === 'hourly') return { retime: '' } // 每几小时一次的，没有「几点」可改
    return { retime: 'time', timeValue: r.repeat.time || '09:00' }
  }
  const p = parse(r.next_fire_at || r.at)
  const { days } = range()
  if (!p) return { retime: 'at', atValue: [0, 9, 0] }
  const di = days.indexOf(p.y + '-' + pad(p.mo) + '-' + pad(p.d))
  return { retime: 'at', atValue: [Math.max(0, di), p.h, Math.min(11, Math.round(p.mi / 5))] }
}

// 选择器的值 → PATCH /api/reminders/{id} 的请求体
function body(kind, value) {
  if (kind === 'time') return { time: value }
  const { range: r, days } = range()
  const v = value || [0, 9, 0]
  return { at: days[v[0]] + ' ' + r[1][v[1]] + ':' + r[2][v[2]] }
}

module.exports = { range, fields, body }
