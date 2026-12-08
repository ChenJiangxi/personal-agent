// 会员：会员页、「我的」、聊天卡片、录音纪要共用的几句文字和跳转。
// 规则见 docs/MEMBERSHIP.md，接口见 docs/api.md「会员（小程序虚拟支付）」。

// 服务端给的是带时区的 ISO，前 10 位就是用户当地的日期
function dayOf(iso) {
  return iso ? String(iso).slice(0, 10) : ''
}

// 分 → 元，去掉多余的 0：1500 → 15，1490 → 14.9，1499 → 14.99
function yuan(fen) {
  const n = Math.round(Number(fen) || 0)
  return (n / 100).toFixed(2).replace(/\.?0+$/, '')
}

// 天数 → 大概多久：365 → 1 年，31 → 约 1 个月，93 → 约 3 个月
function lengthText(days) {
  const d = Math.round(Number(days) || 0)
  if (d >= 360) {
    const y = Math.round(d / 365)
    if (Math.abs(d - y * 365) <= 5) return y + ' 年'
  }
  if (d >= 28) return '约 ' + Math.round(d / 30.4) + ' 个月'
  return d + ' 天'
}

// 「我的」那一行：会员到哪天，或免费版今天还剩几条
function statusLine(st) {
  if (!st) return ''
  if (st.is_member) return st.member_until ? '会员到 ' + dayOf(st.member_until) : '会员'
  if (typeof st.messages_left === 'number') return '免费版 · 今天还剩 ' + st.messages_left + ' 条'
  return '免费版'
}

// 开了会员制没有（config.membership）
function enabled() {
  const app = getApp()
  const c = app && app.globalData && app.globalData.config
  return !!(c && c.membership)
}

// 拿到最新的会员状态后写回全局用户，别的页面不用再拉一次
function syncUser(st) {
  const app = getApp()
  const u = app && app.globalData && app.globalData.user
  if (!u || !st || typeof st.is_member !== 'boolean') return
  app.setUser(Object.assign({}, u, { is_member: st.is_member, member_until: st.member_until || null }))
}

function open() {
  wx.navigateTo({ url: '/pages/member/index' })
}

module.exports = { dayOf, yuan, lengthText, statusLine, enabled, syncUser, open }
