const config = require('./config')
const subscribe = require('./utils/subscribe')

const TOKEN_KEY = 'pa_token'

// 大数字的字体（.figure）：先用内置的 data URL，不支持时退回服务端的同一个文件；都失败就用系统字，不影响使用
function loadFigureFont() {
  if (!wx.loadFontFace) return
  const fallback = () => wx.loadFontFace({
    global: true, family: 'Figure', source: 'url("' + config.API_BASE + '/static/figure.woff")', fail() {}
  })
  wx.loadFontFace({
    global: true,
    family: 'Figure',
    source: 'url("' + require('./utils/figurefont.js') + '")',
    fail: fallback
  })
}

App({
  globalData: {
    token: '',
    user: null,
    config: null,
    // 别的页面想让聊天输入框先填好一句话（如「帮我想想送妈妈什么」）：放这里再 switchTab 到聊天，聊天页 onShow 取走
    chatDraft: ''
  },

  onLaunch() {
    loadFigureFont()
    this.globalData.token = wx.getStorageSync(TOKEN_KEY) || ''
    // 每次启动都重新登录一次，拿到最新的用户信息和配置。失败时页面自己重试。
    this.ready = this.login().catch(() => null)
    subscribe.refresh()
  },

  // 已登录直接返回；否则发起（或复用进行中的）登录。resolve 的是 globalData。
  ensureLogin() {
    if (this.globalData.token && this.globalData.user) {
      return Promise.resolve(this.globalData)
    }
    return this.login()
  },

  login() {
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
            data: { code: res.code },
            header: { 'content-type': 'application/json' },
            success: (r) => {
              if (r.statusCode === 200 && r.data && r.data.token) {
                this.globalData.token = r.data.token
                this.globalData.user = r.data.user || null
                this.globalData.config = r.data.config || null
                wx.setStorageSync(TOKEN_KEY, r.data.token)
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

  // 还没走完首次设置（起名、选样子和性格）的，先去设置页。tab 页的 onShow 里调用。
  // 只认明确的 false：老版本服务端没有这个字段时不拦。resolve 为 true 表示已经跳走。
  guardOnboarding() {
    return this.ensureLogin().then((g) => {
      const u = g.user
      if (!u || u.onboarded !== false) return false
      if (!this._onboardingOpen) {
        this._onboardingOpen = true
        wx.reLaunch({
          url: '/pages/onboarding/index',
          complete: () => { this._onboardingOpen = false }
        })
      }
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
