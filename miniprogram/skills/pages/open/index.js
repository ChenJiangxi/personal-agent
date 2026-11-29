// 独立分包里的落脚页：从小微点进来时转到主包对应的页面（默认聊天页）
Page({
  onLoad(options) {
    const to = (options && options.to) || '/pages/chat/index'
    const tabs = ['/pages/chat/index', '/pages/board/index', '/pages/library/index', '/pages/me/index']
    if (tabs.indexOf(to.split('?')[0]) >= 0) wx.switchTab({ url: to.split('?')[0] })
    else wx.reLaunch({ url: to })
  }
})
