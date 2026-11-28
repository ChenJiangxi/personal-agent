const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { decorateOccurrence, decorateReminder } = require('../../utils/format')

const BOARD_TAB_INDEX = 1

function updateBadge(count) {
  if (count > 0) {
    wx.setTabBarBadge({ index: BOARD_TAB_INDEX, text: count > 99 ? '99+' : String(count), fail() {} })
  } else {
    wx.removeTabBarBadge({ index: BOARD_TAB_INDEX, fail() {} })
  }
}

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

Page({
  data: {
    loading: true,
    loaded: false,
    error: '',
    pending: [],
    upcoming: [],
    recent: [],
    showRecent: false,
    busyId: null
  },

  onShow() {
    subscribe.refresh()
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  // 第一次显示整页加载；之后静默刷新，不清空已有内容
  load() {
    if (!this.data.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/board').then((res) => {
      const pending = (res.pending || []).map(decorateOccurrence)
      this.setData({
        loading: false,
        loaded: true,
        error: '',
        pending,
        upcoming: (res.upcoming || []).map(decorateReminder),
        recent: (res.recent || []).map(decorateOccurrence)
      })
      updateBadge(pending.length)
    }).catch((err) => {
      if (this.data.loaded) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  onRetry() {
    this.load()
  },

  toggleRecent() {
    this.setData({ showRecent: !this.data.showRecent })
  },

  openOccurrence(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/occurrence/index?id=' + id })
  },

  onConfirm(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const prev = { pending: this.data.pending, recent: this.data.recent }
    const item = prev.pending.find((p) => p.id === id)
    if (!item) return
    const optimistic = Object.assign({}, item, { status: 'confirmed', statusText: '已完成' })
    const pending = prev.pending.filter((p) => p.id !== id)
    this.setData({ pending, recent: [optimistic].concat(prev.recent) })
    updateBadge(pending.length)

    api.post('/api/occurrences/' + id + '/confirm').then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ recent: this.data.recent.map((r) => (r.id === id ? fresh : r)) })
    }).catch((err) => {
      this.setData(prev)
      updateBadge(prev.pending.length)
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onDelete(e) {
    const { id, title } = e.currentTarget.dataset
    wx.showModal({
      title: '删除提醒',
      content: '删除「' + title + '」？之后不会再提醒。',
      confirmText: '删除',
      confirmColor: '#C2410C',
      success: (r) => {
        if (!r.confirm) return
        this.setData({ busyId: id })
        api.del('/api/reminders/' + id).then(() => {
          this.setData({
            busyId: null,
            upcoming: this.data.upcoming.filter((u) => u.id !== id)
          })
        }).catch((err) => {
          this.setData({ busyId: null })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
