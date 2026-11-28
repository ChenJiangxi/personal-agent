const { formatTime } = require('./time')

const STATUS_TEXT = {
  pending: '待发送',
  sent: '待确认',
  confirmed: '已完成',
  missed: '错过了',
  undelivered: '没送达',
  done: '已提醒'
}

function statusText(status) {
  return STATUS_TEXT[status] || ''
}

// 提醒规则的时间描述：重复提醒「工作日 08:55 · 下次 明天 08:55」，一次性「明天 08:55」
function reminderWhen(r) {
  if (!r) return ''
  if (r.repeat) {
    const next = r.next_fire_at ? ' · 下次 ' + formatTime(r.next_fire_at) : ''
    return (r.repeat_text || '') + next
  }
  return formatTime(r.at || r.next_fire_at)
}

// 聊天里的短描述，不带「下次」
function reminderShort(r) {
  if (!r) return ''
  return r.repeat_text || formatTime(r.at || r.next_fire_at)
}

function clip(s, n) {
  s = s || ''
  return s.length > n ? s.slice(0, n) + '…' : s
}

function decorateOccurrence(o) {
  return Object.assign({}, o, {
    timeText: formatTime(o.scheduled_at),
    statusText: statusText(o.status),
    confirmedText: o.confirmed_at ? formatTime(o.confirmed_at) : ''
  })
}

function decorateReminder(r) {
  return Object.assign({}, r, { whenText: reminderWhen(r) })
}

module.exports = { statusText, reminderWhen, reminderShort, clip, decorateOccurrence, decorateReminder }
