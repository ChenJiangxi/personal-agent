// 早报：像手机上的「快拍」一页页翻。点右边下一页、点左边上一页、按住暂停，每页自动翻。
const api = require('../../utils/api')
const member = require('../../utils/member')
const { weatherView, formatMoney } = require('../../utils/format')
const { skyOf } = require('../../utils/tones')
const { identity } = require('../../utils/avatar')
const { decorateIdea, acceptIdea, dismissIdea } = require('../../utils/ideas')

const SLIDE_MS = 6000
const IDEAS_MS = 10000 // 点子那页要读、要点，多留一会儿
const LEFT_ZONE = 0.3 // 左边 30% 是上一页

// 每种页的底色和小标题（功能色，见 utils/tones.js）
const LOOK = {
  cover: { tone: '', kicker: '' },
  schedule: { tone: 'tone-persimmon', kicker: '今天的安排', clay: '/assets/clay/calendar.png' },
  todo: { tone: 'tone-berry', kicker: '今天要做', clay: '/assets/clay/lists.png' },
  dates: { tone: 'tone-coral', kicker: '快到的日子', clay: '/assets/clay/people.png' },
  money: { tone: 'tone-mint', kicker: '钱', clay: '/assets/clay/money.png' },
  goals: { tone: 'tone-sage', kicker: '今天推进一步', clay: '/assets/clay/goals.png' },
  ideas: { tone: 'tone-amber', kicker: '它想到的', clay: '/assets/clay/spaces.png' },
  topics: { tone: 'tone-sky', kicker: '你关注的', clay: '/assets/clay/web.png' }
}

// 要读、要点的页多留一会儿
const LONG_SLIDES = { ideas: 1, topics: 1 }

function thousands(n) {
  return String(Math.round(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

const KIND_DOT = { followup: 'tone-sky', habit: 'tone-sage', agent: 'tone-lilac' }

function money(n) {
  return formatMoney(Math.round(Number(n) || 0)).replace(/\.00$/, '')
}

function decorateSlide(s) {
  const look = LOOK[s.type] || { tone: '', kicker: s.title || '' }
  const base = Object.assign({}, s, { tone: look.tone, kicker: s.title || look.kicker, clay: look.clay || '' })
  if (s.type === 'cover') {
    base.weather = weatherView(s.weather)
    base.stepsText = typeof s.steps_yesterday === 'number' ? '昨天走了 ' + thousands(s.steps_yesterday) + ' 步' : ''
  } else if (s.type === 'schedule') {
    const items = s.items || []
    base.count = items.length
    base.shown = items.slice(0, 5).map((it) => Object.assign({}, it, { dot: KIND_DOT[it.kind] || 'tone-persimmon' }))
    base.more = Math.max(0, items.length - 5)
  } else if (s.type === 'dates') {
    const items = s.items || []
    const first = items[0] || {}
    base.lead = Object.assign({}, first, {
      figure: first.days_left === 0 ? '今天' : String(first.days_left),
      unit: first.days_left === 0 ? '' : (first.days_left === 1 ? '天后，就是明天' : '天后')
    })
    base.rest = items.slice(1, 4)
  } else if (s.type === 'money') {
    const pct = s.budget ? Math.round((s.month_total || 0) * 100 / s.budget) : 0
    base.total = money(s.month_total)
    base.budgetText = s.budget ? '预算 ¥' + money(s.budget) + ' · 还剩 ¥' + money(Math.max(0, s.budget - (s.month_total || 0))) : '还没设预算'
    base.pct = Math.min(100, pct)
    base.pctText = s.budget ? pct + '%' : ''
    base.over = !!s.budget && (s.month_total || 0) > s.budget
    base.bills = (s.bills_due || []).slice(0, 3).map((b) => ({
      name: b.name,
      amount: money(b.amount),
      when: b.days_left === 0 ? '今天' : b.days_left === 1 ? '明天' : b.days_left + ' 天后',
      soon: b.days_left <= 1,
      auto: !!b.auto_renew
    }))
  } else if (s.type === 'todo') {
    // 按用户自己的分组，最多显示 7 件，多的到「今天」里看
    let left = 7
    let total = 0
    base.groups = (s.groups || []).map((g) => {
      const open = (g.items || []).filter((it) => !it.done)
      total += open.length
      const shown = open.slice(0, Math.max(0, left))
      left -= shown.length
      return { name: g.name, items: shown.map((it) => ({ content: it.content, late: it.due_text && it.due_text.indexOf('已过') === 0 ? it.due_text : '' })) }
    }).filter((g) => g.items.length)
    base.count = total
    base.more = Math.max(0, total - 7)
  } else if (s.type === 'goals') {
    base.shown = (s.items || []).slice(0, 3)
  } else if (s.type === 'ideas') {
    base.shown = (s.items || []).slice(0, 3).map(decorateIdea)
  } else if (s.type === 'topics') {
    const items = s.items || []
    base.shown = items.slice(0, 4)
    base.topicCount = items.reduce((acc, it) => (acc.indexOf(it.topic) < 0 ? acc.concat([it.topic]) : acc), []).length
  }
  return base
}

function menuRect() {
  let menu = null
  try { menu = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null } catch (e) { /* 用默认值 */ }
  return menu && menu.bottom ? menu : { top: 48, bottom: 80, height: 32 }
}

Page({
  data: {
    loading: true,
    error: '',
    empty: false,
    memberOnly: false,
    slides: [],
    cur: 0,
    paused: false,
    durations: [],
    sky: 'sky-dawn',
    timeText: '',
    headTop: 48,
    headHeight: 32,
    barsTop: 88,
    stageTop: 108
  },

  onLoad() {
    const m = menuRect()
    let width = 375
    try { width = (wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()).windowWidth || 375 } catch (e) { /* 默认 */ }
    this.width = width
    this.setData(Object.assign({
      headTop: m.top,
      headHeight: m.height,
      barsTop: m.bottom + 10,
      stageTop: m.bottom + 34,
      sky: skyOf(new Date()).sky
    }, identity()))
    this.load()
  },

  onHide() { this.pause(true) },
  onShow() { if (this.loaded && this.data.slides.length && !this.holding) this.resume() },
  onUnload() { this.stopTimer() },

  load() {
    api.get('/api/briefing/today').then((res) => {
      if (res && res.member_only) {
        this.setData({ loading: false, memberOnly: true })
        return
      }
      const b = res && res.briefing
      if (!b || !(b.slides || []).length) {
        this.setData({ loading: false, empty: true })
        return
      }
      const slides = b.slides.map(decorateSlide)
      // 封面上的开场白放在 cover 里
      if (slides[0] && slides[0].type === 'cover') slides[0].intro = b.intro || ''
      this.loaded = true
      this.setData({
        loading: false,
        slides,
        durations: slides.map((s) => (LONG_SLIDES[s.type] ? IDEAS_MS : SLIDE_MS)),
        timeText: (b.day || '').slice(5).replace('-', '月') + '日'
      }, () => this.go(0))
      if (!b.read) api.post('/api/briefing/today/read').catch(() => {})
    }).catch((err) => {
      this.setData({ loading: false, error: err.message })
    })
  },

  // ---------- 翻页和计时 ----------

  go(i) {
    const n = this.data.slides.length
    if (i >= n) {
      this.close()
      return
    }
    const cur = Math.max(0, i)
    this.stopTimer()
    this.setData({ cur, paused: false })
    this.remain = this.data.durations[cur] || SLIDE_MS
    this.startTimer()
  },

  startTimer() {
    this.startedAt = Date.now()
    this.timer = setTimeout(() => this.go(this.data.cur + 1), this.remain)
  },

  stopTimer() {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  },

  pause(silent) {
    if (!this.timer) return
    this.stopTimer()
    this.remain = Math.max(300, this.remain - (Date.now() - this.startedAt))
    if (!silent || !this.data.paused) this.setData({ paused: true })
  },

  resume() {
    if (this.timer || !this.data.slides.length) return
    this.setData({ paused: false })
    this.startTimer()
  },

  onTap(e) {
    const x = (e.detail && e.detail.x) || 0
    if (x < this.width * LEFT_ZONE) this.go(this.data.cur - 1)
    else this.go(this.data.cur + 1)
  },

  onHold() {
    this.holding = true
    this.pause()
  },

  onRelease() {
    if (!this.holding) return
    this.holding = false
    this.resume()
  },

  close() {
    this.stopTimer()
    const pages = getCurrentPages()
    if (pages.length > 1) wx.navigateBack()
    else wx.switchTab({ url: '/pages/board/index' })
  },

  openMember() {
    member.open()
  },

  // ---------- 点子：按钮用 catchtap，不触发翻页 ----------

  ideaAt(e) {
    const slide = this.data.slides[this.data.cur]
    const i = e.currentTarget.dataset.index
    return { slide, i, idea: slide && slide.shown && slide.shown[i] }
  },

  onIdeaAccept(e) {
    const { i, idea } = this.ideaAt(e)
    if (!idea || idea.busy) return
    this.pause()
    const base = 'slides[' + this.data.cur + '].shown[' + i + ']'
    this.setData({ [base + '.busy']: true })
    acceptIdea(idea).then((r) => {
      this.setData({ [base + '.done']: r.kind === 'task' ? '在后台办了' : '去聊天里办', [base + '.busy']: false })
    }).catch((err) => {
      this.setData({ [base + '.busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onIdeaDismiss(e) {
    const { i, idea } = this.ideaAt(e)
    if (!idea) return
    dismissIdea(idea)
    this.setData({ ['slides[' + this.data.cur + '].shown[' + i + '].gone']: true })
  },

  noop() {}
})
