const api = require('../../utils/api')
const { formatTime } = require('../../utils/time')
const { formatMoney, daysLeftText, decorateSpace } = require('../../utils/format')
const { feature, spaceTone } = require('../../utils/tones')

// 资料页的拼块：key 对应 /api/library 的 counts；f 是功能（决定颜色和软陶图标）。
// 「钱」「快到的日子」单独做成通栏的大块，不在这里
const TILES = [
  { key: 'saved', f: 'saved', name: '收藏', url: '/pages/saved/index', unit: '篇' },
  { key: 'people', f: 'people', name: '人', url: '/pages/people/index', unit: '位' },
  { key: 'docs', f: 'docs', name: '文档', url: '/pages/records/index?tab=docs', unit: '份' },
  { key: 'goals', f: 'goals', name: '目标', url: '/pages/records/index?tab=goals', unit: '个进行中' },
  { key: 'lists', f: 'lists', name: '清单', url: '/pages/records/index?tab=lists', unit: '项没做' },
  { key: 'habits', f: 'habits', name: '习惯', url: '/pages/records/index?tab=habits', unit: '个在坚持' }
]
const MEMORY_TILE = { key: 'memories', f: 'memory', name: '它了解的你', url: '/pages/memory/index', unit: '件事' }

// 页头那句话只挑三样有数的说
const SUMMARY = [
  { key: 'saved', unit: '篇收藏' },
  { key: 'people', unit: '个人' },
  { key: 'docs', unit: '份文档' },
  { key: 'goals', unit: '个目标' },
  { key: 'memories', unit: '件关于你的事' }
]

const RECENT_FEATURE = { saved: 'saved', doc: 'docs', person: 'people' }
const RECENT_URL = { saved: '/pages/saved/detail?id=', doc: '/pages/doc/index?id=', person: '/pages/person/index?id=' }

function tileOf(t, counts) {
  const v = counts[t.key] || 0
  const f = feature(t.f)
  return Object.assign({}, t, { tone: f.tone, clay: f.clay, value: v, empty: !v })
}

// 钱的通栏块：本月花了多少、总预算用了多少（没设预算就只显示花费）
function moneyTile(spent, budget) {
  const pct = budget ? Math.round(spent * 100 / budget) : 0
  return {
    figure: '¥' + formatMoney(spent).replace(/\.00$/, ''),
    meta: budget ? '预算 ¥' + formatMoney(budget).replace(/\.00$/, '') + ' · ' + (spent > budget ? '超了 ¥' + formatMoney(spent - budget).replace(/\.00$/, '') : '还剩 ¥' + formatMoney(budget - spent).replace(/\.00$/, '')) : (spent ? '还没设预算，跟它说一声就行' : '本月还没记账'),
    pct: Math.min(100, pct),
    pctText: pct + '%',
    over: !!budget && spent > budget,
    hasBudget: !!budget
  }
}

function calendarState(c) {
  if (c && c.enabled) return { calendarText: '已订阅，手机日历自动同步', calendarTone: 'c-2' }
  return { calendarText: '提醒、生日、账单同步到手机日历', calendarTone: 'c-3' }
}

function familyState(f) {
  if (!f) return { familyText: '和家人共享清单', familyTone: 'c-3' }
  const n = (f.members || []).length
  const lists = f.lists || []
  return {
    familyText: f.name + ' · ' + n + ' 人' + (lists.length ? ' · 共享「' + lists.slice(0, 2).join('」「') + '」' : ''),
    familyTone: 'c-2'
  }
}

function mailState(acc) {
  if (!acc) return { mailText: '连上邮箱，每天帮你挑出要处理的邮件', mailTone: 'c-3' }
  if (acc.status === 'error') return { mailText: acc.address + ' · 连不上了，点开看看', mailTone: 'c-warn' }
  return {
    mailText: acc.address + (acc.digest ? ' · 每天 ' + (acc.digest_time || '08:30') + ' 整理' : ''),
    mailTone: 'c-2'
  }
}

Page({
  data: {
    skeletons: [1, 2, 3, 4, 5, 6],
    loading: true,
    error: '',
    summary: '',
    dates: [],
    bigDate: null,
    tiles: [],
    memoryTile: null,
    money: null,
    calendarText: '',
    calendarTone: 'c-3',
    recent: [],
    mailText: '',
    mailTone: 'c-3',
    spaces: [],
    familyText: '',
    familyTone: 'c-3'
  },

  onShow() {
    getApp().guardOnboarding()
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.loaded) this.setData({ loading: true, error: '' })
    return Promise.all([
      api.get('/api/library'),
      api.get('/api/spaces').catch(() => ({ items: [] })),
      api.get('/api/money').catch(() => null),
      api.get('/api/family').catch(() => null),
      api.get('/api/calendar').catch(() => null)
    ]).then(([res, sp, money, fam, cal]) => {
      this.loaded = true
      const counts = res.counts || {}
      const total = money && (money.budgets || []).find((b) => b.category === '总')
      const budget = total ? total.amount : 0
      const summary = SUMMARY.filter((x) => counts[x.key]).slice(0, 3).map((x) => counts[x.key] + ' ' + x.unit).join('、')
      this.setData(Object.assign({
        loading: false,
        error: '',
        summary,
        dates: (res.upcoming_dates || []).slice(0, 3).map((d, i) => Object.assign({}, d, {
          key: d.person_id + '-' + i,
          leftText: daysLeftText(d.days_left),
          soon: d.days_left <= 7,
          figure: d.days_left === 0 ? '今天' : String(d.days_left),
          unit: d.days_left === 0 ? '' : '天后'
        })),
        tiles: TILES.map((t) => tileOf(t, counts)),
        memoryTile: tileOf(MEMORY_TILE, counts),
        money: moneyTile(Number(money ? money.total_spent : counts.expenses_month) || 0, budget),
        // 钉住的在前（服务端已排好），最多放 8 个；颜色跟着页面的图标走
        spaces: ((sp && sp.items) || []).slice(0, 8).map((x) => Object.assign(decorateSpace(x), { tone: spaceTone(x.icon) })),
        recent: (res.recent || []).slice(0, 5).map((r) => {
          const f = feature(RECENT_FEATURE[r.type] || 'saved')
          return Object.assign({}, r, {
            key: r.type + r.id,
            tone: f.tone,
            clay: f.clay,
            timeText: r.at ? formatTime(r.at) : ''
          })
        })
      }, mailState(res.mail), familyState(fam && fam.family), calendarState(cal)))
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  openTile(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.navigateTo({ url })
  },

  openPerson(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/person/index?id=' + id })
  },

  openRecent(e) {
    const { type, id } = e.currentTarget.dataset
    if (RECENT_URL[type] && id) wx.navigateTo({ url: RECENT_URL[type] + id })
  },

  openMail() {
    wx.navigateTo({ url: '/pages/mail/index' })
  },

  openFamily() {
    wx.navigateTo({ url: '/pages/family/index' })
  },

  openCalendar() {
    wx.navigateTo({ url: '/pages/calendar/index' })
  },

  openMoney() {
    wx.navigateTo({ url: '/pages/money/index' })
  },

  openSpace(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/space/index?id=' + id })
  },

  // 让它搭一个：回聊天，话先填好一半
  onNewSpace() {
    getApp().draftToChat('帮我做一个……的页面')
  }
})
