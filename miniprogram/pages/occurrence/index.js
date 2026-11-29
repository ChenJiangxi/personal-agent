const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { decorateOccurrence } = require('../../utils/format')
const { identity } = require('../../utils/avatar')
const cal = require('../../utils/calendar')
const navtint = require('../../utils/navtint')

const SNOOZES = [
  { minutes: 10, label: '10 分钟后' },
  { minutes: 30, label: '30 分钟后' },
  { minutes: 60, label: '1 小时后' }
]

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    id: null,
    loading: true,
    error: '',
    occ: null,
    snoozes: SNOOZES,
    busy: '',
    agentName: '',
    avatar: '/assets/avatars/persimmon.png',
    avatarHappy: '/assets/avatars/persimmon-happy.png'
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
    this.setData(identity())
    getApp().ensureLogin().then(() => this.setData(identity())).catch(() => {})
  },

  load() {
    this.setData({ loading: true, error: '' })
    api.get('/api/occurrences/' + this.data.id).then((occ) => {
      this.setData({ occ: decorateOccurrence(occ), loading: false })
      navtint.tint(this, this.data.occ && this.data.occ.status === 'confirmed' ? 'tone-sage' : 'tone-persimmon')
    }).catch((err) => {
      this.setData({ loading: false, error: err.message })
    })
  },

  onRetry() {
    this.load()
  },

  onCalendar() {
    cal.addOccurrence(this.data.occ)
  },

  onConfirm() {
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    if (this.data.busy) return
    this.setData({ busy: 'confirm' })
    api.post('/api/occurrences/' + this.data.id + '/confirm').then((occ) => {
      this.setData({ occ: decorateOccurrence(occ), busy: '' })
      navtint.tint(this, this.data.occ && this.data.occ.status === 'confirmed' ? 'tone-sage' : 'tone-persimmon')
    }).catch((err) => {
      this.setData({ busy: '' })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onSnooze(e) {
    subscribe.askBank(templateId()) // 稍后还要再发一次，顺便攒额度
    if (this.data.busy) return
    const minutes = +e.currentTarget.dataset.minutes || 10
    const label = e.currentTarget.dataset.label || ''
    this.setData({ busy: 'snooze-' + minutes })
    api.post('/api/occurrences/' + this.data.id + '/snooze', { minutes }).then((occ) => {
      this.setData({ occ: decorateOccurrence(occ), busy: '' })
      navtint.tint(this, this.data.occ && this.data.occ.status === 'confirmed' ? 'tone-sage' : 'tone-persimmon')
      wx.showToast({ title: label + '再提醒你', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: '' })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  goBoard() {
    wx.switchTab({ url: '/pages/board/index' })
  }
})
