// 「功能」（第六版）：首屏 2×2 高频日常直达 + AI 效率工具独立分组 + 全量直出（无折叠） + 紧凑专属页面。
const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const { decorateSpace, formatMoney } = require('../../utils/format')
const { spaceTone } = require('../../utils/tones')
const { updateBoardBadge } = require('../../utils/badge')
const largetitle = require('../../utils/largetitle')
const { identity } = require('../../utils/avatar')

// 首屏 2×2 高频日常直达
const QUICK_GRID = [
  { key: 'calendar', title: '日历', sub: '月历与手机同步', icon: 'calendar', tone: 'tone-persimmon', url: '/pages/calendar/index' },
  { key: 'money', title: '账本', sub: '本月花销与预算', icon: 'money', tone: 'tone-mint', url: '/pages/money/index' },
  { key: 'lists', title: '清单', sub: '待办与购物清单', icon: 'lists', tone: 'tone-amber', url: '/pages/records/index?tab=lists' },
  { key: 'journal', title: '日记', sub: '随手记与晚间小结', icon: 'journal', tone: 'tone-coral', url: '/pages/journal/index' }
]

// 其余功能按使用心智清晰分组、直接呈现（去除与「今天」页签重复的提醒/后台任务入口）
const GROUPS = [
  {
    key: 'ai',
    label: 'AI 效率工具',
    rows: [
      { key: 'recorder', title: '录音纪要', sub: '长会议与课程录音一键出要点', icon: 'recorder', tone: 'tone-lilac', url: '/pages/recorder/index' },
      { key: 'mail', title: '邮箱', sub: '自动挑重点邮件与账单', icon: 'mail', tone: 'tone-sky', url: '/pages/mail/index' },
      { key: 'automations', title: '自动化', sub: '定时或来信自动按规则办', icon: 'auto', tone: 'tone-amber', url: '/pages/automations/index' },
      { key: 'topics', title: '关注的话题', sub: '每天联网整理进早报', icon: 'web', tone: 'tone-mint', url: '/pages/topics/index' }
    ]
  },
  {
    key: 'life',
    label: '生活与资料',
    spaces: true,
    rows: [
      { key: 'people', title: '身边的人', icon: 'people', tone: 'tone-coral', url: '/pages/people/index' },
      { key: 'saved', title: '收藏', icon: 'saved', tone: 'tone-amber', url: '/pages/saved/index' },
      { key: 'docs', title: '文档', icon: 'docs', tone: 'tone-sky', url: '/pages/records/index?tab=docs' },
      { key: 'health', title: '健康', icon: 'health', tone: 'tone-coral', url: '/pages/health/index' },
      { key: 'family', title: '家庭', icon: 'family', tone: 'tone-lilac', url: '/pages/family/index' }
    ]
  },
  {
    key: 'plan',
    label: '计划与习惯',
    rows: [
      { key: 'goals', title: '目标', icon: 'goals', tone: 'tone-sage', url: '/pages/records/index?tab=goals' },
      { key: 'habits', title: '习惯', icon: 'habits', tone: 'tone-sage', url: '/pages/records/index?tab=habits' },
      { key: 'focus', title: '专注', icon: 'focus', tone: 'tone-amber', url: '/pages/focus/index' },
      { key: 'insights', title: '回顾和步数', icon: 'insights', tone: 'tone-sky', url: '/pages/insights/index' }
    ]
  },
  {
    key: 'agent',
    label: '助理记忆与控制',
    rows: [
      { key: 'memory', title: '它了解的你', icon: 'memory', tone: 'tone-berry', url: '/pages/memory/index' },
      { key: 'activity', title: '做过的事', icon: 'activity', tone: 'tone-sage', url: '/pages/activity/index' },
      { key: 'intents', title: '约定', icon: 'intents', tone: 'tone-coral', url: '/pages/intents/index' },
      { key: 'skills', title: '技能', icon: 'skills', tone: 'tone-amber', url: '/pages/skills/index' },
      { key: 'abilities', title: '它会做的事', icon: 'abilities', tone: 'tone-persimmon', url: '/pages/abilities/index' }
    ]
  }
]

function money(n) {
  return '¥' + formatMoney(n).replace(/\.00$/, '')
}

function values(r) {
  const c = (r.lib && r.lib.counts) || {}
  const user = getApp().globalData.user || {}
  const v = {}
  const n = (x) => Number(x) || 0
  if (r.cal && r.cal.enabled) v.calendar = '已订阅'
  if (n(c.lists)) v.lists = c.lists + ' 项'
  if (n(c.goals)) v.goals = c.goals + ' 个'
  if (n(c.habits)) v.habits = c.habits + ' 个'
  if (r.lib && n(c.expenses_month)) v.money = money(n(c.expenses_month))
  if (r.fam && r.fam.family) v.family = (r.fam.family.members || []).length + ' 人'
  if (user.reflection) v.journal = user.reflection_time || '21:30'
  const hm = (r.health && r.health.metrics) || {}
  const latest = (k) => hm[k] && hm[k].latest
  if (r.health) v.health = latest('weight') ? latest('weight').text : (latest('bp') ? latest('bp').text : '')
  if (user.werun) v.insights = '已同步'
  if (n(c.saved)) v.saved = c.saved + ' 篇'
  if (n(c.docs)) v.docs = c.docs + ' 份'
  if (n(c.people)) v.people = c.people + ' 位'
  const acc = r.lib && r.lib.mail
  if (r.lib && acc) v.mail = acc.status === 'error' ? '连不上了' : acc.address
  if (r.auto) {
    const on = (r.auto.items || []).filter((a) => a.enabled).length
    if (on) v.automations = on + ' 条开着'
  }
  if (r.topics && (r.topics.items || []).length) v.topics = r.topics.items.length + ' 个'
  if (n(c.memories)) v.memory = c.memories + ' 条'
  return v
}

Page({
  onSearch() {
    wx.navigateTo({ url: '/pages/search/index' })
  },

  openIntro() {
    wx.navigateTo({ url: '/pages/intro/index' })
  },

  data: {
    lt: largetitle.metrics(),
    loading: true,
    error: '',
    quickGrid: [],
    groups: [],
    spaces: [],
    agentName: '记事柴'
  },

  onLoad() {
    this.setData(Object.assign({ lt: largetitle.metrics() }, identity()))
  },

  onPageScroll(e) {
    largetitle.scroll(this, e.scrollTop)
  },

  onShow() {
    tabbar.select(this, 2)
    const app = getApp()
    if (app.needsConsent()) {
      this.setData({ loading: false, error: '' })
      app.openConsent()
      return
    }
    app.guardOnboarding()
    this.setData(identity())
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    const soft = (p) => p.catch(() => null)
    return Promise.all([
      api.get('/api/library'),
      soft(api.get('/api/board')),
      soft(api.get('/api/spaces')),
      soft(api.get('/api/automations')),
      soft(api.get('/api/topics')),
      soft(api.get('/api/family')),
      soft(api.get('/api/calendar')),
      soft(api.get('/api/health'))
    ]).then(([lib, board, sp, auto, topics, fam, cal, health]) => {
      this.loaded = true
      if (board) updateBoardBadge((board.pending || []).length + (board.proposals || []).length)
      const v = values({ lib, auto, topics, fam, cal, health })
      const quickGrid = QUICK_GRID.map((row) => Object.assign({}, row, { value: v[row.key] || '' }))
      const groups = GROUPS.map((g) => Object.assign({}, g, {
        rows: g.rows.map((row) => Object.assign({}, row, { value: v[row.key] || '' }))
      }))
      this.setData({
        loading: false,
        error: '',
        quickGrid,
        groups,
        spaces: ((sp && sp.items) || []).slice(0, 8).map((x) => Object.assign(decorateSpace(x), { tone: spaceTone(x.icon) }))
      })
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  onRetry() {
    if (getApp().needsConsent()) {
      getApp().openConsent()
      return
    }
    this.load()
  },

  open(e) {
    const { url, tab } = e.currentTarget.dataset
    if (tab) wx.switchTab({ url: tab })
    else if (url) wx.navigateTo({ url })
  },

  openSpace(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/space/index?id=' + id })
  },

  onNewSpace() {
    getApp().globalData.chatDraft = '帮我搭一个专属页面，整理：'
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
