// 健康（第十四批）：体重、血压、血糖、心率、睡眠，步数，体检单，今天吃的，在吃的药。
// 只做记录和参考，不做诊断。大部分记录在聊天里说一句就行（「血压 128/82」「早饭吃了牛肉面」「体检单拍给你」），
// 这里看趋势、补一笔、上传体检单、停掉不吃的药。
const api = require('../../utils/api')
const { upload } = require('../../utils/upload')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

// 指标块：图标用线条图标，颜色只留给小标签
const METRICS = [
  { key: 'weight', title: '体重', icon: 'scale', unit: 'kg' },
  { key: 'bp', title: '血压', icon: 'health', unit: 'mmHg' },
  { key: 'glucose', title: '血糖', icon: 'drop', unit: 'mmol/L' },
  { key: 'heart_rate', title: '心率', icon: 'heart', unit: '次/分' },
  { key: 'sleep', title: '睡眠', icon: 'moon', unit: '小时' }
]
// 「记一笔」能记的
const KINDS = [
  { key: 'weight', label: '体重', unit: 'kg', ph: '62.5' },
  { key: 'bp', label: '血压', unit: 'mmHg', ph: '128', ph2: '82' },
  { key: 'glucose', label: '血糖', unit: 'mmol/L', ph: '5.6' },
  { key: 'heart_rate', label: '心率', unit: '次/分', ph: '72' },
  { key: 'sleep', label: '睡眠', unit: '小时', ph: '7.5' },
  { key: 'temperature', label: '体温', unit: '°C', ph: '36.6' }
]
const MEALS = { breakfast: '早饭', lunch: '午饭', dinner: '晚饭', snack: '加餐' }
const EXAMPLES = ['血压 128/82', '早饭吃了一碗牛肉面', '体检单拍给你']

function num(v) {
  const n = Number(v)
  if (!isFinite(n)) return ''
  return String(Math.round(n * 10) / 10)
}

function thousands(n) {
  return String(Math.round(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

// 最近 14 个点画成小柱子：最低的也留 18% 高，没记的那天不画；不够 14 个时前面补空位，柱子宽度各块一致
function bars(days, pick, slots) {
  const n = slots || 14
  const raw = (days || []).slice(-n)
  const pts = new Array(n - raw.length).fill(null).concat(raw.map((d) => (d && d.value !== null && d.value !== undefined ? Number(pick ? pick(d) : d.value) : null)))
  const vals = pts.filter((v) => v !== null && isFinite(v))
  if (vals.length < 2) return []
  const lo = Math.min.apply(null, vals)
  const hi = Math.max.apply(null, vals)
  return pts.map((v, i) => ({
    key: i,
    h: v === null ? 0 : (hi === lo ? 60 : Math.round(18 + (v - lo) / (hi - lo) * 82)),
    last: i === pts.length - 1
  }))
}

function decorateMetric(def, m) {
  const latest = m && m.latest
  let figure = ''
  if (latest) figure = def.key === 'bp' ? num(latest.value) + '/' + num(latest.value2) : num(latest.value)
  return {
    key: def.key,
    title: def.title,
    icon: '/assets/icons/' + def.icon + '.svg',
    figure,
    unit: (latest && latest.unit) || def.unit,
    timeText: latest ? (latest.measured_text || '') : '',
    bars: bars(m && m.days)
  }
}

function decorateReport(r) {
  const n = r.abnormal_count || 0
  const u = r.unknown_count || 0
  return {
    id: r.id,
    title: r.title || '体检报告',
    dateText: r.date || '',
    flagText: n ? n + ' 项异常' : (u ? u + ' 项无法判断' : '都在参考范围内'),
    abnormal: n > 0
  }
}

function decorateMeal(m) {
  return {
    id: m.id,
    label: MEALS[m.meal] || '吃了',
    items: (m.items || []).map((x) => x.name + (x.amount ? ' ' + x.amount : '')).join('、'),
    kcalText: m.kcal ? thousands(m.kcal) + ' 千卡' : '',
    timeText: m.eaten_text || ''
  }
}

function decorateMed(x) {
  return {
    id: x.id,
    name: x.name,
    detail: [(x.times || []).length ? '每天 ' + x.times.join('、') : '', x.dose || ''].filter(Boolean).join(' · '),
    active: x.active !== false
  }
}

function emptyForm(kind) {
  return { kind: kind || 'weight', value: '', value2: '', note: '' }
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    metrics: [],
    steps: null,
    reports: [],
    meals: [],
    mealsKcal: '',
    meds: [],
    empty: false,
    examples: EXAMPLES,
    kinds: KINDS,
    sheet: '', // '' | 'add' | 'history'
    form: emptyForm(),
    kind: KINDS[0],
    saving: false,
    history: { title: '', items: [], loading: false },
    reading: false, // 正在读体检单
    busyMed: null,
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onLoad() {
    this.setData({ avatarHappy: identity().avatarHappy })
    navtint.title(this, '健康')
    this.load()
  },

  onShow() {
    const g = getApp().globalData
    if (g.healthDirty) {
      g.healthDirty = false
      this.load()
    }
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/health').then((o) => {
      this.loaded = true
      const metrics = METRICS.map((d) => decorateMetric(d, (o.metrics || {})[d.key]))
      const st = o.steps
      const steps = st && st.today !== null && st.today !== undefined ? {
        figure: thousands(st.today),
        goalText: st.goal ? '目标 ' + thousands(st.goal) : '',
        bars: bars((st.days || []).map((d) => ({ value: d.steps })), null, 7)
      } : null
      const meals = ((o.meals_today && o.meals_today.items) || []).map(decorateMeal)
      const meds = (o.medications || []).map(decorateMed)
      const reports = (o.reports || []).map(decorateReport)
      const empty = !metrics.some((m) => m.figure) && !steps && !reports.length && !meals.length && !meds.length
      this.setData({
        loading: false,
        error: '',
        metrics,
        steps,
        reports,
        meals,
        mealsKcal: o.meals_today && o.meals_today.kcal ? thousands(o.meals_today.kcal) : '',
        meds,
        empty
      })
      navtint.tint(this, null)
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  onRetry() {
    this.load()
  },

  // ---------- 记一笔 ----------
  onAdd(e) {
    const kind = (e && e.currentTarget.dataset.kind) || 'weight'
    this.setData({ sheet: 'add', form: emptyForm(kind), kind: KINDS.find((k) => k.key === kind) || KINDS[0] })
  },

  onKind(e) {
    const kind = e.currentTarget.dataset.kind
    this.setData({ 'form.kind': kind, 'form.value': '', 'form.value2': '', kind: KINDS.find((k) => k.key === kind) || KINDS[0] })
  },

  onValue(e) { this.setData({ 'form.value': e.detail.value }) },
  onValue2(e) { this.setData({ 'form.value2': e.detail.value }) },
  onNote(e) { this.setData({ 'form.note': e.detail.value }) },

  closeSheet() {
    if (this.data.saving) return
    this.setData({ sheet: '' })
  },

  onSave() {
    const f = this.data.form
    const v = Number(f.value)
    if (!f.value || !isFinite(v) || v <= 0) {
      wx.showToast({ title: '填一个数', icon: 'none' })
      return
    }
    const body = { kind: f.kind, value: v }
    if (f.kind === 'bp') {
      const v2 = Number(f.value2)
      if (!f.value2 || !isFinite(v2) || v2 <= 0) {
        wx.showToast({ title: '血压要填高压和低压', icon: 'none' })
        return
      }
      body.value2 = v2
    }
    if (f.note.trim()) body.note = f.note.trim()
    this.setData({ saving: true })
    api.post('/api/health/metrics', body).then(() => {
      this.setData({ saving: false, sheet: '' })
      wx.showToast({ title: '记下了', icon: 'success' })
      this.load()
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 一个指标的历史 ----------
  openMetric(e) {
    const key = e.currentTarget.dataset.key
    const def = METRICS.find((m) => m.key === key)
    if (!def) return
    this.historyKind = key
    this.setData({ sheet: 'history', history: { title: def.title, kind: key, items: [], loading: true } })
    this.loadHistory()
  },

  loadHistory() {
    const key = this.historyKind
    return api.get('/api/health/metrics', { kind: key, days: 90 }).then((res) => {
      if (this.historyKind !== key) return
      this.setData({
        'history.loading': false,
        'history.items': (res.items || []).map((m) => ({ id: m.id, text: m.text, timeText: m.measured_text || '', note: m.note || '' }))
      })
    }).catch((err) => {
      this.setData({ 'history.loading': false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onHistoryItem(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['删除这一条'],
      itemColor: '#C8553D',
      success: () => {
        api.del('/api/health/metrics/' + id).then(() => {
          this.loadHistory()
          this.load()
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  addFromHistory() {
    this.onAdd({ currentTarget: { dataset: { kind: this.historyKind } } })
  },

  // ---------- 体检单 ----------
  onUpload() {
    if (this.data.reading) return
    wx.showActionSheet({
      itemList: ['拍照或从相册选', '从聊天记录里选（图片或 PDF）'],
      success: (r) => {
        if (r.tapIndex === 0) {
          wx.chooseMedia({
            count: 1,
            mediaType: ['image'],
            sourceType: ['camera', 'album'],
            success: (res) => this.sendReport(res.tempFiles[0].tempFilePath)
          })
        } else {
          wx.chooseMessageFile({
            count: 1,
            type: 'all',
            extension: ['pdf', 'jpg', 'jpeg', 'png'],
            success: (res) => this.sendReport(res.tempFiles[0].path)
          })
        }
      }
    })
  },

  sendReport(path) {
    if (!path) return
    this.setData({ reading: true })
    upload('/api/upload', path).then((res) => {
      const att = res.attachment || res
      return api.post('/api/health/reports', { attachment_id: att.id })
    }).then((rep) => {
      this.setData({ reading: false })
      this.load()
      if (rep && rep.id) wx.navigateTo({ url: '/pages/health/report?id=' + rep.id })
    }).catch((err) => {
      this.setData({ reading: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openReport(e) {
    wx.navigateTo({ url: '/pages/health/report?id=' + e.currentTarget.dataset.id })
  },

  // ---------- 吃的、药 ----------
  onMeal(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['删除这一条'],
      itemColor: '#C8553D',
      success: () => {
        api.del('/api/health/meals/' + id).then(() => this.load())
          .catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  onMed(e) {
    const id = e.currentTarget.dataset.id
    const active = !!e.detail.value
    this.setData({ busyMed: id })
    api.patch('/api/health/medications/' + id, { active }).then(() => {
      this.setData({ busyMed: null })
      wx.showToast({ title: active ? '恢复提醒了' : '停了，不再提醒', icon: 'none' })
      this.load()
    }).catch((err) => {
      this.setData({ busyMed: null })
      wx.showToast({ title: err.message, icon: 'none' })
      this.load()
    })
  },

  // 去聊天里说一句
  onSay(e) {
    getApp().draftToChat(e.currentTarget.dataset.text || '')
  },

  noop() {}
})
