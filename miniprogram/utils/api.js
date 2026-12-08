const config = require('../config')

function buildQuery(query) {
  if (!query) return ''
  const parts = []
  Object.keys(query).forEach((k) => {
    const v = query[k]
    if (v === undefined || v === null || v === '') return
    parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(v))
  })
  return parts.length ? '?' + parts.join('&') : ''
}

// 从错误响应里取一句给人看的话。FastAPI 的校验错误 detail 是数组，统一成一句。
function readableError(res) {
  const data = res && res.data
  if (data && typeof data.detail === 'string' && data.detail) return data.detail
  if (res && res.statusCode >= 500) return '服务暂时不可用，请稍后再试'
  if (res && res.statusCode === 404) return '内容不存在或已删除'
  return '请求没成功，请稍后再试'
}

function rawRequest(method, url, data, token) {
  return new Promise((resolve, reject) => {
    wx.request({
      url,
      method,
      data,
      header: {
        'content-type': 'application/json',
        Authorization: 'Bearer ' + token
      },
      success: resolve,
      fail: () => reject(new Error('网络不太好，请稍后再试'))
    })
  })
}

function request(method, path, data, retried) {
  const app = getApp()
  return app.ensureLogin().then((g) => {
    return rawRequest(method, config.API_BASE + path, data, g.token)
  }).then((res) => {
    if (res.statusCode === 401 && !retried) {
      return app.relogin().then(() => request(method, path, data, true))
    }
    if (res.statusCode >= 200 && res.statusCode < 300) return res.data
    const err = new Error(readableError(res))
    err.statusCode = res.statusCode // 要按状态区分的页面用（如录音纪要的 403 = 会员功能）
    throw err
  })
}

module.exports = {
  request,
  readableError,
  get: (path, query) => request('GET', path + buildQuery(query)),
  post: (path, data) => request('POST', path, data || {}),
  patch: (path, data) => request('PATCH', path, data || {}),
  put: (path, data) => request('PUT', path, data || {}),
  del: (path) => request('DELETE', path)
}
