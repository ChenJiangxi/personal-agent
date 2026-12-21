// 会员：当前状态、会员权益、月/季/年卡选档、虚拟支付下单与查单。
// 付款走小程序虚拟支付（wx.requestVirtualPayment），以服务端发货通知 / 查单结果为准。
const api = require('../../utils/api')
const navtint = require('../../utils/navtint')
const member = require('../../utils/member')
const { identity } = require('../../utils/avatar')

const CHECK_GAP_MS = 2000
const CHECK_RETRIES = 5 // 第一次查单之后，还是 created 就隔 2 秒再查，最多再查 5 次
const rtlog = wx.getRealtimeLogManager ? wx.getRealtimeLogManager() : null

function wxLogin() {
  return new Promise((resolve, reject) => {
    wx.login({
      success: (r) => (r && r.code ? resolve(r.code) : reject(new Error('微信登录没成功，再试一次'))),
      fail: () => reject(new Error('微信登录没成功，再试一次'))
    })
  })
}

function versionLess(a, b) {
  const x = String(a || '0').split('.').map(Number)
  const y = String(b || '0').split('.').map(Number)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0)
    if (d) return d < 0
  }
  return false
}

function deviceEnv() {
  try {
    const dev = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    const app = wx.getAppBaseInfo ? wx.getAppBaseInfo() : wx.getSystemInfoSync()
    return {
      platform: String((dev && dev.platform) || '').toLowerCase(),
      wx_version: String((app && app.version) || ''),
      sdk_version: String((app && app.SDKVersion) || '')
    }
  } catch (e) {
    return { platform: '', wx_version: '', sdk_version: '' }
  }
}

function iosWechatTooOld() {
  const info = deviceEnv()
  return info.platform === 'ios' && !!info.wx_version && versionLess(info.wx_version, '8.0.68')
}

function payErrorText(code, rawMsg, platform) {
  const c = code !== undefined && code !== null && code !== '' ? String(code) : ''
  const msg = String(rawMsg || '')
  if (/尚未开启iOS支付|iOS支付/i.test(msg)) {
    return '当前小程序尚未开通 iOS 虚拟支付，需在微信公众平台「虚拟支付 → 基本配置」中开启 iOS 支付（错误码 ' + (c || '-15001') + '）'
  }
  const hints = {
    '-15001': platform === 'ios'
      ? '参数或 iOS 虚拟支付配置未就绪（请确认微信后台已设置小程序简称且开通 iOS 支付）'
      : '支付参数校验未通过',
    '-15002': '订单号重复，请重新点一次购买',
    '-15003': '微信支付服务暂时繁忙，请稍后再试',
    '-15005': '登录状态校验失败，请重新打开小程序再试',
    '-15006': '支付签名校验未通过',
    '-15007': '登录态已过期，请再试一次',
    '-15011': '支付环境配置不匹配（现网/沙箱）',
    '-15013': '商品价格与微信后台配置不一致',
    '-15014': '商品刚发布，同步生效约需 10–30 分钟，请稍后再试'
  }
  const base = hints[c] || '支付未能发起，请稍后再试'
  const detail = [c ? '错误码 ' + c : '', rawMsg ? String(rawMsg).slice(0, 120) : ''].filter(Boolean).join(' · ')
  return detail ? base + '\n（' + detail + '）' : base
}

function reportPayFail(outTradeNo, code, rawMsg, cancelled) {
  const info = deviceEnv()
  const payload = Object.assign({
    err_code: code !== undefined && code !== null ? String(code) : '',
    err_msg: String(rawMsg || '').slice(0, 380)
  }, info)
  if (!cancelled) {
    console.error('virtualPayment fail', outTradeNo, payload)
    if (rtlog) rtlog.error('virtualPayment fail', JSON.stringify({ order: outTradeNo, ...payload }))
  }
  if (!outTradeNo) return
  api.post('/api/member/orders/' + encodeURIComponent(outTradeNo) + '/fail', payload).catch(() => {})
}

// 拉起虚拟支付。sign_data 是字符串，原样传，不能再 JSON.stringify 或改动
function pay(order) {
  return new Promise((resolve, reject) => {
    wx.requestVirtualPayment({
      mode: order.mode,
      signData: order.sign_data,
      paySig: order.pay_sig,
      signature: order.signature,
      success: () => resolve(),
      fail: (e) => {
        const rawCode = e && (e.errCode !== undefined ? e.errCode : e.errno)
        const rawMsg = (e && e.errMsg) || ''
        const cancelled = Number(rawCode) === -2 || /cancel/i.test(rawMsg)
        const info = deviceEnv()
        reportPayFail(order.out_trade_no, rawCode, rawMsg, cancelled)
        const err = new Error(cancelled ? '已取消支付' : payErrorText(rawCode, rawMsg, info.platform))
        err.cancelled = cancelled
        err.code = rawCode
        err.rawMsg = rawMsg
        reject(err)
      }
    })
  })
}

function perMonthText(priceFen, days) {
  const d = Math.max(1, Number(days) || 30)
  const months = d >= 360 ? 12 : Math.max(1, Math.round(d / 30.4))
  const per = (Number(priceFen) || 0) / 100 / months
  const formatted = per >= 10 ? per.toFixed(1).replace(/\.0$/, '') : per.toFixed(2).replace(/\.?0+$/, '')
  return months <= 1 ? '¥' + formatted + '/月' : '约 ¥' + formatted + '/月'
}

function buildProducts(rawProducts) {
  const list = rawProducts || []
  const monthItem = list.find((p) => Number(p.days) >= 28 && Number(p.days) <= 35) || list[0]
  const baseDaily = monthItem && monthItem.days ? Number(monthItem.price) / Number(monthItem.days) : 0
  return list.map((p) => {
    const days = Number(p.days) || 31
    const price = Number(p.price) || 0
    let badge = ''
    let best = false
    if (baseDaily > 0 && days >= 60) {
      const savePct = Math.round((1 - (price / days) / baseDaily) * 100)
      if (days >= 300) {
        badge = savePct >= 10 ? '最划算 · 省' + savePct + '%' : '最划算'
        best = true
      } else if (savePct >= 5) {
        badge = '省' + savePct + '%'
      }
    }
    return {
      id: p.id,
      name: p.name || p.id,
      price: member.yuan(price),
      daysText: days + ' 天',
      length: member.lengthText(days),
      perMonth: perMonthText(price, days),
      badge,
      best
    }
  })
}

function buildPerks(freeN, memberN) {
  return [
    {
      key: 'chat',
      icon: '/assets/clay/abilities.png',
      tone: 'tone-persimmon',
      title: '每日 ' + (memberN || 200) + ' 条对话',
      desc: '告别每日 ' + (freeN || 5) + ' 条上限，全天随时畅聊'
    },
    {
      key: 'brief',
      icon: '/assets/clay/calendar.png',
      tone: 'tone-amber',
      title: '早报与晚间复盘',
      desc: '晨间卡片简报、关注话题与每晚小结'
    },
    {
      key: 'auto',
      icon: '/assets/clay/auto.png',
      tone: 'tone-sky',
      title: '自动化与后台调研',
      desc: '定时巡检、来信自动处理与联网长任务'
    },
    {
      key: 'tools',
      icon: '/assets/clay/mail.png',
      tone: 'tone-sage',
      title: '邮箱与录音纪要',
      desc: '重点邮件整理、账单识别与录音一键出要点'
    }
  ]
}

function view(st) {
  const on = !!st.enabled
  const limit = Math.max(0, Number(st.messages_limit) || 0)
  const used = Math.max(0, Number(st.messages_today) || 0)
  const until = member.dayOf(st.member_until)
  const daysLeft = Math.max(0, Number(st.days_left) || 0)
  let plan = '免费版'
  let planTag = '当前方案'
  let planSub = '提醒、清单、记账永久免费'
  if (!on) {
    plan = '全部功能免费开放'
    planTag = '免费体验'
    planSub = '当前所有能力不限次数使用'
  } else if (st.is_member) {
    planTag = st.expiring_soon ? '即将到期' : 'Foldie 会员'
    plan = daysLeft ? '还剩 ' + daysLeft + ' 天' : '会员生效中'
    planSub = until ? '有效期至 ' + until + ' · 续费顺延叠加' : '全部会员功能已解锁'
  } else if (until) {
    planTag = '已到期'
    planSub = '会员已于 ' + until + ' 到期，规则已保留'
  }
  const products = buildProducts(st.products)
  return {
    on,
    isMember: !!st.is_member,
    expiringSoon: !!st.expiring_soon,
    daysLeft,
    plan,
    planTag,
    planSub,
    used,
    limit,
    left: Math.max(0, limit - used),
    usePct: limit ? Math.min(100, Math.round((used / limit) * 100)) : 0,
    freeN: st.free_daily_messages || 5,
    memberN: st.member_daily_messages || 200,
    perks: buildPerks(st.free_daily_messages, st.member_daily_messages),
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
    waiting: false,
    avatar: '/assets/avatars/shiba.png',
    avatarHappy: '/assets/avatars/shiba-happy.png'
  },

  onLoad() {
    this.raw = null
    this.pickedByUser = false
    navtint.title(this, '会员')
    this.setData(identity())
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

  apply(st) {
    this.raw = Object.assign({}, this.raw || {}, st)
    const m = view(this.raw)
    let pick = this.data.pick
    if (!this.pickedByUser && m.products.length >= 2) {
      // 默认选中「季卡」或标注最划算的档位，三卡并排时更有层次
      const bestIdx = m.products.findIndex((p) => p.best)
      pick = bestIdx >= 0 ? bestIdx : 0
    }
    pick = Math.min(pick, Math.max(0, m.products.length - 1))
    this.setData({ m, pick, loading: false, error: '' })
    member.syncUser(this.raw)
  },

  arrived(st) {
    return !!st.is_member && (!this.before.member || st.member_until !== this.before.until)
  },

  onPick(e) {
    if (this.data.phase || !(this.data.m && this.data.m.canBuy)) return
    this.pickedByUser = true
    this.setData({ pick: +e.currentTarget.dataset.i })
  },

  onBuy() {
    const m = this.data.m
    if (this.data.phase || !m || !m.canBuy) return
    const p = m.products[this.data.pick]
    if (!p) return
    if (typeof wx.requestVirtualPayment !== 'function') {
      wx.showModal({ title: '微信版本过低', content: '当前微信版本不支持虚拟支付，请更新微信后再试。', showCancel: false })
      return
    }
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
        const msg = (err && err.message) || '没付成功，再试一次'
        if (err && (err.code !== undefined || err.rawMsg)) {
          wx.showModal({ title: '支付未完成', content: msg, showCancel: false, confirmText: '知道了' })
        } else {
          wx.showToast({ title: msg, icon: 'none' })
        }
      })
  },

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
    this.setData({ waiting: true })
  }
})
