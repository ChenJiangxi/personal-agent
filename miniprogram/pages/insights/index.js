// 回顾（第十批）：一周或一个月的花费、习惯、目标、提醒、它替你做的事，做成一份有图表的小报告。
// 图表全部是 CSS：柱子、环（conic-gradient）、打卡格子、横条。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')
const { moodOf } = require('../../utils/mood')

// 分类环的配色顺序（app.wxss 的功能色）
const PALETTE = ['mint', 'amber', 'coral', 'sky', 'lilac', 'sage', 'berry']

function money(n) {
  const v = Math.round(Number(n || 0))
  return String(v).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function money2(n) {
  const v = Number(n || 0)
  const [i, d] = v.toFixed(2).split('.')
  return i.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + d
}

// 坐标轴顶端取一个整齐的数：1 / 2 / 5 × 10^n
function niceMax(v) {
  if (!(v > 0)) return 100
  const p = Math.pow(10, Math.floor(Math.log10(v)))
  const r = v / p
  const step = r <= 1 ? 1 : r <= 2 ? 2 : r <= 5 ? 5 : 10
  return step * p
}

function spending(sp, range) {
  const total = Number(sp.total || 0)
  const prev = Number(sp.prev_total || 0)
  const word = range === 'month' ? '上月' : '上周'
  let delta = null
  if (prev > 0) delta = Math.round(((total - prev) / prev) * 100)
  let deltaText = ''
  if (delta === null) deltaText = ''
  else if (Math.abs(delta) < 2) deltaText = '和' + word + '差不多'
  else deltaText = '比' + word + (delta > 0 ? '多 ' : '少 ') + Math.abs(delta) + '%'

  const days = sp.by_day || []
  const maxVal = days.reduce((m, d) => Math.max(m, Number(d.total || 0)), 0)
  const top = niceMax(maxVal)
  const bars = days.map((d, i) => {
    const v = Number(d.total || 0)
    return {
      key: i,
      label: d.label || '',
      h: v > 0 ? Math.max(3, Math.round((v / top) * 100)) : 0,
      valueText: '¥' + money(v),
      isMax: v > 0 && v === maxVal,
      showLabel: range === 'week' || i === 0 || (i + 1) % 5 === 0 || i === days.length - 1
    }
  })

  const cats = (sp.by_category || []).filter((c) => Number(c.total) > 0)
  let acc = 0
  const stops = []
  const legend = cats.map((c, i) => {
    const color = PALETTE[i % PALETTE.length]
    const pct = Math.max(0, Math.min(100, Number(c.pct || 0)))
    const from = acc
    acc = Math.min(100, acc + pct)
    // 段与段之间留 0.6% 的缝，看起来是一块块的
    stops.push('var(--' + color + ') ' + from + '% ' + Math.max(from, acc - (cats.length > 1 ? 0.6 : 0)) + '%')
    stops.push('transparent ' + Math.max(from, acc - (cats.length > 1 ? 0.6 : 0)) + '% ' + acc + '%')
    return { key: i, name: c.category, pct, amount: '¥' + money(c.total), tone: 'tone-' + color }
  })
  if (acc < 100) stops.push('rgba(31, 28, 24, 0.08) ' + acc + '% 100%')

  return {
    totalText: money2(total),
    prevText: prev > 0 ? word + ' ¥' + money(prev) : '',
    deltaText,
    up: delta !== null && delta >= 2,
    down: delta !== null && delta <= -2,
    grid: [top, top / 2, 0].map((v, i) => ({ key: i, label: v ? '¥' + money(v) : '' })),
    bars,
    hasBars: maxVal > 0,
    legend,
    donutStyle: legend.length ? 'background: conic-gradient(' + stops.join(', ') + ')' : '',
    topCat: legend.length ? legend[0].name : ''
  }
}

function habits(list) {
  return (list || []).map((h) => {
    const days = h.days || []
    return {
      key: h.id,
      name: h.name,
      rate: Math.round(Number(h.rate || 0)),
      done: days.filter((d) => d.done).length,
      cells: days.map((d, i) => ({ key: i, done: !!d.done, last: i === days.length - 1, gap: (i + 1) % 7 === 0 && i < days.length - 1 }))
    }
  })
}

function goals(list) {
  return (list || []).map((g) => ({
    key: g.id,
    id: g.id,
    title: g.title,
    pct: Math.round(Number(g.pct || 0)),
    done: g.done || 0,
    total: g.total || 0,
    moved: g.moved || 0
  }))
}

function agent(a) {
  const kinds = (a && a.by_kind) || []
  const max = kinds.reduce((m, k) => Math.max(m, Number(k.count || 0)), 0) || 1
  return {
    total: (a && a.total) || 0,
    bars: kinds.map((k, i) => ({ key: i, label: k.label, count: k.count, w: Math.max(4, Math.round((Number(k.count || 0) / max) * 100)), top: i === 0 }))
  }
}

function thousands(n) {
  return String(Math.round(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

// 第十二批：步数。柱子 + 一条目标虚线，达标的柱子用实色
function stepsView(st, range) {
  if (!st) return null
  const days = st.days || []
  const goal = Number(st.goal) || 0
  const maxVal = days.reduce((m, d) => Math.max(m, Number(d.steps) || 0), 0)
  const peak = Math.max(maxVal, goal)
  const top = peak > 0 ? Math.ceil((peak * 1.18) / 1000) * 1000 : 10000
  return {
    avgText: thousands(st.avg),
    goalText: goal ? thousands(goal) : '',
    hitDays: st.hit_days || 0,
    dayCount: days.length,
    goalLine: goal ? Math.round((goal / top) * 100) : 0,
    hasBars: maxVal > 0,
    bars: days.map((d, i) => {
      const v = Number(d.steps) || 0
      return {
        key: i,
        label: d.label || '',
        h: v > 0 ? Math.max(3, Math.round((v / top) * 100)) : 0,
        hit: !!d.hit,
        isMax: v > 0 && v === maxVal,
        valueText: thousands(v),
        showLabel: range === 'week' || i === 0 || (i + 1) % 5 === 0 || i === days.length - 1
      }
    })
  }
}

// 第十二批：心情。每天一根细杆，杆头是那天的心情脸（月视图太密，用圆点）
function moodsView(md, range) {
  if (!md) return null
  const days = md.days || []
  const avg = Number(md.avg) || 0
  const avgMood = moodOf(avg)
  const marked = days.filter((d) => moodOf(d.mood)).length
  return {
    avgText: avg ? avg.toFixed(1) : '',
    avgLabel: avgMood ? avgMood.label : '',
    avgTone: avgMood ? avgMood.tone : 'tone-lilac',
    avgMood: avgMood ? avgMood.v : 3,
    marked,
    top: md.top || [],
    dense: range === 'month',
    cols: days.map((d, i) => {
      const m = moodOf(d.mood)
      return {
        key: i,
        label: d.label || '',
        mood: m ? m.v : 0,
        tone: m ? m.tone : '',
        h: m ? 12 + (m.v - 1) * 22 : 0,
        showLabel: range === 'week' || i === 0 || (i + 1) % 5 === 0 || i === days.length - 1
      }
    })
  }
}

// 热力图：周一开头的月历，格子按做完的件数分 5 档（0 档是浅底）
function decorateHeat(d) {
  const days = d.days || []
  const max = d.max || 0
  const today = (() => {
    const t = new Date()
    const p = (x) => (x < 10 ? '0' : '') + x
    return t.getFullYear() + '-' + p(t.getMonth() + 1) + '-' + p(t.getDate())
  })()
  const cells = []
  for (let i = 0; i < (d.first_weekday || 0); i++) cells.push({ key: 'b' + i, blank: true, level: 0 })
  days.forEach((x) => {
    const level = x.count && max ? Math.max(1, Math.min(4, Math.ceil(x.count * 4 / max))) : 0
    cells.push({ key: x.day, d: Number(x.day.slice(8)), level, future: x.future, today: x.day === today, count: x.count })
  })
  return {
    month: d.month, label: d.label, prev: d.prev, next: d.next,
    total: d.total || 0, activeDays: d.active_days || 0, cells
  }
}

function decorate(d, range) {
  const r = d.reminders || {}
  return {
    label: d.label || '',
    highlight: d.highlight || '',
    spend: spending(d.spending || {}, range),
    habits: habits(d.habits),
    focus: d.focus || { minutes: 0, count: 0 },
    goals: goals(d.goals),
    reminders: { done: r.done || 0, missed: r.missed || 0, rate: Math.round(Number(r.on_time_rate || 0)) },
    agent: agent(d.agent),
    saved: { count: (d.saved && d.saved.count) || 0, tags: (d.saved && d.saved.top_tags) || [] },
    people: { contacted: (d.people && d.people.contacted) || 0, upcoming: (d.people && d.people.upcoming) || 0 },
    steps: stepsView(d.steps, range),
    moods: moodsView(d.moods, range)
  }
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    range: 'week',
    ranges: [{ key: 'week', label: '本周' }, { key: 'month', label: '本月' }],
    loading: true,
    error: '',
    view: null,
    heat: null,
    weekLabels: ['一', '二', '三', '四', '五', '六', '日'],
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onLoad(options) {
    const range = options && options.range === 'month' ? 'month' : 'week'
    this.setData(Object.assign({ range }, identity()))
    this.load()
    this.loadHeat()
  },

  onPullDownRefresh() {
    Promise.all([this.load(), this.loadHeat(this.data.heat && this.data.heat.month)]).then(() => wx.stopPullDownRefresh())
  },

  // 完成热力图：这个月每天做完了几件，可以翻到以前的月份
  loadHeat(month) {
    return api.get('/api/insights/heatmap', month ? { month } : {}).then((d) => {
      this.setData({ heat: decorateHeat(d) })
    }).catch(() => {}) // 热力图拿不到不影响回顾的其余部分
  },

  onHeatPrev() {
    if (this.data.heat && this.data.heat.prev) this.loadHeat(this.data.heat.prev)
  },

  onHeatNext() {
    if (this.data.heat && this.data.heat.next) this.loadHeat(this.data.heat.next)
  },

  load() {
    const range = this.data.range
    this.seq = (this.seq || 0) + 1
    const seq = this.seq
    return api.get('/api/insights', { range }).then((d) => {
      if (seq !== this.seq) return // 切换得快时，只认最后一次
      this.setData({ view: decorate(d, range), loading: false, error: '' })
      navtint.tint(this, 'tone-lilac')
    }).catch((err) => {
      if (seq !== this.seq) return
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  onRange(e) {
    const range = e.currentTarget.dataset.key
    if (!range || range === this.data.range) return
    this.setData({ range, loading: !this.data.view })
    this.load()
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  onGoal(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  onMoney() {
    wx.navigateTo({ url: '/pages/money/index' })
  },

  onActivity() {
    wx.navigateTo({ url: '/pages/activity/index' })
  },

  onSaved() {
    wx.navigateTo({ url: '/pages/saved/index' })
  },

  onPeople() {
    wx.navigateTo({ url: '/pages/people/index' })
  },

  onJournal() {
    wx.navigateTo({ url: '/pages/journal/index' })
  }
})
