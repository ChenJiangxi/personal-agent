const api = require('../../utils/api')
const cal = require('../../utils/calendar')
const { decoratePerson } = require('../../utils/format')
const { nameTone } = require('../../utils/tones')
const { monthNames, dayNames, toDate } = require('../../utils/lunar')
const navtint = require('../../utils/navtint')

// 手机号按 3-4-4 分组
function phoneText(p) {
  const raw = String(p || '').trim()
  const d = raw.replace(/\D/g, '')
  if (d.length === 11 && d[0] === '1') return d.slice(0, 3) + ' ' + d.slice(3, 7) + ' ' + d.slice(7)
  return raw
}

const EVERY = [
  { label: '不提醒', days: 0 },
  { label: '每 2 周', days: 14 },
  { label: '每个月', days: 30 },
  { label: '每 3 个月', days: 90 }
]
const LABELS = ['生日', '纪念日', '忌日', '其他']

function everyIndex(days) {
  const i = EVERY.findIndex((x) => x.days === days)
  if (i >= 0) return i
  // 聊天里设的天数不在选项里：落到最接近的一档
  if (!days) return 0
  return days <= 21 ? 1 : days <= 60 ? 2 : 3
}

// 接口回来的日子 → PATCH 要的格式（只留 label、date、lunar）
function plainDates(dates) {
  return (dates || []).map((d) => ({ label: d.label, date: d.date, lunar: !!d.lunar }))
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
    p: null,
    aliasText: '',
    noteDraft: '',
    busy: false,
    everyOptions: EVERY,
    everyIndex: 0,
    sheet: false,
    labels: LABELS,
    form: { label: '生日', lunar: false, month: 0, day: 0, year: '' },
    months: monthNames(false),
    days: dayNames(false)
  },

  onLoad(options) {
    const id = Number(options && options.id) || null
    this.setData({ id })
    if (!id) {
      this.setData({ loading: false, error: '没找到这个人' })
      return
    }
    this.load()
  },

  load() {
    this.setData({ loading: !this.data.p, error: '' })
    return api.get('/api/people/' + this.data.id).then((raw) => this.apply(raw)).catch((err) => {
      if (this.data.p) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  apply(raw) {
    this.raw = raw
    const p = decoratePerson(raw)
    navtint.title(this, p.name || '')
    this.setData({
      p,
      phoneText: phoneText(p.phone),
      tone: nameTone(p.name),
      loading: false,
      aliasText: (p.aliases || []).join('、'),
      everyIndex: everyIndex(p.contact_every_days || 0)
    })
    navtint.tint(this, this.data.tone)
  },

  patch(body, okText) {
    if (this.data.busy) return Promise.resolve(false)
    this.setData({ busy: true })
    return api.patch('/api/people/' + this.data.id, body).then((raw) => {
      this.setData({ busy: false })
      this.apply(raw)
      if (okText) wx.showToast({ title: okText, icon: 'none' })
      return true
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
      return false
    })
  },

  // ---------- 帮忙 ----------

  askGift() {
    const p = this.data.p
    if (!p) return
    const why = p.next ? '，' + p.next.label + '快到了' : ''
    getApp().draftToChat('帮我想想送' + p.name + '什么' + why + '，')
  },

  askWish() {
    const p = this.data.p
    if (!p) return
    const label = p.next ? p.next.label : '生日'
    getApp().draftToChat('帮我给' + p.name + '写一句' + label + '祝福，')
  },

  // ---------- 记着的事 ----------

  onNoteInput(e) {
    this.setData({ noteDraft: e.detail.value })
  },

  onNoteAdd() {
    const text = (this.data.noteDraft || '').trim()
    if (!text || !this.raw) return
    this.patch({ notes: (this.raw.notes || []).concat([text]) }).then((ok) => {
      if (ok) this.setData({ noteDraft: '' })
    })
  },

  onNoteRemove(e) {
    const i = e.currentTarget.dataset.index
    if (!this.raw) return
    const notes = (this.raw.notes || []).filter((_, k) => k !== i)
    this.patch({ notes })
  },

  // ---------- 联系 ----------

  onContacted() {
    this.patch({ contacted: true }, '记下了')
  },

  onEvery(e) {
    const opt = EVERY[Number(e.detail.value) || 0]
    this.patch({ contact_every_days: opt.days }, opt.days ? '没联系超过这么久会提醒你' : '')
  },

  // ---------- 日子 ----------

  openDate() {
    this.setData({
      sheet: true,
      form: { label: this.data.p && this.data.p.dates.length ? '纪念日' : '生日', lunar: false, month: 0, day: 0, year: '' },
      months: monthNames(false),
      days: dayNames(false)
    })
  },

  closeDate() {
    if (!this.data.busy) this.setData({ sheet: false })
  },

  onLabel(e) {
    this.setData({ 'form.label': e.currentTarget.dataset.value })
  },

  onCalendar(e) {
    const lunar = e.currentTarget.dataset.value === 'lunar'
    const days = dayNames(lunar)
    this.setData({
      'form.lunar': lunar,
      'form.day': Math.min(this.data.form.day, days.length - 1),
      months: monthNames(lunar),
      days
    })
  },

  onMonth(e) {
    this.setData({ 'form.month': Number(e.detail.value) || 0 })
  },

  onDay(e) {
    this.setData({ 'form.day': Number(e.detail.value) || 0 })
  },

  onYear(e) {
    this.setData({ 'form.year': e.detail.value })
  },

  onDateSave() {
    const f = this.data.form
    const dates = plainDates(this.raw && this.raw.dates)
    dates.push({ label: f.label, date: toDate(f.month, f.day, f.year), lunar: f.lunar })
    this.patch({ dates }, '记下了').then((ok) => {
      if (ok) this.setData({ sheet: false })
    })
  },

  onDateTap(e) {
    const i = e.currentTarget.dataset.index
    const d = this.data.p && this.data.p.dates[i]
    if (!d) return
    wx.showActionSheet({
      itemList: ['加到手机日历', '删掉「' + d.label + '」'],
      success: (r) => {
        if (r.tapIndex === 0) {
          cal.addPersonDate(this.data.p.name, d)
          return
        }
        if (r.tapIndex !== 1) return
        const dates = plainDates(this.raw.dates).filter((_, k) => k !== i)
        this.patch({ dates })
      }
    })
  },

  // ---------- 联系方式 ----------

  editPhone() {
    wx.showModal({
      title: (this.data.p && this.data.p.name ? this.data.p.name + '的' : '') + '电话',
      editable: true,
      placeholderText: '手机号或座机',
      content: (this.data.p && this.data.p.phone) || '',
      success: (m) => {
        if (!m.confirm) return
        const phone = (m.content || '').replace(/[^\d+\-\s]/g, '').trim()
        if (m.content && m.content.trim() && !phone) {
          wx.showToast({ title: '只能填数字', icon: 'none' })
          return
        }
        if (phone !== ((this.data.p && this.data.p.phone) || '')) this.patch({ phone: phone.slice(0, 20) }, phone ? '记下了' : '删掉了')
      }
    })
  },

  editAddress() {
    wx.showModal({
      title: (this.data.p && this.data.p.name ? this.data.p.name + '的' : '') + '地址',
      editable: true,
      placeholderText: '比如：上海市徐汇区…',
      content: (this.data.p && this.data.p.address) || '',
      success: (m) => {
        if (!m.confirm) return
        const address = (m.content || '').trim().slice(0, 200)
        if (address !== ((this.data.p && this.data.p.address) || '')) this.patch({ address }, address ? '记下了' : '删掉了')
      }
    })
  },

  callPhone() {
    const phone = this.data.p && this.data.p.phone
    if (phone) wx.makePhoneCall({ phoneNumber: String(phone).replace(/\s/g, ''), fail: () => {} })
  },

  // 人的地址没有坐标，导航先复制地址，到地图 App 里粘贴
  copyAddress() {
    const address = this.data.p && this.data.p.address
    if (!address) return
    wx.setClipboardData({
      data: address,
      success: () => wx.showToast({ title: '地址已复制，打开地图粘贴就能导航', icon: 'none' })
    })
  },

  // ---------- 更多 ----------

  onMore() {
    wx.showActionSheet({
      itemList: ['改称呼', '删除这个人'],
      success: (r) => {
        if (r.tapIndex === 0) this.rename()
        else if (r.tapIndex === 1) this.remove()
      }
    })
  },

  rename() {
    wx.showModal({
      title: '改称呼',
      editable: true,
      placeholderText: '比如：老妈',
      content: (this.data.p && this.data.p.name) || '',
      success: (m) => {
        const name = (m.content || '').trim()
        if (m.confirm && name) this.patch({ name })
      }
    })
  },

  remove() {
    const p = this.data.p
    wx.showModal({
      title: '删除' + (p ? p.name : '这个人') + '？',
      content: '记着的日子和事情都会一起删掉。',
      confirmText: '删除',
      confirmColor: '#C8553D',
      success: (m) => {
        if (!m.confirm) return
        api.del('/api/people/' + this.data.id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
          setTimeout(() => wx.navigateBack(), 400)
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  }
})
