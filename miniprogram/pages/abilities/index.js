// 它会做的事（第十一批）：它手上的工具，按用途分组。
// 「每次都带着」的一小组随每句话发给模型；其余说到相关的事时它自己拿出来。每个工具标着会不会改你的数据。
const api = require('../../utils/api')
const { identity } = require('../../utils/avatar')
const { feature } = require('../../utils/tones')

const RISK = {
  read: { label: '只看', cls: 'ab-r-read' },
  write: { label: '会改，能撤销', cls: 'ab-r-write' },
  confirm: { label: '要你点头', cls: 'ab-r-confirm' }
}
const LEGEND = ['read', 'write', 'confirm'].map((k) => ({ key: k, label: RISK[k].label, cls: RISK[k].cls }))

function seconds(ms) {
  const v = Number(ms || 0) / 1000
  if (!(v > 0)) return ''
  return (v < 10 ? v.toFixed(1) : String(Math.round(v))) + ' 秒'
}

function decorateGroup(g) {
  const f = feature(g.feature)
  const tools = (g.tools || []).map((t) => {
    const r = RISK[t.risk] || RISK.read
    return { name: t.name, title: t.title || t.name, cls: r.cls, riskLabel: r.label, used: t.used_7d || 0 }
  })
  return {
    id: g.id,
    title: g.title || '',
    desc: g.desc || '',
    tone: f.tone,
    clay: f.clay,
    always: !!g.always,
    available: g.available !== false,
    note: g.note || '',
    tools,
    used: tools.reduce((n, t) => n + t.used, 0)
  }
}

Page({
  data: {
    loading: true,
    error: '',
    stats: null,
    top: [],
    always: [],
    later: [],
    legend: LEGEND,
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onLoad() {
    this.setData(identity())
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return api.get('/api/capabilities').then((res) => {
      // 未开通的做图能力不在前端展示，避免误导用户或触及未选类目
      const groups = (res.groups || [])
        .filter((g) => !(g.id === 'image' && g.available === false))
        .map(decorateGroup)
      const st = res.stats || {}
      const top = st.top || []
      const max = Math.max(1, ...top.map((t) => t.count || 0))
      const toolCount = groups.reduce((n, g) => n + g.tools.length, 0)
      this.setData({
        loading: false,
        error: '',
        stats: {
          tools: toolCount || st.tools || 0,
          always: st.always || 0,
          calls: st.calls_7d || 0,
          perDay: Math.round((st.calls_7d || 0) / 7),
          okRate: Math.max(0, Math.min(100, Math.round(st.ok_rate || 0))),
          groups: groups.length
        },
        top: top.map((t, i) => ({
          key: i,
          rank: i + 1,
          title: t.title || t.name,
          count: t.count || 0,
          pct: Math.max(6, Math.round(((t.count || 0) / max) * 100)),
          meta: (t.count || 0) + ' 次' + (seconds(t.avg_ms) ? ' · 平均 ' + seconds(t.avg_ms) : '')
        })),
        always: groups.filter((g) => g.always),
        // 用到再拿的：开通了的在前，没开通的放最后
        later: groups.filter((g) => !g.always).sort((a, b) => (b.available ? 1 : 0) - (a.available ? 1 : 0))
      })
    }).catch((err) => {
      if (this.data.stats) return
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  }
})
