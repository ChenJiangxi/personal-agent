const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const subscribe = require('../../utils/subscribe')
const { formatDayLong, formatClock, dayKey } = require('../../utils/time')
const { formatMoney, decorateGoal, decorateDoc } = require('../../utils/format')
const { nameTone } = require('../../utils/tones')

const TABS = [
  { key: 'goals', label: '目标' },
  { key: 'lists', label: '清单' },
  { key: 'expenses', label: '账本' },
  { key: 'habits', label: '习惯' },
  { key: 'docs', label: '文档' }
]
const CATEGORIES = ['餐饮', '交通', '购物', '日用', '住房', '娱乐', '医疗', '学习', '人情', '其他']

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

function pad(n) {
  return n < 10 ? '0' + n : '' + n
}

function thisMonth() {
  const d = new Date()
  return d.getFullYear() + '-' + pad(d.getMonth() + 1)
}

function shiftMonth(month, delta) {
  const [y, m] = month.split('-').map(Number)
  const d = new Date(y, m - 1 + delta, 1)
  return d.getFullYear() + '-' + pad(d.getMonth() + 1)
}

function monthLabel(month) {
  const [y, m] = month.split('-').map(Number)
  return y === new Date().getFullYear() ? m + '月' : y + '年' + m + '月'
}

// 清单：未完成在前，已完成折叠到组尾。sharedNames：家庭共享的清单名
function decorateLists(lists, openDone, sharedNames) {
  return (lists || []).map((l) => {
    const items = (l.items || []).map((i) => Object.assign({}, i, {
      byText: i.by ? i.by + '加的' : '',
      dueLate: !!(i.due_text && i.due_text.indexOf('已过') === 0)
    }))
    return {
      name: l.name,
      shared: (sharedNames || []).indexOf(l.name) >= 0 || items.some((i) => i.shared),
      open: items.filter((i) => !i.done),
      done: items.filter((i) => i.done),
      showDone: !!(openDone && openDone[l.name])
    }
  })
}

function decorateExpenses(res) {
  const total = Number(res.total) || 0
  const cats = (res.by_category || []).slice().sort((a, b) => b.total - a.total)
  const bar = cats.map((c, i) => ({
    category: c.category,
    totalText: formatMoney(c.total),
    pct: total ? Math.max(2, Math.round((c.total / total) * 1000) / 10) : 0,
    seg: nameTone(c.category) // 第三版：每个分类一种固定颜色，条、图例、流水行一致
  }))
  const groups = []
  const index = {}
  ;(res.items || []).forEach((e) => {
    const key = dayKey(e.spent_at)
    if (index[key] === undefined) {
      index[key] = groups.length
      groups.push({ key: 'd' + key, sort: key, label: formatDayLong(e.spent_at), total: 0, items: [] })
    }
    const g = groups[index[key]]
    g.total += Number(e.amount) || 0
    g.items.push(Object.assign({}, e, {
      amountText: formatMoney(e.amount), clock: formatClock(e.spent_at),
      tone: nameTone(e.category), initial: String(e.category || '其').slice(0, 1)
    }))
  })
  groups.sort((a, b) => b.sort - a.sort)
  groups.forEach((g) => { g.totalText = formatMoney(g.total) })
  return { totalText: formatMoney(total), bar, groups, count: (res.items || []).length }
}

function decorateHabit(h) {
  const last7 = (h.last7 || []).slice(-7)
  while (last7.length < 7) last7.unshift(false)
  const weekOn = last7.filter(Boolean).length
  return Object.assign({}, h, {
    dots: last7.map((on, i) => ({ on, today: i === 6 })),
    weekOn,
    weekPct: Math.round(weekOn / 7 * 100)
  })
}

// 目标：进行中的在上面（下一步有截止日期且更早的排前面），完成和放弃的收在底部
function splitGoals(items) {
  const all = (items || []).map(decorateGoal)
  const active = all.filter((g) => g.status === 'active')
  active.sort((a, b) => {
    const da = (a.next_step && a.next_step.due) || '9999'
    const db = (b.next_step && b.next_step.due) || '9999'
    return da < db ? -1 : da > db ? 1 : 0
  })
  const closed = all.filter((g) => g.status !== 'active')
  closed.sort((a, b) => ((b.finished_at || b.updated_at || '') > (a.finished_at || a.updated_at || '') ? 1 : -1))
  return { active, closed }
}


// 今天往后数 n 天的日期 YYYY-MM-DD（手机本地日期）
function dayOffset(n) {
  const d = new Date(Date.now() + n * 86400000)
  const p = (x) => (x < 10 ? '0' : '') + x
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
}

Page({
  data: {
    tabs: TABS,
    tab: 'lists', // 默认清单：没有目标的人一进来不会看到空页面；目标从「今天」和聊天卡片也能直接进

    // 目标
    goalsLoading: true,
    goalsError: '',
    goals: [],
    closedGoals: [],
    showClosed: false,
    // 文档
    docsLoading: true,
    docsError: '',
    docs: [],

    // 清单
    listsLoading: true,
    listsError: '',
    lists: [],
    drafts: {}, // 每个清单底部输入框里的字
    // 账本
    month: thisMonth(),
    monthText: monthLabel(thisMonth()),
    isThisMonth: true,
    expLoading: true,
    expError: '',
    exp: null,
    // 习惯
    habitsLoading: true,
    habitsError: '',
    habits: [],

    // 底部表单：expense | habit
    sheet: '',
    categories: CATEGORIES,
    form: { amount: '', category: '餐饮', note: '', name: '', remind: false, time: '08:00' },
    saving: false,
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onLoad(options) {
    if (options && options.tab && TABS.some((t) => t.key === options.tab)) this.setData({ tab: options.tab })
  },

  onShow() {
    const app = getApp()
    if (app.needsConsent()) {
      app.openConsent()
      return
    }
    app.guardOnboarding()
    this.setData({ avatarHappy: identity().avatarHappy })
    subscribe.refresh()
    this.loadCurrent()
  },

  onPullDownRefresh() {
    this.loadCurrent().then(() => wx.stopPullDownRefresh())
  },

  onTab(e) {
    const tab = e.currentTarget.dataset.tab
    if (tab === this.data.tab) return
    this.setData({ tab }, () => this.loadCurrent())
  },

  loadCurrent() {
    const tab = this.data.tab
    if (tab === 'goals') return this.loadGoals()
    if (tab === 'lists') return this.loadLists()
    if (tab === 'expenses') return this.loadExpenses()
    if (tab === 'docs') return this.loadDocs()
    return this.loadHabits()
  },

  // ---------- 目标 ----------

  loadGoals() {
    const empty = !this.data.goals.length && !this.data.closedGoals.length
    if (empty) this.setData({ goalsLoading: true, goalsError: '' })
    return api.get('/api/goals', { status: 'all' }).then((res) => {
      const { active, closed } = splitGoals(res.items)
      this.setData({ goals: active, closedGoals: closed, goalsLoading: false, goalsError: '' })
    }).catch((err) => {
      this.setData({ goalsLoading: false, goalsError: empty ? err.message : '' })
      if (!empty) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  toggleClosed() {
    this.setData({ showClosed: !this.data.showClosed })
  },

  openGoal(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  // ---------- 文档 ----------

  loadDocs() {
    if (!this.data.docs.length) this.setData({ docsLoading: true, docsError: '' })
    return api.get('/api/docs').then((res) => {
      this.setData({ docs: (res.items || []).map(decorateDoc), docsLoading: false, docsError: '' })
    }).catch((err) => {
      this.setData({ docsLoading: false, docsError: this.data.docs.length ? '' : err.message })
      if (this.data.docs.length) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openDoc(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/doc/index?id=' + id })
  },

  // ---------- 清单 ----------

  openDoneMap() {
    const map = {}
    this.data.lists.forEach((l) => { if (l.showDone) map[l.name] = true })
    return map
  },

  loadLists() {
    if (!this.data.lists.length) this.setData({ listsLoading: true, listsError: '' })
    return Promise.all([
      api.get('/api/lists'),
      api.get('/api/family').catch(() => null)
    ]).then(([res, fam]) => {
      this.family = (fam && fam.family) || null
      // 本地新建、还没加东西的空清单保留着
      const fresh = decorateLists(res.lists, this.openDoneMap(), this.family ? this.family.lists : [])
      const names = fresh.map((l) => l.name)
      const localEmpty = this.data.lists.filter((l) => !l.open.length && !l.done.length && names.indexOf(l.name) < 0)
      this.setData({ lists: fresh.concat(localEmpty), listsLoading: false, listsError: '' })
    }).catch((err) => {
      this.setData({ listsLoading: false, listsError: this.data.lists.length ? '' : err.message })
      if (this.data.lists.length) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  findItem(id) {
    for (let li = 0; li < this.data.lists.length; li++) {
      const l = this.data.lists[li]
      const oi = l.open.findIndex((i) => i.id === id)
      if (oi >= 0) return { li, field: 'open', ii: oi, item: l.open[oi] }
      const di = l.done.findIndex((i) => i.id === id)
      if (di >= 0) return { li, field: 'done', ii: di, item: l.done[di] }
    }
    return null
  },

  // 勾选：乐观更新，失败恢复。完成的移到组尾，取消完成的放回未完成末尾
  onToggleItem(e) {
    const id = e.currentTarget.dataset.id
    const found = this.findItem(id)
    if (!found) return
    const prev = this.data.lists
    const lists = prev.map((l) => Object.assign({}, l, { open: l.open.slice(), done: l.done.slice() }))
    const l = lists[found.li]
    const item = Object.assign({}, found.item, { done: !found.item.done })
    l[found.field].splice(found.ii, 1)
    if (item.done) l.done.unshift(item)
    else l.open.push(item)
    this.setData({ lists })
    api.patch('/api/lists/items/' + id, { done: item.done }).catch((err) => {
      this.setData({ lists: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onToggleDone(e) {
    const i = e.currentTarget.dataset.index
    this.setData({ ['lists[' + i + '].showDone']: !this.data.lists[i].showDone })
  },

  onDraft(e) {
    const name = e.currentTarget.dataset.list
    this.setData({ drafts: Object.assign({}, this.data.drafts, { [name]: e.detail.value }) })
  },

  onAddItem(e) {
    const name = e.currentTarget.dataset.list
    const content = ((this.data.drafts[name]) || (e.detail && e.detail.value) || '').trim()
    if (!content) return
    const li = this.data.lists.findIndex((l) => l.name === name)
    if (li < 0) return
    const temp = { id: 'tmp' + Date.now(), list: name, content, done: false }
    this.setData({
      ['lists[' + li + '].open']: this.data.lists[li].open.concat([temp]),
      drafts: Object.assign({}, this.data.drafts, { [name]: '' })
    })
    api.post('/api/lists/items', { list: name, content }).then((item) => {
      const found = this.findItem(temp.id)
      if (found) this.setData({ ['lists[' + found.li + '].' + found.field + '[' + found.ii + ']']: item })
    }).catch((err) => {
      const found = this.findItem(temp.id)
      if (found) {
        const arr = this.data.lists[found.li][found.field].filter((i) => i.id !== temp.id)
        this.setData({
          ['lists[' + found.li + '].' + found.field]: arr,
          drafts: Object.assign({}, this.data.drafts, { [name]: content })
        })
      }
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onItemMore(e) {
    const id = e.currentTarget.dataset.id
    if (String(id).indexOf('tmp') === 0) return
    // 专注做这件；改哪天做（出现在那天「今天」页的「今天要做」里）；删除。做完的只能删
    const found = this.findItem(id)
    const done = !!(found && found.field === 'done')
    wx.showActionSheet({
      itemList: done ? ['删除'] : ['专注做这件', '今天做', '明天做', '不定哪天', '删除'],
      success: (r) => {
        if (done) r = { tapIndex: 4 }
        if (r.tapIndex === 0) {
          const title = found ? found.item.content : ''
          wx.navigateTo({ url: '/pages/focus/index?item_id=' + id + '&title=' + encodeURIComponent(title) })
          return
        }
        if (r.tapIndex < 4) {
          this.setDue(id, r.tapIndex === 3 ? '' : dayOffset(r.tapIndex - 1))
          return
        }
        const prev = this.data.lists
        const lists = prev.map((l) => Object.assign({}, l, {
          open: l.open.filter((i) => i.id !== id),
          done: l.done.filter((i) => i.id !== id)
        }))
        this.setData({ lists })
        api.del('/api/lists/items/' + id).catch((err) => {
          this.setData({ lists: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  setDue(id, due) {
    api.patch('/api/lists/items/' + id, { due }).then((item) => {
      const lists = this.data.lists.map((l) => Object.assign({}, l, {
        open: l.open.map((i) => i.id !== id ? i : Object.assign({}, i, {
          due: item.due, due_text: item.due_text, dueLate: !!(item.due_text && item.due_text.indexOf('已过') === 0)
        }))
      }))
      this.setData({ lists })
      wx.showToast({ title: item.due_text ? '排到' + item.due_text : '不定哪天了', icon: 'none' })
    }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
  },

  // 清单组头部「…」：和家人共享 / 不共享了
  onListMore(e) {
    const name = e.currentTarget.dataset.name
    const list = this.data.lists.find((l) => l.name === name)
    if (!list) return
    if (!this.family) {
      wx.showActionSheet({
        itemList: ['建个家庭，和家人共享这个清单'],
        success: (r) => { if (r.tapIndex === 0) wx.navigateTo({ url: '/pages/family/index' }) }
      })
      return
    }
    wx.showActionSheet({
      itemList: [list.shared ? '不和家人共享了' : '和家人共享'],
      success: (r) => {
        if (r.tapIndex !== 0) return
        const req = list.shared
          ? api.del('/api/family/lists/' + encodeURIComponent(name))
          : api.post('/api/family/lists', { name })
        req.then((res) => {
          this.family = res.family || this.family
          wx.showToast({ title: list.shared ? '不共享了' : '「' + name + '」家人都能看到了', icon: 'none' })
          this.loadLists()
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  onNewList() {
    wx.showModal({
      title: '新清单',
      editable: true,
      placeholderText: '清单名，比如：购物',
      confirmText: '建好',
      success: (r) => {
        const name = ((r && r.content) || '').trim()
        if (!r.confirm || !name) return
        if (this.data.lists.some((l) => l.name === name)) {
          wx.showToast({ title: '已经有这个清单了', icon: 'none' })
          return
        }
        this.setData({ lists: this.data.lists.concat([{ name, open: [], done: [], showDone: false }]) })
      }
    })
  },

  // ---------- 账本 ----------

  loadExpenses() {
    const month = this.data.month
    if (!this.data.exp) this.setData({ expLoading: true, expError: '' })
    return api.get('/api/expenses', { month }).then((res) => {
      if (month !== this.data.month) return // 期间切了月份
      this.setData({ exp: decorateExpenses(res), expLoading: false, expError: '' })
    }).catch((err) => {
      if (month !== this.data.month) return
      this.setData({ expLoading: false, expError: this.data.exp ? '' : err.message })
      if (this.data.exp) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onMonth(e) {
    const delta = Number(e.currentTarget.dataset.delta)
    if (delta > 0 && this.data.isThisMonth) return
    const month = shiftMonth(this.data.month, delta)
    this.setData({
      month,
      monthText: monthLabel(month),
      isThisMonth: month === thisMonth(),
      exp: null
    }, () => this.loadExpenses())
  },

  onExpenseMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['删除这笔'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        api.del('/api/expenses/' + id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
          this.loadExpenses()
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  // ---------- 习惯 ----------

  loadHabits() {
    if (!this.data.habits.length) this.setData({ habitsLoading: true, habitsError: '' })
    return api.get('/api/habits').then((res) => {
      this.setData({ habits: (res.items || []).map(decorateHabit), habitsLoading: false, habitsError: '' })
    }).catch((err) => {
      this.setData({ habitsLoading: false, habitsError: this.data.habits.length ? '' : err.message })
      if (this.data.habits.length) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onCheckin(e) {
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const id = e.currentTarget.dataset.id
    const i = this.data.habits.findIndex((h) => h.id === id)
    if (i < 0) return
    const prev = this.data.habits[i]
    if (prev.done_today || prev.busy) return
    const last7 = (prev.last7 || []).slice()
    last7[last7.length - 1] = true
    const optimistic = decorateHabit(Object.assign({}, prev, {
      done_today: true,
      streak: (prev.streak || 0) + 1,
      total: (prev.total || 0) + 1,
      last7
    }))
    optimistic.busy = true
    this.setData({ ['habits[' + i + ']']: optimistic })
    api.post('/api/habits/' + id + '/checkin').then((h) => {
      const j = this.data.habits.findIndex((x) => x.id === id)
      if (j >= 0) this.setData({ ['habits[' + j + ']']: decorateHabit(h) })
    }).catch((err) => {
      const j = this.data.habits.findIndex((x) => x.id === id)
      if (j >= 0) this.setData({ ['habits[' + j + ']']: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onHabitMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['删除这个习惯'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = this.data.habits
        this.setData({ habits: prev.filter((h) => h.id !== id) })
        api.del('/api/habits/' + id).catch((err) => {
          this.setData({ habits: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  // ---------- 底部表单 ----------

  openExpenseSheet() {
    this.setData({ sheet: 'expense', form: Object.assign({}, this.data.form, { amount: '', note: '', category: '餐饮' }) })
  },

  openHabitSheet() {
    this.setData({ sheet: 'habit', form: Object.assign({}, this.data.form, { name: '', remind: false, time: '08:00' }) })
  },

  closeSheet() {
    if (this.data.saving) return
    this.setData({ sheet: '' })
  },

  noop() {},

  onFormInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ ['form.' + field]: e.detail.value })
  },

  onPickCategory(e) {
    this.setData({ 'form.category': e.currentTarget.dataset.cat })
  },

  onRemindSwitch(e) {
    this.setData({ 'form.remind': !!e.detail.value })
  },

  onPickTime(e) {
    this.setData({ 'form.time': e.detail.value })
  },

  submitExpense() {
    const f = this.data.form
    const amount = Math.round(parseFloat(f.amount) * 100) / 100
    if (!(amount > 0)) {
      wx.showToast({ title: '金额要大于 0', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    api.post('/api/expenses', { amount, category: f.category, note: (f.note || '').trim() }).then(() => {
      this.setData({ saving: false, sheet: '' })
      wx.showToast({ title: '记好了', icon: 'none' })
      if (!this.data.isThisMonth) {
        const month = thisMonth()
        this.setData({ month, monthText: monthLabel(month), isThisMonth: true, exp: null })
      }
      this.loadExpenses()
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  submitHabit() {
    subscribe.askBank(templateId()) // 带每日提醒时到点要发通知，顺便攒额度
    const f = this.data.form
    const name = (f.name || '').trim()
    if (!name) {
      wx.showToast({ title: '给习惯起个名字', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    api.post('/api/habits', { name, remind_time: f.remind ? f.time : null }).then((h) => {
      const next = decorateHabit(h)
      const list = this.data.habits.filter((x) => x.id !== next.id).concat([next])
      this.setData({ saving: false, sheet: '', habits: list })
      wx.showToast({ title: '开始打卡吧', icon: 'none' })
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
