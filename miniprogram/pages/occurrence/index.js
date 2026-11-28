const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { decorateOccurrence } = require('../../utils/format')

const ACTIONABLE = { sent: true, missed: true, undelivered: true, pending: true }

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

Page({
  data: {
    id: null,
    loading: true,
    error: '',
    occ: null,
    actionable: false,
    busy: ''
  },

  onLoad(query) {
    const id = parseInt(query && query.id, 10)
    if (!id) {
      this.setData({ loading: false, error: '找不到这条提醒' })
      return
    }
    this.setData({ id })
    this.load()
  },

  onShow() {
    subscribe.refresh()
  },

  load() {
    this.setData({ loading: true, error: '' })
    api.get('/api/occurrences/' + this.data.id).then((occ) => {
      this.apply(occ)
      this.setData({ loading: false })
    }).catch((err) => {
      this.setData({ loading: false, error: err.message })
    })
  },

  apply(occ) {
    this.setData({
      occ: decorateOccurrence(occ),
      actionable: !!ACTIONABLE[occ.status]
    })
  },

  onRetry() {
    this.load()
  },

  onConfirm() {
    if (this.data.busy) return
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    this.setData({ busy: 'confirm' })
    api.post('/api/occurrences/' + this.data.id + '/confirm').then((occ) => {
      this.apply(occ)
      this.setData({ busy: '' })
    }).catch((err) => {
      this.setData({ busy: '' })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onSnooze() {
    if (this.data.busy) return
    subscribe.askBank(templateId()) // 稍后还要再发一次提醒，顺便攒额度
    this.setData({ busy: 'snooze' })
    api.post('/api/occurrences/' + this.data.id + '/snooze', { minutes: 10 }).then((occ) => {
      this.apply(occ)
      this.setData({ busy: '' })
      wx.showToast({ title: '10 分钟后再提醒', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: '' })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  goBoard() {
    wx.switchTab({ url: '/pages/board/index' })
  }
})
