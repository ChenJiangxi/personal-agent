// 用 Word 打开文档：下载服务端生成的 .docx，存成「标题.docx」，再用微信自带的文档查看器打开。
// 查看器右上角菜单里可以「发送给朋友」，转发出去的文件名就是标题。
const config = require('../config')

function safeName(title) {
  const name = String(title || '文档').replace(/[\\/:*?"<>|\s]+/g, ' ').trim().slice(0, 40)
  return name || '文档'
}

function download(url, token, filePath) {
  return new Promise((resolve, reject) => {
    const opts = {
      url,
      header: { Authorization: 'Bearer ' + token },
      success: resolve,
      fail: reject
    }
    if (filePath) opts.filePath = filePath
    wx.downloadFile(opts)
  })
}

function fileOf(res) {
  return res.filePath || res.tempFilePath
}

function openDocx(id, title) {
  const app = getApp()
  const url = config.API_BASE + '/api/docs/' + id + '/file'
  const userDir = wx.env && wx.env.USER_DATA_PATH
  const target = userDir ? userDir + '/' + safeName(title) + '.docx' : ''
  wx.showLoading({ title: '正在生成', mask: true })

  const attempt = (retried) => app.ensureLogin()
    .then((g) => download(url, g.token, target).catch(() => download(url, g.token, ''))) // 存不进用户目录就用临时文件
    .then((res) => {
      if (res.statusCode === 401 && !retried) return app.relogin().then(() => attempt(true))
      if (res.statusCode !== 200) throw new Error(res.statusCode === 404 ? '这份文档找不到了' : '文件没生成出来，稍后再试')
      return res
    })

  return attempt(false).then((res) => {
    if (!res || !fileOf(res)) return
    wx.hideLoading()
    return new Promise((resolve, reject) => {
      wx.openDocument({
        filePath: fileOf(res),
        fileType: 'docx',
        showMenu: true,
        success: resolve,
        fail: () => reject(new Error('这台手机打不开 Word 文件'))
      })
    })
  }).catch((err) => {
    wx.hideLoading()
    wx.showToast({ title: (err && err.message) || '网络不太好，请稍后再试', icon: 'none' })
  })
}

module.exports = { openDocx }
