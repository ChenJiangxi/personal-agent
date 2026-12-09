const { formatTime, formatClock, formatDayLong, formatDate, dayKey, isToday, toEpoch } = require('./time')
const { currentAgentName } = require('./avatar')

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

// 规则说明：图标 + 文字。记事柴会来问的、AI 整理的用星芒；重复的用循环；一次性的显示备注；
// 别人帮你设的在后面注明是谁
function decorateReminder(r) {
  let metaIcon = ''
  let metaText = ''
  if (r.kind === 'followup') {
    metaIcon = 'sparkle'
    metaText = currentAgentName() + '会来问'
  } else if (r.kind === 'watch') {
    metaIcon = 'sparkle'
    metaText = '在盯着 · ' + watchEvery(r)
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

// 「帮你盯着」多久查一次：每 6 小时 / 每天 09:00
function watchEvery(r) {
  const rep = r && r.repeat
  if (rep && rep.freq === 'hourly' && rep.every) return '每 ' + rep.every + ' 小时'
  return (r && r.repeat_text) || ''
}

function decorateWatch(r) {
  const w = r.watch || {}
  const every = watchEvery(r)
  return Object.assign({}, r, {
    lastStatus: w.last_status || '还没开始查',
    hasStatus: !!w.last_status,
    ruleText: [every ? every + '看一次' : '', w.checked_at ? formatTime(w.checked_at) + ' 查过' : '']
      .filter(Boolean).join(' · ')
  })
}

// 确认卡片：每项带勾选状态；办完后每项对上结果
const PROPOSAL_HEAD = { pending: '需要你点头', approved: '办好了', rejected: '没办', expired: '已过期' }

function decorateProposal(p, prev) {
  if (!p) return null
  const results = {}
  ;(p.results || []).forEach((r) => { results[r.index] = r })
  const prevChecked = {}
  ;((prev && prev.items) || []).forEach((it) => { prevChecked[it.index] = it.checked })
  const status = p.status || 'pending'
  // 老版本把没勾选的项也存成 ok=false「没选，没办」，不算失败
  const resultList = (p.results || []).filter((r) => r.ok || r.label !== '没选，没办')
  const successCount = resultList.filter((r) => r.ok).length
  const failedCount = resultList.length - successCount
  let headText = PROPOSAL_HEAD[status] || ''
  if (status === 'approved' && failedCount) {
    headText = successCount ? '部分办好 · ' + successCount + ' 成功，' + failedCount + ' 失败' : '没办成'
  }
  const items = (p.items || []).map((it) => {
    const r = results[it.index]
    return {
      index: it.index,
      label: it.label,
      // 等待中保留用户已经点过的勾选；默认全选
      checked: status === 'pending' ? prevChecked[it.index] !== false : !!r,
      done: !!(r && r.ok),
      failed: !!(r && !r.ok),
      skipped: status === 'approved' && !r,
      text: (r && r.label) || it.label
    }
  })
  return {
    kind: 'proposal',
    id: p.id,
    summary: p.summary || '',
    status,
    headText,
    items,
    anyChecked: items.some((it) => it.checked),
    busy: false
  }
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

// 后台任务：状态行、语义色、结果是否需要折叠
const TASK_STATUS = {
  queued: { text: '排队中', tone: 'c-2' },
  running: { text: '正在办', tone: 'c-2' },
  done: { text: '办完了', tone: 'c-ok' },
  failed: { text: '没办成', tone: 'c-warn' },
  cancelled: { text: '已取消', tone: 'c-3' }
}

function isLong(text, lines, chars) {
  const s = text || ''
  return s.split('\n').length > lines || s.length > chars
}

// prev：刷新前的同一个任务，保留用户已经点开的「展开」
function decorateTask(t, prev) {
  if (!t) return null
  const st = TASK_STATUS[t.status] || { text: t.status || '', tone: 'c-2' }
  let statusLine = st.text
  if (t.status === 'running' && t.progress) statusLine += ' · ' + t.progress
  if ((t.status === 'done' || t.status === 'failed') && t.finished_at) statusLine += ' · ' + formatTime(t.finished_at)
  const result = t.result || ''
  return Object.assign({}, t, {
    statusLine,
    tone: st.tone,
    live: t.status === 'queued' || t.status === 'running',
    result,
    longPreview: isLong(result, 3, 66),
    expanded: !!(prev && prev.expanded),
    busy: false
  })
}

// 聊天里「后台任务办完了」的结果卡片：超过 8 行折叠；结果存成了文档的带 docId
function taskCard(t) {
  if (!t) return null
  return {
    kind: 'task',
    id: t.id,
    goal: t.goal || '',
    result: t.result || '',
    failed: t.status === 'failed',
    long: isLong(t.result, 8, 200),
    expanded: false,
    docId: t.doc_id || null
  }
}

// ---------- 目标 ----------

const GOAL_STATUS = { active: '进行中', done: '完成了', dropped: '放弃了' }

function decorateStep(st) {
  return Object.assign({}, st, {
    dueText: st.due_text || (st.due ? formatDate(st.due) : ''),
    overdue: !!st.overdue && !st.done
  })
}

// 进度、截止日期、下一步；steps 可能没有（「今天」页的 goals 不带 steps）
function decorateGoal(g) {
  if (!g) return null
  const total = g.total || 0
  const done = g.done || 0
  const next = g.next_step ? decorateStep(g.next_step) : null
  return Object.assign({}, g, {
    steps: (g.steps || []).map(decorateStep),
    pct: total ? Math.round((done / total) * 100) : 0,
    progressText: done + '/' + total,
    targetText: g.target_date ? formatDate(g.target_date) + '截止' : '',
    statusText: GOAL_STATUS[g.status] || '',
    nextText: next ? next.title : '',
    nextDue: next ? next.dueText : '',
    nextOverdue: !!(next && next.overdue),
    finishedText: g.finished_at ? formatTime(g.finished_at) : ''
  })
}

const GOAL_CARD_STEPS = 5

// 聊天里的目标卡片：标题、进度、最多 5 步
function goalCard(g) {
  const d = decorateGoal(g)
  if (!d) return null
  return {
    kind: 'goal',
    id: d.id,
    title: d.title || '',
    status: d.status,
    head: d.status === 'done' ? '目标完成了' : d.status === 'dropped' ? '目标放弃了' : '定了一个目标',
    done: d.done || 0,
    total: d.total || 0,
    pct: d.pct,
    targetText: d.targetText,
    // 卡片窄：日期只写「11/30」，把位置留给步骤名；完整日期在目标页
    steps: d.steps.slice(0, GOAL_CARD_STEPS).map((st) => Object.assign({}, st, {
      dueText: st.due ? Number(st.due.slice(5, 7)) + '/' + Number(st.due.slice(8, 10)) : ''
    })),
    more: Math.max(0, d.steps.length - GOAL_CARD_STEPS)
  }
}

// ---------- 文档 ----------

function decorateDoc(d) {
  if (!d) return null
  return Object.assign({}, d, {
    kindText: d.kind_text || '文档',
    timeText: formatTime(d.updated_at || d.created_at),
    wordsText: d.words ? d.words + ' 字' : '',
    fromTask: d.source === 'task'
  })
}

// 聊天里的文档卡片：类型、标题、两行预览
function docCard(d, updated) {
  const x = decorateDoc(d)
  if (!x) return null
  return {
    kind: 'doc',
    id: x.id,
    title: x.title || '',
    kindText: x.kindText,
    preview: x.preview || '',
    head: updated ? '改好了 · ' + x.kindText : x.kindText
  }
}

// ---------- 收藏 ----------

const SAVED_KIND = { link: '文章', image: '图片', file: '文件', note: '随手记' }
const SAVED_ICON = { link: 'link', image: 'image', file: 'file', note: 'note' }

// 要点是「- 」开头的几行，拆成数组
function points(summary) {
  return (summary || '').split('\n').map((l) => l.replace(/^\s*[-*•]\s*/, '').trim()).filter(Boolean)
}

function decorateSaved(it) {
  if (!it) return null
  const kindText = it.kind_text || SAVED_KIND[it.kind] || '收藏'
  const pts = points(it.summary)
  return Object.assign({}, it, {
    kindText,
    icon: SAVED_ICON[it.kind] || 'bookmark',
    metaText: [kindText, it.source, formatTime(it.created_at)].filter(Boolean).join(' · '),
    points: pts,
    firstPoint: pts[0] || '',
    tags: it.tags || []
  })
}

// 聊天里的收藏卡片：类型 · 来源、标题、最多 3 条要点、标签
function savedCard(it) {
  const x = decorateSaved(it)
  if (!x) return null
  return {
    kind: 'saved',
    id: x.id,
    title: x.title || '',
    head: '存好了 · ' + [x.kindText, x.source].filter(Boolean).join(' · '),
    icon: x.icon,
    points: x.points.slice(0, 3),
    tags: x.tags.slice(0, 3),
    imageUrl: x.image_url || ''
  }
}

// ---------- 人 ----------

function daysLeftText(n) {
  if (n === 0) return '就是今天'
  if (n === 1) return '明天'
  if (n === 2) return '后天'
  return '还有 ' + n + ' 天'
}

function decoratePersonDate(d) {
  if (!d) return null
  return Object.assign({}, d, {
    leftText: typeof d.days_left === 'number' ? daysLeftText(d.days_left) : '',
    soon: typeof d.days_left === 'number' && d.days_left <= 7,
    ageText: d.age ? d.age + ' 岁' : ''
  })
}

function contactText(iso) {
  if (!iso) return '还没记过联系'
  const days = Math.floor((Date.now() - toEpochSafe(iso)) / 86400000)
  if (days <= 0) return '今天联系过'
  if (days === 1) return '昨天联系过'
  return '上次联系 ' + days + ' 天前'
}

function toEpochSafe(iso) {
  return toEpoch(iso) || Date.now()
}

function decoratePerson(p) {
  if (!p) return null
  const dates = (p.dates || []).map((d, i) => Object.assign(decoratePersonDate(d), { key: i + ':' + d.label + d.date }))
  const next = p.next_date ? decoratePersonDate(p.next_date) : null
  const notes = p.notes || []
  return Object.assign({}, p, {
    initial: (p.name || '?').slice(0, 1),
    dates,
    next,
    nextText: next ? next.label + ' · ' + next.next_text + ' · ' + next.leftText : '',
    firstNote: notes[0] || '',
    notes,
    contactText: contactText(p.last_contact_at)
  })
}

// ---------- 邮件 ----------

function decorateMail(m, i) {
  return Object.assign({}, m, {
    n: i + 1,
    fromText: m.from || m.from_addr || '（没有发件人）',
    dateText: m.date ? formatTime(m.date) : '',
    subjectText: m.subject || '（无标题）'
  })
}

// 聊天里的邮件列表卡片：最多 5 封，点一封就问「看看第 N 封」
function mailCard(a) {
  const emails = (a.emails || []).slice(0, 5).map(decorateMail)
  return {
    kind: 'mail',
    head: a.query ? '找到的邮件 · ' + clip(a.query, 12) : '找到的邮件',
    emails,
    more: Math.max(0, (a.emails || []).length - emails.length)
  }
}

// 每天早上推送的「今天邮箱里要看的」
function digestCard(a) {
  return {
    kind: 'digest',
    emails: (a.emails || []).slice(0, 6).map(decorateMail)
  }
}

// ---------- 图片 ----------

function imageCard(a) {
  const att = a.attachment || {}
  if (!att.url) return null
  return { kind: 'image', id: att.id, url: att.url, prompt: clip(a.prompt || '', 30) }
}

// ---------- 专属页面 ----------

const SPACE_ICONS = { home: 1, travel: 1, school: 1, heart: 1, money: 1, list: 1, star: 1, work: 1, health: 1 }

// 图标名对到 assets/icons 里的文件（money 用钱包）
function spaceIcon(icon) {
  if (icon === 'money') return 'wallet'
  return SPACE_ICONS[icon] ? icon : 'layout'
}

function decorateSpace(sp) {
  if (!sp) return null
  const count = typeof sp.block_count === 'number' ? sp.block_count : (sp.blocks || []).length
  return Object.assign({}, sp, {
    iconFile: spaceIcon(sp.icon),
    countText: count ? count + ' 块' : '',
    timeText: sp.updated_at ? formatTime(sp.updated_at) : ''
  })
}

// 聊天里的专属页面卡片
function spaceCard(sp, updated) {
  const x = decorateSpace(sp)
  if (!x) return null
  return {
    kind: 'space',
    id: x.id,
    title: x.title || '专属页面',
    description: x.description || '',
    iconFile: x.iconFile,
    head: (updated ? '改好了' : '搭好了') + ' · 专属页面',
    countText: x.countText
  }
}

// ---------- 钱 ----------

function decorateBudget(b) {
  if (!b) return null
  const pct = typeof b.pct === 'number' ? b.pct : (b.amount ? Math.round((b.spent || 0) / b.amount * 100) : 0)
  return Object.assign({}, b, {
    pct,
    barPct: Math.min(100, pct),
    over: !!b.over || pct >= 100,
    near: pct >= 80 && pct < 100,
    amountText: formatMoney(b.amount),
    spentText: formatMoney(b.spent),
    leftText: b.amount > (b.spent || 0) ? '还剩 ¥' + formatMoney(b.amount - (b.spent || 0)) : '超了 ¥' + formatMoney((b.spent || 0) - b.amount)
  })
}

const CYCLE_TEXT = { monthly: '每月', yearly: '每年', weekly: '每周' }

function decorateBill(b) {
  if (!b) return null
  const n = b.days_left
  return Object.assign({}, b, {
    amountText: formatMoney(b.amount),
    cycleText: b.cycle_text || CYCLE_TEXT[b.cycle] || '',
    leftText: typeof n === 'number' ? (n < 0 ? '过期 ' + (-n) + ' 天' : daysLeftText(n)) : '',
    soon: typeof n === 'number' && n <= 3,
    monthlyText: b.cycle !== 'monthly' && b.monthly_equiv ? '折合每月 ¥' + formatMoney(b.monthly_equiv) : ''
  })
}

// 金额：32.5 → 32.50；1234 → 1,234.00
function formatMoney(n) {
  const v = Math.round((Number(n) || 0) * 100) / 100
  const [int, dec] = Math.abs(v).toFixed(2).split('.')
  return (v < 0 ? '-' : '') + int.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + dec
}

// ---------- 天气（第十批：聊天里的天气卡片、早报封面） ----------

const WX_ICONS = ['sun', 'partly', 'cloud', 'rain', 'snow', 'storm', 'fog', 'moon']

function wxIcon(icon) {
  return '/assets/clay/wx-' + (WX_ICONS.indexOf(icon) >= 0 ? icon : 'cloud') + '.png'
}

function roundDeg(n) {
  return n === null || n === undefined || n === '' ? '' : Math.round(Number(n)) + '°'
}

// Weather → 卡片用的样子：大温度、图标、高低温、降雨；days 最多 3 天
function weatherView(w) {
  if (!w) return null
  const days = (w.days || []).slice(0, 3).map((d, i) => ({
    label: d.label || (i === 0 ? '今天' : i === 1 ? '明天' : '后天'),
    text: d.text || '',
    icon: wxIcon(d.icon),
    hi: roundDeg(d.high),
    lo: roundDeg(d.low),
    rain: d.rain_chance !== null && d.rain_chance !== undefined && d.rain_chance >= 20 ? d.rain_chance + '%' : ''
  }))
  return {
    city: w.city || '',
    text: w.text || '',
    temp: roundDeg(w.temp),
    icon: wxIcon(w.icon),
    range: w.low !== undefined && w.high !== undefined && w.low !== null && w.high !== null ? roundDeg(w.low) + ' / ' + roundDeg(w.high) : '',
    rain: w.rain_chance >= 50 ? '降雨 ' + w.rain_chance + '%' : '',
    days
  }
}

module.exports = {
  weatherView,
  wxIcon,
  decorateSpace,
  spaceCard,
  spaceIcon,
  decorateBudget,
  decorateBill,
  decorateSaved,
  savedCard,
  points,
  decoratePerson,
  decoratePersonDate,
  daysLeftText,
  decorateMail,
  mailCard,
  digestCard,
  imageCard,
  decorateTask,
  taskCard,
  decorateGoal,
  decorateStep,
  goalCard,
  decorateDoc,
  docCard,
  formatMoney,
  watchEvery,
  decorateWatch,
  decorateProposal,
  STATUS,
  statusText,
  clip,
  ruleOnly,
  reminderShort,
  decorateOccurrence,
  decorateReminder,
  groupByDay
}
