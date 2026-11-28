// 把有时间的东西加进手机日历：提醒、某次到点、人的日子、目标步骤、账单。
// 微信会弹出系统的确认框；重复的用 addPhoneRepeatCalendar，规则手机日历表达不了的（工作日、每几小时）只加下一次。

const { toEpoch } = require('./time')

const INTERVAL = { daily: 'day', weekly: 'week', monthly: 'month', yearly: 'year' }
const CYCLE = { weekly: 'week', monthly: 'month', yearly: 'year' }

// 带时区的 ISO → 秒
function secOf(iso) {
  const ms = toEpoch(iso)
  return ms ? Math.floor(ms / 1000) : 0
}

// 只有日期的 YYYY-MM-DD → 那天手机本地 09:00（全天事件也需要一个开始时间）
function secOfDay(ymd) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(ymd || '')
  if (!m) return 0
  return Math.floor(new Date(+m[1], +m[2] - 1, +m[3], 9, 0, 0).getTime() / 1000)
}

function fail(err) {
  const msg = (err && err.errMsg) || ''
  if (/cancel/.test(msg)) return
  wx.showToast({ title: /auth|deny|permission/i.test(msg) ? '没有日历权限，去设置里打开' : '没加上，稍后再试', icon: 'none' })
}

// opts: { title, start（秒）, allDay, description, repeat: 'day'|'week'|'month'|'year'|'' }
function add(opts) {
  if (!opts || !opts.title || !opts.start) {
    wx.showToast({ title: '这件事没有具体时间', icon: 'none' })
    return
  }
  const base = {
    title: String(opts.title).slice(0, 60),
    startTime: opts.start,
    description: opts.description || '',
    allDay: !!opts.allDay,
    alarm: true,
    alarmOffset: 0,
    success: () => wx.showToast({ title: '加到手机日历了', icon: 'none' }),
    fail
  }
  if (opts.repeat && wx.addPhoneRepeatCalendar) {
    wx.addPhoneRepeatCalendar(Object.assign(base, { repeatInterval: opts.repeat }))
  } else if (wx.addPhoneCalendar) {
    wx.addPhoneCalendar(base)
  } else {
    wx.showToast({ title: '微信版本太低，加不了日历', icon: 'none' })
  }
}

// 提醒规则（Reminder）：每周只有一天的才按周重复；工作日、每周几天、每几小时只加下一次
function addReminder(r) {
  if (!r) return
  const rep = r.repeat || null
  let repeat = rep ? INTERVAL[rep.freq] || '' : ''
  if (rep && rep.freq === 'weekly' && (rep.weekdays || []).length !== 1) repeat = ''
  add({ title: r.title, start: secOf(r.next_fire_at || r.at), description: r.note || r.repeat_text || '', repeat })
}

// 某一次到点（Occurrence）
function addOccurrence(o) {
  if (!o) return
  add({ title: o.title, start: secOf(o.scheduled_at), description: o.note || '' })
}

// 人的日子：公历的按年重复；农历每年公历日期不同，只加下一次
function addPersonDate(name, d) {
  if (!d || !d.next) return
  add({
    title: (name || '') + (d.label || '生日'),
    start: secOfDay(d.next),
    allDay: true,
    description: d.lunar ? d.date_text || '' : '',
    repeat: d.lunar ? '' : 'year'
  })
}

// 目标里的一步
function addStep(goalTitle, st) {
  if (!st || !st.due) {
    wx.showToast({ title: '这一步还没有日期', icon: 'none' })
    return
  }
  add({ title: st.title, start: secOfDay(st.due), allDay: true, description: goalTitle ? '目标：' + goalTitle : '' })
}

// 账单：按周期重复
function addBill(b) {
  if (!b || !b.next_due) return
  add({
    title: b.name + (b.amount ? ' ¥' + b.amount : ''),
    start: secOfDay(b.next_due),
    allDay: true,
    description: b.cycle_text || '',
    repeat: CYCLE[b.cycle] || ''
  })
}

module.exports = { add, addReminder, addOccurrence, addPersonDate, addStep, addBill, secOf, secOfDay }
