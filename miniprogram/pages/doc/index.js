const api = require('../../utils/api')
const { decorateDoc } = require('../../utils/format')
const { parse, toPlain } = require('../../utils/markdown')
const { openDocx } = require('../../utils/docfile')
const navtint = require('../../utils/navtint')

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    id: null,
    loading: true,
    error: '',
    doc: null,
    blocks: []
  },

  onLoad(options) {
    const id = Number(options && options.id) || null
    this.raw = null
    this.setData({ id })
    if (!id) {
      this.setData({ loading: false, error: '没找到这份文档' })
      return
    }
    this.load()
  },

  load() {
    this.setData({ loading: !this.raw, error: '' })
    return api.get('/api/docs/' + this.data.id).then((d) => {
      this.raw = d
      this.setData({ doc: decorateDoc(d), blocks: parse(d.content), loading: false })
      navtint.tint(this, 'tone-sky')
    }).catch((err) => {
      this.setData({ loading: false, error: this.raw ? '' : err.message })
      if (this.raw) wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onRetry() {
    this.load()
  },

  // 复制的是去掉格式符号的纯文字，贴进微信里不会有 # 和 **
  onCopy() {
    if (!this.raw) return
    // 《人工智能生成合成内容标识办法》：复制出去的文字也带上 AI 生成的标识
    wx.setClipboardData({ data: toPlain(this.raw.content) + '\n\n（本文由 AI 辅助生成）' })
  },

  onWord() {
    if (!this.raw) return
    openDocx(this.raw.id, this.raw.title)
  },

  onMore() {
    wx.showActionSheet({
      itemList: ['删除这份文档'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        wx.showModal({
          title: '删除这份文档？',
          content: '删了找不回来。',
          confirmText: '删除',
          confirmColor: '#C8553D',
          success: (m) => {
            if (!m.confirm) return
            api.del('/api/docs/' + this.data.id).then(() => {
              wx.showToast({ title: '已删除', icon: 'none' })
              setTimeout(() => wx.navigateBack(), 400)
            }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
          }
        })
      }
    })
  }
})
