// 隐私与数据（第十二批）：导出我的数据、注销账号。
// 导出：先下载打包好的 zip，再让用户点一下发到聊天里保存（转发文件必须是用户亲手点的，所以分两步）。
// 注销：说清楚会删掉什么，建议先导出；输入「注销」两个字才能点，点了再确认一次。
const api = require('../../utils/api')
const config = require('../../config')

function sizeText(n) {
  if (!n) return ''
  if (n < 1024 * 1024) return Math.max(1, Math.round(n / 1024)) + ' KB'
  return (n / 1024 / 1024).toFixed(1) + ' MB'
}

function stamp() {
  const d = new Date()
  const pad = (n) => (n < 10 ? '0' : '') + n
  return d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate())
}

Page({
  data: {
    agentName: '',
    exporting: false,
    exportPath: '',
    exportSize: '',
    confirmText: '',
    canDelete: false,
    deleting: false
  },

  onLoad(options) {
    const app = getApp()
    const cfg = (app.globalData && app.globalData.config) || {}
    const u = (app.globalData && app.globalData.user) || {}
    this.focus = options && options.focus
    this.setData({ agentName: u.agent_name || cfg.agent_name || '记事柴' })
  },

  onReady() {
    if (this.focus === 'delete') {
      setTimeout(() => wx.pageScrollTo({ selector: '#delete', duration: 300 }), 120)
    }
  },

  // ---------- 导出 ----------

  onExport() {
    if (this.data.exporting) return
    this.setData({ exporting: true, exportPath: '', exportSize: '' })
    getApp().ensureLogin().then((g) => new Promise((resolve, reject) => {
      wx.downloadFile({
        url: config.API_BASE + '/api/me/export',
        header: { Authorization: 'Bearer ' + g.token },
        success: (res) => {
          if (res.statusCode === 200) resolve(res.tempFilePath)
          else if (res.statusCode === 429) reject(new Error('10 分钟内只能导出一次，过一会儿再来'))
          else reject(new Error('没打包成功，稍后再试'))
        },
        fail: () => reject(new Error('网络不太好，稍后再试'))
      })
    })).then((path) => {
      this.setData({ exporting: false, exportPath: path })
      try {
        wx.getFileSystemManager().getFileInfo({
          filePath: path,
          success: (r) => this.setData({ exportSize: sizeText(r.size) })
        })
      } catch (e) { /* 拿不到大小就不显示 */ }
    }).catch((err) => {
      this.setData({ exporting: false })
      wx.showToast({ title: (err && err.message) || '没打包成功', icon: 'none' })
    })
  },

  // 必须在点击里直接调，所以和下载分开
  onShare() {
    const path = this.data.exportPath
    if (!path) return
    wx.shareFileMessage({
      filePath: path,
      fileName: this.data.agentName + '的数据-' + stamp() + '.zip',
      success: () => wx.showToast({ title: '发出去了', icon: 'none' }),
      fail: (e) => {
        if (e && /cancel/.test(e.errMsg || '')) return
        wx.showToast({ title: '没发出去，再点一次试试', icon: 'none' })
      }
    })
  },

  // ---------- 注销 ----------

  onConfirmInput(e) {
    const v = (e.detail.value || '').trim()
    this.setData({ confirmText: v, canDelete: v === '注销' })
  },

  scrollToExport() {
    wx.pageScrollTo({ scrollTop: 0, duration: 300 })
  },

  onDelete() {
    if (!this.data.canDelete || this.data.deleting) return
    wx.showModal({
      title: '最后确认',
      content: '账号和全部数据会马上删掉，不能恢复。确定注销吗？',
      confirmText: '注销',
      confirmColor: '#C2412E',
      cancelText: '再想想',
      success: (m) => {
        if (!m.confirm) return
        this.setData({ deleting: true })
        api.post('/api/me/delete', { confirm: '注销' }).then(() => {
          // 本地存的登录信息、草稿、缓存都属于这个账号，一起清掉
          const app = getApp()
          app.globalData.token = ''
          app.globalData.user = null
          try { wx.clearStorageSync() } catch (e) { /* 清不掉也不影响：token 在服务端已经失效 */ }
          wx.showToast({ title: '已注销', icon: 'none' })
          setTimeout(() => wx.reLaunch({ url: '/pages/onboarding/index' }), 600)
        }).catch((err) => {
          this.setData({ deleting: false })
          wx.showToast({ title: (err && err.message) || '没注销成功，稍后再试', icon: 'none' })
        })
      }
    })
  }
})
