// 约定：「下次提到 X，提醒我 Y」。生效中的可以取消
const api = require('../../utils/api')
const { formatDay } = require('../../utils/time')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

const STATE = {
  armed: { text: '生效中', tone: 'c-ok' },
  done: { text: '已用完', tone: 'c-3' },
  cancelled: { text: '已取消', tone: 'c-3' },
  expired: { text: '已过期', tone: 'c-3' }
}

function decorate(it) {
  const st = STATE[it.state] || { text: it.state || '', tone: 'c-3' }
  const meta = [st.text]
  if (it.max_fires) meta.push('提醒过 ' + (it.fires || 0) + '/' + it.max_fires + ' 次')
  if (it.state === 'armed' && it.expires_at) meta.push('到 ' + formatDay(it.expires_at))
  return Object.assign({}, it, {
    triggers: it.triggers || [],
    armed: it.state === 'armed',
    stateTone: st.tone,
    metaText: meta.join(' · '),
    busy: false
  })
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    avatarHappy: '',
    items: []
  },

  onLoad() {
    this.setData({ avatarHappy: identity().avatarHappy })
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/intents').then((res) => {
      this.loaded = true
      // 生效中的在前
      const items = (res.items || []).map(decorate)
      items.sort((a, b) => (b.armed ? 1 : 0) - (a.armed ? 1 : 0))
      this.setData({ loading: false, error: '', items })
      navtint.tint(this, 'tone-lilac')
    }).catch((err) => {
      if (this.loaded) {
        this.setData({ loading: false })
        wx.showToast({ title: err.message, icon: 'none' })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  onCancel(e) {
    const id = e.currentTarget.dataset.id
    const index = this.data.items.findIndex((it) => it.id === id)
    if (index < 0) return
    const prev = this.data.items[index]
    this.setData({ ['items[' + index + '].busy']: true })
    api.del('/api/intents/' + id).then(() => {
      this.setData({ ['items[' + index + ']']: decorate(Object.assign({}, prev, { state: 'cancelled' })) })
      wx.showToast({ title: '已取消', icon: 'none' })
    }).catch((err) => {
      this.setData({ ['items[' + index + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
