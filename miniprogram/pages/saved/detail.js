const api = require('../../utils/api')
const { decorateSaved } = require('../../utils/format')
const navtint = require('../../utils/navtint')

const LONG_CHARS = 280 // 全文超过这么多字才出「展开全文」

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    id: null,
    loading: true,
    error: '',
    item: null,
    expanded: false,
    long: false
  },

  onLoad(options) {
    const id = Number(options && options.id) || null
    this.setData({ id })
    if (!id) {
      this.setData({ loading: false, error: '没找到这条收藏' })
      return
    }
    this.load()
  },

  load() {
    this.setData({ loading: !this.data.item, error: '' })
    return api.get('/api/saved/' + this.data.id).then((it) => {
      const item = decorateSaved(it)
      this.setData({ item, loading: false, long: (it.content || '').length > LONG_CHARS })
      navtint.tint(this, 'tone-amber')
    }).catch((err) => {
      if (this.data.item) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  onToggle() {
    this.setData({ expanded: !this.data.expanded })
  },

  onPreview() {
    const url = this.data.item && this.data.item.image_url
    if (url) wx.previewImage({ current: url, urls: [url] })
  },

  // 小程序打不开第三方网页：复制链接，让用户去浏览器或微信聊天里打开
  onOpenUrl() {
    const url = this.data.item && this.data.item.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => {
        wx.showModal({
          title: '链接已复制',
          content: '小程序里打不开外部网页，粘贴到浏览器或发到微信聊天里就能打开。',
          showCancel: false,
          confirmText: '知道了'
        })
      }
    })
  },

  onAsk() {
    const it = this.data.item
    if (!it) return
    getApp().draftToChat('关于《' + it.title + '》，')
  },

  onMore() {
    wx.showActionSheet({
      itemList: ['删除这条收藏'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        wx.showModal({
          title: '删除这条收藏？',
          content: '删了它就找不到这条了。',
          confirmText: '删除',
          confirmColor: '#C8553D',
          success: (m) => {
            if (!m.confirm) return
            api.del('/api/saved/' + this.data.id).then(() => {
              wx.showToast({ title: '已删除', icon: 'none' })
              setTimeout(() => wx.navigateBack(), 400)
            }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
          }
        })
      }
    })
  }
})
