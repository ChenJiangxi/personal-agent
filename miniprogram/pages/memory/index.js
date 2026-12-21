// 它了解的你：画像两段（你的要求 / 关于你）可以直接改；下面是记住的事，按「关于你」和各个专属页面、目标、人分组。
// 每条都写着从哪来（哪句原话、哪封邮件、哪张图）、回答时用过几次；过期的、很久没用到的夜里自动收起来，能放回来。
const api = require('../../utils/api')
const { formatDay } = require('../../utils/time')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

const SECTIONS = {
  directives: { title: '你的要求', limit: 1500, placeholder: '比如：提醒要说具体时间；晚上 11 点后别打扰；回复简短' },
  core: { title: '关于你', limit: 2000, placeholder: '比如：在上海工作，工作日 9 点上班；对芒果过敏' }
}
const KIND_LABEL = { preference: '偏好', fact: '事实', plan: '计划', event: '事情' }
const KIND_TONE = { preference: 'tone-persimmon', fact: 'tone-sky', plan: 'tone-amber', event: 'tone-sage' }
const SOURCE_LABEL = {
  chat: '聊天里说的', review: '聊天里说的', page: '你自己写的', email: '来自邮件', saved: '来自收藏',
  doc: '来自文档', journal: '来自日记', photo: '来自你发的图', import: '导入的'
}

function decorate(m) {
  const source = SOURCE_LABEL[m.source] || '聊天里说的'
  const quote = (m.source_text || '').trim()
  return Object.assign({}, m, {
    kindLabel: KIND_LABEL[m.kind] || '事实',
    kindTone: KIND_TONE[m.kind] || 'tone-sky',
    sourceLine: source + (m.source_at_text ? ' · ' + m.source_at_text : ''),
    quote: quote.length > 60 ? quote.slice(0, 60) + '…' : quote,
    useLine: m.use_count ? '回答时用过 ' + m.use_count + ' 次' + (m.last_used_text ? ' · 上次 ' + m.last_used_text : '') : '',
    untilText: m.valid_until ? '到 ' + formatDay(m.valid_until) + ' 为止' : '',
    groupKey: m.scope && m.scope.id ? m.scope.type + ':' + m.scope.id : 'general'
  })
}

// 按服务端给的分组顺序；范围的标题拿不到（比如那个页面删了）就归进「关于你」
function group(items, groups) {
  const order = (groups && groups.length ? groups : [{ key: 'general', title: '关于你' }])
  const known = {}
  order.forEach((g) => { known[g.key] = true })
  return order.map((g) => ({
    key: g.key,
    title: g.title,
    items: items.filter((m) => (known[m.groupKey] ? m.groupKey : 'general') === g.key)
  })).filter((g) => g.items.length)
}

function profileOut(p) {
  const profile = p || {}
  return {
    directives: profile.directives || '',
    core: profile.core || '',
    updatedText: profile.updated_at ? formatDay(profile.updated_at) + ' 更新' : ''
  }
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    avatarHappy: '',
    mode: 'active', // active 记着的 | archived 收起来的
    profile: { directives: '', core: '', updatedText: '' },
    limits: { directives: SECTIONS.directives.limit, core: SECTIONS.core.limit },
    items: [],
    groups: [],
    total: 0,
    archivedCount: 0,
    archived: [],
    archivedLoading: false,
    restoring: 0,
    // 编辑画像：{ section, title, limit, placeholder }
    sheet: null,
    draft: '',
    draftLen: 0,
    over: false,
    changed: false,
    saving: false
  },

  onLoad() {
    this.setData({ avatarHappy: identity().avatarHappy })
    this.load()
  },

  onPullDownRefresh() {
    const p = this.data.mode === 'archived' ? this.loadArchived() : this.load()
    p.then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/memories').then((res) => {
      this.loaded = true
      const items = (res.items || []).map(decorate)
      this.rawGroups = res.groups || []
      this.setData({
        loading: false,
        error: '',
        profile: profileOut(res.profile),
        items,
        groups: group(items, this.rawGroups),
        total: items.length,
        archivedCount: res.archived_count || 0
      })
      navtint.tint(this, null)
    }).catch((err) => {
      if (this.loaded) {
        this.setData({ loading: false })
        wx.showToast({ title: err.message, icon: 'none' })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  // ---------- 收起来的 ----------

  openArchived() {
    this.setData({ mode: 'archived', archived: [], archivedLoading: true })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    this.loadArchived()
  },

  loadArchived() {
    return api.get('/api/memories?archived=1').then((res) => {
      this.setData({ archived: (res.items || []).map(decorate), archivedLoading: false, archivedCount: res.archived_count || 0 })
    }).catch((err) => {
      this.setData({ archivedLoading: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  closeArchived() {
    this.setData({ mode: 'active' })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  onRestore(e) {
    const id = e.currentTarget.dataset.id
    if (!id || this.data.restoring) return
    this.setData({ restoring: id })
    api.post('/api/memories/' + id + '/restore').then(() => {
      const archived = this.data.archived.filter((m) => m.id !== id)
      this.setData({ restoring: 0, archived, archivedCount: Math.max(0, this.data.archivedCount - 1) })
      wx.showToast({ title: '放回来了', icon: 'none' })
      this.load()
    }).catch((err) => {
      this.setData({ restoring: 0 })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 改画像 ----------

  onEdit(e) {
    const section = e.currentTarget.dataset.section
    const cfg = SECTIONS[section]
    if (!cfg) return
    const draft = this.data.profile[section] || ''
    this.setData({
      sheet: { section, title: cfg.title, limit: cfg.limit, placeholder: cfg.placeholder },
      draft,
      draftLen: draft.length,
      over: draft.length > cfg.limit,
      changed: false
    })
  },

  onDraft(e) {
    const draft = e.detail.value || ''
    const sheet = this.data.sheet
    if (!sheet) return
    this.setData({
      draft,
      draftLen: draft.length,
      over: draft.length > sheet.limit,
      changed: draft !== (this.data.profile[sheet.section] || '')
    })
  },

  closeSheet() {
    if (this.data.saving) return
    this.setData({ sheet: null })
  },

  noop() {},

  saveProfile() {
    const sheet = this.data.sheet
    if (!sheet || this.data.saving || this.data.over || !this.data.changed) return
    const section = sheet.section
    this.setData({ saving: true })
    api.patch('/api/memories/profile', { [section]: this.data.draft.trim() }).then((res) => {
      const p = (res && res.profile) || res
      this.setData({ saving: false, sheet: null, profile: profileOut(p) })
      wx.showToast({ title: '已保存', icon: 'none' })
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 忘掉一条 ----------

  onMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['忘掉这条'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = this.data.items
        const next = prev.filter((m) => m.id !== id)
        this.setData({ items: next, groups: group(next, this.rawGroups), total: next.length })
        api.del('/api/memories/' + id).then(() => {
          wx.showToast({ title: '忘掉了', icon: 'none' })
        }).catch((err) => {
          this.setData({ items: prev, groups: group(prev, this.rawGroups), total: prev.length })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
