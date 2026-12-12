// 「功能」（第四版，底栏第三个）：它能帮你做的所有事，按用途分组，像系统设置。
// 最上面「常用」是最常用的四件：提醒、清单、钱、身边的人（2026-12-13），其余照用途分组，一个都不少。
// 每行：功能图标 + 名字 + 右边一句当前状态（几条、开着几个）。状态拿不到就不写，不影响点进去。
const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const { decorateSpace, formatMoney } = require('../../utils/format')
const { spaceTone } = require('../../utils/tones')
const { updateBoardBadge } = require('../../utils/badge')
const largetitle = require('../../utils/largetitle')

// tab：底栏页（提醒、后台任务都在「今天」里）；url：普通页面
const GROUPS = [
  { key: 'common', label: '常用', rows: [
    { key: 'remind', title: '提醒', icon: 'remind', tab: '/pages/board/index' },
    { key: 'lists', title: '清单', icon: 'lists', url: '/pages/records/index?tab=lists' },
    { key: 'money', title: '钱', icon: 'money', url: '/pages/money/index' },
    { key: 'people', title: '身边的人', icon: 'people', url: '/pages/people/index' }
  ] },
  { key: 'plan', label: '安排', rows: [
    { key: 'calendar', title: '日历', icon: 'calendar', url: '/pages/calendar/index' },
    { key: 'recorder', title: '录音纪要', icon: 'recorder', url: '/pages/recorder/index' },
    { key: 'goals', title: '目标', icon: 'goals', url: '/pages/records/index?tab=goals' },
    { key: 'habits', title: '习惯', icon: 'habits', url: '/pages/records/index?tab=habits' },
    { key: 'focus', title: '专注', icon: 'focus', url: '/pages/focus/index' }
  ] },
  { key: 'life', label: '生活', rows: [
    { key: 'health', title: '健康', icon: 'health', url: '/pages/health/index' },
    { key: 'family', title: '家庭', icon: 'family', url: '/pages/family/index' },
    { key: 'journal', title: '日记', icon: 'journal', url: '/pages/journal/index' },
    { key: 'insights', title: '回顾和步数', icon: 'insights', url: '/pages/insights/index' }
  ] },
  { key: 'files', label: '资料', spaces: true, rows: [
    { key: 'saved', title: '收藏', icon: 'saved', url: '/pages/saved/index' },
    { key: 'docs', title: '文档', icon: 'docs', url: '/pages/records/index?tab=docs' },
    { key: 'mail', title: '邮箱', icon: 'mail', url: '/pages/mail/index' }
  ] },
  { key: 'agent', label: '替你办', rows: [
    { key: 'automations', title: '自动化', icon: 'auto', url: '/pages/automations/index' },
    { key: 'topics', title: '关注的话题', icon: 'web', url: '/pages/topics/index' },
    { key: 'tasks', title: '后台任务', icon: 'tasks', tab: '/pages/board/index' },
    { key: 'activity', title: '做过的事', icon: 'activity', url: '/pages/activity/index' }
  ] },
  { key: 'you', label: '关于你', rows: [
    { key: 'memory', title: '它了解的你', icon: 'memory', url: '/pages/memory/index' },
    { key: 'intents', title: '约定', icon: 'intents', url: '/pages/intents/index' },
    { key: 'skills', title: '技能', icon: 'skills', url: '/pages/skills/index' },
    { key: 'abilities', title: '它会做的事', icon: 'abilities', url: '/pages/abilities/index' }
  ] }
]

// 每行图标的浅色底，跟软陶物件的颜色走
const ROW_TONE = {
  remind: 'coral', calendar: 'persimmon', recorder: 'lilac', lists: 'berry', goals: 'sage', habits: 'sage',
  focus: 'amber', money: 'mint', health: 'coral', family: 'lilac', journal: 'persimmon', insights: 'sky',
  saved: 'amber', docs: 'sky', people: 'coral', mail: 'sky', auto: 'amber', web: 'mint', tasks: 'sky',
  activity: 'sage', memory: 'berry', intents: 'coral', skills: 'amber', abilities: 'persimmon'
}
GROUPS.forEach((g) => g.rows.forEach((r) => { r.tone = 'tone-' + (ROW_TONE[r.icon] || 'persimmon') }))

function money(n) {
  return '¥' + formatMoney(n).replace(/\.00$/, '')
}

// 各行右边的状态：只用这几个接口里现成的数，算不出来的行留空
function values(r) {
  const c = (r.lib && r.lib.counts) || {}
  const board = r.board || {}
  const user = getApp().globalData.user || {}
  const v = {}
  const n = (x) => Number(x) || 0
  if (r.board) {
    const live = (board.upcoming || []).length
    if (live) v.remind = live + ' 个在跑'
    const doing = (board.tasks || []).filter((t) => t.status === 'running' || t.status === 'queued').length
    if (doing) v.tasks = doing + ' 件在办'
  }
  if (r.cal && r.cal.enabled) v.calendar = '已订阅'
  if (n(c.lists)) v.lists = c.lists + ' 项没做'
  if (n(c.goals)) v.goals = c.goals + ' 个进行中'
  if (n(c.habits)) v.habits = c.habits + ' 个'
  if (r.lib) v.money = '本月 ' + money(n(c.expenses_month))
  if (r.fam && r.fam.family) v.family = (r.fam.family.members || []).length + ' 人'
  if (user.reflection) v.journal = '每晚 ' + (user.reflection_time || '21:30')
  // 健康：有体重就写最新体重，其次血压；都没有写能记什么
  const hm = (r.health && r.health.metrics) || {}
  const latest = (k) => hm[k] && hm[k].latest
  if (r.health) v.health = latest('weight') ? latest('weight').text : (latest('bp') ? '血压 ' + latest('bp').text : '血压、体检单、饮食')
  if (user.werun) v.insights = '已接微信运动'
  if (n(c.saved)) v.saved = c.saved + ' 篇'
  if (n(c.docs)) v.docs = c.docs + ' 份'
  if (n(c.people)) v.people = c.people + ' 位'
  const acc = r.lib && r.lib.mail
  if (r.lib) v.mail = acc ? (acc.status === 'error' ? '连不上了' : acc.address) : '没连'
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
    groups: [],
    spaces: []
  },

  onLoad() {
    this.setData({ lt: largetitle.metrics() })
  },

  onPageScroll(e) {
    largetitle.scroll(this, e.scrollTop)
  },

  onShow() {
    tabbar.select(this, 2)
    getApp().guardOnboarding()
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
      const groups = GROUPS.map((g) => Object.assign({}, g, {
        rows: g.rows.map((row) => Object.assign({}, row, { value: v[row.key] || '' }))
      }))
      this.setData({
        loading: false,
        error: '',
        groups,
        // 钉住的在前（服务端已排好），横着放最多 8 个，最后一张是「让它搭一个」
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

  open(e) {
    const { url, tab } = e.currentTarget.dataset
    if (tab) wx.switchTab({ url: tab })
    else if (url) wx.navigateTo({ url })
  },

  openSpace(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/space/index?id=' + id })
  },

  // 让它搭一个：回聊天，话先填好一半
  onNewSpace() {
    getApp().draftToChat('帮我做一个……的页面')
  }
})
