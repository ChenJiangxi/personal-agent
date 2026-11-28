const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { identity, currentAgentName } = require('../../utils/avatar')

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

Page({
  data: {
    token: '',
    loading: true,
    error: '',
    invite: null,
    accepting: false,
    accepted: false,
    agentName: '',
    avatar: '/assets/avatars/persimmon.png',
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onLoad(options) {
    const token = (options && options.token) || ''
    this.setData({ token })
    if (!token) {
      this.setData({ loading: false, error: '链接不完整，打不开这个邀请' })
      return
    }
    subscribe.refresh()
    this.load()
  },

  onShow() {
    this.applyIdentity()
    // 登录后才知道这个人给助理起的名字和样子
    getApp().ensureLogin().then(() => this.applyIdentity()).catch(() => {})
  },

  applyIdentity() {
    const id = identity()
    this.setData(id)
    wx.setNavigationBarTitle({ title: id.agentName })
  },

  load() {
    this.setData({ loading: true, error: '' })
    return api.get('/api/invites/' + this.data.token).then((invite) => {
      this.setData({ invite, loading: false, accepted: invite.status === 'accepted' && !invite.mine })
    }).catch((err) => {
      this.setData({ loading: false, error: err.message })
    })
  },

  onAccept() {
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用：之后到点要用它发通知
    if (this.data.accepting || !this.data.invite) return
    this.setData({ accepting: true })
    api.post('/api/invites/' + this.data.token + '/accept').then(() => {
      this.setData({ accepting: false, accepted: true, 'invite.status': 'accepted' })
    }).catch((err) => {
      this.setData({ accepting: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  goBoard() {
    wx.switchTab({ url: '/pages/board/index' })
  },

  onShareAppMessage() {
    const inv = this.data.invite
    if (inv && inv.mine && inv.status === 'pending') {
      return {
        title: inv.from_label + '请' + currentAgentName() + '提醒你' + inv.title,
        path: '/pages/invite/index?token=' + encodeURIComponent(inv.token)
      }
    }
    return { title: currentAgentName() + ' · 住在微信里的私人助理', path: '/pages/chat/index' }
  }
})
