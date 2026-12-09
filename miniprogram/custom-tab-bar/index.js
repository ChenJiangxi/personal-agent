// 底部页签（自定义 tabBar）：浮在底部的胶囊条，选中的一项衬白色圆底，图标没选中时是灰的。
// 每个页签页有自己的一份；页签页在 onShow 里用 utils/tabbar.js 的 select() 告诉它选中第几个。
// 「今天」上的数字由 utils/badge.js 更新（自定义 tabBar 不能用 wx.setTabBarBadge）。
const TABS = [
  { path: '/pages/chat/index', label: '聊天', icon: 'chat' },
  { path: '/pages/board/index', label: '今天', icon: 'today' },
  { path: '/pages/library/index', label: '功能', icon: 'apps' },
  { path: '/pages/me/index', label: '我的', icon: 'me' }
]

Component({
  data: { tabs: TABS, selected: -1, badge: '', hidden: false },
  lifetimes: {
    attached() {
      const g = (getApp() && getApp().globalData) || {}
      this.setData({ badge: g.boardBadge || '' })
    }
  },
  methods: {
    onTap(e) {
      const i = Number(e.currentTarget.dataset.i)
      if (i === this.data.selected) return
      this.setData({ selected: i }) // 先亮起来，切页时不闪
      wx.switchTab({ url: TABS[i].path })
    }
  }
})
