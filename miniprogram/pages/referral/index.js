// 邀请朋友：自己的邀请码（复制给朋友）、进展；新用户可以填朋友的邀请码。
// 不放分享按钮、分享卡片不带邀请码：「邀请得奖励 + 分享按钮」是审核常见的诱导分享拒绝理由。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')

Page({
  data: {
    loading: true,
    error: '',
    st: null,
    code: '',
    saving: false,
    agentName: '记事柴',
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onShow() {
    this.setData(identity())
    this.load()
  },

  load() {
    if (!this.data.st) this.setData({ loading: true, error: '' })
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
      const onboarded = !!(getApp().globalData.user && getApp().globalData.user.onboarded)
      wx.showToast({ title: onboarded ? '填好了，会员天数已到账' : '填好了，完成首次设置后到账', icon: 'none' })
      if (onboarded) {
        api.get('/api/me').then((u) => getApp().setUser(u)).catch(() => {})
      }
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 分享卡片不带邀请码、不提奖励（小程序运营规范里有「诱导分享」的条款）；邀请只靠复制邀请码、对方手动填
  onShareAppMessage() {
    return { title: '我在用' + this.data.agentName + '记事、设提醒', path: '/pages/chat/index' }
  }
})
