const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const { decorateSaved } = require('../../utils/format')

const KINDS = [
  { key: '', label: '全部' },
  { key: 'link', label: '文章' },
  { key: 'image', label: '图片' },
  { key: 'file', label: '文件' },
  { key: 'note', label: '随手记' }
]
const SEARCH_DELAY = 400

Page({
  data: {
    kinds: KINDS,
    kind: '',
    q: '',
    loading: true,
    error: '',
    items: [],
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onShow() {
    this.setData({ avatarHappy: identity().avatarHappy })
    this.load()
  },

  onUnload() {
    clearTimeout(this.searchTimer)
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    const seq = (this.seq = (this.seq || 0) + 1)
    return api.get('/api/saved', { q: this.data.q.trim(), kind: this.data.kind }).then((res) => {
      if (seq !== this.seq) return
      this.loaded = true
      this.setData({ loading: false, error: '', items: (res.items || []).map(decorateSaved) })
    }).catch((err) => {
      if (seq !== this.seq) return
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  onQuery(e) {
    this.setData({ q: e.detail.value })
    clearTimeout(this.searchTimer)
    this.searchTimer = setTimeout(() => this.load(), SEARCH_DELAY)
  },

  onSearch() {
    clearTimeout(this.searchTimer)
    this.load()
  },

  onClear() {
    clearTimeout(this.searchTimer)
    this.setData({ q: '' }, () => this.load())
  },

  onKind(e) {
    const kind = e.currentTarget.dataset.kind
    if (kind === this.data.kind) return
    this.setData({ kind }, () => this.load())
  },

  openItem(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/saved/detail?id=' + id })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
