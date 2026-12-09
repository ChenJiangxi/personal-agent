// 记事柴表情：空页面、出错页、专注结束时用。图片在服务端 /static/stickers/<key>.png（不进小程序包）。
const config = require('../../config')

Component({
  properties: {
    key: { type: String, value: 'okay' },
    size: { type: String, value: 'm' } // s 160rpx / m 240rpx / l 320rpx
  },
  data: { src: '' },
  observers: {
    key(k) {
      this.setData({ src: config.API_BASE + '/static/stickers/' + (k || 'okay') + '.png' })
    }
  }
})
