const api = require('../../utils/api')
const { formatTime } = require('../../utils/time')
const { formatMoney, daysLeftText, decorateSpace } = require('../../utils/format')

// 资料页的格子：key 对应 /api/library 的 counts
const TILES = [
  { key: 'saved', name: '收藏', icon: 'bookmark', url: '/pages/saved/index', unit: '篇' },
  { key: 'people', name: '人', icon: 'people', url: '/pages/people/index', unit: '位' },
  { key: 'docs', name: '文档', icon: 'file', url: '/pages/records/index?tab=docs', unit: '份' },
  { key: 'goals', name: '目标', icon: 'target', url: '/pages/records/index?tab=goals', unit: '个进行中' },
  { key: 'lists', name: '清单', icon: 'list', url: '/pages/records/index?tab=lists', unit: '项没做' },
  { key: 'expenses_month', name: '钱', icon: 'wallet', url: '/pages/money/index', money: true },
  { key: 'habits', name: '习惯', icon: 'repeat', url: '/pages/records/index?tab=habits', unit: '个在坚持' },
  { key: 'memories', name: '它了解的你', icon: 'heart', url: '/pages/memory/index', unit: '件事' }
]

// 页头那句话只挑三样有数的说
const SUMMARY = [
  { key: 'saved', unit: '篇收藏' },
  { key: 'people', unit: '个人' },
  { key: 'docs', unit: '份文档' },
  { key: 'goals', unit: '个目标' },
  { key: 'memories', unit: '件关于你的事' }
]

const RECENT_ICON = { saved: 'bookmark', doc: 'file', person: 'people' }
const RECENT_URL = { saved: '/pages/saved/detail?id=', doc: '/pages/doc/index?id=', person: '/pages/person/index?id=' }

// budget：本月总预算（没设为 0）
function tileValue(t, counts, budget) {
  const v = counts[t.key]
  if (t.money) {
    if (!v) return { valueText: budget ? '预算 ¥' + formatMoney(budget) : '本月还没记', empty: true }
    return { valueText: '本月 ¥' + formatMoney(v) + (budget ? ' / ' + formatMoney(budget) : ''), empty: false, over: budget && v > budget }
  }
  return v ? { valueText: v + ' ' + t.unit, empty: false } : { valueText: '还没有', empty: true }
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
    tiles: [],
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
      api.get('/api/family').catch(() => null)
    ]).then(([res, sp, money, fam]) => {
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
          soon: d.days_left <= 7
        })),
        tiles: TILES.map((t) => Object.assign({}, t, tileValue(t, counts, budget))),
        // 钉住的在前（服务端已排好），最多放 8 个
        spaces: ((sp && sp.items) || []).slice(0, 8).map(decorateSpace),
        recent: (res.recent || []).slice(0, 5).map((r) => Object.assign({}, r, {
          key: r.type + r.id,
          icon: RECENT_ICON[r.type] || 'bookmark',
          timeText: r.at ? formatTime(r.at) : ''
        }))
      }, mailState(res.mail), familyState(fam && fam.family)))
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

  openSpace(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/space/index?id=' + id })
  },

  // 让它搭一个：回聊天，话先填好一半
  onNewSpace() {
    getApp().draftToChat('帮我做一个……的页面')
  }
})
