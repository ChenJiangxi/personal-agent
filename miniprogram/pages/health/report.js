// 一份体检单 / 化验单（第十四批）：先列不在参考范围里的，再列全部指标，最后是它的解读（不是诊断）和原件。
const api = require('../../utils/api')
const navtint = require('../../utils/navtint')

const FLAG = {
  high: { arrow: '↑', text: '偏高' },
  low: { arrow: '↓', text: '偏低' }
}

function decorateItem(x, i) {
  const f = FLAG[x.flag] || null
  return {
    key: i,
    name: x.name || '',
    value: (x.value || '') + (x.unit ? ' ' + x.unit : ''),
    ref: x.ref ? '参考 ' + x.ref : '',
    arrow: f ? f.arrow : '',
    flagText: f ? f.text : '',
    abnormal: !!f
  }
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    r: null,
    abnormal: [],
    items: [],
    deleting: false
  },

  onLoad(options) {
    this.id = options && options.id
    if (!this.id) {
      this.setData({ loading: false, error: '没有指定是哪份报告' })
      return
    }
    this.load()
  },

  load() {
    return api.get('/api/health/reports/' + this.id).then((r) => {
      const items = (r.items || []).map(decorateItem)
      this.setData({
        loading: false,
        error: '',
        r: {
          title: r.title || '体检报告',
          date: r.date || '',
          summary: r.summary || '',
          abnormalCount: r.abnormal_count || 0,
          unknownCount: r.unknown_count || 0,
          attachment: r.attachment || null
        },
        abnormal: items.filter((x) => x.abnormal),
        items
      })
      navtint.title(this, r.title || '体检报告')
      navtint.tint(this, null)
    }).catch((err) => this.setData({ loading: false, error: err.message }))
  },

  onRetry() {
    this.setData({ loading: true })
    this.load()
  },

  // 原件：图片直接预览；PDF 下载下来用系统打开
  openOriginal() {
    const a = this.data.r && this.data.r.attachment
    if (!a || !a.url) {
      wx.showToast({ title: '原件过了保留期，已经删了', icon: 'none' })
      return
    }
    if (a.kind === 'image') {
      wx.previewImage({ urls: [a.url], current: a.url })
      return
    }
    wx.showLoading({ title: '打开中' })
    wx.downloadFile({
      url: a.url,
      success: (res) => {
        wx.hideLoading()
        if (res.statusCode !== 200) {
          wx.showToast({ title: '没打开', icon: 'none' })
          return
        }
        wx.openDocument({ filePath: res.tempFilePath, fileType: 'pdf', showMenu: true, fail: () => wx.showToast({ title: '没打开', icon: 'none' }) })
      },
      fail: () => {
        wx.hideLoading()
        wx.showToast({ title: '网络不太好', icon: 'none' })
      }
    })
  },

  onDelete() {
    if (this.data.deleting) return
    wx.showModal({
      title: '删掉这份报告？',
      content: '抄下来的指标和原件都会删掉。',
      confirmText: '删掉',
      confirmColor: '#C8553D',
      success: (res) => {
        if (!res.confirm) return
        this.setData({ deleting: true })
        api.del('/api/health/reports/' + this.id).then(() => {
          getApp().globalData.healthDirty = true // 回到健康页时重新拉列表，不留已删的报告
          wx.showToast({ title: '删了', icon: 'success' })
          setTimeout(() => wx.navigateBack(), 500)
        }).catch((err) => {
          this.setData({ deleting: false })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
