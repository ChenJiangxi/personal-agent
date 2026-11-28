// 技能：学来的（从你反复做的事里总结的）在前，内置的在后
const api = require('../../utils/api')
const { formatDay } = require('../../utils/time')
const { identity } = require('../../utils/avatar')

function decorate(s) {
  const meta = []
  meta.push(s.use_count ? '用过 ' + s.use_count + ' 次' : '还没用过')
  if (s.last_used_at) meta.push('上次 ' + formatDay(s.last_used_at))
  return Object.assign({}, s, { metaText: meta.join(' · ') })
}

Page({
  data: {
    loading: true,
    error: '',
    agentName: '',
    avatarHappy: '',
    learned: [],
    builtin: []
  },

  onLoad() {
    const id = identity()
    this.setData({ agentName: id.agentName, avatarHappy: id.avatarHappy })
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/skills').then((res) => {
      this.loaded = true
      const items = (res.items || []).map(decorate)
      this.setData({
        loading: false,
        error: '',
        learned: items.filter((s) => !s.builtin),
        builtin: items.filter((s) => s.builtin)
      })
    }).catch((err) => {
      if (this.loaded) {
        this.setData({ loading: false })
        wx.showToast({ title: err.message, icon: 'none' })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  }
})
