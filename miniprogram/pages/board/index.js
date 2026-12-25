const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const cal = require('../../utils/calendar')
const subscribe = require('../../utils/subscribe')
const {
  decorateOccurrence, decorateReminder, decorateWatch, decorateTask, decorateProposal, decorateGoal, groupByDay,
  formatMoney, daysLeftText
} = require('../../utils/format')
const { skyOf } = require('../../utils/tones')
const { identity } = require('../../utils/avatar')
const { todayText, offsetOf, toEpoch } = require('../../utils/time')
const { updateBoardBadge } = require('../../utils/badge')
const { decorateIdea, acceptIdea, dismissIdea } = require('../../utils/ideas')
const werun = require('../../utils/werun')
const retime = require('../../utils/retime')
const member = require('../../utils/member')

const LATER_SHOWN = 6 // 「接下来」直接摊开的条数，再多才折起「还有 N 条」

const STEPS_INVITE_KEY = 'werunInviteHiddenUntil'
const { burst } = require('../../utils/confetti')

const TASK_POLL_MS = 10000
const TASK_RECENT_MS = 24 * 3600 * 1000
const USAGE_HOT = 0.8
const GOALS_SHOWN = 3

// 后台任务：排队中、进行中的都显示；办完和没办成的只留 24 小时内的
function visibleTasks(items, prevList) {
  const prev = {}
  ;(prevList || []).forEach((t) => { prev[t.id] = t })
  const now = Date.now()
  return (items || []).filter((t) => {
    if (t.status === 'queued' || t.status === 'running') return true
    if (t.status !== 'done' && t.status !== 'failed') return false
    const at = toEpoch(t.finished_at || t.created_at)
    return !at || now - at < TASK_RECENT_MS
  }).map((t) => decorateTask(t, prev[t.id]))
}

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

function openProposals(proposals) {
  return proposals.filter((p) => p.status === 'pending')
}

// 页头那句话：先说要你点头的，再说要你确认的，再说后台在办的
function summarize(proposals, pending, tasks) {
  const ask = openProposals(proposals).length
  if (ask) return '有 ' + ask + ' 件事等你点头'
  if (pending.length) return '有 ' + pending.length + ' 件事等你确认'
  const live = tasks.filter((t) => t.live).length
  if (live) return '后台在办 ' + live + ' 件事'
  return '今天都安排好了'
}

// 自定义导航：天色从状态栏下面就开始，内容从右上角胶囊按钮下面开始
function menuRect() {
  let menu = null
  try { menu = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null } catch (e) { /* 用默认值 */ }
  return menu && menu.bottom ? menu : { top: 48, bottom: 80, height: 32 }
}

function navTop() {
  return menuRect().bottom + 12
}

// 天气一行：14° · 上海 多云 · 9°/16°
function decorateWeather(w) {
  if (!w || w.temp === null || w.temp === undefined) return null
  const r = (n) => Math.round(Number(n))
  const range = w.low !== null && w.low !== undefined && w.high !== null && w.high !== undefined ? r(w.low) + '°/' + r(w.high) + '°' : ''
  return {
    temp: r(w.temp) + '°',
    text: [w.city, w.text].filter(Boolean).join(' '),
    range,
    rain: w.rain_chance >= 50 ? '可能下雨' : ''
  }
}

// 距离现在多久：还有 35 分钟 / 还有 2 小时 10 分
function untilText(ms) {
  if (ms <= 60000) return '马上就到'
  const m = Math.round(ms / 60000)
  if (m < 60) return '还有 ' + m + ' 分钟'
  const h = Math.floor(m / 60)
  const mm = m % 60
  return '还有 ' + h + ' 小时' + (mm ? ' ' + mm + ' 分' : '')
}

// 「下一件事」主角卡：先是最早的待确认，没有就是今天下一个提醒；被它占了的那一条不在下面重复
function heroOf(pending, todayItems) {
  const p = pending[0]
  if (p) {
    return {
      kind: 'pending',
      id: p.id,
      label: p.status === 'pending' ? '稍后再提醒' : '等你确认',
      clock: p.clockText,
      sub: p.status === 'pending' ? '到点再叫你' : (p.nagText || '到点了'),
      title: p.title,
      note: p.note || '',
      canSnooze: p.status === 'sent'
    }
  }
  const r = todayItems[0]
  if (r) {
    return {
      kind: 'next',
      id: r.id,
      reminderKind: r.kind,
      label: '下一件事',
      clock: r.clockText,
      sub: untilText(toEpoch(r.next_fire_at || r.at) - Date.now()),
      title: r.title,
      note: r.metaText || '',
      canSnooze: false
    }
  }
  return null
}

// 时间轴上的圆点：跟进用天蓝，习惯用青绿，其余提醒用柿子橙
const DOT_TONE = { followup: 'tone-sky', habit: 'tone-sage', watch: 'tone-lilac' }

// 早报入口：快拍那样的一圈；看过了圈变灰
function decorateBrief(b) {
  if (!b || !(b.slides || []).length) return null
  return { read: !!b.read, intro: b.intro || '今天的事都在这里', count: b.slides.length }
}

// 回顾小组件：本周花费和上周比、提醒按时完成率、它替你做了多少件事
function decorateWeek(ins) {
  if (!ins) return null
  const sp = ins.spending || {}
  const total = Number(sp.total) || 0
  const prev = Number(sp.prev_total) || 0
  let delta = ''
  if (prev > 0) {
    const d = Math.round((total - prev) * 100 / prev)
    delta = d === 0 ? '和上周差不多' : '比上周' + (d < 0 ? '少 ' : '多 ') + Math.abs(d) + '%'
  }
  const rate = ins.reminders && ins.reminders.on_time_rate
  return {
    spent: '¥' + formatMoney(Math.round(total)).replace(/\.00$/, ''),
    delta,
    down: prev > 0 && total < prev,
    rate: typeof rate === 'number' ? rate : null,
    agent: (ins.agent && ins.agent.total) || 0
  }
}

function usageLine(usage) {
  if (!usage || !usage.limit) return { usageText: '', usageHot: false }
  const calls = usage.calls || 0
  return { usageText: '今天用了 ' + calls + '/' + usage.limit + ' 次', usageHot: calls / usage.limit > USAGE_HOT }
}


// 今天要做：服务端已经按用户自己的分组（工作 / 科研 / 实习）排好；之前排了日子还没做的带「已过 N 天」
function decorateTodo(groups) {
  return (groups || []).map((g) => ({
    name: g.name,
    items: (g.items || []).map((it) => ({
      id: it.id,
      content: it.content,
      done: !!it.done,
      late: it.due_text && it.due_text.indexOf('已过') === 0 ? it.due_text : ''
    }))
  })).filter((g) => g.items.length)
}

// 一周日期条：今天起连续 7 天（即使接口无排期也补齐），星期单字 + 两位日期，像日历条一样整齐
const WEEK_CN = ['日', '一', '二', '三', '四', '五', '六']
function pad2(n) { return n < 10 ? '0' + n : String(n) }
function fallbackWeek() {
  const out = []
  const now = new Date()
  for (let i = 0; i < 7; i++) {
    const dt = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i)
    out.push({ day: dt.getFullYear() + '-' + pad2(dt.getMonth() + 1) + '-' + pad2(dt.getDate()), count: 0 })
  }
  return out
}
function reminderDayOf(r) {
  const iso = (r && (r.next_fire_at || r.at)) || ''
  return iso.length >= 10 ? iso.slice(0, 10) : ''
}
function decorateDays(days, picked, upcoming) {
  const list = (days && days.length) ? days : fallbackWeek()
  const remByDay = {}
  ;(upcoming || []).forEach((r) => {
    const dk = reminderDayOf(r)
    if (dk) remByDay[dk] = (remByDay[dk] || 0) + 1
  })
  const sel = picked && list.some((d) => d.day === picked) ? picked : (list[0] && list[0].day)
  return list.slice(0, 7).map((d, i) => {
    const parts = d.day.split('-')
    const dt = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]))
    const wd = WEEK_CN[dt.getDay()]
    return {
      day: d.day,
      name: wd,
      fullName: i === 0 ? '今天' : (i === 1 ? '明天' : '周' + wd),
      num: pad2(Number(parts[2])),
      count: (d.count || 0) + (remByDay[d.day] || 0),
      on: d.day === sel
    }
  })
}
function remindersForDay(upcoming, day) {
  if (!day) return []
  return (upcoming || [])
    .filter((r) => reminderDayOf(r) === day)
    .map((r) => Object.assign({}, r, { dotTone: DOT_TONE[r.kind] || 'tone-persimmon' }))
}

function todoLeftOf(todo) {
  return todo.reduce((n, g) => n + g.items.filter((it) => !it.done).length, 0)
}

Page({
  data: {
    retimeRange: retime.range().range,
    loading: true,
    loaded: false,
    error: '',
    todayText: todayText(),
    summary: '',
    needsYou: false,
    proposals: [],
    pending: [],
    tasks: [],
    watches: [],
    upcoming: [],
    todayItems: [],
    laterGroups: [],
    laterTop: [],
    laterHidden: 0,
    laterCount: 0,
    laterRisk: 0, // 「之后」收起时也要让人看见有几条可能收不到
    recent: [],
    goals: [],
    todo: [],
    todoLeft: 0,
    week: decorateDays([], '', []),
    weekAny: false,
    onToday: true,
    todoDay: '',
    todoDayText: '今天',
    todoLoading: false,
    pickedReminders: [],
    showLater: false,
    showRecent: false,
    showMoreBoard: false,
    moreBoardSummary: '',
    busyId: null,
    usageText: '',
    usageHot: false,
    avatar: '/assets/avatars/shiba.png',
    avatarHappy: '/assets/avatars/shiba-happy.png',
    // 第三版：天色、问候、天气、主角卡、小组件
    navTop: 88,
    barOn: false,
    barHeight: 88,
    barTitleTop: 48,
    barTitleHeight: 32,
    sky: 'sky-day',
    hello: '你好',
    weather: null,
    hero: null,
    pendingRest: [],
    todayRest: [],
    wDate: null,
    wMoney: null,
    wGoal: null,
    halfCount: 0,
    // 第十批：早报入口、它想到的、回顾小组件、记事柴完成时跳一下撒彩屑
    brief: null,
    ideas: [],
    ideasBusy: false,
    wWeek: null,
    // 第十二批：微信运动（开了显示步数块，没开显示一个邀请块）
    wSteps: null,
    stepsInvite: false,
    memberBanner: null,
    lowCreditsBanner: false,
    creditsCount: 0,
    celebrate: false,
    confetti: []
  },

  onLoad() {
    const m = menuRect()
    // 滚动后出现的顶栏：高度到胶囊按钮下沿，标题和胶囊垂直对齐
    this.setData({ navTop: navTop(), barHeight: m.bottom + 8, barTitleTop: m.top, barTitleHeight: m.height })
  },

  // 内容滚到天色区下面后，顶上铺一条纸色顶栏，免得和状态栏的时间、电量叠在一起
  onPageScroll(e) {
    const on = e.scrollTop > 72
    if (on !== this.data.barOn) this.setData({ barOn: on })
  },

  onShow() {
    tabbar.select(this, 1)
    const app = getApp()
    if (app.needsConsent()) {
      this.setData({ loading: false, error: '' })
      app.openConsent()
      return
    }
    app.guardOnboarding()
    subscribe.refresh()
    this.visible = true
    // 这次打开页面期间点过的确认卡片留着看结果，下次进来再收掉
    this.decided = {}
    const sky = skyOf(new Date())
    this.setData(Object.assign(identity(), { sky: sky.sky, hello: sky.hello }))
    this.load()
    this.loadWidgets()
    this.loadSteps()
    this.syncMemberBanner()
    this.syncCreditsBanner()
  },

  onHide() {
    this.visible = false
    this.stopPoll()
  },

  onUnload() {
    this.visible = false
    this.stopPoll()
    clearTimeout(this.cheerTimer)
  },

  onPullDownRefresh() {
    Promise.all([this.load(), this.loadWidgets(), this.loadSteps()]).then(() => wx.stopPullDownRefresh())
  },

  // 微信运动：先显示服务端已有的步数，再同步一次最新的（30 分钟内同步过就不再同步）
  loadSteps() {
    return getApp().ensureLogin().then(() => {
      if (!werun.enabled()) {
        const until = Number(wx.getStorageSync(STEPS_INVITE_KEY)) || 0
        this.setData({ wSteps: null, stepsInvite: Date.now() > until })
        return null
      }
      return api.get('/api/steps').catch(() => null).then((st) => {
        const w = werun.decorateSteps(st)
        if (w || !this.data.wSteps) this.setData({ wSteps: w, stepsInvite: false })
        return werun.sync()
      }).then((st) => {
        if (st) this.setData({ wSteps: werun.decorateSteps(st) })
      })
    }).catch(() => {})
  },

  onEnableWerun() {
    if (this.werunBusy) return
    this.werunBusy = true
    wx.showLoading({ title: '正在接上' })
    werun.enable().then((st) => {
      wx.hideLoading()
      this.setData({ wSteps: werun.decorateSteps(st), stepsInvite: false })
      wx.showToast({ title: '接上了', icon: 'success' })
    }).catch((err) => {
      wx.hideLoading()
      wx.showToast({ title: (err && err.message) || '没接上，稍后再试', icon: 'none' })
    }).then(() => { this.werunBusy = false })
  },

  // 邀请块点「先不用」：30 天内不再出现（「我的」页里随时能打开）
  onHideStepsInvite() {
    wx.setStorageSync(STEPS_INVITE_KEY, Date.now() + 30 * 24 * 3600 * 1000)
    this.setData({ stepsInvite: false })
  },

  syncMemberBanner() {
    getApp().ensureLogin().then((g) => {
      this.setData({ memberBanner: member.expiryBanner(g.user, g.config) })
    }).catch(() => {})
  },

  openMember() {
    member.open()
  },

  onDismissMemberBanner() {
    const b = this.data.memberBanner
    if (b && b.until) member.dismissExpiryBanner(b.until)
    this.setData({ memberBanner: null })
  },

  syncCreditsBanner(liveCredits) {
    const g = getApp().globalData
    const credits = typeof liveCredits === 'number'
      ? liveCredits
      : (g.user && typeof g.user.credits === 'number' ? g.user.credits : null)
    const hasReminders = !!(this.data.hero || (this.data.pending || []).length || (this.data.upcoming || []).length)
    const show = !this.creditsDismissed && !!templateId() && typeof credits === 'number' && credits < 2 && hasReminders
    const nextCount = typeof credits === 'number' ? credits : this.data.creditsCount
    if (show !== this.data.lowCreditsBanner || nextCount !== this.data.creditsCount) {
      this.setData({ lowCreditsBanner: show, creditsCount: nextCount })
    }
  },

  onQuickAddCredit() {
    const tmpl = templateId()
    if (!tmpl) {
      wx.showToast({ title: '提醒模板还没配置', icon: 'none' })
      return
    }
    subscribe.askBank(tmpl).then((r) => {
      if (r.accepted) {
        const next = typeof r.credits === 'number' ? r.credits : (this.data.creditsCount + 1)
        this.syncCreditsBanner(next)
        this.load()
        wx.showToast({ title: '多存了一次通知额度', icon: 'none' })
      } else {
        wx.showToast({ title: '没允许通知：也可以在服务号发句话保活', icon: 'none' })
      }
    })
  },

  onDismissCreditsBanner() {
    this.creditsDismissed = true
    this.setData({ lowCreditsBanner: false })
  },

  // 小组件：快到的日子、这个月的钱。和看板分开取，轮询后台任务时不重复取
  loadWidgets() {
    this.loadExtras()
    return Promise.all([
      api.get('/api/library').catch(() => null),
      api.get('/api/money').catch(() => null)
    ]).then(([lib, money]) => {
      const d = lib && (lib.upcoming_dates || [])[0]
      const wDate = d ? {
        personId: d.person_id,
        figure: d.days_left === 0 ? '今天' : String(d.days_left),
        unit: d.days_left === 0 ? '' : '天',
        who: d.name + ' · ' + d.label,
        when: (d.next_text || '') + (d.lunar ? ' · 农历' : ''),
        leftText: daysLeftText(d.days_left)
      } : null
      const total = money && (money.budgets || []).find((b) => b.category === '总')
      const spent = money ? Number(money.total_spent) || 0 : Number(lib && lib.counts && lib.counts.expenses_month) || 0
      let wMoney = null
      if (spent || total) {
        const pct = total && total.amount ? Math.round(spent * 100 / total.amount) : 0
        wMoney = {
          figure: '¥' + formatMoney(Math.round(spent)).replace(/\.00$/, ''),
          meta: total ? '预算 ¥' + formatMoney(total.amount).replace(/\.00$/, '') + ' · 用了 ' + pct + '%' : '还没设预算',
          pct: Math.min(100, pct),
          over: !!total && spent > total.amount,
          hasBudget: !!total
        }
      }
      this.setData({ wDate, wMoney, halfCount: (wDate ? 1 : 0) + (wMoney ? 1 : 0) })
    })
  },

  // 第十批：早报、它想到的、本周回顾。各自取，取不到就不显示，不影响主列表
  loadExtras() {
    return Promise.all([
      api.get('/api/briefing/today').catch(() => null),
      api.get('/api/ideas').catch(() => null),
      api.get('/api/insights', { range: 'week' }).catch(() => null)
    ]).then(([b, ideas, ins]) => {
      this.setData({
        brief: decorateBrief(b && b.briefing),
        ideas: ((ideas && ideas.items) || []).slice(0, 5).map(decorateIdea),
        wWeek: decorateWeek(ins)
      })
    })
  },

  openBriefing() {
    wx.navigateTo({ url: '/pages/briefing/index' })
  },

  openCalendar() {
    wx.navigateTo({ url: '/pages/calendar/index' })
  },

  openGoals() {
    wx.navigateTo({ url: '/pages/records/index?tab=goals' })
  },

  toggleMoreBoard() {
    this.setData({ showMoreBoard: !this.data.showMoreBoard })
  },

  openInsights() {
    wx.navigateTo({ url: '/pages/insights/index?range=week' })
  },

  ideaIndex(id) {
    return this.data.ideas.findIndex((x) => x.id === id)
  },

  onIdeaAccept(e) {
    const i = this.ideaIndex(e.currentTarget.dataset.id)
    const idea = this.data.ideas[i]
    if (!idea || idea.busy) return
    this.setData({ ['ideas[' + i + '].busy']: true })
    acceptIdea(idea).then(() => {
      this.setData({ ideas: this.data.ideas.filter((x) => x.id !== idea.id) })
      this.load() // 放到后台的任务出现在「后台在办」
    }).catch((err) => {
      const j = this.ideaIndex(idea.id)
      if (j >= 0) this.setData({ ['ideas[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onIdeaDismiss(e) {
    const id = e.currentTarget.dataset.id
    const idea = this.data.ideas.find((x) => x.id === id)
    if (!idea) return
    dismissIdea(idea)
    this.setData({ ideas: this.data.ideas.filter((x) => x.id !== id) })
  },

  onIdeasRefresh() {
    if (this.data.ideasBusy) return
    this.setData({ ideasBusy: true })
    api.post('/api/ideas/refresh').then((res) => {
      this.setData({ ideas: ((res && res.items) || []).slice(0, 5).map(decorateIdea), ideasBusy: false })
    }).catch((err) => {
      this.setData({ ideasBusy: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 一周日期条：点一天看那天要做的
  onPickDay(e) {
    const day = e.currentTarget.dataset.day
    const first = this.data.week[0] && this.data.week[0].day
    if (!day || (day === this.data.todoDay && this.data.todoDay)) return
    if (!this.data.todoDay && day === first) return
    const week = this.data.week.map((d) => Object.assign({}, d, { on: d.day === day }))
    const picked = week.find((d) => d.on)
    this.setData({
      week,
      onToday: day === first,
      todoDay: day,
      todoDayText: picked ? (picked.fullName || picked.name) : '',
      pickedReminders: day === first ? [] : remindersForDay(this.data.upcoming, day)
    })
    this.loadTodoDay(day)
  },

  loadTodoDay(day) {
    this.setData({ todoLoading: true })
    api.get('/api/lists/day?day=' + day).then((res) => {
      if (res.day !== this.data.todoDay && this.data.todoDay) return // 等结果时又点了别的日子
      const todo = decorateTodo(res.groups)
      this.setData({ todo, todoLeft: todoLeftOf(todo), todoLoading: false })
    }).catch((err) => {
      this.setData({ todoLoading: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 从一件待办开始专注
  onTodoFocus(e) {
    const it = this.data.todo[e.currentTarget.dataset.gi].items[e.currentTarget.dataset.ii]
    if (!it) return
    wx.navigateTo({ url: '/pages/focus/index?item_id=' + it.id + '&title=' + encodeURIComponent(it.content) })
  },

  // 今天要做：点圆圈勾掉或取消，先改界面，失败再改回来
  onTodoToggle(e) {
    const gi = e.currentTarget.dataset.gi
    const ii = e.currentTarget.dataset.ii
    const prev = this.data.todo
    const g = prev[gi]
    const item = g && g.items[ii]
    if (!item) return
    const done = !item.done
    const todo = prev.map((x, i) => i !== gi ? x : Object.assign({}, x, {
      items: x.items.map((it, j) => j !== ii ? it : Object.assign({}, it, { done }))
    }))
    this.setData({ todo, todoLeft: todoLeftOf(todo) })
    if (done) this.cheer()
    api.patch('/api/lists/items/' + item.id, { done }).catch((err) => {
      this.setData({ todo: prev, todoLeft: todoLeftOf(prev) })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 完成一件事：记事柴跳一下，旁边撒一小把彩屑（1 秒内结束，不挡操作）
  cheer() {
    clearTimeout(this.cheerTimer)
    this.setData({ celebrate: true, confetti: burst(14) })
    this.cheerTimer = setTimeout(() => this.setData({ celebrate: false, confetti: [] }), 1100)
  },

  // 第一次显示整页加载；之后静默刷新，不清空已有内容
  load() {
    if (!this.data.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/board').then((res) => {
      const prevCards = {}
      this.data.proposals.forEach((p) => { prevCards[p.id] = p })
      const proposals = (res.proposals || []).filter((p) => !this.decided[p.id])
        .map((p) => {
          const card = decorateProposal(p, prevCards[p.id])
          if (prevCards[p.id] && prevCards[p.id].busy) card.busy = true // 轮询刷新时，点了还没回来的别又能点
          return card
        })
      Object.keys(this.decided || {}).forEach((id) => proposals.push(this.decided[id]))
      const sample = (res.upcoming && res.upcoming[0] && res.upcoming[0].next_fire_at) ||
        (res.pending && res.pending[0] && res.pending[0].scheduled_at)
      this.applyLists({
        proposals,
        pending: (res.pending || []).map(decorateOccurrence),
        upcoming: (res.upcoming || []).map((r) => Object.assign(decorateReminder(r), retime.fields(r))),
        recent: (res.recent || []).map(decorateOccurrence),
        tasks: visibleTasks(res.tasks, this.data.tasks)
      })
      const goals = (res.goals || []).slice(0, GOALS_SHOWN).map(decorateGoal)
      this._todoWeek = res.todo_week || []
      // 选过的日子已经不在这一周里（比如跨过了午夜），回到今天
      if (this.data.todoDay && !(res.todo_week || []).some((d) => d.day === this.data.todoDay)) {
        this.setData({ todoDay: '', todoDayText: '今天' })
      }
      const week = decorateDays(res.todo_week, this.data.todoDay, this.data.upcoming)
      // 看的是别的日子时，那天的单子另取，这里只更新日期条
      const onToday = !this.data.todoDay || this.data.todoDay === (week[0] && week[0].day)
      const todo = onToday ? decorateTodo(res.todo) : this.data.todo
      if (!onToday) this.loadTodoDay(this.data.todoDay)
      const watches = (res.watches || []).map(decorateWatch)
      const moreTotal = (this.data.laterCount || 0) + (this.data.tasks || []).length + watches.length + (this.data.recent || []).length
      const extraBits = []
      if (this.data.laterCount) extraBits.push(this.data.laterCount + ' 后续')
      const busyN = (this.data.tasks || []).length + watches.length
      if (busyN) extraBits.push(busyN + ' 在办')
      this.setData(Object.assign({
        week,
        onToday,
        pickedReminders: onToday ? [] : remindersForDay(this.data.upcoming, this.data.todoDay),
        weekAny: week.some((d) => d.count),
        watches,
        moreBoardSummary: extraBits.length ? extraBits.join(' · ') : (moreTotal ? moreTotal + ' 项' : ''),
        goals,
        todo,
        todoLeft: todoLeftOf(todo),
        wGoal: goals[0] || null,
        weather: decorateWeather(res.weather),
        loading: false,
        loaded: true,
        error: '',
        todayText: todayText(sample ? offsetOf(sample) : null)
      }, usageLine(res.usage)))
      if (typeof res.credits === 'number') getApp().setCredits(res.credits)
      this.syncCreditsBanner(res.credits)
      this.syncPoll()
    }).catch((err) => {
      if (this.data.loaded) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
      this.syncPoll()
    })
  },

  // 只传要改的那几样；页头、今天/之后的拆分、角标跟着重算
  applyLists(patch) {
    const next = Object.assign({
      proposals: this.data.proposals,
      pending: this.data.pending,
      upcoming: this.data.upcoming,
      recent: this.data.recent,
      tasks: this.data.tasks
    }, patch)
    const later = next.upcoming.filter((r) => !r.today)
    const asks = openProposals(next.proposals).length
    const todayItems = next.upcoming.filter((r) => r.today).map((r) => Object.assign({}, r, { dotTone: DOT_TONE[r.kind] || 'tone-persimmon' }))
    const hero = heroOf(next.pending, todayItems)
    const extra = {}
    if (!this.data.onToday && this.data.todoDay) {
      extra.pickedReminders = remindersForDay(next.upcoming, this.data.todoDay)
    }
    if (this._todoWeek) {
      const week = decorateDays(this._todoWeek, this.data.todoDay, next.upcoming)
      extra.week = week
      extra.weekAny = week.some((d) => d.count)
    }
    this.setData(Object.assign(next, extra, {
      todayItems,
      hero,
      pendingRest: hero && hero.kind === 'pending' ? next.pending.slice(1) : next.pending,
      todayRest: hero && hero.kind === 'next' ? todayItems.slice(1) : todayItems,
      laterGroups: groupByDay(later),
      // 摊开前 6 条；可能收不到的不管排在第几都摊开，不能藏在「还有 N 条」里
      laterTop: groupByDay(later.filter((r, i) => i < LATER_SHOWN || r.delivery === 'none')),
      laterHidden: later.filter((r, i) => i >= LATER_SHOWN && r.delivery !== 'none').length,
      laterCount: later.length,
      laterRisk: later.filter((r) => r.delivery === 'none').length,
      summary: summarize(next.proposals, next.pending, next.tasks),
      needsYou: !!(asks || next.pending.length)
    }))
    updateBoardBadge(asks + next.pending.length)
  },

  // ---------- 后台任务：有排队或进行中的、页面在前台时，每 10 秒刷一次 ----------

  syncPoll() {
    const live = this.data.tasks.some((t) => t.live)
    if (live && this.visible) {
      if (!this.pollTimer) this.pollTimer = setInterval(() => this.load(), TASK_POLL_MS)
    } else {
      this.stopPoll()
    }
  },

  stopPoll() {
    if (this.pollTimer) clearInterval(this.pollTimer)
    this.pollTimer = null
  },

  // 后台在办的卡片：点开看办事过程
  onOpenTask(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/task/index?id=' + id })
  },

  onExpandTask(e) {
    const id = e.currentTarget.dataset.id
    const i = this.data.tasks.findIndex((t) => t.id === id)
    if (i >= 0) this.setData({ ['tasks[' + i + '].expanded']: !this.data.tasks[i].expanded })
  },

  onCancelTask(e) {
    const id = e.currentTarget.dataset.id
    const i = this.data.tasks.findIndex((t) => t.id === id)
    if (i < 0 || this.data.tasks[i].busy) return
    this.setData({ ['tasks[' + i + '].busy']: true })
    api.del('/api/tasks/' + id).then(() => {
      this.applyLists({ tasks: this.data.tasks.filter((t) => t.id !== id) })
      this.syncPoll()
      wx.showToast({ title: '已取消', icon: 'none' })
    }).catch((err) => {
      const j = this.data.tasks.findIndex((t) => t.id === id)
      if (j >= 0) this.setData({ ['tasks[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 确认卡片：和聊天里同一套 ----------

  proposalIndex(id) {
    return this.data.proposals.findIndex((p) => p.id === id)
  },

  // 卡片换成服务器返回的新状态，并记下来，刷新时不被收掉
  replaceProposal(i, proposal) {
    const next = decorateProposal(proposal, this.data.proposals[i])
    if (!next) return
    if (next.status !== 'pending') this.decided[next.id] = next
    const list = this.data.proposals.slice()
    list[i] = next
    this.applyLists({ proposals: list })
  },

  onProposalToggle(e) {
    const i = this.proposalIndex(e.currentTarget.dataset.id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    const item = e.currentTarget.dataset.item
    const items = card.items.map((it, k) => (k === item ? Object.assign({}, it, { checked: !it.checked }) : it))
    const base = 'proposals[' + i + ']'
    this.setData({ [base + '.items']: items, [base + '.anyChecked']: items.some((it) => it.checked) })
  },

  onProposalReject(e) {
    const id = e.currentTarget.dataset.id
    const i = this.proposalIndex(id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    this.setData({ ['proposals[' + i + '].busy']: true })
    api.post('/api/proposals/' + id + '/reject').then((res) => {
      this.replaceProposal(this.proposalIndex(id), res && res.proposal)
    }).catch((err) => {
      const j = this.proposalIndex(id)
      if (j >= 0) this.setData({ ['proposals[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onProposalApprove(e) {
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用：办完多半会有提醒要发
    const id = e.currentTarget.dataset.id
    const i = this.proposalIndex(id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    const indexes = card.items.filter((it) => it.checked).map((it) => it.index)
    if (!indexes.length) {
      wx.showToast({ title: '至少勾一项', icon: 'none' })
      return
    }
    this.setData({ ['proposals[' + i + '].busy']: true })
    api.post('/api/proposals/' + id + '/approve', { indexes }).then((res) => {
      this.replaceProposal(this.proposalIndex(id), res && res.proposal)
      this.load() // 新设的提醒、记下的事出现在下面
    }).catch((err) => {
      const j = this.proposalIndex(id)
      if (j >= 0) this.setData({ ['proposals[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 其他 ----------

  onRetry() {
    if (getApp().needsConsent()) {
      getApp().openConsent()
      return
    }
    this.load()
  },

  toggleLater() {
    this.setData({ showLater: !this.data.showLater })
  },

  toggleRecent() {
    this.setData({ showRecent: !this.data.showRecent })
  },

  openOccurrence(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/occurrence/index?id=' + id })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  openGoal(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  // 主角卡：待确认的点开详情；今天下一个提醒没有详情页，点了不跳
  onHeroTap() {
    const hero = this.data.hero
    if (hero && hero.kind === 'pending') wx.navigateTo({ url: '/pages/occurrence/index?id=' + hero.id })
  },

  openPerson(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/person/index?id=' + id })
  },

  openMoney() {
    wx.navigateTo({ url: '/pages/money/index' })
  },

  onConfirm(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const prev = { pending: this.data.pending, recent: this.data.recent }
    const item = prev.pending.find((p) => p.id === id)
    if (!item) return
    const optimistic = decorateOccurrence(Object.assign({}, item, { status: 'confirmed' }))
    this.applyLists({ pending: prev.pending.filter((p) => p.id !== id), recent: [optimistic].concat(prev.recent) })
    this.cheer()

    api.post('/api/occurrences/' + id + '/confirm').then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ recent: this.data.recent.map((r) => (r.id === id ? fresh : r)) })
    }).catch((err) => {
      this.applyLists(prev)
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onSnooze(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 稍后还要再发一次，顺便攒额度
    if (this.data.busyId) return
    this.setData({ busyId: id })
    api.post('/api/occurrences/' + id + '/snooze', { minutes: 10 }).then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ busyId: null })
      this.applyLists({ pending: this.data.pending.map((p) => (p.id === id ? fresh : p)) }) // 主角卡跟着变
      wx.showToast({ title: '10 分钟后再提醒你', icon: 'none' })
    }).catch((err) => {
      this.setData({ busyId: null })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 在盯着的：停止
  onWatchMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['停止盯着'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = this.data.watches
        this.setData({ watches: prev.filter((w) => w.id !== id) })
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '不盯了', icon: 'none' })
        }).catch((err) => {
          this.setData({ watches: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  noop() {},

  // 点提醒的时间直接改：一次性的选哪天几点，重复的只改每次几点
  onRowRetime(e) {
    const id = Number(e.currentTarget.dataset.id)
    const r = (this.data.upcoming || []).find((u) => u.id === id)
    if (!r || !r.retime) return
    api.patch('/api/reminders/' + id, retime.body(r.retime, e.detail.value)).then((res) => {
      wx.showToast({ title: '改好了' + (res.next ? '：' + res.next : ''), icon: 'none' })
      this.load()
    }).catch((err) => wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' }))
  },

  // 「可能收不到」：点一下申请一次订阅额度。askBank 必须是点击处理里的第一步同步调用
  onRiskTap() {
    const tid = (getApp().globalData.config || {}).reminder_template_id
    if (!tid) {
      wx.showToast({ title: '提醒模板还没配置', icon: 'none' })
      return
    }
    subscribe.askBank(tid).then((r) => {
      if (r.accepted) this.load()
      else wx.showToast({ title: '没允许通知：到点前在服务号随便发句话，也能收到', icon: 'none' })
    })
  },

  onMore(e) {
    const { id, kind } = e.currentTarget.dataset
    const reminder = (this.data.upcoming || []).find((u) => u.id === id)
    wx.showActionSheet({
      itemList: ['加到手机日历', kind === 'followup' ? '不用来问了' : '删除这个提醒'],
      success: (r) => {
        if (r.tapIndex === 0) {
          cal.addReminder(reminder)
          return
        }
        if (r.tapIndex !== 1) return
        const prev = this.data.upcoming
        this.applyLists({ upcoming: prev.filter((u) => u.id !== id) })
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
        }).catch((err) => {
          this.applyLists({ upcoming: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
