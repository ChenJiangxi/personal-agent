// 一个搜索框找所有东西：提醒、清单、记忆、身边的人、收藏、文档、日记、发来过的文件、聊天记录。
// 后台是 GET /api/search（提醒和清单按字面找，其余用聊天里「回想」那一套）。邮件不在这里找：要连邮箱，慢。
const api = require('../../utils/api')

const DEBOUNCE_MS = 300

const SOURCE_LOOK = {
  reminders: { clay: 'remind', tone: 'tone-persimmon' },
  lists: { clay: 'lists', tone: 'tone-berry' },
  memory: { clay: 'memory', tone: 'tone-lilac' },
  people: { clay: 'people', tone: 'tone-coral' },
  saved: { clay: 'saved', tone: 'tone-amber' },
  docs: { clay: 'docs', tone: 'tone-sky' },
  journal: { clay: 'journal', tone: 'tone-sage' },
  chat: { clay: 'abilities', tone: 'tone-mint' }
}

const SCOPES = [
  { key: 'reminders', label: '提醒', clay: 'remind', tone: 'tone-persimmon', tab: '/pages/board/index' },
  { key: 'lists', label: '清单', clay: 'lists', tone: 'tone-berry', url: '/pages/records/index?tab=lists' },
  { key: 'saved', label: '收藏', clay: 'saved', tone: 'tone-amber', url: '/pages/saved/index' },
  { key: 'people', label: '亲友', clay: 'people', tone: 'tone-coral', url: '/pages/people/index' },
  { key: 'docs', label: '文档', clay: 'docs', tone: 'tone-sky', url: '/pages/records/index?tab=docs' },
  { key: 'memory', label: '记忆', clay: 'memory', tone: 'tone-lilac', url: '/pages/memory/index' }
]

const SUGGESTIONS = ['房租', '生日', '账单', '面试', '请假条', '体检']

// 每一类点了去哪
function target(source, ref) {
  ref = ref || {}
  switch (source) {
    case 'reminders': return { tab: '/pages/board/index' }
    case 'lists': return { url: '/pages/records/index?tab=lists' }
    case 'memory': return { url: '/pages/memory/index' }
    case 'people': return ref.person_id ? { url: '/pages/person/index?id=' + ref.person_id } : { url: '/pages/people/index' }
    case 'saved': return ref.item_id ? { url: '/pages/saved/detail?id=' + ref.item_id } : { url: '/pages/saved/index' }
    case 'docs': return ref.doc_id ? { url: '/pages/doc/index?id=' + ref.doc_id } : { url: '/pages/records/index?tab=docs' }
    case 'journal': return { url: '/pages/journal/index' + (ref.day ? '?day=' + ref.day : '') }
    default: return { tab: '/pages/chat/index' } // 聊天记录、发来过的文件：回到聊天
  }
}

Page({
  data: {
    q: '',
    searching: false,
    searched: '',
    groups: [],
    error: '',
    scopes: SCOPES,
    suggestions: SUGGESTIONS
  },

  // 别的页面可以带着词进来：/pages/search/index?q=房租
  onLoad(options) {
    this.seq = 0
    const q = options && options.q ? decodeURIComponent(options.q).trim() : ''
    if (q) {
      this.setData({ q })
      this.run(q)
    }
  },

  onInput(e) {
    const q = (e.detail.value || '').trim()
    this.setData({ q })
    clearTimeout(this.timer)
    if (!q) {
      this.setData({ groups: [], searched: '', error: '', searching: false })
      return
    }
    this.timer = setTimeout(() => this.run(q), DEBOUNCE_MS)
  },

  onConfirm() {
    clearTimeout(this.timer)
    if (this.data.q) this.run(this.data.q)
  },

  onClear() {
    clearTimeout(this.timer)
    this.setData({ q: '', groups: [], searched: '', error: '', searching: false })
  },

  onPickSuggestion(e) {
    const q = e.currentTarget.dataset.q || ''
    if (!q) return
    clearTimeout(this.timer)
    this.setData({ q })
    this.run(q)
  },

  onScopeTap(e) {
    const { url, tab } = e.currentTarget.dataset
    if (tab) wx.switchTab({ url: tab })
    else if (url) wx.navigateTo({ url })
  },

  run(q) {
    const seq = ++this.seq // 打字快时只认最后一次的结果
    this.setData({ searching: true, error: '' })
    api.get('/api/search', { q }).then((res) => {
      if (seq !== this.seq) return
      const groups = (res.groups || []).map((g) => {
        const look = SOURCE_LOOK[g.source] || SOURCE_LOOK.chat
        return Object.assign({}, g, look, {
          items: (g.items || []).map((it, i) => Object.assign({ key: g.source + i }, it))
        })
      })
      this.setData({ groups, searched: q, searching: false })
    }).catch((err) => {
      if (seq !== this.seq) return
      this.setData({ searching: false, searched: q, groups: [], error: (err && err.message) || '没搜成，再试一次' })
    })
  },

  onOpen(e) {
    const { gi, ii } = e.currentTarget.dataset
    const g = this.data.groups[gi]
    const it = g && g.items[ii]
    if (!it) return
    const t = target(g.source, it.ref)
    if (t.tab) wx.switchTab({ url: t.tab })
    else wx.navigateTo({ url: t.url })
  },

  // 没找到：交给聊天去翻（它还能翻邮件）
  onAsk() {
    getApp().globalData.chatDraft = '帮我找找：' + this.data.searched
    getApp().globalData.chatDraftSend = true
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
