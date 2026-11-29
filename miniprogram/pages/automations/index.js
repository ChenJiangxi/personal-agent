// 自动化（第十一批）：「当……就……」的规则列表。开关直接在卡片上拨；点卡片看每次办了什么。
// 新的自动化在聊天里说一句就能建，所以这里只放「试试这些」的例子，点了带到聊天。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const { decorate, decorateExample } = require('../../utils/automation')
const navtint = require('../../utils/navtint')

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    items: [],
    examples: [],
    onCount: 0,
    runTotal: 0,
    busyId: null,
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onLoad() {
    this.setData(identity())
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return api.get('/api/automations').then((res) => {
      const items = (res.items || []).map(decorate)
      this.setData({
        loading: false,
        error: '',
        items,
        examples: (res.examples || []).map(decorateExample),
        onCount: items.filter((a) => a.enabled).length,
        runTotal: items.reduce((n, a) => n + a.runs, 0)
      })
      navtint.tint(this, 'tone-amber')
    }).catch((err) => {
      if (this.data.items.length) return // 刷新失败不打断已有内容
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  open(e) {
    wx.navigateTo({ url: '/pages/automation/index?id=' + e.currentTarget.dataset.id })
  },

  noop() {},

  onToggle(e) {
    const id = e.currentTarget.dataset.id
    const idx = this.data.items.findIndex((a) => a.id === id)
    if (idx < 0 || this.data.busyId) return
    const enabled = !!e.detail.value
    const key = 'items[' + idx + '].enabled'
    this.setData({ [key]: enabled, busyId: id, onCount: this.data.onCount + (enabled ? 1 : -1) })
    api.patch('/api/automations/' + id, { enabled }).then((a) => {
      const d = decorate(a)
      this.setData({ ['items[' + idx + ']']: d, busyId: null })
      wx.showToast({ title: enabled ? '开了' : '停了，规则还留着', icon: 'none' })
    }).catch((err) => {
      this.setData({ [key]: !enabled, busyId: null, onCount: this.data.onCount + (enabled ? -1 : 1) })
      wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' })
    })
  },

  onExample(e) {
    const x = this.data.examples[e.currentTarget.dataset.index]
    if (x && x.prompt) getApp().draftToChat(x.prompt)
  },

  onNew() {
    getApp().draftToChat('以后')
  }
})
