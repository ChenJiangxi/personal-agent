const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const { decorateSaved } = require('../../utils/format')
const navtint = require('../../utils/navtint')

const KINDS = [
  { key: '', label: '全部' },
  { key: 'link', label: '文章' },
  { key: 'image', label: '图片' },
  { key: 'file', label: '文件' },
  { key: 'note', label: '随手记' }
]
const SEARCH_DELAY = 400

// 行开头的彩色图标：按收藏的类型
const KIND_LEADS = {
  link: { tone: 'tone-amber', icon: '/assets/icons/link.svg' },
  image: { tone: 'tone-sky', icon: '/assets/icons/image.svg' },
  file: { tone: 'tone-sage', icon: '/assets/icons/file.svg' },
  note: { tone: 'tone-berry', icon: '/assets/icons/note.svg' }
}
function kindLead(kind) {
  const l = KIND_LEADS[kind] || KIND_LEADS.link
  return { leadTone: l.tone, leadIcon: l.icon }
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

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
      this.setData({ loading: false, error: '', items: (res.items || []).map(decorateSaved).map((it) => Object.assign(it, kindLead(it.kind))) })
      navtint.tint(this, 'tone-amber')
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
