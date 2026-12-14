// 打开同主体/已关联服务号主页（基础库 >= 3.7.10 支持 wx.openOfficialAccountProfile）。
// 未配置服务号原始 ID（gh_...）、基础库版本较低或跳转失败时，自动退回到复制服务号名称引导搜索。

function openProfile(opts) {
  const o = opts || {}
  const username = (o.username || '').trim()
  const name = (o.name || '').trim()

  const copyFallback = () => {
    if (!name) {
      wx.showToast({ title: '服务号还没配置', icon: 'none' })
      return
    }
    wx.setClipboardData({
      data: name,
      success: () => {
        wx.showToast({
          title: '已复制「' + name + '」，去微信搜一搜关注',
          icon: 'none',
          duration: 2800
        })
        if (typeof o.onFallback === 'function') o.onFallback()
      }
    })
  }

  if (username && typeof wx.openOfficialAccountProfile === 'function') {
    wx.openOfficialAccountProfile({
      username,
      success: () => {
        if (typeof o.onOpened === 'function') o.onOpened()
      },
      fail: (err) => {
        if (err && /cancel/i.test(err.errMsg || '')) return
        copyFallback()
      }
    })
    return true
  }

  copyFallback()
  return false
}

module.exports = { openProfile }
