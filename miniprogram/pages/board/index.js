const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { decorateOccurrence, decorateReminder, decorateWatch, groupByDay } = require('../../utils/format')
const { identity } = require('../../utils/avatar')
const { todayText, offsetOf } = require('../../utils/time')
const { updateBoardBadge } = require('../../utils/badge')

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

// 页头那句话：先说要你处理的，再说今天还剩的
function summarize(pending, upcoming) {
  if (pending.length) return '有 ' + pending.length + ' 件事等你确认'
  const today = upcoming.filter((r) => r.today).length
  if (today) return '今天还有 ' + today + ' 件事'
  if (upcoming.length) return '今天都安排好了'
  return '还没有提醒'
}

Page({
  data: {
    loading: true,
    loaded: false,
    error: '',
    todayText: todayText(),
    summary: '',
    pending: [],
    upcoming: [],
    groups: [],
    recent: [],
    watches: [],
    showRecent: false,
    busyId: null,
    avatar: '/assets/avatars/persimmon.svg',
    avatarHappy: '/assets/avatars/persimmon-happy.svg'
  },

  onShow() {
    getApp().guardOnboarding()
    subscribe.refresh()
    this.setData(identity())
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
      const upcoming = (res.upcoming || []).map(decorateReminder)
      const sample = (res.upcoming && res.upcoming[0] && res.upcoming[0].next_fire_at) ||
        (res.pending && res.pending[0] && res.pending[0].scheduled_at)
      this.applyLists(pending, upcoming, (res.recent || []).map(decorateOccurrence))
      this.setData({
        watches: (res.watches || []).map(decorateWatch),
        loading: false,
        loaded: true,
        error: '',
        todayText: todayText(sample ? offsetOf(sample) : null)
      })
    }).catch((err) => {
      if (this.data.loaded) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  applyLists(pending, upcoming, recent) {
    this.setData({
      pending,
      upcoming,
      groups: groupByDay(upcoming),
      recent,
      summary: summarize(pending, upcoming)
    })
    updateBoardBadge(pending.length)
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

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  onConfirm(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const prev = { pending: this.data.pending, upcoming: this.data.upcoming, recent: this.data.recent }
    const item = prev.pending.find((p) => p.id === id)
    if (!item) return
    const optimistic = decorateOccurrence(Object.assign({}, item, { status: 'confirmed' }))
    this.applyLists(prev.pending.filter((p) => p.id !== id), prev.upcoming, [optimistic].concat(prev.recent))

    api.post('/api/occurrences/' + id + '/confirm').then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ recent: this.data.recent.map((r) => (r.id === id ? fresh : r)) })
    }).catch((err) => {
      this.applyLists(prev.pending, prev.upcoming, prev.recent)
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
      this.setData({
        busyId: null,
        pending: this.data.pending.map((p) => (p.id === id ? fresh : p))
      })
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

  onMore(e) {
    const { id, kind } = e.currentTarget.dataset
    wx.showActionSheet({
      itemList: [kind === 'followup' ? '不用来问了' : '删除这个提醒'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = { pending: this.data.pending, upcoming: this.data.upcoming, recent: this.data.recent }
        this.applyLists(prev.pending, prev.upcoming.filter((u) => u.id !== id), prev.recent)
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
        }).catch((err) => {
          this.applyLists(prev.pending, prev.upcoming, prev.recent)
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
