const { formatTime, formatClock, formatDayLong, dayKey, isToday } = require('./time')

// 每种状态的文字和语义色调（accent 要你处理 / ok 完成 / warn 出问题 / plain 不需要处理）
const STATUS = {
  pending: { text: '稍后再提醒', tone: 'accent' },
  sent: { text: '待确认', tone: 'accent' },
  confirmed: { text: '已完成', tone: 'ok' },
  missed: { text: '错过了', tone: 'warn' },
  undelivered: { text: '没送达', tone: 'warn' },
  done: { text: '已提醒', tone: 'plain' }
}

// 还能点「完成」的状态（服务端允许确认错过和没送达的）
const ACTIONABLE = { sent: true, pending: true, missed: true, undelivered: true }

function statusText(status) {
  return (STATUS[status] && STATUS[status].text) || ''
}

function clip(s, n) {
  s = s || ''
  return s.length > n ? s.slice(0, n) + '…' : s
}

// 重复规则去掉末尾的钟点：「工作日 08:55」→「工作日」（时间列已经显示了钟点）
function ruleOnly(repeatText) {
  return (repeatText || '').replace(/\s*\d{1,2}:\d{2}$/, '')
}

// 提醒规则的时间描述：「工作日 08:55」或「明天 08:55」
function reminderShort(r) {
  if (!r) return ''
  return r.repeat_text || formatTime(r.at || r.next_fire_at)
}

function decorateOccurrence(o) {
  if (!o) return null
  const st = STATUS[o.status] || { text: '', tone: 'plain' }
  return Object.assign({}, o, {
    timeText: formatTime(o.scheduled_at),
    clockText: formatClock(o.scheduled_at),
    dayText: formatDayLong(o.scheduled_at),
    statusText: st.text,
    tone: st.tone,
    actionable: !!ACTIONABLE[o.status],
    canSnooze: o.status === 'sent' || o.status === 'pending',
    confirmedText: o.confirmed_at ? formatTime(o.confirmed_at) : '',
    nagText: o.nag_count && o.status !== 'confirmed' ? '已追问 ' + o.nag_count + ' 次' : ''
  })
}

// 规则说明：图标 + 文字。小盯会来问的、AI 整理的用星芒；重复的用循环；一次性的显示备注；
// 别人帮你设的在后面注明是谁
function decorateReminder(r) {
  let metaIcon = ''
  let metaText = ''
  if (r.kind === 'followup') {
    metaIcon = 'sparkle'
    metaText = '小盯会来问'
  } else if (r.kind === 'habit') {
    metaIcon = 'repeat'
    metaText = (ruleOnly(r.repeat_text) || '每天') + ' · 打卡'
  } else if (r.kind === 'agent') {
    metaIcon = 'sparkle'
    metaText = r.repeat_text ? ruleOnly(r.repeat_text) + ' · AI 整理' : 'AI 整理'
  } else if (r.repeat) {
    metaIcon = 'repeat'
    metaText = ruleOnly(r.repeat_text)
  } else {
    metaText = r.note || ''
  }
  if (r.from_label) metaText = (metaText ? metaText + ' · ' : '') + r.from_label + '设的'
  return Object.assign({}, r, {
    clockText: formatClock(r.next_fire_at || r.at),
    timeText: formatTime(r.next_fire_at || r.at),
    shortText: reminderShort(r),
    metaIcon,
    metaText,
    noteBelow: r.repeat || r.kind === 'agent' || r.kind === 'followup' ? (r.note || '') : '',
    today: isToday(r.next_fire_at || r.at)
  })
}

// 按下一次触发的日期分组：[{ key, label, items }]，组内和组间都按时间先后
function groupByDay(reminders) {
  const groups = []
  const index = {}
  reminders.forEach((r) => {
    const iso = r.next_fire_at || r.at
    const key = dayKey(iso)
    if (index[key] === undefined) {
      index[key] = groups.length
      groups.push({ key: 'd' + key, sort: key, label: formatDayLong(iso), items: [] })
    }
    groups[index[key]].items.push(r)
  })
  groups.sort((a, b) => a.sort - b.sort)
  return groups
}

// 金额：32.5 → 32.50；1234 → 1,234.00
function formatMoney(n) {
  const v = Math.round((Number(n) || 0) * 100) / 100
  const [int, dec] = Math.abs(v).toFixed(2).split('.')
  return (v < 0 ? '-' : '') + int.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + dec
}

module.exports = {
  formatMoney,
  STATUS,
  statusText,
  clip,
  ruleOnly,
  reminderShort,
  decorateOccurrence,
  decorateReminder,
  groupByDay
}
