const { nameTone } = require('../../utils/tones')
const api = require('../../utils/api')
const { currentAgentName } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    family: null,
    isOwner: false,
    me: null,
    others: [],
    sharable: [],
    busy: false
  },

  onShow() {
    this.load()
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return Promise.all([
      api.get('/api/family'),
      api.get('/api/lists').catch(() => ({ lists: [] }))
    ]).then(([res, lists]) => {
      this.loaded = true
      this.listNames = (lists.lists || []).map((g) => g.name)
      this.apply(res.family)
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  apply(f) {
    this.family = f || null
    if (!f) {
      this.setData({ loading: false, error: '', family: null })
      navtint.tint(this, null) // 还没有家庭：没有色块，导航栏用纸色
      return
    }
    const members = f.members || []
    const me = members.find((m) => m.is_me) || null
    const shared = f.lists || []
    this.setData({
      loading: false,
      error: '',
      family: f,
      isOwner: !!(me && me.role === 'owner'),
      me,
      others: members.filter((m) => !m.is_me).map((m) => Object.assign({}, m, { initial: (m.label || '?').slice(0, 1), tone: nameTone(m.label) })),
      sharable: (this.listNames || []).filter((n) => shared.indexOf(n) < 0)
    })
    navtint.tint(this, 'tone-lilac')
  },

  // ---------- 还没有家庭 ----------
  onCreate() {
    wx.showModal({
      title: '给家庭起个名字',
      editable: true,
      placeholderText: '比如：我们家',
      content: '我们家',
      success: (m) => {
        if (!m.confirm) return
        const name = (m.content || '').trim() || '我们家'
        this.setData({ busy: true })
        api.post('/api/family', { name: name.slice(0, 16) }).then((res) => {
          this.setData({ busy: false })
          this.apply(res.family)
          wx.showToast({ title: '建好了，邀请家人吧', icon: 'none' })
        }).catch((err) => {
          this.setData({ busy: false })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  // ---------- 成员 ----------
  onRenameMe() {
    const me = this.data.me
    wx.showModal({
      title: '家人怎么叫你',
      editable: true,
      placeholderText: '比如：老公、妈妈',
      content: me && me.label && me.label !== '我' ? me.label : '',
      success: (m) => {
        const label = (m.content || '').trim()
        if (!m.confirm || !label) return
        api.patch('/api/family/me', { label: label.slice(0, 8) }).then((res) => {
          this.apply(res.family)
          wx.showToast({ title: '改好了', icon: 'none' })
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  // ---------- 共享清单 ----------
  onShareList() {
    const options = this.data.sharable
    if (!options.length) {
      wx.showToast({ title: '先在清单里记点东西，再来共享', icon: 'none' })
      return
    }
    wx.showActionSheet({
      itemList: options.slice(0, 6),
      success: (r) => {
        const name = options[r.tapIndex]
        api.post('/api/family/lists', { name }).then((res) => {
          this.apply(res.family)
          wx.showToast({ title: '「' + name + '」家人都能看到了', icon: 'none' })
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  onListTap(e) {
    const name = e.currentTarget.dataset.name
    wx.showActionSheet({
      itemList: ['打开清单', '不共享了'],
      success: (r) => {
        if (r.tapIndex === 0) {
          wx.navigateTo({ url: '/pages/records/index?tab=lists' })
          return
        }
        wx.showModal({
          title: '不再共享「' + name + '」？',
          content: '里面的东西各自回到加的人自己的清单里。',
          confirmText: '不共享',
          success: (m) => {
            if (!m.confirm) return
            api.del('/api/family/lists/' + encodeURIComponent(name)).then((res) => {
              this.apply(res.family)
              wx.showToast({ title: '不共享了', icon: 'none' })
            }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
          }
        })
      }
    })
  },

  // ---------- 退出 ----------
  onLeave() {
    const owner = this.data.isOwner
    wx.showModal({
      title: owner ? '解散这个家庭？' : '退出这个家庭？',
      content: owner ? '你是建家庭的人，退出后家庭就解散了，共享清单里的东西各自回到加的人那里。' : '退出后看不到共享清单了，你加过的东西会回到你自己的清单里。',
      confirmText: owner ? '解散' : '退出',
      confirmColor: '#C8553D',
      success: (m) => {
        if (!m.confirm) return
        api.del('/api/family/me').then(() => {
          wx.showToast({ title: owner ? '已解散' : '已退出', icon: 'none' })
          this.apply(null)
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  // ---------- 邀请：分享卡片 ----------
  onShareAppMessage() {
    const f = this.family
    const me = this.data.me
    const who = me && me.label && me.label !== '我' ? me.label : '家人'
    if (!f || !f.invite_token) {
      return { title: currentAgentName() + '：你的私人助理', path: '/pages/chat/index' }
    }
    return {
      title: who + '邀请你加入「' + f.name + '」，一起用共享清单',
      path: '/pages/family/join?token=' + f.invite_token
    }
  }
})
