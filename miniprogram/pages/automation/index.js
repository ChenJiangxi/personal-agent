// 一条自动化（第十一批）：规则（当 → 就 → 它能改什么）、开关、每次被触发后办了什么，可以改名、删掉。
const api = require('../../utils/api')
const { decorate, decorateRun } = require('../../utils/automation')
const navtint = require('../../utils/navtint')

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    a: null,
    runs: [],
    busy: false
  },

  onLoad(options) {
    this.id = options && options.id
    if (!this.id) {
      this.setData({ loading: false, error: '没有指定是哪条自动化' })
      return
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.id) return Promise.resolve()
    return api.get('/api/automations/' + this.id).then((res) => {
      this.setData({
        loading: false,
        error: '',
        a: decorate(res.automation || {}),
        runs: (res.runs || []).map(decorateRun)
      })
      navtint.tint(this, this.data.a && this.data.a.tone)
    }).catch((err) => {
      if (this.data.a) return
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  onToggle(e) {
    const a = this.data.a
    if (!a || this.data.busy) return
    const enabled = !!e.detail.value
    this.setData({ 'a.enabled': enabled, busy: true })
    api.patch('/api/automations/' + a.id, { enabled }).then((res) => {
      this.setData({ a: decorate(res), busy: false })
      wx.showToast({ title: enabled ? '开了' : '停了，规则还留着', icon: 'none' })
    }).catch((err) => {
      this.setData({ 'a.enabled': !enabled, busy: false })
      wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' })
    })
  },

  copyUrl(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.setClipboardData({ data: url })
  },

  onRename() {
    const a = this.data.a
    if (!a || this.data.busy) return
    wx.showModal({
      title: '改个名字',
      editable: true,
      placeholderText: a.title,
      content: a.title,
      confirmText: '改好了',
      success: (r) => {
        const title = ((r && r.content) || '').trim()
        if (!r.confirm || !title || title === a.title) return
        this.setData({ busy: true })
        api.patch('/api/automations/' + a.id, { title: title.slice(0, 40) }).then((res) => {
          this.setData({ a: decorate(res), busy: false })
        }).catch((err) => {
          this.setData({ busy: false })
          wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' })
        })
      }
    })
  },

  onEditRule() {
    const a = this.data.a
    if (!a) return
    getApp().draftToChat('把自动化「' + a.title + '」改一下：')
  },

  onDelete() {
    const a = this.data.a
    if (!a || this.data.busy) return
    wx.showModal({
      title: '删掉这条自动化？',
      content: '以后再收到同样的事，它不会自己办了。办过的事不受影响。',
      confirmText: '删掉',
      confirmColor: '#C8553D',
      cancelText: '留着',
      success: (r) => {
        if (!r.confirm) return
        this.setData({ busy: true })
        api.del('/api/automations/' + a.id).then(() => {
          wx.showToast({ title: '删掉了', icon: 'none' })
          setTimeout(() => wx.navigateBack({ fail: () => wx.redirectTo({ url: '/pages/automations/index' }) }), 400)
        }).catch((err) => {
          this.setData({ busy: false })
          wx.showToast({ title: (err && err.message) || '没删掉', icon: 'none' })
        })
      }
    })
  }
})
