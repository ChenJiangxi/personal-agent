// 关注的话题（第十二批）：每天早上替你查一次，结果放进早报的「你关注的」。最多 5 个。
// 卡片上：开关、搜什么、最近一次查到的几条（点一条复制链接）、「现在查一次」（每个话题 1 小时一次）。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

const MAX_TOPICS = 5

function decorate(t) {
  const latest = t.latest || null
  return Object.assign({}, t, {
    queryText: t.query && t.query !== t.title ? t.query : '',
    latestText: latest ? latest.day_text + ' 查的' : '',
    items: latest ? (latest.items || []).slice(0, 4) : [],
    refreshing: false
  })
}

function emptyForm() {
  return { id: null, title: '', query: '' }
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    items: [],
    examples: [],
    onCount: 0,
    room: MAX_TOPICS,
    sheet: false,
    form: emptyForm(),
    busy: false,
    busyId: null,
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onLoad() {
    this.setData(identity())
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return api.get('/api/topics').then((res) => {
      this.apply(res.items || [], res.examples)
      navtint.tint(this, 'tone-sky')
    }).catch((err) => {
      if (this.data.items.length) return
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  apply(raw, examples) {
    const items = raw.map(decorate)
    const update = {
      loading: false,
      error: '',
      items,
      onCount: items.filter((t) => t.enabled).length,
      room: Math.max(0, MAX_TOPICS - items.length)
    }
    if (examples) update.examples = examples.filter((x) => !items.some((t) => t.title === x.title))
    this.setData(update)
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  indexOf(id) {
    return this.data.items.findIndex((t) => t.id === id)
  },

  noop() {},

  onToggle(e) {
    const id = e.currentTarget.dataset.id
    const idx = this.indexOf(id)
    if (idx < 0 || this.data.busyId) return
    const enabled = !!e.detail.value
    const key = 'items[' + idx + '].enabled'
    this.setData({ [key]: enabled, busyId: id, onCount: this.data.onCount + (enabled ? 1 : -1) })
    api.patch('/api/topics/' + id, { enabled }).then((t) => {
      this.setData({ ['items[' + idx + ']']: decorate(t), busyId: null })
      wx.showToast({ title: enabled ? '早报里会有它' : '先不查了，话题还留着', icon: 'none' })
    }).catch((err) => {
      this.setData({ [key]: !enabled, busyId: null, onCount: this.data.onCount + (enabled ? -1 : 1) })
      wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' })
    })
  },

  onRefresh(e) {
    const id = e.currentTarget.dataset.id
    const idx = this.indexOf(id)
    if (idx < 0 || this.data.items[idx].refreshing) return
    this.setData({ ['items[' + idx + '].refreshing']: true })
    api.post('/api/topics/' + id + '/refresh').then((t) => {
      this.setData({ ['items[' + idx + ']']: decorate(t) })
      const n = ((t.latest || {}).items || []).length
      wx.showToast({ title: n ? '查到 ' + n + ' 条' : '这次没查到新东西', icon: 'none' })
    }).catch((err) => {
      this.setData({ ['items[' + idx + '].refreshing']: false })
      wx.showToast({ title: (err && err.message) || '没查成，稍后再试', icon: 'none' })
    })
  },

  // 点一条：复制链接，到浏览器里打开
  onItem(e) {
    const url = e.currentTarget.dataset.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '链接已复制，可以在浏览器里打开', icon: 'none' })
    })
  },

  onMore(e) {
    const id = e.currentTarget.dataset.id
    const t = this.data.items[this.indexOf(id)]
    if (!t) return
    wx.showActionSheet({
      itemList: ['改一下', '不再关注'],
      itemColor: '#1A1917',
      success: (r) => {
        if (r.tapIndex === 0) {
          this.setData({ sheet: true, form: { id: t.id, title: t.title, query: t.query || '' } })
        } else if (r.tapIndex === 1) {
          this.remove(t)
        }
      }
    })
  },

  remove(t) {
    wx.showModal({
      title: '不再关注「' + t.title + '」？',
      content: '早报里就不再有它了',
      confirmText: '不再关注',
      confirmColor: '#C2412E',
      success: (r) => {
        if (!r.confirm) return
        api.del('/api/topics/' + t.id).then(() => {
          this.apply(this.data.items.filter((x) => x.id !== t.id))
          wx.showToast({ title: '不再关注了', icon: 'none' })
        }).catch((err) => wx.showToast({ title: (err && err.message) || '没删成', icon: 'none' }))
      }
    })
  },

  // ---------- 添加 / 修改 ----------

  onAdd() {
    if (!this.data.room) {
      wx.showToast({ title: '最多关注 ' + MAX_TOPICS + ' 个，先停掉或删掉一个', icon: 'none' })
      return
    }
    this.setData({ sheet: true, form: emptyForm() })
  },

  closeForm() {
    if (this.data.busy) return
    this.setData({ sheet: false })
  },

  onTitle(e) {
    this.setData({ 'form.title': e.detail.value })
  },

  onQuery(e) {
    this.setData({ 'form.query': e.detail.value })
  },

  onSave() {
    const f = this.data.form
    const title = (f.title || '').trim()
    if (!title) {
      wx.showToast({ title: '先写关注什么', icon: 'none' })
      return
    }
    const body = { title, query: (f.query || '').trim() || undefined }
    this.setData({ busy: true })
    const req = f.id ? api.patch('/api/topics/' + f.id, body) : api.post('/api/topics', body)
    req.then((t) => {
      const items = f.id
        ? this.data.items.map((x) => (x.id === t.id ? t : x))
        : this.data.items.concat([t])
      this.setData({ busy: false, sheet: false })
      this.apply(items, this.data.examples)
      wx.showToast({ title: f.id ? '改好了' : '关注了，明早早报里给你', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: (err && err.message) || '没存上', icon: 'none' })
    })
  },

  // 点一个例子：直接关注
  onExample(e) {
    const x = this.data.examples[e.currentTarget.dataset.index]
    if (!x || this.data.busy) return
    if (!this.data.room) {
      wx.showToast({ title: '最多关注 ' + MAX_TOPICS + ' 个', icon: 'none' })
      return
    }
    this.setData({ busy: true })
    api.post('/api/topics', { title: x.title, query: x.query }).then((t) => {
      this.setData({ busy: false })
      this.apply(this.data.items.concat([t]), this.data.examples)
      wx.showToast({ title: '关注了，明早早报里给你', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: (err && err.message) || '没关注上', icon: 'none' })
    })
  }
})
