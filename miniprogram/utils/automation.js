// 自动化（第十一批）：触发方式的图标、每次运行的状态、运行里做过的事 → 一行字。列表页、详情页共用。
const { feature } = require('./tones')

const TRIGGERS = {
  email: { icon: '/assets/icons/mail.svg', label: '收到邮件' },
  expense: { icon: '/assets/icons/wallet.svg', label: '记了一笔' },
  saved: { icon: '/assets/icons/bookmark.svg', label: '收藏了东西' },
  schedule: { icon: '/assets/icons/repeat.svg', label: '定时' },
  // 第十四批：网页上盯着的东西变了（价格、库存、公告……）才办
  web_change: { icon: '/assets/icons/globe.svg', label: '网页有变化' }
}

// web_change 才有 state：上次看到的值和时间 → 「上次看到：999 元 · 今天 09:00」
function stateText(a) {
  const st = a && a.state
  if (!st || !st.value) return ''
  return '上次看到：' + clip(st.value, 24) + (st.checked_text ? ' · ' + st.checked_text : '')
}

const RUN_STATUS = {
  done: { text: '办了', tone: 'tone-sage', live: false },
  skipped: { text: '没动', tone: 'au-tone-quiet', live: false },
  failed: { text: '没办成', tone: 'tone-coral', live: false },
  running: { text: '正在办', tone: 'tone-persimmon', live: true },
  queued: { text: '排队中', tone: 'tone-amber', live: true }
}

function money(n) {
  const v = Number(n || 0)
  const s = Math.abs(v - Math.round(v)) < 0.005 ? String(Math.round(v)) : v.toFixed(2).replace(/0$/, '')
  return s.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function clip(s, n) {
  s = String(s || '')
  return s.length > n ? s.slice(0, n) + '…' : s
}

// 运行里替你做的事（格式同聊天里的 action）→ 小条上的一句话
function actionLabel(a) {
  if (!a || !a.type) return ''
  const title = (o, k) => clip((o && o[k || 'title']) || '', 16)
  switch (a.type) {
    case 'reminder_created': return '设了提醒：' + title(a.reminder)
    case 'reminder_updated': return '改了提醒：' + title(a.reminder)
    case 'followup_scheduled': return '到时来问你：' + title(a.reminder)
    case 'bill_saved': return '记下固定支出：' + title(a.bill, 'name') + (a.bill && a.bill.amount ? ' ' + money(a.bill.amount) + ' 元' : '')
    case 'bill_paid': return '标记已付：' + title(a.bill, 'name')
    case 'expense_added': return '记了一笔：' + ((a.expense && a.expense.category) || '') + ' ' + money(a.expense && a.expense.amount) + ' 元'
    case 'list_changed': return '记到「' + clip(a.list, 8) + '」：' + clip((a.added || []).concat(a.done || []).join('、'), 14)
    case 'item_saved': return '收藏了：' + title(a.item)
    case 'space_created': return '搭了页面：' + title(a.space)
    case 'space_updated': return '改了页面：' + title(a.space)
    case 'memory_saved': return '记住了：' + title(a.memory, 'content')
    case 'person_saved': return '记在 ' + title(a.person, 'name') + ' 名下'
    case 'doc_saved': return '写了文档：' + title(a.doc)
    case 'habit_checked': return '打了卡：' + title(a.habit, 'name')
    case 'goal_updated': return '记了进展：' + title(a.goal)
    default: return '做了一件事'
  }
}

function decorateRun(r) {
  const st = RUN_STATUS[r.status] || RUN_STATUS.done
  return {
    id: r.id,
    atText: r.at_text || '',
    status: r.status,
    statusText: st.text,
    tone: st.tone,
    live: st.live,
    triggerText: r.trigger_text || '',
    summary: r.summary || '',
    actions: (r.actions || []).map((a, i) => ({ key: i, label: actionLabel(a) })).filter((x) => x.label)
  }
}

function decorate(a) {
  const f = feature(a.feature)
  const trig = TRIGGERS[(a.trigger && a.trigger.type) || ''] || TRIGGERS.schedule
  const last = a.last_run ? decorateRun(a.last_run) : null
  return {
    id: a.id,
    title: a.title || a.name || a.action || '',
    tone: f.tone,
    clay: f.clay,
    triggerType: (a.trigger && a.trigger.type) || '',
    triggerIcon: trig.icon,
    triggerLabel: trig.label,
    triggerText: a.trigger_text || trig.label,
    stateText: stateText(a),
    watchUrl: (a.trigger && a.trigger.type === 'web_change' && a.trigger.url) || '',
    action: a.action || '',
    toolsText: a.tools_text || [],
    enabled: !!a.enabled,
    runs: a.runs || 0,
    last,
    nextText: String(a.next_text || '').replace(/^下次\s*/, '')
  }
}

function decorateExample(x, i) {
  const f = feature(x.feature)
  return {
    key: i,
    title: x.title || '',
    triggerText: x.trigger_text || '',
    actionText: x.action_text || '',
    prompt: x.prompt || '',
    tone: f.tone,
    clay: f.clay
  }
}

module.exports = { TRIGGERS, RUN_STATUS, actionLabel, decorate, decorateRun, decorateExample }
