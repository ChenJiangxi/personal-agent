// 它了解的你：画像两段（怎么做事 / 关于你）可以直接改，下面是按类型分组的记忆条目
const api = require('../../utils/api')
const { formatDay } = require('../../utils/time')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

const SECTIONS = {
  directives: { title: '你希望它怎么做事', limit: 1500, placeholder: '比如：提醒要说具体时间；晚上 11 点后别打扰；回复简短' },
  core: { title: '关于你', limit: 2000, placeholder: '比如：在上海工作，工作日 9 点上班；对芒果过敏' }
}
const KINDS = [
  { key: 'preference', label: '偏好' },
  { key: 'fact', label: '事实' },
  { key: 'plan', label: '计划' },
  { key: 'event', label: '事件' }
]

function decorate(m) {
  return Object.assign({}, m, {
    dayText: formatDay(m.created_at),
    untilText: m.valid_until ? '到 ' + formatDay(m.valid_until) : ''
  })
}

// 不认识的类型归到「事实」
function group(items) {
  const known = {}
  KINDS.forEach((k) => { known[k.key] = true })
  return KINDS.map((k) => ({
    key: k.key,
    label: k.label,
    items: items.filter((m) => (known[m.kind] ? m.kind : 'fact') === k.key)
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
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    agentName: '',
    avatarHappy: '',
    profile: { directives: '', core: '', updatedText: '' },
    limits: { directives: SECTIONS.directives.limit, core: SECTIONS.core.limit },
    items: [],
    groups: [],
    // 编辑画像：{ section, title, limit, placeholder }
    sheet: null,
    draft: '',
    draftLen: 0,
    over: false,
    changed: false,
    saving: false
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
    return api.get('/api/memories').then((res) => {
      this.loaded = true
      const items = (res.items || []).map(decorate)
      this.setData({
        loading: false,
        error: '',
        profile: profileOut(res.profile),
        items,
        groups: group(items)
      })
      navtint.tint(this, 'tone-berry')
    }).catch((err) => {
      if (this.loaded) {
        this.setData({ loading: false })
        wx.showToast({ title: err.message, icon: 'none' })
      } else {
        this.setData({ loading: false, error: err.message })
      }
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
        this.setData({ items: next, groups: group(next) })
        api.del('/api/memories/' + id).then(() => {
          wx.showToast({ title: '已忘掉', icon: 'none' })
        }).catch((err) => {
          this.setData({ items: prev, groups: group(prev) })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
