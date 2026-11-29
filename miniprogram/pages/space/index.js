const api = require('../../utils/api')
const md = require('../../utils/markdown')
const cal = require('../../utils/calendar')
const {
  decorateSpace, decorateGoal, decorateReminder, decorateSaved, decorateDoc, decorateBill, formatMoney, daysLeftText
} = require('../../utils/format')
const { spaceTone } = require('../../utils/tones')
const navtint = require('../../utils/navtint')

// 专属页面图标 → 页头用的软陶图标
const SPACE_CLAY = {
  home: 'family', travel: 'calendar', school: 'docs', heart: 'memory', money: 'money',
  list: 'lists', star: 'spaces', work: 'docs', health: 'habits'
}

// 每种块整理成页面要的样子。live 块的数据服务端已经填好，这里只做显示用的文字
function decorateBlock(b) {
  if (!b || !b.type) return null
  const x = Object.assign({}, b, { key: b.id || b.type })
  switch (b.type) {
    case 'text':
      x.md = md.parse(b.text || '')
      break
    case 'countdown': {
      const n = typeof b.days_left === 'number' ? b.days_left : null
      x.num = n === null ? '' : String(Math.abs(n))
      x.unit = n === 0 ? '' : (n < 0 ? '天前' : '天')
      x.today = n === 0
      x.past = n !== null && n < 0
      break
    }
    case 'checklist': {
      const items = b.items || []
      x.items = items
      x.doneCount = items.filter((i) => i.done).length
      x.countText = items.length ? x.doneCount + '/' + items.length : ''
      x.donePct = items.length ? Math.round(x.doneCount / items.length * 100) : 0
      break
    }
    case 'table':
      x.columns = b.columns || []
      x.rows = (b.rows || []).map((r, ri) => ({ key: 'r' + ri, cells: (r || []).map((c, ci) => ({ key: ci, text: c === null || c === undefined ? '' : String(c) })) }))
      break
    case 'contacts':
    case 'links':
      x.items = (b.items || []).map((it, i) => Object.assign({ key: i }, it, {
        host: it.url ? String(it.url).replace(/^https?:\/\/(www\.)?/, '').split('/')[0] : ''
      }))
      break
    case 'list':
      x.items = (b.items || []).map((it) => Object.assign({}, it, { byText: it.by ? it.by + '加的' : '' }))
      x.openCount = x.items.filter((i) => !i.done).length
      break
    case 'reminders':
      x.items = (b.items || []).map(decorateReminder)
      break
    case 'goal':
      x.goal = b.goal ? decorateGoal(b.goal) : null
      break
    case 'dates':
      x.items = (b.items || []).map((d, i) => Object.assign({ key: i }, d, {
        leftText: typeof d.days_left === 'number' ? daysLeftText(d.days_left) : '',
        soon: typeof d.days_left === 'number' && d.days_left <= 7
      }))
      break
    case 'saved':
      x.items = (b.items || []).map(decorateSaved)
      break
    case 'docs':
      x.items = (b.items || []).map(decorateDoc)
      break
    case 'money': {
      const budget = b.budget || 0
      const pct = budget ? Math.round((b.month_total || 0) / budget * 100) : 0
      x.totalText = formatMoney(b.month_total || 0)
      x.budgetText = budget ? '预算 ¥' + formatMoney(budget) : ''
      x.pct = pct
      x.barPct = Math.min(100, pct)
      x.over = budget && pct >= 100
      x.bills = (b.bills_due || []).map(decorateBill)
      break
    }
    default:
      break
  }
  return x
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    id: null,
    loading: true,
    error: '',
    space: null,
    blocks: []
  },

  onLoad(options) {
    const id = Number(options && options.id) || null
    this.raw = null
    this.setData({ id })
    if (!id) {
      this.setData({ loading: false, error: '没找到这个页面' })
      return
    }
    this.load()
  },

  onShow() {
    // 从清单、目标、收藏详情回来时，live 块的数据可能变了
    if (this.raw) this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    this.setData({ loading: !this.raw, error: '' })
    return api.get('/api/spaces/' + this.data.id).then((sp) => this.apply(sp)).catch((err) => {
      this.setData({ loading: false, error: this.raw ? '' : err.message })
      if (this.raw) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  apply(sp) {
    this.raw = sp
    wx.setNavigationBarTitle({ title: sp.title || '专属页面' })
    this.setData({
      loading: false,
      space: decorateSpace(sp),
      tone: spaceTone(sp.icon),
      clay: '/assets/clay/' + (SPACE_CLAY[sp.icon] || 'spaces') + '.png',
      blocks: (sp.blocks || []).map(decorateBlock).filter(Boolean)
    })
    navtint.tint(this, this.data.tone)
  },

  onRetry() {
    this.load()
  },

  blockIndex(blockId) {
    return this.data.blocks.findIndex((b) => b.id === blockId)
  },

  // ---------- 勾选：页面自己的待办 ----------
  onCheck(e) {
    const { block, item } = e.currentTarget.dataset
    const bi = this.blockIndex(block)
    if (bi < 0) return
    const b = this.data.blocks[bi]
    const ii = b.items.findIndex((i) => i.id === item)
    if (ii < 0) return
    const done = !b.items[ii].done
    const items = b.items.map((it, k) => (k === ii ? Object.assign({}, it, { done }) : it))
    const doneCount = items.filter((i) => i.done).length
    this.setData({
      ['blocks[' + bi + '].items']: items,
      ['blocks[' + bi + '].doneCount']: doneCount,
      ['blocks[' + bi + '].countText']: doneCount + '/' + items.length,
      ['blocks[' + bi + '].donePct']: Math.round(doneCount / items.length * 100)
    })
    if (done) wx.vibrateShort({ type: 'light' })
    api.post('/api/spaces/' + this.data.id + '/check', { block_id: block, item_id: item, done })
      .then((sp) => this.apply(sp))
      .catch((err) => {
        wx.showToast({ title: err.message, icon: 'none' })
        this.load()
      })
  },

  // ---------- 勾选：实时清单 ----------
  onListCheck(e) {
    const { block, id } = e.currentTarget.dataset
    const bi = this.blockIndex(block)
    if (bi < 0) return
    const items = this.data.blocks[bi].items
    const ii = items.findIndex((i) => i.id === id)
    if (ii < 0) return
    const done = !items[ii].done
    this.setData({ ['blocks[' + bi + '].items[' + ii + '].done']: done })
    if (done) wx.vibrateShort({ type: 'light' })
    api.patch('/api/lists/items/' + id, { done }).catch((err) => {
      this.setData({ ['blocks[' + bi + '].items[' + ii + '].done']: !done })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 勾选：目标步骤 ----------
  onStepCheck(e) {
    const { block, step } = e.currentTarget.dataset
    const bi = this.blockIndex(block)
    if (bi < 0) return
    const g = this.data.blocks[bi].goal
    if (!g) return
    const si = g.steps.findIndex((s) => s.id === step)
    if (si < 0) return
    const done = !g.steps[si].done
    this.setData({ ['blocks[' + bi + '].goal.steps[' + si + '].done']: done })
    if (done) wx.vibrateShort({ type: 'light' })
    api.patch('/api/goals/' + g.id + '/steps/' + step, { done }).then((goal) => {
      this.setData({ ['blocks[' + bi + '].goal']: decorateGoal(goal) })
    }).catch((err) => {
      this.setData({ ['blocks[' + bi + '].goal.steps[' + si + '].done']: !done })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 备注：失焦保存 ----------
  onNoteBlur(e) {
    const block = e.currentTarget.dataset.block
    const text = e.detail.value || ''
    const bi = this.blockIndex(block)
    if (bi < 0 || this.data.blocks[bi].text === text) return
    this.setData({ ['blocks[' + bi + '].text']: text })
    api.patch('/api/spaces/' + this.data.id + '/blocks/' + block, { text }).then(() => {
      wx.showToast({ title: '存好了', icon: 'none' })
    }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
  },

  // ---------- 联系人、链接 ----------
  onCall(e) {
    const phone = e.currentTarget.dataset.phone
    if (phone) wx.makePhoneCall({ phoneNumber: String(phone), fail: () => {} })
  },

  onLink(e) {
    const url = e.currentTarget.dataset.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '链接已复制，到浏览器里打开', icon: 'none' })
    })
  },

  // ---------- 跳到别处 ----------
  onReminder(e) {
    const { block, index } = e.currentTarget.dataset
    const bi = this.blockIndex(block)
    const r = bi >= 0 ? this.data.blocks[bi].items[index] : null
    if (!r) return
    wx.showActionSheet({
      itemList: ['加到手机日历'],
      success: (res) => { if (res.tapIndex === 0) cal.addReminder(r) }
    })
  },

  openGoal(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  openPerson(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/person/index?id=' + id })
  },

  openSaved(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/saved/detail?id=' + id })
  },

  openDoc(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/doc/index?id=' + id })
  },

  openMoney() {
    wx.navigateTo({ url: '/pages/money/index' })
  },

  openLists() {
    wx.navigateTo({ url: '/pages/records/index?tab=lists' })
  },

  // 想加什么：回聊天说
  onAsk() {
    const title = (this.raw && this.raw.title) || ''
    getApp().draftToChat('在《' + title + '》页面里加')
  },

  // ---------- 更多 ----------
  onMore() {
    if (!this.raw) return
    const pinned = !!this.raw.pinned
    wx.showActionSheet({
      itemList: [pinned ? '不钉在资料页了' : '钉在资料页最上面', '改标题', '删除这个页面'],
      success: (r) => {
        if (r.tapIndex === 0) this.patchSpace({ pinned: !pinned }, pinned ? '取消钉住了' : '钉好了')
        else if (r.tapIndex === 1) this.rename()
        else if (r.tapIndex === 2) this.remove()
      }
    })
  },

  patchSpace(body, done) {
    return api.patch('/api/spaces/' + this.data.id, body).then((sp) => {
      this.apply(sp)
      if (done) wx.showToast({ title: done, icon: 'none' })
    }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
  },

  rename() {
    wx.showModal({
      title: '改标题',
      editable: true,
      placeholderText: '比如：搬家',
      content: (this.raw && this.raw.title) || '',
      success: (m) => {
        const title = (m.content || '').trim()
        if (m.confirm && title) this.patchSpace({ title: title.slice(0, 40) }, '改好了')
      }
    })
  },

  remove() {
    wx.showModal({
      title: '删除这个页面？',
      content: '页面上自己的待办和备注会一起删掉；里面引用的清单、目标、收藏不受影响。',
      confirmText: '删除',
      confirmColor: '#C8553D',
      success: (m) => {
        if (!m.confirm) return
        api.del('/api/spaces/' + this.data.id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
          setTimeout(() => wx.navigateBack(), 400)
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  }
})
