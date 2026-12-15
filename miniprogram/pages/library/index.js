// 「功能」（第五版）：核心日常 5 项单卡呈现 + 统一实色白线图标 + 进阶能力按需展开，保持整页饱满简单。
const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const { decorateSpace, formatMoney } = require('../../utils/format')
const { spaceTone } = require('../../utils/tones')
const { updateBoardBadge } = require('../../utils/badge')
const largetitle = require('../../utils/largetitle')
const { identity } = require('../../utils/avatar')

const CORE_ROWS = [
  { key: 'calendar', title: '日历', icon: 'calendar', tone: 'tone-persimmon', url: '/pages/calendar/index' },
  { key: 'lists', title: '清单', icon: 'lists', tone: 'tone-berry', url: '/pages/records/index?tab=lists' },
  { key: 'money', title: '账本', icon: 'money', tone: 'tone-mint', url: '/pages/money/index' },
  { key: 'journal', title: '日记', icon: 'journal', tone: 'tone-persimmon', url: '/pages/journal/index' },
  { key: 'people', title: '身边的人', icon: 'people', tone: 'tone-coral', url: '/pages/people/index' }
]

const MORE_GROUPS = [
  { key: 'plan', label: '安排与专注', rows: [
    { key: 'remind', title: '提醒', icon: 'remind', tone: 'tone-coral', tab: '/pages/board/index' },
    { key: 'goals', title: '目标', icon: 'goals', tone: 'tone-sage', url: '/pages/records/index?tab=goals' },
    { key: 'habits', title: '习惯', icon: 'habits', tone: 'tone-sage', url: '/pages/records/index?tab=habits' },
    { key: 'focus', title: '专注', icon: 'focus', tone: 'tone-amber', url: '/pages/focus/index' },
    { key: 'recorder', title: '录音纪要', icon: 'recorder', tone: 'tone-lilac', url: '/pages/recorder/index' }
  ] },
  { key: 'life', label: '生活与资料', spaces: true, rows: [
    { key: 'health', title: '健康', icon: 'health', tone: 'tone-coral', url: '/pages/health/index' },
    { key: 'family', title: '家庭', icon: 'family', tone: 'tone-lilac', url: '/pages/family/index' },
    { key: 'insights', title: '回顾和步数', icon: 'insights', tone: 'tone-sky', url: '/pages/insights/index' },
    { key: 'saved', title: '收藏', icon: 'saved', tone: 'tone-amber', url: '/pages/saved/index' },
    { key: 'docs', title: '文档', icon: 'docs', tone: 'tone-sky', url: '/pages/records/index?tab=docs' },
    { key: 'mail', title: '邮箱', icon: 'mail', tone: 'tone-sky', url: '/pages/mail/index' }
  ] },
  { key: 'agent', label: '替你办与关于你', rows: [
    { key: 'automations', title: '自动化', icon: 'auto', tone: 'tone-amber', url: '/pages/automations/index' },
    { key: 'topics', title: '关注的话题', icon: 'web', tone: 'tone-mint', url: '/pages/topics/index' },
    { key: 'tasks', title: '后台任务', icon: 'tasks', tone: 'tone-sky', tab: '/pages/board/index' },
    { key: 'activity', title: '做过的事', icon: 'activity', tone: 'tone-sage', url: '/pages/activity/index' },
    { key: 'memory', title: '它了解的你', icon: 'memory', tone: 'tone-berry', url: '/pages/memory/index' },
    { key: 'intents', title: '约定', icon: 'intents', tone: 'tone-coral', url: '/pages/intents/index' },
    { key: 'skills', title: '技能', icon: 'skills', tone: 'tone-amber', url: '/pages/skills/index' },
    { key: 'abilities', title: '它会做的事', icon: 'abilities', tone: 'tone-persimmon', url: '/pages/abilities/index' }
  ] }
]

const MORE_COUNT = MORE_GROUPS.reduce((sum, g) => sum + g.rows.length, 0)

function money(n) {
  return '¥' + formatMoney(n).replace(/\.00$/, '')
}

function values(r) {
  const c = (r.lib && r.lib.counts) || {}
  const board = r.board || {}
  const user = getApp().globalData.user || {}
  const v = {}
  const n = (x) => Number(x) || 0
  if (r.board) {
    const live = (board.upcoming || []).length
    if (live) v.remind = live + ' 个'
    const doing = (board.tasks || []).filter((t) => t.status === 'running' || t.status === 'queued').length
    if (doing) v.tasks = doing + ' 件在办'
  }
  if (r.cal && r.cal.enabled) v.calendar = '已订阅'
  if (n(c.lists)) v.lists = String(c.lists)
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
  if (n(c.people)) v.people = String(c.people)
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

  data: {
    lt: largetitle.metrics(),
    loading: true,
    error: '',
    coreRows: [],
    moreGroups: [],
    moreCount: MORE_COUNT,
    showMore: false,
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
    getApp().guardOnboarding()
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
      const v = values({ lib, board, auto, topics, fam, cal, health })
      const coreRows = CORE_ROWS.map((row) => Object.assign({}, row, { value: v[row.key] || '' }))
      const moreGroups = MORE_GROUPS.map((g) => Object.assign({}, g, {
        rows: g.rows.map((row) => Object.assign({}, row, { value: v[row.key] || '' }))
      }))
      this.setData({
        loading: false,
        error: '',
        coreRows,
        moreGroups,
        spaces: ((sp && sp.items) || []).slice(0, 8).map((x) => Object.assign(decorateSpace(x), { tone: spaceTone(x.icon) }))
      })
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  onRetry() {
    this.load()
  },

  toggleMore() {
    this.setData({ showMore: !this.data.showMore })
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
