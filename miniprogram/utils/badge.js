// 「今天」tab 上的数字：待确认的提醒 + 等你点头的确认卡片。聊天页和「今天」页拿到数据时都会调一次。
const BOARD_TAB_INDEX = 1

function updateBoardBadge(count) {
  if (count > 0) {
    wx.setTabBarBadge({ index: BOARD_TAB_INDEX, text: count > 99 ? '99+' : String(count), fail() {} })
  } else {
    wx.removeTabBarBadge({ index: BOARD_TAB_INDEX, fail() {} })
  }
}

module.exports = { updateBoardBadge }
