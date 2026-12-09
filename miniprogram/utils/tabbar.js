// 页签页在 onShow 里调：告诉底部页签选中第几个，顺便带上「今天」的数字。
function select(page, index) {
  const bar = page && typeof page.getTabBar === 'function' ? page.getTabBar() : null
  if (!bar) return
  const g = (getApp() && getApp().globalData) || {}
  bar.setData({ selected: index, badge: g.boardBadge || '', hidden: false })
}

// 聊天页用：翻旧消息、打字时把页签栏收起来，回到底部再放出来
function hide(page, hidden) {
  const bar = page && typeof page.getTabBar === 'function' ? page.getTabBar() : null
  if (bar && bar.data.hidden !== hidden) bar.setData({ hidden })
}

module.exports = { select, hide }
