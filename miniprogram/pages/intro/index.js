// 功能介绍：六张图（服务端 /static/intro/1-6.jpg，不进小程序包），最后一个按钮去聊天试试
const config = require('../../config')

Page({
  data: {
    shots: [1, 2, 3, 4, 5, 6].map((n) => config.API_BASE + '/static/intro/' + n + '.jpg')
  },
  onPreview(e) {
    wx.previewImage({ current: e.currentTarget.dataset.src, urls: this.data.shots })
  },
  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
