// 会员：会员页、「我的」、聊天卡片、录音纪要共用的几句文字和跳转。
// 规则见 docs/MEMBERSHIP.md，接口见 docs/api.md「会员（小程序虚拟支付）」。
const { formatTime, toEpoch } = require('./time')

const EXPIRY_REMIND_MS = 24 * 3600 * 1000
const EXPIRY_DISMISS_KEY = 'pa_member_expiry_dismissed'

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

// 到期前 1 天内的顶部横幅数据；不在窗口内或当前到期周期已被用户关闭时返回 null
function expiryBanner(user, cfg) {
  const app = getApp()
  const c = cfg || (app && app.globalData && app.globalData.config)
  const u = user || (app && app.globalData && app.globalData.user)
  if (!(c && c.membership) || !u || !u.is_member || !u.member_until) return null
  const endMs = toEpoch(u.member_until)
  const leftMs = endMs ? endMs - Date.now() : 0
  const withinWindow = endMs
    ? (leftMs > 0 && leftMs <= EXPIRY_REMIND_MS) || (!!u.member_expiring && leftMs > -60000 && leftMs <= EXPIRY_REMIND_MS + 60000)
    : !!u.member_expiring
  if (!withinWindow) return null
  try {
    if (wx.getStorageSync(EXPIRY_DISMISS_KEY) === u.member_until) return null
  } catch (e) { /* 读不到缓存就正常展示 */ }
  const when = formatTime(u.member_until)
  return {
    until: u.member_until,
    text: when ? '会员将在 ' + when + ' 到期，续费后自动延续' : '会员即将到期，续费后自动延续',
    action: '去续费'
  }
}

function dismissExpiryBanner(until) {
  if (!until) return
  try {
    wx.setStorageSync(EXPIRY_DISMISS_KEY, until)
  } catch (e) { /* 存不了就算了 */ }
}

// 拿到最新的会员状态后写回全局用户，别的页面不用再拉一次
function syncUser(st) {
  const app = getApp()
  const u = app && app.globalData && app.globalData.user
  if (!u || !st || typeof st.is_member !== 'boolean') return
  const patch = { is_member: st.is_member, member_until: st.member_until || null }
  if (typeof st.expiring_soon === 'boolean') patch.member_expiring = st.expiring_soon
  app.setUser(Object.assign({}, u, patch))
}

function open() {
  wx.navigateTo({ url: '/pages/member/index' })
}

module.exports = { dayOf, yuan, lengthText, statusLine, enabled, expiryBanner, dismissExpiryBanner, syncUser, open }
