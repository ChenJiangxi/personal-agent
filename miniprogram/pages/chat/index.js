const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const { streamChat } = require('../../utils/sse')
const subscribe = require('../../utils/subscribe')
const { formatTime, toEpoch, offsetOf, isoFromEpoch } = require('../../utils/time')
const { reminderShort, clip, decorateOccurrence, decorateProposal, watchEvery, taskCard, goalCard, docCard, savedCard, mailCard, digestCard, imageCard, spaceCard } = require('../../utils/format')
const { openDocx } = require('../../utils/docfile')
const { updateBoardBadge } = require('../../utils/badge')
const { upload, formatSize } = require('../../utils/upload')
const { formatMoney, weatherView } = require('../../utils/format')
const { decorateIdea, acceptIdea, dismissIdea } = require('../../utils/ideas')
const { identity, currentAgentName } = require('../../utils/avatar')
const recorderUtil = require('../../utils/recorder')
const member = require('../../utils/member')
const retime = require('../../utils/retime')

const PAGE_SIZE = 30
const LOW_CREDITS = 3 // 额度少于这个数时，在新设的提醒下面露出「到点通知我」
const FLUSH_MS = 60
const SEPARATOR_GAP = 15 * 60 * 1000 // 隔 15 分钟以上显示一行时间

// 四类各一句，故意不只是日程：存东西、记住身边的人、替你写和做、看邮箱。attach 的点了先填字，再打开「＋」选文件
const { FEATURES, feature, spaceTone } = require('../../utils/tones')

// 示例：f 决定拼块和小图标的颜色、软陶图标（utils/tones.js）
// 最常用的四件：提醒、清单、记账、记人（2026-12-13）。其余能力在「功能」页，用到时它也会主动拿出来
const SUGGESTIONS = [
  { text: '2 分钟后提醒我喝口水', f: 'remind', label: '设个提醒' },
  { text: '把买牛奶、交水费加到清单', f: 'lists', label: '加进清单' },
  { text: '午饭花了 38', f: 'money', label: '记一笔' },
  { text: '妈妈生日是农历十月初八，她膝盖不好，记一下', f: 'people', label: '记住家人' }
].map((x) => {
  const f = feature(x.f)
  return Object.assign(x, { tone: f.tone, clay: f.clay })
})

// 输入框上方的常驻轻引导：让老用户不用翻设置页也能一眼发现高频潜力玩法
const DISCOVER_CHIPS = [
  { key: 'mail', label: '查邮箱账单', text: '帮我看看最近邮箱里有没有账单或重要通知', clay: '/assets/clay/mail.png' },
  { key: 'auto', label: '设邮件自动盯', text: '以后只要收到面试或笔试邮件，立刻提醒我', clay: '/assets/clay/auto.png' },
  { key: 'shot', label: '传图自动记', text: '帮我把图里的待办、截止时间和要点整理出来', clay: '/assets/clay/saved.png', attach: true },
  { key: 'word', label: '写稿导 Word', text: '帮我起草一份本周工作总结，存成文档方便导出 Word', clay: '/assets/clay/docs.png' },
  { key: 'family', label: '帮家人设提醒', text: '帮我给妈妈设一个每天早上 8 点吃药的提醒', clay: '/assets/clay/family.png' },
  { key: 'people', label: '记亲友生日', text: '帮我记下妈妈生日和喜好，生日前一周提醒我', clay: '/assets/clay/people.png' },
  { key: 'space', label: '搭专属页面', text: '帮我搭一个求职或旅行的专属页面，把待办和提醒放一起', clay: '/assets/clay/spaces.png' },
  { key: 'rec', label: '录音出纪要', url: '/pages/recorder/index', clay: '/assets/clay/recorder.png' },
  { key: 'more', label: '全部玩法 →', url: '/pages/intro/index', clay: '/assets/clay/abilities.png', accent: true }
]

// 聊天里的卡片：头部的图标底和软陶图标按卡片种类来（专属页面按它自己的图标），一眼分得出是哪类东西
const CARD_FEATURE = {
  proposal: 'remind', task: 'docs', goal: 'goals', doc: 'docs', saved: 'saved',
  mail: 'mail', digest: 'mail', invite: 'family', space: 'spaces'
}
const CARD_CLAY = { proposal: '/assets/clay/lists.png' }
const SPACE_FILE_ICON = { wallet: 'money', layout: 'star' }

// 第十一批的卡片：功能色优先用 tones.js 里的 code / web / auto，没有就退回相近的
function lookOf(key, fallback) {
  return feature(FEATURES[key] ? key : fallback)
}

function withLook(card) {
  if (card && card.kind === 'handoff') {
    const f = feature(card.feature)
    card.lookTone = f.tone
    card.lookClay = f.clay
    return card
  }
  if (card && (card.kind === 'code' || card.kind === 'browse' || card.kind === 'auto' || card.kind === 'autorun')) {
    const f = card.kind === 'code' ? lookOf('code', 'docs')
      : card.kind === 'browse' ? lookOf('web', 'mail')
        : lookOf(card.feature, FEATURES.auto ? 'auto' : 'remind')
    card.lookTone = f.tone
    card.lookClay = f.clay
    return card
  }
  if (card && (card.kind === 'meal' || card.kind === 'report')) {
    // 健康卡片：珊瑚色的健康图标（tones.js 里没有 health 这个功能色）
    card.lookTone = 'tone-coral'
    card.lookClay = '/assets/clay/health.png'
    return card
  }
  if (!card || !CARD_FEATURE[card.kind]) {
    if (card && card.goalSync) withLook(card.goalSync)
    return card
  }
  const f = feature(CARD_FEATURE[card.kind])
  card.lookTone = card.kind === 'space' ? spaceTone(SPACE_FILE_ICON[card.iconFile] || card.iconFile) : f.tone
  card.lookClay = CARD_CLAY[card.kind] || f.clay
  return card
}
const CHIPS_HIDE_DELAY = 300 // 输入框失焦后晚一点收起示例，点示例时先失焦也能点上
const MAX_ATTACHMENTS = 4
const MAX_UPLOAD_BYTES = 20 * 1024 * 1024
const MAX_RECORD_MS = 60000
const MIN_RECORD_MS = 500
const TAIL_HOLD_MS = 150 // 松手后留一点尾音，避免吞掉最后一个字
const SLIDE_UP_DISTANCE = 56 // 上滑超过这么多 px 进入取消 / 转文字区

function shareDefault() {
  return { title: currentAgentName() + ' · 住在微信里的私人助理', path: '/pages/chat/index' }
}

// 自定义导航：头像、名字和状态排成一行，和右上角胶囊按钮同高同行
function headerBox() {
  let win = {}
  try { win = (wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()) || {} } catch (e) { /* 用默认值 */ }
  const statusBar = win.statusBarHeight || 20
  const width = win.windowWidth || 375
  let menu = null
  try { menu = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null } catch (e) { /* 用默认值 */ }
  if (!menu || !menu.height) menu = { top: statusBar + 4, height: 32, left: width - 95 }
  const left = menu.left || width - 95
  return {
    headTop: Math.max(statusBar, Math.round(menu.top)),
    headH: Math.round(menu.height),
    headRight: Math.max(0, Math.round(width - left + 8))
  }
}

let seq = 0
function localKey(prefix) {
  seq += 1
  return prefix + Date.now().toString(36) + seq
}

function requestKey() {
  return 'cr-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12) + '-' + (++seq)
}

function decorateAttachment(a) {
  return {
    id: a.id,
    kind: a.kind === 'image' ? 'image' : 'file',
    name: a.name || (a.kind === 'image' ? '图片' : '文件'),
    sizeText: a.size ? formatSize(a.size) : '',
    url: a.url || ''
  }
}

// 一条回复里「查了什么、读了哪些网页」合成一行：搜了 2 次 · 读了 1 个网页，点开看来源（像 Perplexity 的来源条）。
// 读过的网页只给第一个出链接预览卡片，其余只进来源列表，免得刷屏
function processOf(actions, prev) {
  const srcs = actions.filter((a) => a && a.kind === 'src')
  const links = actions.filter((a) => a && a.kind === 'link')
  links.forEach((l, i) => { l.hidden = i > 0 })
  if (!srcs.length && !links.length) return null
  const parts = []
  if (srcs.length) parts.push('搜了 ' + srcs.length + ' 次')
  if (links.length) parts.push('读了 ' + links.length + ' 个网页')
  const seen = {}
  const sources = []
  srcs.forEach((s) => (s.results || []).forEach((r) => {
    if (r && r.url && !seen[r.url]) { seen[r.url] = true; sources.push({ title: r.title || r.url, site: r.site || '', url: r.url }) }
  }))
  links.forEach((l) => {
    if (l.url && !seen[l.url]) { seen[l.url] = true; sources.push({ title: l.title || l.url, site: l.site || '', url: l.url, read: true }) }
  })
  return {
    summary: parts.join(' · '),
    queries: srcs.map((s) => s.query).filter(Boolean).slice(0, 4),
    sources: sources.slice(0, 8),
    open: !!(prev && prev.open)
  }
}

function expandServerActions(list) {
  const flat = []
  ;(list || []).forEach((a) => {
    if (!a) return
    flat.push(a)
    // 兼容历史消息里嵌套在 proposal_decided.actions 下的子动作
    if (a.type === 'proposal_decided' && Array.isArray(a.actions)) {
      a.actions.forEach((sub) => {
        if (sub && sub.type !== 'proposal_created' && sub.type !== 'proposal_decided') flat.push(sub)
      })
    }
  })
  return flat.map(actionChip).filter(Boolean)
}

function fromServer(m) {
  const out = {
    key: 'm' + m.id,
    id: m.id,
    role: m.role,
    channel: m.channel,
    text: m.text || '',
    createdAt: m.created_at || '',
    occ: m.channel === 'push' && m.occurrence ? decorateOccurrence(m.occurrence) : null,
    attachments: (m.attachments || []).map(decorateAttachment),
    status: 'done',
    errorText: '',
    // 服务端若在消息里存了当时的工具结果（和流式 action 事件同形），重新加载后小条和卡片还在
    actions: expandServerActions(m.actions)
  }
  out.process = processOf(out.actions)
  return out
}

// 列表结构变化时重算：时间分隔、是否显示头像、同一次提醒只留最新一张卡片
function decorateList(messages, offset) {
  const seenOcc = {}
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    m.skip = false
    if (m.occ) {
      if (seenOcc[m.occ.id]) m.skip = true
      seenOcc[m.occ.id] = true
    }
  }
  mergeProposals(messages)
  mergeGoals(messages)
  let prevTs = 0
  let prevRole = ''
  let prevDay = ''
  messages.forEach((m) => {
    if (m.skip) return
    const ts = m.createdAt ? toEpoch(m.createdAt) : (m.ts || Date.now())
    m.ts = ts
    const iso = m.createdAt || isoFromEpoch(ts, offset)
    const day = iso.slice(0, 10)
    m.sepText = !prevTs || ts - prevTs > SEPARATOR_GAP || day !== prevDay ? formatTime(iso) : ''
    m.showAvatar = m.role === 'assistant' && (prevRole !== 'assistant' || !!m.sepText)
    m.fromOa = m.role === 'user' && m.channel === 'oa'
    prevTs = ts
    prevRole = m.role
    prevDay = day
  })
  return messages
}

// 同一个确认卡片可能出现两次（提出时 + 在服务号或聊天里说「好」之后的回复），
// 只在第一次出现的位置显示，状态取已有结果的那一份
function mergeProposals(messages) {
  const seen = {}
  messages.forEach((m, mi) => {
    (m.actions || []).forEach((a, ai) => {
      if (!a || a.kind !== 'proposal') return
      a.hidden = false
      const loc = seen[a.id]
      if (!loc) {
        seen[a.id] = { mi, ai }
        return
      }
      const first = messages[loc.mi].actions[loc.ai]
      if (a.status !== 'pending' || first.status === 'pending') {
        messages[loc.mi].actions[loc.ai] = Object.assign({}, a, { hidden: false })
      }
      a.hidden = true
    })
  })
}

// 目标后来有了进展（goal_updated 带着最新的目标）：前面那张目标卡片显示最新状态
function mergeGoals(messages) {
  const latest = {}
  messages.forEach((m) => {
    (m.actions || []).forEach((a) => {
      if (a && a.kind === 'goal') latest[a.id] = a
      else if (a && a.goalSync) latest[a.goalSync.id] = a.goalSync
    })
  })
  messages.forEach((m) => {
    if (!m.actions || !m.actions.length) return
    m.actions = m.actions.map((a) => (a && a.kind === 'goal' && latest[a.id] ? latest[a.id] : a))
  })
}

// goal_updated：完成了哪几步、目标完成或放弃时出小条；没有可说的就只用来刷新卡片（kind=sync，不显示）
function goalUpdate(a) {
  const card = goalCard(a.goal)
  if (!card) return null
  const done = a.done || []
  let label = ''
  let icon = 'check'
  if (a.status_changed) {
    if (card.status === 'done') {
      label = '目标完成了：' + clip(card.title, 14)
    } else if (card.status === 'dropped') {
      label = '放弃了目标：' + clip(card.title, 14)
      icon = 'close'
    } else {
      label = '重新开始：' + clip(card.title, 14)
      icon = 'repeat'
    }
  } else if (done.length) {
    label = '完成：' + clip(done.join('、'), 14) + ' · ' + card.done + '/' + card.total
  }
  return {
    kind: label ? 'chip' : 'sync',
    icon,
    label,
    canNotify: false,
    notified: false,
    link: 'goal:' + card.id,
    goalSync: card
  }
}

function listChangeText(a) {
  const parts = []
  if (a.added && a.added.length) parts.push('加了 ' + clip(a.added.join('、'), 14))
  if (a.done && a.done.length) parts.push('勾掉 ' + clip(a.done.join('、'), 10))
  if (a.removed && a.removed.length) parts.push('删了 ' + clip(a.removed.join('、'), 10))
  return (a.list ? a.list + ' · ' : '') + (parts.join('，') || '清单有变动')
}

// 整数金额不带「.00」：2000 → 2,000；32.5 → 32.50
function moneyShort(n) {
  return formatMoney(n).replace(/\.00$/, '')
}

// ---------- 第十一批：算一算、用浏览器看、自动化 ----------

const OUT_LINES = 10 // 输出超过这么多行先折起来

function secondsText(ms) {
  if (typeof ms !== 'number' || ms < 0) return ''
  const s = ms / 1000
  return (s < 10 ? Math.max(0.1, s).toFixed(1) : String(Math.round(s))) + ' 秒'
}

function trimEnd(text) {
  return String(text || '').replace(/\s+$/, '')
}

function fileView(a) {
  const name = a.name || '文件'
  const dot = name.lastIndexOf('.')
  return {
    id: a.id,
    url: a.url || '',
    name,
    ext: dot > 0 ? name.slice(dot + 1, dot + 5).toUpperCase() : 'FILE',
    sizeText: a.size ? formatSize(a.size) : ''
  }
}

function codeCard(a) {
  const ok = a.ok !== false
  const output = trimEnd(a.stdout)
  const lines = output ? output.split('\n') : []
  const code = trimEnd(a.code)
  const secs = secondsText(a.ms)
  const error = ok ? '' : trimEnd(a.error).split('\n').slice(-6).join('\n')
  return {
    kind: 'code',
    title: a.title || '算了一下',
    ok,
    meta: ok ? 'Python' + (secs ? ' · ' + secs : '') : '没跑通',
    output,
    outHead: lines.slice(0, OUT_LINES).join('\n'),
    outLong: lines.length > OUT_LINES,
    outLines: lines.length,
    outOpen: false,
    error,
    code,
    codeLines: code ? code.split('\n').length : 0,
    codeOpen: false,
    images: (a.images || []).filter((x) => x && x.url).map((x) => ({ id: x.id, url: x.url })),
    files: (a.files || []).filter((x) => x && x.url).map(fileView)
  }
}

function hostOf(url) {
  const m = /^https?:\/\/([^/?#]+)/i.exec(url || '')
  return m ? m[1].replace(/^www\./, '') : ''
}

function browseCard(a) {
  const shot = a.screenshot && a.screenshot.url ? a.screenshot.url : ''
  return {
    kind: 'browse',
    url: a.url || '',
    site: a.site || hostOf(a.url) || '网页',
    title: a.title || a.url || '网页',
    shot,
    steps: (a.steps || []).filter(Boolean).slice(0, 6).map((x) => clip(x, 18))
  }
}

function autoCard(au, updated) {
  if (!au || !au.id) return null
  const toolsText = (au.tools_text || []).join('、')
  return {
    kind: 'auto',
    id: au.id,
    feature: au.feature || '',
    title: au.title || '自动化',
    triggerText: au.trigger_text || '',
    action: au.action || '',
    enabled: au.enabled !== false,
    updated: !!updated,
    footText: au.next_text ? '下次 ' + au.next_text : (toolsText ? '它能改：' + toolsText + '，别的只看不动' : '在后台自己办，办完告诉你')
  }
}

const RUN_STATUS = {
  done: { text: '自动化办了一次', tone: 'c-tone' },
  failed: { text: '自动化这次没办成', tone: 'c-warn' },
  skipped: { text: '自动化看了一眼，没有要办的', tone: 'c-3' },
  running: { text: '自动化正在办', tone: 'c-tone' },
  queued: { text: '自动化马上办', tone: 'c-tone' }
}

function autoRanCard(a) {
  const au = a.automation || {}
  const run = a.run || {}
  if (!au.id) return null
  const st = RUN_STATUS[run.status] || RUN_STATUS.done
  const chips = (run.actions || []).map(buildAction)
    .filter((c) => c && c.kind === 'chip')
    .slice(0, 4)
    .map((c) => ({ icon: c.icon, label: c.label }))
  return {
    kind: 'autorun',
    id: au.id,
    feature: au.feature || '',
    title: au.title || '自动化',
    statusText: st.text,
    statusTone: st.tone,
    triggerText: run.trigger_text || '',
    summary: run.summary || '',
    chips,
    timeText: run.at_text || ''
  }
}

// 代码跑出的文件：手机能打开的（Word、Excel、PPT、PDF）用微信自带的查看器打开，其余复制链接
const OPENABLE = { doc: 1, docx: 1, xls: 1, xlsx: 1, ppt: 1, pptx: 1, pdf: 1 }

function openFile(url, name) {
  const ext = (String(name || '').split('.').pop() || '').toLowerCase()
  if (!OPENABLE[ext]) {
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '手机上打不开这种文件，链接已复制，可以在电脑上打开', icon: 'none' })
    })
    return
  }
  wx.showLoading({ title: '正在打开', mask: true })
  wx.downloadFile({
    url,
    success: (res) => {
      wx.hideLoading()
      if (res.statusCode !== 200) {
        wx.showToast({ title: '文件找不到了', icon: 'none' })
        return
      }
      wx.openDocument({
        filePath: res.tempFilePath,
        fileType: ext,
        showMenu: true,
        fail: () => wx.showToast({ title: '这台手机打不开这个文件', icon: 'none' })
      })
    },
    fail: () => {
      wx.hideLoading()
      wx.showToast({ title: '网络不太好，稍后再试', icon: 'none' })
    }
  })
}

// ---------- 第十二批：日记、话题、交给手机去办 ----------

const MOOD_TEXT = { 1: '很差', 2: '不太好', 3: '一般', 4: '不错', 5: '很好' }

function todayStr() {
  const d = new Date()
  const pad = (n) => (n < 10 ? '0' : '') + n
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}

function journalLabel(entry) {
  const e = entry || {}
  const day = e.day === todayStr() ? '今天' : (e.day_text || '那天').replace(/\s*周.$/, '')
  return '记进' + day + '的日记' + (MOOD_TEXT[e.mood] ? ' · 心情' + MOOD_TEXT[e.mood] : '')
}

// 手机号按 3-4-4 分组，读起来不费劲
function phoneText(p) {
  const raw = String(p || '').trim()
  const d = raw.replace(/\D/g, '')
  if (d.length === 11 && d[0] === '1') return d.slice(0, 3) + ' ' + d.slice(3, 7) + ' ' + d.slice(7)
  return raw
}

function handoffCard(a) {
  const base = { kind: 'handoff', hk: a.kind, title: a.label || '', phone: String(a.phone || ''), name: a.name || '',
    address: a.address || '', text: a.text || '', lat: a.lat, lon: a.lon, sub: '', mono: false }
  switch (a.kind) {
    case 'call':
      if (!base.phone) return null
      return Object.assign(base, { tag: '打电话', icon: 'phone', feature: 'people', value: phoneText(base.phone),
        btn: '拨打 ' + phoneText(base.phone) })
    case 'contact':
      if (!base.phone) return null
      return Object.assign(base, { tag: '存号码', icon: 'people', feature: 'people', value: base.name || phoneText(base.phone),
        sub: base.name ? phoneText(base.phone) : '', btn: '存到通讯录' })
    case 'navigate': {
      const geo = typeof a.lat === 'number' && typeof a.lon === 'number'
      if (!base.address && !base.name) return null
      return Object.assign(base, { tag: '去这里', icon: 'travel', feature: 'web', geo, value: base.name || base.address,
        sub: base.name && base.address ? base.address : '', btn: geo ? '导航过去' : '复制地址' })
    }
    case 'copy':
      if (!base.text) return null
      return Object.assign(base, { tag: '要用的内容', icon: 'note', feature: 'docs', value: base.text, mono: true, btn: '复制' })
    case 'mini_program': {
      // 跳到别的小程序去办：有 text 先复制，到那边粘贴（对方不一定支持预填）
      const appId = a.app_id || ''
      if (!appId) return null
      const name = a.name || '小程序'
      return Object.assign(base, { tag: '去小程序办', icon: 'bolt', feature: 'web', appId, appName: name, path: a.path || '', value: '',
        sub: '会打开「' + name + '」' + (base.text ? '，「' + clip(base.text, 14) + '」已复制，到那边粘贴' : ''),
        btn: '打开' + name })
    }
    default:
      return null
  }
}

// 健康：体检单、一餐
function reportCard(r) {
  if (!r || !r.id) return null
  const lines = String(r.summary || '').split(/\n+/).filter(Boolean)
  return { kind: 'report', id: r.id, title: r.title || '检查报告', date: r.date || '',
    abnormal: r.abnormal_count || 0, unknown: r.unknown_count || 0, summary: lines.slice(0, 2).join(' ') }
}

function mealCard(m) {
  if (!m || !m.id) return null
  const items = (m.items || []).slice(0, 4).map((x) => (x.name || '') + (x.amount ? ' ' + x.amount : ''))
  return { kind: 'meal', id: m.id, mealText: m.meal_text || '一餐', kcal: m.kcal || 0, itemsText: items.join('、'),
    more: Math.max(0, (m.items || []).length - 4) }
}

// 工具结果 → 气泡下的小条或卡片。link：board 去「今天」；goal:/doc:/person:/saved: 带 id 去详情；
// memory/intents/skills 去各自页面；其余（lists/expenses/habits/goals/docs）是「记录」页的哪一段
function actionChip(a) {
  return withLook(buildAction(a))
}

// 小条上的「改时间」「撤销」「可能收不到」：所有小条通用的部分
function buildAction(a) {
  const card = buildActionBase(a)
  if (!card || card.kind !== 'chip') return card
  const extra = { activityId: a.activity_id || 0, undone: false, atRisk: false, retime: '' }
  extra.canUndo = !!extra.activityId
  const r = a.reminder
  if (r && r.id && (a.type === 'reminder_created' || a.type === 'reminder_updated') && r.status !== 'cancelled') {
    extra.rid = r.id
    extra.atRisk = r.delivery === 'none' // 到点时服务号窗口关了、订阅额度也不够
    Object.assign(extra, retime.fields(r))
  }
  return Object.assign(card, extra)
}

function buildActionBase(a) {
  if (!a || !a.type) return null
  const r = a.reminder
  const o = a.occurrence
  const mem = a.memory
  const chip = (label, extra) => Object.assign({ kind: 'chip', icon: 'check', label, canNotify: false, notified: false, link: '' }, extra || {})
  switch (a.type) {
    case 'reminder_created':
      // 前面已有勾号，不再写「已设提醒」，把位置留给事项和时间
      return chip(clip(r && r.title, 10) + ' · ' + reminderShort(r), { canNotify: true })
    case 'reminder_updated':
      return chip('已改 · ' + clip(r && r.title, 10) + ' ' + reminderShort(r), { canNotify: true })
    case 'reminder_cancelled':
      return chip('已取消 · ' + clip(r && r.title, 14))
    case 'followup_scheduled':
      return chip('到时我来问你 · ' + formatTime(r && (r.next_fire_at || r.at)), { icon: 'sparkle', canNotify: true })
    case 'occurrence_confirmed':
      return chip('已完成 · ' + clip(o && o.title, 14))
    case 'occurrence_snoozed':
      return chip('稍后提醒 · ' + formatTime(o && o.scheduled_at), { canNotify: true })
    case 'memory_saved':
      return chip('记住了 · ' + clip(mem && mem.content, 16))
    case 'memory_forgotten':
      return chip('已忘掉 · ' + clip(mem && mem.content, 16))
    case 'list_changed':
      return chip(listChangeText(a), { link: 'lists' })
    case 'expense_added': {
      const e = a.expense || {}
      return chip('记了一笔 · ' + (e.category || '其他') + ' ¥' + formatMoney(e.amount), { link: 'expenses' })
    }
    case 'habit_created': {
      const h = a.habit || {}
      return chip('新习惯 · ' + clip(h.name, 10) + (h.remind_time ? ' · 每天 ' + h.remind_time + ' 提醒' : ''), { link: 'habits', canNotify: !!h.remind_time })
    }
    case 'habit_checked': {
      const h = a.habit || {}
      return chip('打卡 · ' + clip(h.name, 10) + (h.streak ? ' · 连续 ' + h.streak + ' 天' : ''), { link: 'habits' })
    }
    case 'searched':
      // 不单独出小条，合进回答下面的「过程」行
      return { kind: 'src', query: a.query || '', results: a.results || [] }
    case 'read':
      return {
        kind: 'link',
        url: a.url || '',
        title: a.title || a.url || '',
        site: a.site || '',
        image: a.image || '',
        hidden: false
      }
    case 'weather': {
      const w = weatherView(a.weather)
      return w ? Object.assign({ kind: 'weather' }, w) : null
    }
    case 'watch_created': {
      const every = watchEvery(r)
      return chip('开始盯着：' + clip(r && r.title, 12) + (every ? ' · ' + every + '看一次' : ''), { icon: 'sparkle' })
    }
    case 'task_started': {
      const t = a.task || {}
      return chip('后台在办：' + clip(t.goal, 16) + ' · 看过程', { icon: 'sparkle', link: t.id ? 'task:' + t.id : 'board' })
    }
    case 'task_done':
      return taskCard(a.task)
    case 'intent_created': {
      const it = a.intent || {}
      return chip('记下约定：' + clip(it.note || (it.triggers || []).join('、'), 18), { icon: 'sparkle', link: 'intents' })
    }
    case 'skill_saved': {
      const sk = a.skill || {}
      return chip('学会了：' + clip(sk.name, 14), { icon: 'sparkle', link: 'skills' })
    }
    case 'profile_updated':
      return chip(a.section === 'directives' ? '记下了你希望它怎么做事' : '更新了对你的了解', { icon: 'sparkle', link: 'memory' })
    case 'proposal_created':
    case 'proposal_decided':
      return decorateProposal(a.proposal)
    case 'goal_created':
      return goalCard(a.goal)
    case 'goal_updated':
      return goalUpdate(a)
    case 'doc_saved':
      return docCard(a.doc, !!a.updated)
    case 'item_saved':
      return savedCard(a.item)
    case 'person_saved': {
      // 新的人：「记下了 妈妈 · 生日 农历十月初八」；已有的人：「记在妈妈名下：膝盖不好」
      const p = a.person || {}
      const what = clip((a.changes || []).join('、'), 14)
      const label = a.created
        ? '记下了 ' + clip(p.name, 6) + (what ? ' · ' + what : '')
        : '记在' + clip(p.name, 6) + '名下：' + (what || '更新了')
      return chip(label, { icon: 'people', link: p.id ? 'person:' + p.id : '' })
    }
    // 记事柴表情包：跟在回复后面的一张小图
    case 'sticker':
      return a.url ? { kind: 'sticker', id: 'stk-' + a.key, url: a.url, key: a.key } : null
    case 'image_created':
      return imageCard(a)
    case 'email_found':
      return mailCard(a)
    case 'email_sent':
      return chip('邮件已发给 ' + clip(a.to, 14) + (a.subject ? '：' + clip(a.subject, 10) : ''), { icon: 'mail' })
    case 'email_digest':
      return digestCard(a)
    case 'space_created':
    case 'space_updated':
      return spaceCard(a.space, a.type === 'space_updated')
    case 'budget_set': {
      const b = a.budget || {}
      const what = b.category === '总' ? '每月总预算' : (b.category || '') + '预算每月'
      return chip(b.amount ? what + ' ¥' + moneyShort(b.amount) : '不设' + (b.category === '总' ? '总' : b.category || '') + '预算了', { icon: 'wallet', link: 'money' })
    }
    case 'bill_saved': {
      const b = a.bill || {}
      return chip('记下固定支出：' + clip(b.name, 8) + (b.cycle_text ? ' · ' + b.cycle_text : '') + ' · ¥' + moneyShort(b.amount), { icon: 'wallet', link: 'money' })
    }
    case 'list_shared':
      return chip('「' + clip(a.list, 8) + '」和家人共享了', { icon: 'family', link: 'family' })
    case 'journal_saved':
      return chip(journalLabel(a.entry), { icon: 'note', link: 'journal' })
    case 'topic_followed':
      return chip('开始关注：' + clip((a.topic || {}).title, 12) + '，每天早报里给你', { icon: 'globe', link: 'topics' })
    case 'topic_unfollowed':
      return chip('不再关注：' + clip((a.topic || {}).title, 14), { icon: 'globe', link: 'topics' })
    case 'handoff':
      return handoffCard(a)
    case 'memories_used': {
      // 不是卡片：回答下面一行小字，点开看是哪几条
      const all = (a.items || []).filter((x) => x && x.content)
      if (!all.length) return null
      return { kind: 'memused', items: all.slice(0, 5), count: all.length, open: false }
    }
    case 'health_logged': {
      const m = a.metric || {}
      return chip('记下' + (m.name || '') + '：' + (m.text || ''), { icon: 'health', link: 'health' })
    }
    case 'medication_added': {
      const m = a.medication || {}
      return chip('记下在吃的药：' + clip(m.name, 8) + '，每天 ' + (m.times || []).join('、') + ' 提醒', { icon: 'pill', link: 'health', canNotify: true })
    }
    case 'medication_stopped':
      return chip('停了：' + clip((a.medication || {}).name, 12) + '，不再提醒', { icon: 'pill', link: 'health' })
    case 'meal_logged':
      return mealCard(a.meal)
    case 'lab_report_saved':
      return reportCard(a.report)
    case 'code_ran':
      return codeCard(a)
    case 'browsed':
      return browseCard(a)
    case 'automation_created':
    case 'automation_updated':
      return autoCard(a.automation, a.type === 'automation_updated')
    case 'automation_ran':
      return autoRanCard(a)
    case 'member_limit': {
      // 今天的免费条数用完了：一张「开通会员」卡片。重新加载时已经是会员（或会员制关了）就不再显示
      const app = getApp()
      const u = app && app.globalData && app.globalData.user
      if (u && u.is_member) return null
      const n = a.messages_limit || a.free_daily_messages
      return { kind: 'member', text: '今天的' + (n ? ' ' + n + ' 条' : '') + '免费消息用完了' }
    }
    case 'invite_created': {
      const inv = a.invite || {}
      return {
        kind: 'invite',
        token: inv.token || '',
        forLabel: inv.for_label || 'TA',
        title: inv.title || '',
        ruleText: inv.rule_text || '',
        note: inv.note || '',
        shareTitle: (inv.from_label || '家人') + '请' + currentAgentName() + '提醒你' + (inv.title || '')
      }
    }
    default:
      return null
  }
}

Page({
  data: {
    messages: [],
    retimeRange: retime.range().range,
    needConsent: false,
    loading: true,
    loadError: '',
    hasMore: false,
    loadingMore: false,
    input: '',
    hasInput: false,
    streaming: false,
    scrollTop: 0,
    scrollIntoView: '',
    agentName: '',
    avatar: '/assets/avatars/shiba.png',
    // 顶部一行：头像 + 名字 + 状态，和胶囊按钮对齐
    headTop: 20,
    headH: 32,
    headRight: 100,
    statusText: '',
    statusTone: 'c-2',
    statusLive: false,
    templateId: '',
    lowCredits: false,
    memberBanner: null,
    suggestions: SUGGESTIONS,
    discoverChips: DISCOVER_CHIPS,
    // 空状态上面的「它想到的」前两条
    emptyIdeas: [],
    inputFocused: false,
    inputFocus: false,
    voiceMode: false,
    // 待发送的附件：{ key, kind, path, name, sizeText, progress, status: uploading|done|error, id, url }
    pending: [],
    canSend: false,
    showSend: false,
    // 录音：phase = recording | recognizing；action = send（松手直发）| cancel（上滑取消）| edit（右滑转文字编辑）
    rec: { active: false, phase: '', seconds: 0, action: 'send' },
    barHidden: true, // 聊天页不显示页签栏：去别的页从顶栏右边的「今天」「功能」进
    boardBadge: '',
    endPad: 0,
    kbHeight: 0
  },

  onLoad() {
    this.offset = null
    this.skipNextShowRefresh = true
    this.liveStatus = ''
    this.idle = null
    this._onKb = (res) => this.applyKeyboardHeight(res && res.height)
    if (wx.onKeyboardHeightChange) wx.onKeyboardHeightChange(this._onKb)
    const needConsent = getApp().needsConsent()
    this.setData(Object.assign(headerBox(), identity(), needConsent ? { needConsent: true, loading: false, loadError: '' } : {}))
    this.renderStatus()
    if (!needConsent) this.loadLatest()
  },

  onReady() {
    this.measureBottom()
  },

  onShow() {
    tabbar.select(this, 0)
    tabbar.hide(this, true)
    const app = getApp()
    this.setData({ boardBadge: app.globalData.boardBadge || '' })
    if (app.needsConsent()) {
      if (!this.data.needConsent || this.data.loading || this.data.loadError) {
        this.setData({ needConsent: true, loading: false, loadError: '' })
      }
      app.openConsent()
      return
    }
    const resumedConsent = this.data.needConsent
    if (resumedConsent) this.setData({ needConsent: false, loadError: '' })
    app.guardOnboarding()
    subscribe.refresh()
    this.syncConfig()
    this.loadNext()
    this.takeDraft()
    this.prefetchRecordPerm()
    if (resumedConsent) {
      this.skipNextShowRefresh = false
      this.loadLatest()
      return
    }
    if (this.skipNextShowRefresh) {
      this.skipNextShowRefresh = false
      return
    }
    // 从别的页面回来：服务号或主动推送可能有新消息
    if (!this.data.streaming && !this.data.loading && !this.data.loadError) this.refreshLatest()
  },

  onHide() {
    if (this.data.rec.active && this.data.rec.phase === 'recording') this.cancelRecording()
  },

  onUnload() {
    if (this._onKb && wx.offKeyboardHeightChange) wx.offKeyboardHeightChange(this._onKb)
    if (this.stream) this.stream.abort()
    this.stopWaitReply()
    clearTimeout(this.flushTimer)
    clearTimeout(this.chipsTimer)
    clearTimeout(this.barTimer)
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    clearInterval(this.recTimer)
    if (this.data.rec.active && this.data.rec.phase === 'recording') this.cancelRecording()
    Object.keys(this.uploads || {}).forEach((k) => this.uploads[k].abort())
  },

  // 分享：聊天里「发给 TA」按钮带着邀请；其他情况分享记事柴本身
  onShareAppMessage(e) {
    const ds = e && e.from === 'button' && e.target && e.target.dataset
    if (ds && ds.token) {
      return { title: ds.title || shareDefault().title, path: '/pages/invite/index?token=' + ds.token }
    }
    return shareDefault()
  },

  // 别的页面点了「帮我想想送什么」之类：输入框填好，让用户看一眼再发
  takeDraft() {
    const app = getApp()
    const draft = app.globalData.chatDraft
    if (!draft || this.data.streaming) return
    const send = !!app.globalData.chatDraftSend
    app.globalData.chatDraft = ''
    app.globalData.chatDraftSend = false
    if (send) {
      // 「它想到的」点了「好，帮我做」：直接发出去；历史还在加载的话等加载完再发，免得被刷新盖掉
      if (this.data.loading) this.pendingSend = draft
      else this.startStream(draft, [])
      return
    }
    this.setData({ input: draft, hasInput: true, voiceMode: false }, () => this.syncComposer())
  },

  // 空状态：取「它想到的」前两条，放在建议拼块上面
  loadEmptyIdeas() {
    api.get('/api/ideas').then((res) => {
      this.setData({ emptyIdeas: ((res && res.items) || []).slice(0, 2).map(decorateIdea) })
    }).catch(() => {})
  },

  onEmptyIdea(e) {
    const i = e.currentTarget.dataset.index
    const idea = this.data.emptyIdeas[i]
    if (!idea || idea.busy || this.data.streaming) return
    this.setData({ ['emptyIdeas[' + i + '].busy']: true })
    acceptIdea(idea, true).then((r) => {
      this.setData({ emptyIdeas: this.data.emptyIdeas.filter((x) => x.id !== idea.id) })
      if (r.kind === 'chat' && r.text) this.startStream(r.text, [])
    }).catch((err) => {
      this.setData({ ['emptyIdeas[' + i + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onEmptyIdeaDismiss(e) {
    const idea = this.data.emptyIdeas[e.currentTarget.dataset.index]
    if (!idea) return
    dismissIdea(idea)
    this.setData({ emptyIdeas: this.data.emptyIdeas.filter((x) => x.id !== idea.id) })
  },

  syncConfig() {
    getApp().ensureLogin().then((g) => {
      const cfg = g.config || {}
      const user = g.user || {}
      this.setData(Object.assign({
        templateId: cfg.reminder_template_id || '',
        lowCredits: (user.credits || 0) < LOW_CREDITS,
        memberBanner: member.expiryBanner(user, cfg)
      }, identity()))
    }).catch(() => {})
  },

  // ---------- 顶部状态 ----------

  // 平时的状态来自「今天」：有待确认的提醒或确认卡片先说这个（和底栏角标同一个数），否则说下一件事
  loadNext() {
    api.get('/api/board').then((res) => {
      const pending = (res.pending || []).length + (res.proposals || []).length
      const first = (res.upcoming || [])[0]
      if (first && this.offset === null) this.offset = offsetOf(first.next_fire_at)
      this.idle = {
        pending,
        next: first ? formatTime(first.next_fire_at) + ' ' + first.title : ''
      }
      this.renderStatus()
      updateBoardBadge(pending)
      this.setData({ boardBadge: getApp().globalData.boardBadge || '' })
    }).catch(() => {})
  },

  renderStatus() {
    let text = '在线'
    let tone = 'c-2'
    let live = false
    if (this.data.streaming) {
      text = this.liveStatus || '正在想…'
      live = true
    } else if (this.idle && this.idle.pending) {
      text = '有 ' + this.idle.pending + ' 件事等你确认'
      tone = 'c-accent'
    } else if (this.idle && this.idle.next) {
      text = '下一件：' + this.idle.next
    }
    if (text !== this.data.statusText || tone !== this.data.statusTone || live !== this.data.statusLive) {
      this.setData({ statusText: text, statusTone: tone, statusLive: live })
    }
  },

  openBoard() {
    wx.switchTab({ url: '/pages/board/index' })
  },

  openLibrary() {
    wx.switchTab({ url: '/pages/library/index' })
  },

  openIntro() {
    wx.navigateTo({ url: '/pages/intro/index' })
  },

  // ---------- 历史 ----------

  applyServer(items) {
    if (items.length && this.offset === null) this.offset = offsetOf(items[items.length - 1].created_at)
  },

  loadLatest() {
    this.setData({ loading: true, loadError: '' })
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      const raw = res.items || []
      this.applyServer(raw)
      this.setData({
        messages: decorateList(raw.map(fromServer), this.offset),
        hasMore: !!res.has_more,
        loading: false
      }, () => {
        if (raw.length) this.scrollToBottom()
        if (this.pendingSend) {
          const text = this.pendingSend
          this.pendingSend = ''
          this.startStream(text, [])
        } else if (!raw.length) {
          this.loadEmptyIdeas()
        }
      })
    }).catch((err) => {
      this.setData({ loading: false, loadError: err.message })
    })
  },

  onOpenConsent() {
    getApp().openConsent()
  },

  onReload() {
    if (getApp().needsConsent()) {
      getApp().openConsent()
      return
    }
    this.loadLatest()
    this.syncConfig()
    this.loadNext()
  },

  // 连接断了但服务端可能还在办：每 5 秒看一次，等服务器上真的出现这条之后的回复，才整页刷新
  // （刷新会替换掉出错提示和重试按钮）；5 分钟还没有就不等了，出错提示和重试按钮留着
  waitForReply(sinceId) {
    this.stopWaitReply()
    const started = Date.now()
    const tick = () => {
      api.get('/api/messages', { limit: 6 }).then((res) => {
        if (!this.waitTimer) return
        const got = (res.items || []).some((m) => m.role === 'assistant' && m.channel !== 'push' && m.id > sinceId)
        if (got) {
          this.stopWaitReply()
          if (!this.data.streaming) this.refreshLatest()
          return
        }
        if (Date.now() - started > 300000) return this.stopWaitReply()
        this.waitTimer = setTimeout(tick, 5000)
      }).catch(() => {
        if (!this.waitTimer) return
        if (Date.now() - started > 300000) return this.stopWaitReply()
        this.waitTimer = setTimeout(tick, 5000)
      })
    }
    this.waitTimer = setTimeout(tick, 5000)
  },

  stopWaitReply() {
    if (this.waitTimer) clearTimeout(this.waitTimer)
    this.waitTimer = null
  },

  refreshLatest() {
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      if (this.data.streaming) return
      const raw = res.items || []
      const lastNew = raw.length ? raw[raw.length - 1].id : null
      const known = this.data.messages.filter((m) => m.id)
      const lastKnown = known.length ? known[known.length - 1].id : null
      // 没有新消息也刷新一遍：提醒卡片的状态可能在看板或服务号里改过
      this.applyServer(raw)
      const changed = lastNew !== lastKnown
      this.setData({
        messages: decorateList(raw.map(fromServer), this.offset),
        hasMore: !!res.has_more
      }, () => { if (changed) this.scrollToBottom() })
    }).catch(() => {})
  },

  loadOlder() {
    if (!this.data.hasMore || this.data.loadingMore || this.data.loading || this.data.streaming) return
    const first = this.data.messages.find((m) => m.id)
    if (!first) return
    this.setData({ loadingMore: true })
    api.get('/api/messages', { before_id: first.id, limit: PAGE_SIZE }).then((res) => {
      const older = (res.items || []).map(fromServer)
      this.setData({
        messages: decorateList(older.concat(this.data.messages), this.offset),
        hasMore: !!res.has_more,
        loadingMore: false,
        scrollIntoView: first.key // 保持在原来看的位置
      })
    }).catch(() => {
      this.setData({ loadingMore: false })
    })
  },

  scrollToBottom() {
    this.setData({ scrollIntoView: '', scrollTop: 10000000 + (seq += 1) })
  },

  // ---------- 发送 ----------

  onInput(e) {
    const value = e.detail.value
    this.setData({ input: value, hasInput: !!value.trim() }, () => this.syncComposer())
  },

  onSuggest(e) {
    const item = SUGGESTIONS[e.currentTarget.dataset.index]
    if (!item) return
    clearTimeout(this.chipsTimer)
    this.setData({ input: item.text, hasInput: true, voiceMode: false }, () => this.syncComposer())
    if (item.attach) this.onPlus()
  },

  onDiscoverChip(e) {
    const item = DISCOVER_CHIPS[e.currentTarget.dataset.index]
    if (!item || this.data.streaming) return
    clearTimeout(this.chipsTimer)
    if (item.url) {
      wx.navigateTo({ url: item.url })
      return
    }
    this.setData({ input: item.text, hasInput: true, voiceMode: false }, () => this.syncComposer())
    if (item.attach) this.onPlus()
  },

  onListTap() {
    if (this.data.kbHeight > 0 || this._focused) {
      if (wx.hideKeyboard) wx.hideKeyboard()
    }
  },

  onLineChange(e) {
    const count = e && e.detail && e.detail.lineCount
    if (!count) return
    if (this._lastLineCount === undefined) {
      this._lastLineCount = count
      return
    }
    if (count === this._lastLineCount) return
    this._lastLineCount = count
    this.measureBottom()
  },

  applyKeyboardHeight(h) {
    const next = Math.max(0, Math.round(Number(h) || 0))
    const prev = this.data.kbHeight
    if (next === prev) return
    const patch = { kbHeight: next }
    if (next === 0) {
      this._focused = false
      patch.inputFocused = false
      if (this.data.inputFocus) patch.inputFocus = false
    }
    this.setData(patch, () => {
      if (next > 0 && prev === 0 && this.atBottom !== false) this.scrollToBottom()
    })
  },

  onKeyboardHeightChange(e) {
    this.applyKeyboardHeight(e && e.detail && e.detail.height)
  },

  // 聚焦时只切换浮层状态，不插入前置原生组件、不重复触发列表重排或滚动，避免 iOS 自动失焦
  onInputFocus(e) {
    clearTimeout(this.chipsTimer)
    this._focused = true
    const h = Math.max(0, Math.round(Number(e && e.detail && e.detail.height) || 0))
    const patch = {}
    if (!this.data.inputFocused) patch.inputFocused = true
    if (h > 0 && h !== this.data.kbHeight) patch.kbHeight = h
    if (Object.keys(patch).length) this.setData(patch)
  },

  onInputBlur() {
    this._focused = false
    clearTimeout(this.chipsTimer)
    this.chipsTimer = setTimeout(() => {
      if (this._focused) return
      const patch = {}
      if (this.data.inputFocused) patch.inputFocused = false
      if (this.data.inputFocus) patch.inputFocus = false
      if (this.data.kbHeight) patch.kbHeight = 0
      if (Object.keys(patch).length) this.setData(patch)
    }, 150)
  },

  // ---------- 对话区占满顶栏与输入栏之间，换行或附件变化时在底部自动滚贴 ----------
  onListScroll(e) {
    const top = e.detail.scrollTop
    this.lastTop = top
    this.atBottom = e.detail.scrollHeight - top - (this.listH || 600) < 120
  },

  measureBottom() {
    const q = this.createSelectorQuery()
    q.select('.list').boundingClientRect()
    q.exec((res) => {
      const list = res && res[0]
      if (list) this.listH = list.height
      if (this.atBottom !== false && this.data.messages.length) this.scrollToBottom()
    })
  },

  // 输入栏右侧按钮：没字没附件时是「＋」，有字或附件时露出发送；上传中或失败的附件都不能被静默略过
  syncComposer() {
    const pending = this.data.pending
    const uploading = pending.some((p) => p.status === 'uploading')
    const failed = pending.some((p) => p.status === 'error')
    const ready = pending.some((p) => p.status === 'done')
    this.setData({
      canSend: !this.data.streaming && !uploading && !failed && (this.data.hasInput || ready),
      showSend: this.data.hasInput || pending.length > 0
    }, () => {
      // 附件条出现或消失时输入栏高度会变；换行由 bindlinechange 量，不必每敲一个字都量
      if (pending.length !== this.lastPendLen) {
        this.lastPendLen = pending.length
        this.measureBottom()
      }
    })
  },

  onSend() {
    if (getApp().needsConsent()) {
      getApp().openConsent()
      return
    }
    subscribe.silentBank(this.data.templateId) // 必须在点击处理的第一步同步调用
    const text = (this.data.input || '').trim()
    const ready = this.data.pending.filter((p) => p.status === 'done')
    if (this.data.streaming || (!text && !ready.length)) return
    if (this.data.pending.some((p) => p.status === 'uploading')) {
      wx.showToast({ title: '附件还在上传', icon: 'none' })
      return
    }
    if (this.data.pending.some((p) => p.status === 'error')) {
      wx.showToast({ title: '请先重试或移除失败附件', icon: 'none' })
      return
    }
    const atts = ready.map((p) => ({
      id: p.id,
      kind: p.kind,
      name: p.name,
      sizeText: p.sizeText,
      url: p.kind === 'image' ? p.path : (p.url || '') // 自己发的图片直接用本地路径显示
    }))
    this.setData({ pending: [] })
    this.startStream(text, atts)
  },

  onRetry(e) {
    const index = e.currentTarget.dataset.index
    if (this.data.streaming) return
    subscribe.silentBank(this.data.templateId)
    const messages = this.data.messages.slice()
    const failed = messages[index]
    const prev = messages[index - 1]
    if (!failed || !prev || prev.role !== 'user') return
    const text = prev.text
    const atts = prev.attachments || []
    const requestId = prev.clientRequestId || requestKey()
    messages.splice(index - 1, 2)
    this.setData({ messages: decorateList(messages, this.offset) }, () => this.startStream(text, atts, requestId))
  },

  startStream(text, atts, existingRequestId) {
    const attachments = atts || []
    const clientRequestId = existingRequestId || requestKey()
    this.stopWaitReply()
    // 发之前服务器上最新一条消息的编号：连接断了以后，靠「出现比它新的回复」判断服务端办完了没有
    this.sinceId = this.data.messages.reduce((m, x) => (x.id && x.id > m ? x.id : m), 0)
    const now = Date.now()
    const userMsg = { key: localKey('u'), id: null, role: 'user', channel: 'mp', text, ts: now, occ: null, attachments, status: 'done', errorText: '', actions: [], clientRequestId }
    const botMsg = { key: localKey('a'), id: null, role: 'assistant', channel: 'mp', text: '', ts: now, occ: null, attachments: [], status: 'streaming', errorText: '', actions: [], process: null }
    const messages = decorateList(this.data.messages.concat([userMsg, botMsg]), this.offset)
    this.botIndex = messages.length - 1
    this.botText = ''
    this.blockedText = null
    this.liveStatus = ''
    this.setData({
      messages,
      input: '',
      hasInput: false,
      streaming: true
    }, () => {
      this.syncComposer()
      this.scrollToBottom()
    })
    this.renderStatus()

    this.stream = streamChat(text, {
      status: (st) => {
        this.liveStatus = (st && st.text) || ''
        this.renderStatus()
      },
      delta: (d) => {
        this.botText += (d && d.text) || ''
        this.scheduleFlush()
      },
      // 它说了「记下了」却没真记，服务端收回重来：已经显示的那句换成之前几步真正的话，免得先闪一遍再重复
      reset: (d) => {
        this.botText = (d && d.text) ? d.text + '\n' : ''
        this.flushNow()
      },
      action: (a) => this.addAction(a),
      blocked: (b) => {
        this.blockedText = (b && b.text) || '这条回复不便显示'
        this.flushNow()
      },
      done: (d) => this.finishStream(true, d),
      error: (e) => this.finishStream(false, e)
    }, attachments.map((a) => a.id).filter(Boolean), clientRequestId)
  },

  scheduleFlush() {
    if (this.flushTimer) return
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null
      this.flushNow()
    }, FLUSH_MS)
  },

  flushNow() {
    clearTimeout(this.flushTimer)
    this.flushTimer = null
    const i = this.botIndex
    const text = this.blockedText !== null ? this.blockedText : this.botText
    this.setData({
      ['messages[' + i + '].text']: text,
      ['messages[' + i + '].status']: this.blockedText !== null ? 'blocked' : 'streaming',
      scrollIntoView: '',
      scrollTop: 10000000 + (seq += 1)
    })
  },

  addAction(a) {
    if (a && a.type === 'proposal_decided' && a.proposal) {
      const loc = this.locateProposal(a.proposal.id)
      if (loc) {
        this.updateProposal(loc.msg, loc.act, a.proposal)
        this.actionsChanged = true
        if (Array.isArray(a.actions)) {
          a.actions.forEach((sub) => {
            if (sub && sub.type !== 'proposal_created' && sub.type !== 'proposal_decided') this.addAction(sub)
          })
        }
        return
      }
    }
    // 刚收到「今天用完了」：带着最新的会员状态，先写回全局用户，卡片才不会被旧的 is_member 挡掉
    if (a && a.type === 'member_limit') member.syncUser(a)
    const chip = actionChip(a)
    if (!chip) return
    if (chip.goalSync) this.syncGoalCards(chip.goalSync)
    const i = this.botIndex
    const msg = this.data.messages[i] || {}
    const actions = (msg.actions || []).concat([chip])
    this.setData({
      ['messages[' + i + '].actions']: actions,
      ['messages[' + i + '].process']: processOf(actions, msg.process)
    }, () => this.scrollToBottom())
    this.actionsChanged = true
  },

  finishStream(ok, payload) {
    clearTimeout(this.flushTimer)
    this.flushTimer = null
    this.stream = null
    const i = this.botIndex
    const update = { streaming: false }
    if (ok) {
      const blocked = this.blockedText !== null
      const text = blocked
        ? this.blockedText
        : (payload && typeof payload.text === 'string' ? payload.text : this.botText)
      update['messages[' + i + '].text'] = text
      update['messages[' + i + '].status'] = blocked ? 'blocked' : 'done'
      if (payload && payload.message_id) update['messages[' + i + '].id'] = payload.message_id
      if (payload && payload.user_message_id) update['messages[' + (i - 1) + '].id'] = payload.user_message_id
    } else {
      update['messages[' + i + '].text'] = this.botText
      update['messages[' + i + '].status'] = 'error'
      update['messages[' + i + '].errorText'] = (payload && payload.message) || '没有回复成功'
      // 服务端已经明确结束并记为失败：用户点重试就是重新发一次，换新的请求编号，否则只会取回同一个失败结果。
      // 断网、超时这类没拿到结论的情况保留原编号，重试时只取回结果，不会重复执行。
      if (payload && payload.final) update['messages[' + (i - 1) + '].clientRequestId'] = ''
    }
    this.liveStatus = ''
    this.setData(update, () => {
      this.syncComposer()
      this.scrollToBottom()
    })
    this.renderStatus()
    if (payload && payload.pending) {
      wx.showToast({ title: '原请求仍在处理，没有重复发送', icon: 'none' })
      this.waitForReply(this.sinceId || 0)
    } else if (payload && payload.lost) {
      this.waitForReply(this.sinceId || 0)
    }
    if (this.actionsChanged) {
      this.actionsChanged = false
      this.loadNext()
    }
  },

  // 「到点通知我」：明确的按钮，可以弹授权窗
  onNotifyMe(e) {
    const { msg, act } = e.currentTarget.dataset
    if (!this.data.templateId) {
      wx.showToast({ title: '提醒模板还没配置', icon: 'none' })
      return
    }
    subscribe.askBank(this.data.templateId).then((r) => {
      if (!r.accepted) {
        wx.showToast({ title: '没开启订阅通知：可在右上角设置里打开，或在服务号发句话保活', icon: 'none', duration: 2800 })
        return
      }
      const credits = getApp().globalData.user ? getApp().globalData.user.credits : 0
      this.setData({
        ['messages[' + msg + '].actions[' + act + '].notified']: true,
        ['messages[' + msg + '].actions[' + act + '].atRisk']: false,
        lowCredits: (credits || 0) < LOW_CREDITS
      })
    })
  },

  noop() {},

  // 小条上直接改提醒时间：选择器选完就改，不用再打字
  onChipRetime(e) {
    const { msg, act } = e.currentTarget.dataset
    const m = this.data.messages[msg]
    const a = m && (m.actions || [])[act]
    if (!a || !a.rid || a.undone) return
    api.patch('/api/reminders/' + a.rid, retime.body(a.retime, e.detail.value)).then((res) => {
      const next = buildAction({ type: 'reminder_updated', reminder: res.reminder })
      if (!next) return
      next.activityId = a.activityId // 撤销仍然撤的是最初那一步（设提醒）
      next.canUndo = a.canUndo
      next.notified = a.notified
      this.setData({ ['messages[' + msg + '].actions[' + act + ']']: next })
      wx.showToast({ title: '改好了' + (res.next ? '：' + res.next : ''), icon: 'none' })
    }).catch((err) => wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' }))
  },

  // 小条上的「撤销」：和「做过的事」里的撤销是同一个
  onChipUndo(e) {
    const { msg, act } = e.currentTarget.dataset
    const m = this.data.messages[msg]
    const a = m && (m.actions || [])[act]
    if (!a || !a.activityId || a.undone) return
    api.post('/api/activities/' + a.activityId + '/undo').then(() => {
      this.setData({ ['messages[' + msg + '].actions[' + act + '].undone']: true })
      wx.showToast({ title: '撤销了', icon: 'none' })
    }).catch((err) => wx.showToast({ title: (err && err.message) || '没撤销成', icon: 'none' }))
  },

  // 小条点了去哪：后台任务 → 今天；目标、文档、人、收藏 → 详情页；记忆、约定、技能 → 各自的页面；清单、账本、习惯 → 「记录」对应的那一段
  onChipTap(e) {
    const link = e.currentTarget.dataset.link
    if (!link) return
    const detail = /^(goal|doc|person|saved|space|task|automation):(\d+)$/.exec(link)
    if (detail) {
      const page = { goal: '/pages/goal/index', doc: '/pages/doc/index', person: '/pages/person/index', saved: '/pages/saved/detail', space: '/pages/space/index', task: '/pages/task/index', automation: '/pages/automation/index' }
      wx.navigateTo({ url: page[detail[1]] + '?id=' + detail[2] })
      return
    }
    if (link === 'board') {
      wx.switchTab({ url: '/pages/board/index' })
      return
    }
    const pages = {
      memory: '/pages/memory/index',
      intents: '/pages/intents/index',
      skills: '/pages/skills/index',
      money: '/pages/money/index',
      family: '/pages/family/index',
      journal: '/pages/journal/index',
      topics: '/pages/topics/index',
      health: '/pages/health/index'
    }
    if (pages[link]) {
      wx.navigateTo({ url: pages[link] })
      return
    }
    wx.navigateTo({ url: '/pages/records/index?tab=' + link })
  },

  // ---------- 目标和文档卡片 ----------

  // 同一个目标在这段聊天里的所有卡片换成最新状态
  syncGoalCards(card) {
    withLook(card)
    const update = {}
    this.data.messages.forEach((m, mi) => {
      (m.actions || []).forEach((a, ai) => {
        if (a && a.kind === 'goal' && a.id === card.id) update['messages[' + mi + '].actions[' + ai + ']'] = card
      })
    })
    if (Object.keys(update).length) this.setData(update)
  },

  onGoalOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  onSpaceOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/space/index?id=' + id })
  },

  onDocOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/doc/index?id=' + id })
  },

  onDocWord(e) {
    const { id, title } = e.currentTarget.dataset
    if (id) openDocx(id, title)
  },

  // ---------- 收藏、图片、邮件卡片 ----------

  onSavedOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/saved/detail?id=' + id })
  },

  // 它做的图：点开大图，预览里长按可以转发给朋友、存到相册
  onMadeImage(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.previewImage({ current: url, urls: [url] })
  },

  // 邮件列表里点一封：直接问「看看第 N 封」
  onMailPick(e) {
    const { n, subject } = e.currentTarget.dataset
    if (this.data.streaming || !n) return
    subscribe.silentBank(this.data.templateId)
    const text = '看看第 ' + n + ' 封：' + clip(subject || '', 20)
    if (this.data.voiceMode) this.setData({ voiceMode: false })
    this.startStream(text, [])
  },

  // 后台任务结果卡片：展开全文
  // 后台任务卡片「看过程」：计划、每一步、查了哪些网站
  onTaskProcess(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/task/index?id=' + id })
  },

  // 回答下面的「过程」行：展开 / 收起来源
  onProcessToggle(e) {
    const i = e.currentTarget.dataset.msg
    const p = this.data.messages[i] && this.data.messages[i].process
    if (p) this.setData({ ['messages[' + i + '].process.open']: !p.open })
  },

  // 来源和链接预览卡片：小程序里打不开外部网页，复制链接
  onCopyLink(e) {
    const url = e.currentTarget.dataset.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '链接已复制，可以到浏览器打开', icon: 'none' })
    })
  },

  // ---------- 算一算、用浏览器看、自动化卡片 ----------

  onCodeToggle(e) {
    const { msg, act } = e.currentTarget.dataset
    const card = ((this.data.messages[msg] || {}).actions || [])[act]
    if (card) this.setData({ ['messages[' + msg + '].actions[' + act + '].codeOpen']: !card.codeOpen })
  },

  onCodeOut(e) {
    const { msg, act } = e.currentTarget.dataset
    this.setData({ ['messages[' + msg + '].actions[' + act + '].outOpen']: true })
  },

  // 画出的图：一张卡片里的几张图一起预览，可以左右滑
  onCodeImage(e) {
    const { msg, act, url } = e.currentTarget.dataset
    const card = ((this.data.messages[msg] || {}).actions || [])[act]
    const urls = card && card.images ? card.images.map((x) => x.url) : [url]
    if (url) wx.previewImage({ current: url, urls })
  },

  onCodeFile(e) {
    const { url, name } = e.currentTarget.dataset
    if (url) openFile(url, name)
  },

  // 交给手机去办：拨号、导航、复制、存通讯录
  onHandoff(e) {
    const { msg, act } = e.currentTarget.dataset
    const m = this.data.messages[msg]
    const a = m && (m.actions || [])[act]
    if (!a || a.kind !== 'handoff') return
    const copy = (data, title) => wx.setClipboardData({
      data,
      success: () => wx.showToast({ title, icon: 'none' })
    })
    if (a.hk === 'call') {
      wx.makePhoneCall({ phoneNumber: a.phone, fail: () => {} })
    } else if (a.hk === 'contact') {
      wx.addPhoneContact({
        firstName: a.name || a.phone,
        mobilePhoneNumber: a.phone,
        success: () => wx.showToast({ title: '存好了', icon: 'none' }),
        fail: () => {}
      })
    } else if (a.hk === 'navigate') {
      if (a.geo) {
        wx.openLocation({ latitude: a.lat, longitude: a.lon, name: a.name || a.address, address: a.address || '', scale: 16 })
      } else {
        copy(a.address || a.name, '地址已复制，打开地图粘贴就能导航')
      }
    } else if (a.hk === 'copy') {
      copy(a.text, '复制好了')
    } else if (a.hk === 'mini_program') {
      // 跳转要在点击里直接调；复制同时进行，不等它回来
      if (a.text) wx.setClipboardData({ data: a.text })
      wx.navigateToMiniProgram({
        appId: a.appId,
        path: a.path || '',
        fail: (err) => {
          if (err && /cancel/.test(err.errMsg || '')) return
          wx.showToast({ title: '打不开，去微信里搜「' + (a.appName || '') + '」', icon: 'none' })
        }
      })
    }
  },

  // 「参考了 N 条关于你的记忆」：点开 / 收起；点某一条去「它了解的你」
  onMemToggle(e) {
    const { msg, act } = e.currentTarget.dataset
    const a = ((this.data.messages[msg] || {}).actions || [])[act]
    if (!a || a.kind !== 'memused') return
    this.setData({ ['messages[' + msg + '].actions[' + act + '].open']: !a.open })
  },

  onMemOpen() {
    wx.navigateTo({ url: '/pages/memory/index' })
  },

  onReportOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/health/report?id=' + id })
  },

  onHealthOpen() {
    wx.navigateTo({ url: '/pages/health/index' })
  },

  onMemberOpen() {
    member.open()
  },

  onDismissMemberBanner() {
    const b = this.data.memberBanner
    if (b && b.until) member.dismissExpiryBanner(b.until)
    this.setData({ memberBanner: null })
  },

  onAutoOpen(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/automation/index?id=' + id })
  },

  onTaskExpand(e) {
    const { msg, act } = e.currentTarget.dataset
    this.setData({ ['messages[' + msg + '].actions[' + act + '].expanded']: true })
  },

  // 「接着聊」：把任务目标带进输入框
  onTaskContinue(e) {
    const goal = e.currentTarget.dataset.goal || ''
    if (this.data.streaming) return
    const text = '关于「' + goal + '」，'
    this.setData({ input: text, hasInput: true, voiceMode: false }, () => this.syncComposer())
  },

  onPreviewImage(e) {
    const { msg, url } = e.currentTarget.dataset
    const m = this.data.messages[msg]
    const urls = ((m && m.attachments) || []).filter((a) => a.kind === 'image' && a.url).map((a) => a.url)
    if (!urls.length) return
    wx.previewImage({ current: url || urls[0], urls })
  },

  // ---------- 附件 ----------

  onPlus() {
    if (this.data.streaming) return
    if (this.data.pending.length >= MAX_ATTACHMENTS) {
      wx.showToast({ title: '一次最多 ' + MAX_ATTACHMENTS + ' 个附件', icon: 'none' })
      return
    }
    // 拍一下：通知、票据、快递短信、名片、体检单，它看出能办的事列成确认卡片
    wx.showActionSheet({
      alertText: '拍通知、票据、快递短信、名片、体检单都行，它会看出能替你办的事',
      itemList: ['拍一下', '相册里的图', '聊天里的文件', '录音纪要'],
      success: (r) => {
        if (r.tapIndex === 0) this.chooseImages(['camera'])
        else if (r.tapIndex === 1) this.chooseImages(['album'])
        else if (r.tapIndex === 2) this.chooseFile()
        else if (r.tapIndex === 3) wx.navigateTo({ url: '/pages/recorder/index' })
      }
    })
  },

  chooseImages(sourceType) {
    if (!Array.isArray(sourceType)) sourceType = null // 被当成点击事件直接绑定时，参数是事件对象
    const room = MAX_ATTACHMENTS - this.data.pending.length
    wx.chooseMedia({
      count: Math.min(3, room),
      mediaType: ['image'],
      sourceType: sourceType || ['album', 'camera'],
      sizeType: ['compressed'],
      success: (res) => {
        (res.tempFiles || []).forEach((f) => this.addPending('image', f.tempFilePath, '图片', f.size))
      }
    })
  },

  chooseFile() {
    wx.chooseMessageFile({
      count: 1,
      type: 'all',
      success: (res) => {
        (res.tempFiles || []).forEach((f) => this.addPending(f.type === 'image' ? 'image' : 'file', f.path, f.name, f.size))
      }
    })
  },

  addPending(kind, path, name, size) {
    if (!path) return
    if (size && size > MAX_UPLOAD_BYTES) {
      wx.showToast({ title: '文件太大了，最大 20MB', icon: 'none' })
      return
    }
    if (this.data.pending.length >= MAX_ATTACHMENTS) return
    const item = {
      key: localKey('f'),
      kind,
      path,
      name: name || (kind === 'image' ? '图片' : '文件'),
      sizeText: size ? formatSize(size) : '',
      progress: 0,
      status: 'uploading',
      id: null,
      url: ''
    }
    this.setData({ pending: this.data.pending.concat([item]) }, () => {
      this.syncComposer()
      this.startUpload(item.key)
    })
  },

  pendingIndex(key) {
    return this.data.pending.findIndex((p) => p.key === key)
  },

  startUpload(key) {
    const i = this.pendingIndex(key)
    if (i < 0) return
    const item = this.data.pending[i]
    this.uploads = this.uploads || {}
    let shown = 0
    const job = upload('/api/upload', item.path, {
      onProgress: (p) => {
        // 进度每涨 10% 才刷新一次，少一点 setData
        if (p - shown < 10 && p < 100) return
        shown = p
        const j = this.pendingIndex(key)
        if (j >= 0) this.setData({ ['pending[' + j + '].progress']: p })
      }
    })
    this.uploads[key] = job
    job.then((res) => {
      delete this.uploads[key]
      const j = this.pendingIndex(key)
      const att = (res && res.attachment) || {}
      if (j < 0) return
      if (!att.id) {
        this.setData({ ['pending[' + j + '].status']: 'error' }, () => this.syncComposer())
        wx.showToast({ title: '附件上传结果不完整，请重试', icon: 'none' })
        return
      }
      this.setData({
        ['pending[' + j + '].status']: 'done',
        ['pending[' + j + '].progress']: 100,
        ['pending[' + j + '].id']: att.id,
        ['pending[' + j + '].url']: att.url || ''
      }, () => this.syncComposer())
    }).catch((err) => {
      delete this.uploads[key]
      const j = this.pendingIndex(key)
      if (j < 0) return
      this.setData({ ['pending[' + j + '].status']: 'error' }, () => this.syncComposer())
      if (err && err.message !== '已取消') wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onPendingTap(e) {
    const key = e.currentTarget.dataset.key
    const i = this.pendingIndex(key)
    if (i < 0) return
    if (this.data.pending[i].status === 'error') {
      this.setData({ ['pending[' + i + '].status']: 'uploading', ['pending[' + i + '].progress']: 0 }, () => {
        this.syncComposer()
        this.startUpload(key)
      })
    }
  },

  onRemovePending(e) {
    const key = e.currentTarget.dataset.key
    if (this.uploads && this.uploads[key]) {
      this.uploads[key].abort()
      delete this.uploads[key]
    }
    this.setData({ pending: this.data.pending.filter((p) => p.key !== key) }, () => this.syncComposer())
  },

  // ---------- 微信式语音输入（按住说话、松手直接发送；上滑左取消、右转文字） ----------

  // 静默预检麦克风权限：已授权时按住语音条即可同步开录，避免每次异步 getSetting 吞掉开头几个字
  prefetchRecordPerm() {
    if (!wx.getSetting) return
    wx.getSetting({
      success: (res) => {
        const g = res && res.authSetting && res.authSetting['scope.record']
        if (g === true) this.recPermGranted = true
        else if (g === false) this.recPermGranted = false
      }
    })
  },

  vibrate(type) {
    if (!wx.vibrateShort) return
    try { wx.vibrateShort({ type: type || 'light', fail: () => {} }) } catch (e) { /* 忽略不支持的端 */ }
  },

  onToggleVoiceMode() {
    if (this.data.streaming || this.data.rec.phase === 'recognizing') return
    if (this.data.rec.active && this.data.rec.phase === 'recording') this.cancelRecording()
    const next = !this.data.voiceMode
    if (next) {
      this._focused = false
      clearTimeout(this.chipsTimer)
      if (wx.hideKeyboard) wx.hideKeyboard()
      this.prefetchRecordPerm()
      this.setData({ voiceMode: true, inputFocused: false, inputFocus: false, kbHeight: 0 })
    } else {
      this.setData({ voiceMode: false, inputFocus: true })
    }
  },

  // 录音事件经 utils/recorder 转给当前用它的页面：每次拿都重新接过来（录音纪要页可能用过）
  recorder() {
    if (!this._recHandlers) {
      this._recHandlers = {
        onStart: () => {
          this.recStartedAt = Date.now()
          this.vibrate('light')
          if (this.recStopWanted) {
            try { this._rm.stop() } catch (e) { this.endRecording() }
          }
        },
        onStop: (res) => this.onRecordStop(res),
        onInterruptionBegin: () => {
          if (this.data.rec.active && this.data.rec.phase === 'recording') this.cancelRecording()
        },
        onError: () => {
          this.endRecording()
          wx.showToast({ title: '录音没成功，再试一次', icon: 'none' })
        }
      }
    }
    this._rm = recorderUtil.use(this._recHandlers)
    return this._rm
  },

  onVoiceStart(e) {
    if (this.data.streaming || this.data.rec.active) return
    const touch = e.touches && e.touches[0]
    let winW = 375
    try { winW = ((wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()) || {}).windowWidth || 375 } catch (err) { /* 默认 375 */ }
    this.recWinMidX = winW / 2
    this.recStartY = touch ? touch.clientY : 0
    this.recTouchAt = Date.now()
    this.recReleased = false
    this.recStopWanted = false
    this.recStopping = false
    this.recCancelled = false
    this.recFinalAction = 'send'
    if (this.recPermGranted === true) {
      this.beginRecording()
      return
    }
    wx.getSetting({
      success: (res) => {
        const granted = res.authSetting && res.authSetting['scope.record']
        if (granted === false) {
          this.recPermGranted = false
          wx.showModal({
            title: '需要麦克风权限',
            content: '按住说话要用麦克风。去设置里打开后再试。',
            confirmText: '去设置',
            success: (m) => {
              if (m.confirm) wx.openSetting({ success: (s) => { this.recPermGranted = !!(s.authSetting && s.authSetting['scope.record']) } })
            }
          })
          return
        }
        if (granted !== true) {
          wx.authorize({
            scope: 'scope.record',
            success: () => {
              this.recPermGranted = true
              wx.showToast({ title: '已开启麦克风，按住即可说话', icon: 'none' })
            },
            fail: () => wx.showToast({ title: '没有麦克风权限，可以切回键盘打字', icon: 'none' })
          })
          return
        }
        this.recPermGranted = true
        if (this.recCancelled || this.recReleased) return
        this.beginRecording()
      }
    })
  },

  beginRecording() {
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    clearInterval(this.recTimer)
    this.recStartedAt = 0
    this.recStopping = false
    this.recCancelled = false
    this.recStopWanted = false
    this.recFinalAction = 'send'
    this.setData({ rec: { active: true, phase: 'recording', seconds: 0, action: 'send' } })
    this.recorder().start({
      duration: MAX_RECORD_MS,
      sampleRate: 16000,
      numberOfChannels: 1,
      encodeBitRate: 96000,
      format: 'mp3'
    })
    this.recTimer = setInterval(() => {
      if (!this.data.rec.active || this.data.rec.phase !== 'recording') return
      this.setData({ 'rec.seconds': this.data.rec.seconds + 1 })
    }, 1000)
  },

  onVoiceMove(e) {
    if (!this.data.rec.active || this.data.rec.phase !== 'recording') return
    const touch = e.touches && e.touches[0]
    if (!touch) return
    const up = this.recStartY - touch.clientY
    let action = 'send'
    if (up > SLIDE_UP_DISTANCE) {
      action = touch.clientX >= (this.recWinMidX || 187.5) + 16 ? 'edit' : 'cancel'
    }
    if (action !== this.data.rec.action) {
      this.setData({ 'rec.action': action })
      if (action !== 'send') this.vibrate('medium')
    }
  },

  onVoiceEnd() {
    this.recReleased = true
    if (!this.data.rec.active || this.data.rec.phase !== 'recording' || this.recStopping) return
    const action = this.data.rec.action || 'send'
    if (action === 'cancel') {
      this.cancelRecording()
      return
    }
    const heldMs = Date.now() - (this.recTouchAt || 0)
    if (heldMs < MIN_RECORD_MS) {
      this.cancelRecording()
      wx.showToast({ title: '说话时间太短', icon: 'none' })
      return
    }
    this.recFinalAction = action
    this.finishRecordingWithTail(TAIL_HOLD_MS, action)
  },

  finishRecordingWithTail(delayMs, action) {
    if (this.recStopping) return
    this.recStopping = true
    this.recCancelled = false
    clearInterval(this.recTimer)
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    this.setData({ 'rec.phase': 'recognizing', 'rec.action': action || 'send' })
    this.recTailTimer = setTimeout(() => {
      this.recStopWanted = true
      if (this.recStartedAt) {
        try { this.recorder().stop() } catch (e) { this.endRecording() }
      }
      this.recSafetyTimer = setTimeout(() => {
        if (this.data.rec.active && this.data.rec.phase === 'recognizing' && !this.recUploading) {
          this.endRecording()
        }
      }, 2500)
    }, delayMs)
  },

  cancelRecording() {
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    clearInterval(this.recTimer)
    const wasStarted = !!this.recStartedAt
    this.endRecording()
    this.recCancelled = true
    if (wasStarted) {
      try { this.recorder().stop() } catch (e) { /* 已停 */ }
    } else {
      this.recStopWanted = true
    }
  },

  onRecordStop(res) {
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    clearInterval(this.recTimer)
    if (this.recCancelled) {
      this.endRecording()
      return
    }
    const action = this.recFinalAction || (this.data.rec && this.data.rec.action) || 'send'
    if (action === 'cancel') {
      this.endRecording()
      return
    }
    const duration = (res && res.duration) || (this.recStartedAt ? Date.now() - this.recStartedAt : 0)
    if (duration < MIN_RECORD_MS || !res || !res.tempFilePath) {
      this.endRecording()
      wx.showToast({ title: '说话时间太短', icon: 'none' })
      return
    }
    this.recUploading = true
    if (this.data.rec.phase !== 'recognizing') {
      this.setData({ 'rec.phase': 'recognizing', 'rec.action': action })
    }
    upload('/api/voice', res.tempFilePath).then((body) => {
      this.recUploading = false
      const said = ((body && body.text) || '').trim()
      this.endRecording()
      if (!said) {
        wx.showToast({ title: '没听清，再说一次？', icon: 'none' })
        return
      }
      const fullText = this.data.input ? this.data.input + said : said
      // 默认松手直发（仿微信）；仅当右滑到「文」或存在未就绪附件时落回输入框编辑
      const hasBusyAtt = this.data.pending.some((p) => p.status !== 'done')
      if (action === 'edit' || hasBusyAtt || this.data.streaming) {
        this.setData({ input: fullText, hasInput: true, voiceMode: false, inputFocus: false }, () => this.syncComposer())
        if (hasBusyAtt) wx.showToast({ title: '附件还在处理，已转为文字', icon: 'none' })
        return
      }
      const atts = this.data.pending.filter((p) => p.status === 'done').map((p) => ({
        id: p.id,
        kind: p.kind,
        name: p.name,
        sizeText: p.sizeText,
        url: p.kind === 'image' ? p.path : (p.url || '')
      }))
      if (atts.length) this.setData({ pending: [] })
      this.startStream(fullText, atts)
    }).catch((err) => {
      this.recUploading = false
      this.endRecording()
      wx.showToast({ title: err.message || '没识别出来', icon: 'none' })
    })
  },

  endRecording() {
    clearTimeout(this.recTailTimer)
    clearTimeout(this.recSafetyTimer)
    clearInterval(this.recTimer)
    this.recStartedAt = 0
    this.recStopping = false
    this.recStopWanted = false
    this.recUploading = false
    if (this.data.rec.active || this.data.rec.phase) {
      this.setData({ rec: { active: false, phase: '', seconds: 0, action: 'send' } })
    }
  },

  // ---------- 确认卡片：先问再做 ----------

  locateProposal(id) {
    const messages = this.data.messages
    for (let mi = 0; mi < messages.length; mi++) {
      const acts = messages[mi].actions || []
      for (let ai = 0; ai < acts.length; ai++) {
        const a = acts[ai]
        if (a && a.kind === 'proposal' && a.id === id && !a.hidden) return { msg: mi, act: ai }
      }
    }
    return null
  },

  proposalAt(msg, act) {
    const m = this.data.messages[msg]
    const a = m && m.actions && m.actions[act]
    return a && a.kind === 'proposal' ? a : null
  },

  updateProposal(msg, act, proposal) {
    const next = withLook(decorateProposal(proposal, this.proposalAt(msg, act)))
    if (next) this.setData({ ['messages[' + msg + '].actions[' + act + ']']: next })
  },

  onProposalToggle(e) {
    const { msg, act, item } = e.currentTarget.dataset
    const card = this.proposalAt(msg, act)
    if (!card || card.status !== 'pending' || card.busy) return
    const items = card.items.map((it, k) => (k === item ? Object.assign({}, it, { checked: !it.checked }) : it))
    const base = 'messages[' + msg + '].actions[' + act + ']'
    this.setData({ [base + '.items']: items, [base + '.anyChecked']: items.some((it) => it.checked) })
  },

  onProposalReject(e) {
    const { msg, act } = e.currentTarget.dataset
    const card = this.proposalAt(msg, act)
    if (!card || card.status !== 'pending' || card.busy) return
    const cardId = card.id
    this.setData({ ['messages[' + msg + '].actions[' + act + '].busy']: true })
    api.post('/api/proposals/' + cardId + '/reject').then((res) => {
      const loc = this.locateProposal(cardId)
      if (loc) this.updateProposal(loc.msg, loc.act, res && res.proposal)
    }).catch((err) => {
      const loc = this.locateProposal(cardId)
      if (loc) this.setData({ ['messages[' + loc.msg + '].actions[' + loc.act + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onProposalApprove(e) {
    subscribe.askBank(this.data.templateId) // 必须在点击处理的第一步同步调用：办完多半会有提醒要发
    const { msg, act } = e.currentTarget.dataset
    const card = this.proposalAt(msg, act)
    if (!card || card.status !== 'pending' || card.busy) return
    const indexes = card.items.filter((it) => it.checked).map((it) => it.index)
    if (!indexes.length) {
      wx.showToast({ title: '至少勾一项', icon: 'none' })
      return
    }
    const cardId = card.id
    this.setData({ ['messages[' + msg + '].actions[' + act + '].busy']: true })
    api.post('/api/proposals/' + cardId + '/approve', { indexes }).then((res) => {
      const loc = this.locateProposal(cardId)
      if (loc) {
        this.updateProposal(loc.msg, loc.act, res && res.proposal)
        // 办完的结果（设了提醒、记了账……）跟在卡片下面
        const chips = ((res && res.actions) || []).map(actionChip).filter((c) => c && c.kind !== 'proposal')
        chips.forEach((c) => { if (c.goalSync) this.syncGoalCards(c.goalSync) })
        if (chips.length) {
          const actions = this.data.messages[loc.msg].actions.slice()
          actions.splice(loc.act + 1, 0, ...chips)
          this.setData({ ['messages[' + loc.msg + '].actions']: actions })
        }
      }
      this.loadNext()
    }).catch((err) => {
      const loc = this.locateProposal(cardId)
      if (loc) this.setData({ ['messages[' + loc.msg + '].actions[' + loc.act + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 聊天里的提醒卡片 ----------

  onCardConfirm(e) {
    const i = e.currentTarget.dataset.index
    subscribe.askBank(this.data.templateId) // 必须在点击处理的第一步同步调用
    const m = this.data.messages[i]
    if (!m || !m.occ || m.occ.busy) return
    const prev = m.occ
    const optimistic = decorateOccurrence(Object.assign({}, prev, { status: 'confirmed' }))
    optimistic.busy = true
    this.setData({ ['messages[' + i + '].occ']: optimistic })
    api.post('/api/occurrences/' + prev.id + '/confirm').then((occ) => {
      this.setData({ ['messages[' + i + '].occ']: decorateOccurrence(occ) })
      this.loadNext()
    }).catch((err) => {
      this.setData({ ['messages[' + i + '].occ']: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onCardSnooze(e) {
    const i = e.currentTarget.dataset.index
    subscribe.askBank(this.data.templateId) // 稍后还要再发一次，顺便攒额度
    const m = this.data.messages[i]
    if (!m || !m.occ || m.occ.busy) return
    const prev = m.occ
    this.setData({ ['messages[' + i + '].occ.busy']: true })
    api.post('/api/occurrences/' + prev.id + '/snooze', { minutes: 10 }).then((occ) => {
      this.setData({ ['messages[' + i + '].occ']: decorateOccurrence(occ) })
      wx.showToast({ title: '10 分钟后再提醒你', icon: 'none' })
      this.loadNext()
    }).catch((err) => {
      this.setData({ ['messages[' + i + '].occ']: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openOccurrence(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/occurrence/index?id=' + id })
  }
})
