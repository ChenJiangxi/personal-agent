const config = require('./config')
const subscribe = require('./utils/subscribe')

const TOKEN_KEY = 'pa_token'
const REF_KEY = 'pa_ref'
const CONSENT_KEY = 'pa_consent_version'
const CONSENT_VERSION = '2026-11-30'

// 线上的 JS 错误写进实时日志：小程序后台「开发管理 → 运维中心 → 实时日志」能按用户和时间查到堆栈
const rtlog = wx.getRealtimeLogManager ? wx.getRealtimeLogManager() : null

function logError(kind, detail) {
  const text = detail && detail.stack ? detail.stack : String((detail && detail.message) || detail || '')
  if (rtlog) rtlog.error(kind, text.slice(0, 2000))
  console.error(kind, detail)
}

App({
  globalData: {
    token: '',
    user: null,
    config: null,
    // 别的页面想让聊天输入框先填好一句话（如「帮我想想送妈妈什么」）：放这里再 switchTab 到聊天，聊天页 onShow 取走
    chatDraft: ''
  },

  onError(msg) {
    logError('onError', msg)
  },

  onUnhandledRejection(res) {
    logError('unhandledRejection', res && res.reason)
  },

  onShow(options) {
    this.keepRef(options)
  },

  onLaunch(options) {
    this.keepRef(options)
    this.globalData.token = wx.getStorageSync(TOKEN_KEY) || ''
    // 新用户和需要重新确认隐私版本的用户：先展示说明，未同意前不创建账号。
    // 不在 onLaunch 中直接调用 wx.reLaunch，避免与首页挂载竞态导致跳转被忽略；统一交由页面 onShow 触发跳转。
    if (this.needsConsent()) {
      this.ready = Promise.resolve(this.globalData)
    } else {
      // 每次启动都重新登录一次，拿到最新的用户信息和配置。失败时页面自己重试。
      this.ready = this.login().catch(() => null)
    }
    subscribe.refresh()
  },

  // 从朋友分享的卡片进来：路径里带 ref=邀请码，先存着，登录时交给服务端
  keepRef(options) {
    const ref = options && options.query && options.query.ref
    if (ref) {
      try { wx.setStorageSync(REF_KEY, String(ref).slice(0, 12)) } catch (e) { /* 存不了就算了 */ }
    }
  },

  needsConsent() {
    return wx.getStorageSync(CONSENT_KEY) !== CONSENT_VERSION
  },

  acceptConsent() {
    wx.setStorageSync(CONSENT_KEY, CONSENT_VERSION)
  },

  // 已登录直接返回；否则发起（或复用进行中的）登录。resolve 的是 globalData。
  ensureLogin() {
    if (this.globalData.token && this.globalData.user) {
      return Promise.resolve(this.globalData)
    }
    return this.login()
  },

  login() {
    if (this.needsConsent()) return Promise.reject(new Error('请先阅读并同意使用说明'))
    if (this._loginPromise) return this._loginPromise
    const p = new Promise((resolve, reject) => {
      wx.login({
        success: (res) => {
          if (!res.code) {
            reject(new Error('登录失败，请稍后重试'))
            return
          }
          wx.request({
            url: config.API_BASE + '/api/auth/login',
            method: 'POST',
            data: { code: res.code, privacy_version: wx.getStorageSync(CONSENT_KEY) || '', ref: wx.getStorageSync(REF_KEY) || '' },
            header: { 'content-type': 'application/json' },
            success: (r) => {
              if (r.statusCode === 200 && r.data && r.data.token) {
                this.globalData.token = r.data.token
                this.globalData.user = r.data.user || null
                this.globalData.config = r.data.config || null
                wx.setStorageSync(TOKEN_KEY, r.data.token)
                if (wx.getStorageSync(REF_KEY)) wx.removeStorageSync(REF_KEY)
                resolve(this.globalData)
              } else {
                const detail = r.data && typeof r.data.detail === 'string' ? r.data.detail : ''
                reject(new Error(detail || '登录失败，请稍后重试'))
              }
            },
            fail: () => reject(new Error('网络不太好，登录没成功'))
          })
        },
        fail: () => reject(new Error('登录失败，请稍后重试'))
      })
    })
    this._loginPromise = p
    const clear = () => { this._loginPromise = null }
    p.then(clear, clear)
    return p
  },

  // token 失效时调用：清掉旧 token 重新登录。
  relogin() {
    this.globalData.token = ''
    this.globalData.user = null
    wx.removeStorageSync(TOKEN_KEY)
    return this.login()
  },

  setUser(user, cfg) {
    if (user) this.globalData.user = user
    if (cfg) this.globalData.config = cfg
  },

  openOnboarding(consent) {
    const pages = getCurrentPages()
    const top = pages[pages.length - 1]
    if (top && top.route === 'pages/onboarding/index') return
    if (this._onboardingOpen) return
    this._onboardingOpen = true
    const url = consent ? '/pages/onboarding/index?consent=1' : '/pages/onboarding/index'
    const done = () => {
      clearTimeout(this._onboardingTimer)
      this._onboardingTimer = setTimeout(() => { this._onboardingOpen = false }, 300)
    }
    clearTimeout(this._onboardingTimer)
    this._onboardingTimer = setTimeout(() => { this._onboardingOpen = false }, 2000)
    wx.reLaunch({
      url,
      success: done,
      fail: () => {
        wx.navigateTo({ url, complete: done })
      }
    })
  },

  openConsent() {
    this.openOnboarding(true)
  },

  // 还没同意使用说明或走完首次设置的，先去引导页。tab 页的 onShow 里调用。
  guardOnboarding() {
    if (this.needsConsent()) {
      this.openConsent()
      return Promise.resolve(true)
    }
    return this.ensureLogin().then((g) => {
      const u = g.user
      if (!u || u.onboarded !== false) return false
      this.openOnboarding(false)
      return true
    }).catch(() => false)
  },

  // 跳回聊天并在输入框填好一句话，用户看一眼再发
  // send=true：到了聊天页直接发出去（「它想到的」点了「好，帮我做」）；否则只填进输入框让用户看一眼
  draftToChat(text, send) {
    this.globalData.chatDraft = text || ''
    this.globalData.chatDraftSend = !!send
    wx.switchTab({ url: '/pages/chat/index' })
  },

  setCredits(credits) {
    if (this.globalData.user && typeof credits === 'number') {
      this.globalData.user.credits = credits
    }
  }
})
