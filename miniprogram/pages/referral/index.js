// 邀请朋友：自己的邀请码、分享卡片（带 ref）、战绩；新用户可以填朋友的邀请码。
// 文案只说规则，不写「分享得奖励」这类话（小程序运营规范里的诱导分享条款）。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')

Page({
  data: { loading: true, error: '', st: null, code: '', saving: false, agentName: '记事柴' },

  onShow() {
    this.setData({ agentName: identity().agentName })
    this.load()
  },

  load() {
    return getApp().ensureLogin().then(() => api.get('/api/referral')).then((st) => {
      this.setData({ st, loading: false, error: '' })
    }).catch((err) => this.setData({ loading: false, error: err.message }))
  },

  onCopy() {
    const c = this.data.st && this.data.st.code
    if (c) wx.setClipboardData({ data: c })
  },

  onCodeInput(e) {
    this.setData({ code: (e.detail.value || '').trim().toUpperCase() })
  },

  onSubmitCode() {
    if (!this.data.code || this.data.saving) return
    this.setData({ saving: true })
    api.post('/api/referral/code', { code: this.data.code }).then((st) => {
      this.setData({ st, saving: false, code: '' })
      wx.showToast({ title: '填好了，完成首次设置后到账', icon: 'none' })
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onShareAppMessage() {
    const c = this.data.st && this.data.st.code
    return {
      title: '我在用' + this.data.agentName + '记事、设提醒，你也试试',
      path: '/pages/chat/index' + (c ? '?ref=' + c : '')
    }
  }
})
