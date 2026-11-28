// 文件上传：/api/upload（图片、文件）和 /api/voice（录音）。
// 带登录 token，401 时重新登录再传一次；onProgress 收到 0-100。
const config = require('../config')

function parseBody(raw) {
  if (raw && typeof raw === 'object') return raw
  try { return JSON.parse(raw) } catch (e) { return null }
}

function errorText(statusCode, body) {
  if (body && typeof body.detail === 'string' && body.detail) return body.detail
  if (statusCode === 413) return '文件太大了，最大 20MB'
  if (statusCode >= 500) return '服务暂时不可用，请稍后再试'
  return '上传没成功，请稍后再试'
}

/**
 * upload('/api/upload', tempPath, { onProgress }) → Promise<响应 JSON>
 * 返回的对象带 abort()，用于删掉还在上传的附件。
 */
function upload(path, filePath, opts) {
  const options = opts || {}
  const app = getApp()
  let task = null
  let aborted = false

  function attempt(retried) {
    return app.ensureLogin().then((g) => new Promise((resolve, reject) => {
      task = wx.uploadFile({
        url: config.API_BASE + path,
        filePath,
        name: 'file',
        header: { Authorization: 'Bearer ' + g.token },
        formData: options.formData || {},
        timeout: 120000,
        success: (res) => {
          const body = parseBody(res.data)
          if (res.statusCode === 401 && !retried) {
            app.relogin().then(() => attempt(true)).then(resolve, reject)
            return
          }
          if (res.statusCode >= 200 && res.statusCode < 300 && body) resolve(body)
          else reject(new Error(errorText(res.statusCode, body)))
        },
        fail: (err) => {
          if (aborted) reject(new Error('已取消'))
          else reject(new Error(err && err.errMsg && err.errMsg.indexOf('timeout') >= 0 ? '上传太慢，请重试' : '网络不太好，上传没成功'))
        }
      })
      if (task && task.onProgressUpdate && options.onProgress) {
        task.onProgressUpdate((p) => options.onProgress(p.progress || 0))
      }
    }))
  }

  const promise = attempt(false)
  promise.abort = () => {
    aborted = true
    if (task && task.abort) task.abort()
  }
  return promise
}

// 1536 → 1.5 KB；182044 → 178 KB；2.3 MB
function formatSize(bytes) {
  const n = Number(bytes) || 0
  if (n < 1024) return n + ' B'
  if (n < 1024 * 1024) return Math.round(n / 1024) + ' KB'
  return (n / 1024 / 1024).toFixed(1) + ' MB'
}

module.exports = { upload, formatSize }
