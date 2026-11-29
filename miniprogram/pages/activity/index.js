// 小盯做过的事：按天分组的时间线，能撤销的带「撤销」
const api = require('../../utils/api')
const { formatClock, formatDayLong, dayKey } = require('../../utils/time')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

const PAGE_SIZE = 30

// 时间线圆点按做的是哪类事上色（第三版功能色）
const KIND_TONES = [
  [/^(reminder|followup|watch|occurrence|space)/, 'tone-persimmon'], [/^(goal|habit)/, 'tone-sage'],
  [/^doc/, 'tone-sky'], [/^item_saved/, 'tone-amber'], [/^person/, 'tone-coral'],
  [/^(bill|budget|expense)/, 'tone-mint'], [/^(list|memory|profile|intent|skill)/, 'tone-berry'],
  [/^(invite|list_shared)/, 'tone-lilac'], [/^(email|mcp)/, 'tone-sky']
]
function kindTone(kind) {
  const hit = KIND_TONES.find(([re]) => re.test(kind || ''))
  return hit ? hit[1] : ''
}

function decorate(a) {
  return Object.assign({}, a, {
    tone: kindTone(a.kind),
    clockText: formatClock(a.created_at),
    day: dayKey(a.created_at),
    dayLabel: formatDayLong(a.created_at),
    busy: false
  })
}

// 新的在前；同一天的放一组
function group(items) {
  const groups = []
  items.forEach((it) => {
    const last = groups[groups.length - 1]
    if (last && last.day === it.day) last.items.push(it)
    else groups.push({ key: 'g' + it.day, day: it.day, label: it.dayLabel, items: [it] })
  })
  groups.forEach((g) => g.items.forEach((it, i) => { it.isLast = i === g.items.length - 1 }))
  return groups
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    agentName: '',
    avatarHappy: '',
    loading: true,
    error: '',
    items: [],
    groups: [],
    hasMore: false,
    loadingMore: false
  },

  onLoad() {
    const id = identity()
    this.setData({ agentName: id.agentName, avatarHappy: id.avatarHappy })
    wx.setNavigationBarTitle({ title: id.agentName + '做过的事' })
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    this.loadMore()
  },

  apply(items, hasMore) {
    this.setData({ items, groups: group(items), hasMore })
  },

  load() {
    if (!this.data.items.length) this.setData({ loading: true, error: '' })
    return api.get('/api/activities', { limit: PAGE_SIZE }).then((res) => {
      this.apply((res.items || []).map(decorate), !!res.has_more)
      this.setData({ loading: false, error: '' })
      navtint.tint(this, 'tone-sage')
    }).catch((err) => {
      if (this.data.items.length) wx.showToast({ title: err.message, icon: 'none' })
      this.setData({ loading: false, error: this.data.items.length ? '' : err.message })
    })
  },

  loadMore() {
    if (!this.data.hasMore || this.data.loadingMore || this.data.loading) return
    const last = this.data.items[this.data.items.length - 1]
    if (!last) return
    this.setData({ loadingMore: true })
    api.get('/api/activities', { before_id: last.id, limit: PAGE_SIZE }).then((res) => {
      this.apply(this.data.items.concat((res.items || []).map(decorate)), !!res.has_more)
      this.setData({ loadingMore: false })
    }).catch((err) => {
      this.setData({ loadingMore: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onUndo(e) {
    const id = e.currentTarget.dataset.id
    const i = this.data.items.findIndex((it) => it.id === id)
    if (i < 0) return
    const item = this.data.items[i]
    if (item.busy || item.undone || !item.undoable) return
    this.patchItem(id, { busy: true })
    api.post('/api/activities/' + id + '/undo').then((res) => {
      const fresh = decorate((res && res.activity) || Object.assign({}, item, { undone: true }))
      this.patchItem(id, fresh)
      wx.showToast({ title: '已撤销', icon: 'none' })
    }).catch((err) => {
      this.patchItem(id, { busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 改一行：同步 items 和分组
  patchItem(id, patch) {
    const items = this.data.items.map((it) => (it.id === id ? Object.assign({}, it, patch) : it))
    this.apply(items, this.data.hasMore)
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
