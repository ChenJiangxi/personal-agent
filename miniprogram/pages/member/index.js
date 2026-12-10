// 会员：现在是免费还是会员、今天用了几条、免费和会员差在哪、买月卡年卡。
// 付款走小程序虚拟支付，流程见 docs/api.md「会员」：wx.login → 下单 → wx.requestVirtualPayment → 查单。
// 只有服务端说 is_member 了才算开通，不凭支付回调显示「开通好了」。
const api = require('../../utils/api')
const navtint = require('../../utils/navtint')
const member = require('../../utils/member')

const CHECK_GAP_MS = 2000
const CHECK_RETRIES = 5 // 第一次查单之后，还是 created 就隔 2 秒再查，最多再查 5 次

function wxLogin() {
  return new Promise((resolve, reject) => {
    wx.login({
      success: (r) => (r && r.code ? resolve(r.code) : reject(new Error('微信登录没成功，再试一次'))),
      fail: () => reject(new Error('微信登录没成功，再试一次'))
    })
  })
}

// 拉起虚拟支付。sign_data 是字符串，原样传，不能再 JSON.stringify 或改动
function versionLess(a, b) {
  const x = String(a || '0').split('.').map(Number)
  const y = String(b).split('.').map(Number)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0)
    if (d) return d < 0
  }
  return false
}

function iosWechatTooOld() {
  try {
    const dev = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    const app = wx.getAppBaseInfo ? wx.getAppBaseInfo() : wx.getSystemInfoSync()
    return String(dev.platform || '').toLowerCase() === 'ios' && versionLess(app.version, '8.0.68')
  } catch (e) {
    return false // 拿不到版本就交给微信自己判断
  }
}

function pay(order) {
  return new Promise((resolve, reject) => {
    wx.requestVirtualPayment({
      mode: order.mode,
      signData: order.sign_data,
      paySig: order.pay_sig,
      signature: order.signature,
      success: () => resolve(),
      fail: (e) => {
        const err = new Error('没付成功，再试一次')
        err.cancelled = !!e && Number(e.errCode) === -2
        reject(err)
      }
    })
  })
}

function view(st) {
  const on = !!st.enabled
  const limit = Math.max(0, Number(st.messages_limit) || 0)
  const used = Math.max(0, Number(st.messages_today) || 0)
  const until = member.dayOf(st.member_until)
  let plan = '免费版'
  let planSub = ''
  if (!on) plan = '现在所有功能免费用'
  else if (st.is_member) plan = until ? '会员到 ' + until : '会员'
  else if (until) planSub = '会员 ' + until + ' 到期了'
  const products = (st.products || []).map((p) => ({
    id: p.id,
    name: p.name || p.id,
    price: member.yuan(p.price),
    length: member.lengthText(p.days)
  }))
  return {
    on,
    isMember: !!st.is_member,
    plan,
    planSub,
    used,
    limit,
    usePct: limit ? Math.min(100, Math.round((used / limit) * 100)) : 0,
    freeN: st.free_daily_messages,
    memberN: st.member_daily_messages,
    featuresText: (st.member_features || []).join('、'),
    products,
    canBuy: !!st.can_buy && products.length > 0
  }
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    m: null,
    pick: 0,
    phase: '', // '' | order 下单中 | pay 付款中 | check 查单中
    waiting: false // 付了款，查了几次还没到账：后台会继续查
  },

  onLoad() {
    this.raw = null
    navtint.title(this, '会员')
  },

  onShow() {
    this.gone = false
    this.load()
  },

  onUnload() {
    this.gone = true
    clearTimeout(this.waitTimer)
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  load() {
    return api.get('/api/member').then((st) => {
      this.apply(st)
      if (this.data.waiting && this.arrived(st)) {
        this.setData({ waiting: false })
        wx.showToast({ title: '到账了，' + view(this.raw).plan, icon: 'none' })
      }
    }).catch((err) => {
      if (!this.data.m) this.setData({ loading: false, error: err.message })
    })
  },

  // /check 的返回不带 can_buy：和上一次的完整状态合起来用
  apply(st) {
    this.raw = Object.assign({}, this.raw || {}, st)
    const m = view(this.raw)
    const pick = Math.min(this.data.pick, Math.max(0, m.products.length - 1))
    this.setData({ m, pick, loading: false, error: '' })
    member.syncUser(this.raw)
  },

  // 这次买的到账没有：原来不是会员的变成会员，原来是会员的到期日往后挪了
  arrived(st) {
    return !!st.is_member && (!this.before.member || st.member_until !== this.before.until)
  },

  onPick(e) {
    if (this.data.phase || !(this.data.m && this.data.m.canBuy)) return
    this.setData({ pick: +e.currentTarget.dataset.i })
  },

  onBuy() {
    const m = this.data.m
    if (this.data.phase || !m || !m.canBuy) return
    const p = m.products[this.data.pick]
    if (!p) return
    if (typeof wx.requestVirtualPayment !== 'function') {
      wx.showToast({ title: '这个微信版本不能购买，请更新微信后再试', icon: 'none' })
      return
    }
    // iOS 走苹果支付：要微信 8.0.68 以上（还要 iOS 15 以上、中国大陆的 App Store 账户，那两条由微信自己拦）
    if (iosWechatTooOld()) {
      wx.showModal({ title: '请先更新微信', content: '在 iPhone 上购买需要微信 8.0.68 或更新的版本。', showCancel: false })
      return
    }
    this.before = { member: m.isMember, until: this.raw && this.raw.member_until }
    this.setData({ phase: 'order', waiting: false })
    wxLogin()
      .then((code) => api.post('/api/member/orders', { product_id: p.id, code }))
      .then((order) => {
        if (this.gone) return null
        this.setData({ phase: 'pay' })
        return pay(order).then(() => {
          if (this.gone) return null
          this.setData({ phase: 'check' })
          return this.check(order.out_trade_no, 0)
        })
      })
      .then((st) => {
        if (this.gone) return
        this.setData({ phase: '' })
        this.afterPay(st)
      }, (err) => {
        if (this.gone) return
        this.setData({ phase: '' })
        if (err && err.cancelled) return
        wx.showToast({ title: (err && err.message) || '没付成功，再试一次', icon: 'none' })
      })
  },

  // 查单：还是 created 就隔 2 秒再查；网络出错也按没到账算。查完返回最后一次的状态（可能是 null）
  check(no, tries) {
    return api.post('/api/member/orders/' + encodeURIComponent(no) + '/check')
      .then((st) => st, () => null)
      .then((st) => {
        if (this.gone) return st
        if (st && st.order_status !== 'created') return st
        if (tries >= CHECK_RETRIES) return st
        return new Promise((resolve) => {
          this.waitTimer = setTimeout(resolve, CHECK_GAP_MS)
        }).then(() => this.check(no, tries + 1))
      })
  },

  afterPay(st) {
    if (st) this.apply(st)
    const status = st && st.order_status
    if (status === 'paid' && this.arrived(st)) {
      wx.showToast({ title: (this.before.member ? '续费好了，' : '开通好了，') + view(this.raw).plan, icon: 'none' })
      return
    }
    if (status === 'refunded' || status === 'closed') {
      wx.showToast({ title: '这笔订单没有完成，会员没有开通', icon: 'none' })
      return
    }
    // 还没到账（或查单没查成）：后台会接着查，回到这页或下拉时再看
    this.setData({ waiting: true })
  }
})
