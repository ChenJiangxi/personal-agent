// SKILL 共用：带上登录 token 调记事柴的后端（/api/skill/*）。
// SKILL 在微信客户端的独立环境里运行：先用小程序存下的 token；没有或过期就重新 wx.login 换一个。
const config = require('./config')

const TOKEN_KEY = 'pa_token'

function login() {
  return new Promise((resolve, reject) => {
    wx.login({
      success(res) {
        if (!res.code) return reject(new Error('登录失败'))
        wx.request({
          url: config.API_BASE + '/api/auth/login',
          method: 'POST',
          // 新用户要先在小程序里同意使用说明；主包同意后存的版本号一起带上
          data: { code: res.code, privacy_version: wx.getStorageSync('pa_consent_version') || '' },
          header: { 'content-type': 'application/json' },
          success(r) {
            if (r.statusCode === 200 && r.data && r.data.token) {
              try { wx.setStorageSync(TOKEN_KEY, r.data.token) } catch (e) { /* 存不了就只用这一次 */ }
              resolve(r.data.token)
            } else if (r.statusCode === 403) {
              reject(new Error('请先打开记事柴小程序，看一下使用说明并同意，再回来用'))
            } else {
              reject(new Error((r.data && r.data.detail) || '登录失败'))
            }
          },
          fail() { reject(new Error('网络不太好')) }
        })
      },
      fail() { reject(new Error('登录失败')) }
    })
  })
}

function send(method, path, data, token) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: config.API_BASE + path,
      method,
      data,
      timeout: 120000,
      header: { 'content-type': 'application/json', Authorization: 'Bearer ' + token },
      success(r) { resolve(r) },
      fail() { reject(new Error('网络不太好，没连上记事柴')) }
    })
  })
}

async function call(method, path, data) {
  let token = ''
  try { token = wx.getStorageSync(TOKEN_KEY) || '' } catch (e) { token = '' }
  if (!token) token = await login()
  let r = await send(method, path, data, token)
  if (r.statusCode === 401) {
    token = await login()
    r = await send(method, path, data, token)
  }
  if (r.statusCode !== 200) {
    const detail = r.data && typeof r.data.detail === 'string' ? r.data.detail : '没办成，稍后再试'
    throw new Error(detail)
  }
  return r.data
}

// 统一成小程序 MCP 的返回格式；page 标成 page-link，小微会在回复里带上可以点进来的页面链接
function ok(data) {
  return {
    isError: false,
    content: [{ type: 'text', text: data.text || '好了' }],
    structuredContent: { text: data.text || '', page: '/' + (data.page || 'pages/chat/index') }
  }
}

function fail(e) {
  return { isError: true, content: [{ type: 'text', text: (e && e.message) || '没办成' }] }
}

module.exports = { call, ok, fail }
