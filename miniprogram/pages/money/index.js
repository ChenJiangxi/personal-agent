const api = require('../../utils/api')
const cal = require('../../utils/calendar')
const { decorateBudget, decorateBill, formatMoney } = require('../../utils/format')
const navtint = require('../../utils/navtint')

const CATEGORIES = ['餐饮', '交通', '购物', '日用', '住房', '娱乐', '医疗', '学习', '人情', '其他']
const CYCLES = [{ key: 'monthly', label: '每月' }, { key: 'yearly', label: '每年' }, { key: 'weekly', label: '每周' }]
const REMIND = [{ days: 0, label: '当天' }, { days: 1, label: '提前 1 天' }, { days: 3, label: '提前 3 天' }, { days: 7, label: '提前 7 天' }]

// 固定支出行开头的彩色图标：按记账分类
const BILL_LEADS = {
  住房: { tone: 'tone-amber', icon: 'home' }, 娱乐: { tone: 'tone-berry', icon: 'star' },
  医疗: { tone: 'tone-coral', icon: 'health' }, 教育: { tone: 'tone-lilac', icon: 'school' },
  学习: { tone: 'tone-lilac', icon: 'school' }, 交通: { tone: 'tone-sky', icon: 'travel' },
  餐饮: { tone: 'tone-coral', icon: 'heart' }
}
function billLead(category) {
  const l = BILL_LEADS[category] || { tone: 'tone-mint', icon: 'wallet' }
  return { leadTone: l.tone, leadIcon: '/assets/icons/' + l.icon + '.svg' }
}

function pad(n) {
  return n < 10 ? '0' + n : '' + n
}

function todayYmd() {
  const d = new Date()
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}

function emptyForm() {
  return { id: null, name: '', amount: '', cycle: 'monthly', next_due: todayYmd(), auto_renew: false, remindIndex: 1, note: '' }
}

function monthLabel(m) {
  const x = /^(\d{4})-(\d{2})$/.exec(m || '')
  return x ? Number(x[2]) + ' 月' : '这个月'
}

// 金额输入：只留数字和一个小数点
function cleanAmount(v) {
  const s = String(v || '').replace(/[^\d.]/g, '')
  const i = s.indexOf('.')
  return i < 0 ? s : s.slice(0, i + 1) + s.slice(i + 1).replace(/\./g, '').slice(0, 2)
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    monthText: '',
    totalText: '0.00',
    total: null,
    budgets: [],
    bills: [],
    billsTotalText: '0.00',
    cycles: CYCLES,
    reminds: REMIND,
    sheet: false,
    form: emptyForm(),
    busy: false
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/money').then((res) => this.apply(res)).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  apply(res) {
    this.loaded = true
    this.raw = res
    const budgets = (res.budgets || []).map(decorateBudget)
    const total = budgets.find((b) => b.category === '总') || null
    this.setData({
      loading: false,
      error: '',
      monthText: monthLabel(res.month),
      totalText: formatMoney(res.total_spent || 0),
      total,
      budgets: budgets.filter((b) => b.category !== '总'),
      bills: (res.bills || []).map(decorateBill).map((b) => Object.assign(b, billLead(b.category))),
      billsTotalText: formatMoney(res.bills_monthly_total || 0)
    })
    navtint.tint(this, 'tone-mint')
  },

  // ---------- 预算 ----------

  editBudget(category, current) {
    wx.showModal({
      title: category === '总' ? '每月总预算' : category + '每月预算',
      editable: true,
      placeholderText: '金额，填 0 就是不设了',
      content: current ? String(current) : '',
      success: (m) => {
        if (!m.confirm) return
        const amount = Number(cleanAmount(m.content))
        if (!(amount >= 0)) {
          wx.showToast({ title: '金额不对', icon: 'none' })
          return
        }
        api.put('/api/budgets', { category, amount }).then(() => {
          wx.showToast({ title: amount ? '预算设好了' : '不设了', icon: 'none' })
          this.load()
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  onTotalBudget() {
    this.editBudget('总', this.data.total && this.data.total.amount)
  },

  onBudgetTap(e) {
    const b = this.data.budgets[e.currentTarget.dataset.index]
    if (b) this.editBudget(b.category, b.amount)
  },

  onAddBudget() {
    const used = {}
    this.data.budgets.forEach((b) => { used[b.category] = true })
    const options = CATEGORIES.filter((c) => !used[c])
    if (!options.length) return
    wx.showActionSheet({
      itemList: options.slice(0, 6),
      success: (r) => this.editBudget(options[r.tapIndex], 0)
    })
  },

  // ---------- 固定支出 ----------

  onBillTap(e) {
    const b = this.data.bills[e.currentTarget.dataset.index]
    if (!b) return
    wx.showActionSheet({
      itemList: ['这期付过了', '修改', '加到手机日历', '删除'],
      success: (r) => {
        if (r.tapIndex === 0) this.markPaid(b)
        else if (r.tapIndex === 1) this.openForm(b)
        else if (r.tapIndex === 2) cal.addBill(b)
        else if (r.tapIndex === 3) this.removeBill(b)
      }
    })
  },

  markPaid(b) {
    api.post('/api/bills/' + b.id + '/paid', { record_expense: true }).then(() => {
      wx.showToast({ title: '记下了，顺延到下一期', icon: 'none' })
      this.load()
    }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
  },

  removeBill(b) {
    wx.showModal({
      title: '删掉「' + b.name + '」？',
      content: '只是不再记这笔固定支出，已经记的账不受影响。',
      confirmText: '删除',
      confirmColor: '#C8553D',
      success: (m) => {
        if (!m.confirm) return
        api.del('/api/bills/' + b.id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
          this.load()
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  openForm(b) {
    const form = b && b.id ? {
      id: b.id,
      name: b.name,
      amount: String(b.amount),
      cycle: b.cycle || 'monthly',
      next_due: b.next_due || todayYmd(),
      auto_renew: !!b.auto_renew,
      remindIndex: Math.max(0, REMIND.findIndex((x) => x.days === b.remind_days_before)),
      note: b.note || ''
    } : emptyForm()
    this.setData({ sheet: true, form })
  },

  openImport() {
    wx.navigateTo({ url: '/pages/billimport/index' })
  },

  onAddBill() {
    this.openForm(null)
  },

  closeForm() {
    this.setData({ sheet: false })
  },

  onName(e) {
    this.setData({ 'form.name': e.detail.value })
  },

  onAmount(e) {
    const v = cleanAmount(e.detail.value)
    this.setData({ 'form.amount': v })
    return v
  },

  onCycle(e) {
    this.setData({ 'form.cycle': e.currentTarget.dataset.value })
  },

  onDue(e) {
    this.setData({ 'form.next_due': e.detail.value })
  },

  onRemind(e) {
    this.setData({ 'form.remindIndex': Number(e.detail.value) })
  },

  onAuto(e) {
    this.setData({ 'form.auto_renew': !!e.detail.value })
  },

  onSave() {
    const f = this.data.form
    const name = (f.name || '').trim()
    const amount = Number(f.amount)
    if (!name) {
      wx.showToast({ title: '写一下是什么钱', icon: 'none' })
      return
    }
    if (!(amount > 0)) {
      wx.showToast({ title: '金额要大于 0', icon: 'none' })
      return
    }
    const body = {
      name: name.slice(0, 30),
      amount,
      cycle: f.cycle,
      next_due: f.next_due,
      auto_renew: f.auto_renew,
      remind_days_before: REMIND[f.remindIndex].days,
      note: f.note || ''
    }
    this.setData({ busy: true })
    const req = f.id ? api.patch('/api/bills/' + f.id, body) : api.post('/api/bills', body)
    req.then(() => {
      this.setData({ busy: false, sheet: false })
      wx.showToast({ title: f.id ? '改好了' : '记下了', icon: 'none' })
      this.load()
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openDetail() {
    wx.navigateTo({ url: '/pages/records/index?tab=expenses' })
  }
})
