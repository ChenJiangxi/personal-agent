const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const { decoratePerson } = require('../../utils/format')
const { nameTone } = require('../../utils/tones')
const { monthNames, dayNames, toDate } = require('../../utils/lunar')

const RELATIONS = ['家人', '朋友', '同事', '客户', '其他']
const CALENDARS = [
  { key: 'none', label: '先不记' },
  { key: 'solar', label: '公历' },
  { key: 'lunar', label: '农历' }
]
const SOON_DAYS = 30

function emptyForm() {
  return { name: '', relation: '家人', calendar: 'solar', month: 0, day: 0, year: '' }
}

Page({
  data: {
    loading: true,
    error: '',
    people: [],
    soon: [],
    avatarHappy: '/assets/avatars/shiba-happy.png',
    sheet: false,
    saving: false,
    relations: RELATIONS,
    calendars: CALENDARS,
    form: emptyForm(),
    months: monthNames(false),
    days: dayNames(false)
  },

  onShow() {
    this.setData({ avatarHappy: identity().avatarHappy })
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/people').then((res) => {
      this.loaded = true
      const people = (res.items || []).map(decoratePerson).map((p) => Object.assign(p, { tone: nameTone(p.name) }))
      const soon = people
        .filter((p) => p.next && p.next.days_left <= SOON_DAYS)
        .sort((a, b) => a.next.days_left - b.next.days_left)
        .slice(0, 6)
        .map((p) => {
          const shortDate = String((p.next && p.next.next_text) || '').replace(/（周[一二三四五六日天]）/, '').trim()
          const metaParts = [shortDate]
          if (p.next && p.next.lunar) metaParts.push('农历')
          if (p.next && p.next.ageText) metaParts.push(p.next.ageText)
          return Object.assign({}, p, { key: 'soon' + p.id, soonMeta: metaParts.filter(Boolean).join(' · ') })
        })
      this.setData({ loading: false, error: '', people, soon })
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  openPerson(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/person/index?id=' + id })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  // ---------- 添加 ----------

  openAdd() {
    this.setData({ sheet: true, form: emptyForm(), months: monthNames(false), days: dayNames(false) })
  },

  closeAdd() {
    if (!this.data.saving) this.setData({ sheet: false })
  },

  onName(e) {
    this.setData({ 'form.name': e.detail.value.trim() })
  },

  onRelation(e) {
    this.setData({ 'form.relation': e.currentTarget.dataset.value })
  },

  onCalendar(e) {
    const calendar = e.currentTarget.dataset.value
    const lunar = calendar === 'lunar'
    const days = dayNames(lunar)
    this.setData({
      'form.calendar': calendar,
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

  onSave() {
    const f = this.data.form
    if (!f.name || this.data.saving) return
    const body = { name: f.name, relation: f.relation, dates: [], notes: [] }
    if (f.calendar !== 'none') {
      body.dates.push({ label: '生日', date: toDate(f.month, f.day, f.year), lunar: f.calendar === 'lunar' })
    }
    this.setData({ saving: true })
    api.post('/api/people', body).then(() => {
      this.setData({ saving: false, sheet: false })
      wx.showToast({ title: '记下了', icon: 'none' })
      this.load()
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  }
})
