const api = require('../../utils/api')
const { formatTime } = require('../../utils/time')
const { formatMoney, daysLeftText } = require('../../utils/format')

// 资料页的格子：key 对应 /api/library 的 counts
const TILES = [
  { key: 'saved', name: '收藏', icon: 'bookmark', url: '/pages/saved/index', unit: '篇' },
  { key: 'people', name: '人', icon: 'people', url: '/pages/people/index', unit: '位' },
  { key: 'docs', name: '文档', icon: 'file', url: '/pages/records/index?tab=docs', unit: '份' },
  { key: 'goals', name: '目标', icon: 'target', url: '/pages/records/index?tab=goals', unit: '个进行中' },
  { key: 'lists', name: '清单', icon: 'list', url: '/pages/records/index?tab=lists', unit: '项没做' },
  { key: 'expenses_month', name: '账本', icon: 'wallet', url: '/pages/records/index?tab=expenses', money: true },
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

function tileValue(t, counts) {
  const v = counts[t.key]
  if (t.money) {
    return v ? { valueText: '本月 ¥' + formatMoney(v), empty: false } : { valueText: '本月还没记', empty: true }
  }
  return v ? { valueText: v + ' ' + t.unit, empty: false } : { valueText: '还没有', empty: true }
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
    mailTone: 'c-3'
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
    return api.get('/api/library').then((res) => {
      this.loaded = true
      const counts = res.counts || {}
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
        tiles: TILES.map((t) => Object.assign({}, t, tileValue(t, counts))),
        recent: (res.recent || []).slice(0, 5).map((r) => Object.assign({}, r, {
          key: r.type + r.id,
          icon: RECENT_ICON[r.type] || 'bookmark',
          timeText: r.at ? formatTime(r.at) : ''
        }))
      }, mailState(res.mail)))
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
  }
})
