// 「今天」页签上的数字：待确认的提醒 + 等你点头的确认卡片。聊天页和「今天」页拿到数据时都会调一次。
// 底部是自定义页签栏，wx.setTabBarBadge 管不到它：数字记在 globalData 里，再写给当前页的页签栏。
function updateBoardBadge(count) {
  const text = count > 0 ? (count > 99 ? '99+' : String(count)) : ''
  const app = getApp()
  if (app && app.globalData) app.globalData.boardBadge = text
  const pages = getCurrentPages()
  const page = pages[pages.length - 1]
  const bar = page && typeof page.getTabBar === 'function' ? page.getTabBar() : null
  if (bar) bar.setData({ badge: text })
}

module.exports = { updateBoardBadge }
