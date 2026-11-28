const api = require('../../utils/api')

Page({
  data: {
    token: '',
    label: '',
    busy: false,
    done: false,
    error: ''
  },

  onLoad(options) {
    const token = (options && options.token) || ''
    this.setData({ token, error: token ? '' : '这张邀请卡片不完整，请让家人重新发一次' })
  },

  onLabel(e) {
    this.setData({ label: e.detail.value })
  },

  onJoin() {
    if (!this.data.token) return
    this.setData({ busy: true })
    api.post('/api/family/join', { token: this.data.token, label: (this.data.label || '').trim().slice(0, 8) }).then((res) => {
      const f = res.family || {}
      this.setData({ busy: false, done: true, familyName: f.name || '家庭', lists: f.lists || [] })
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openFamily() {
    wx.redirectTo({ url: '/pages/family/index' })
  },

  openChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
