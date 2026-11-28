// 看板 tab 上的待确认数字。聊天页和看板页拿到看板数据时都会调一次。
const BOARD_TAB_INDEX = 1

function updateBoardBadge(count) {
  if (count > 0) {
    wx.setTabBarBadge({ index: BOARD_TAB_INDEX, text: count > 99 ? '99+' : String(count), fail() {} })
  } else {
    wx.removeTabBarBadge({ index: BOARD_TAB_INDEX, fail() {} })
  }
}

module.exports = { updateBoardBadge }
