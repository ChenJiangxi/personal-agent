const api = require('../../utils/api')
const navtint = require('../../utils/navtint')

// 各家日历的添加步骤
const GUIDES = [
  { key: 'ios', name: 'iPhone', steps: ['复制下面的 webcal 链接', '打开「设置」→「日历」→「账户」→「添加账户」→「其他」', '选「添加已订阅的日历」，粘贴链接，点「下一步」再「存储」'] },
  { key: 'mi', name: '小米', steps: ['复制下面的 https 链接', '打开「日历」→ 右上角「…」→「设置」→「日历账户」或「订阅日历」', '选「添加订阅」，粘贴链接'] },
  { key: 'huawei', name: '华为', steps: ['复制下面的 https 链接', '打开「日历」→ 右上角「…」→「设置」→「订阅日历」或「管理日历账户」', '粘贴链接添加；部分机型没有订阅入口，可以在电脑上用 Outlook 订阅后同步'] },
  { key: 'outlook', name: 'Outlook', steps: ['复制下面的 https 链接', '网页版 Outlook → 日历 →「添加日历」→「从 Internet 订阅」', '粘贴链接，起个名字，保存'] }
]

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    enabled: false,
    url: '',
    webcal: '',
    guides: GUIDES,
    guide: 'ios',
    busy: false
  },

  onLoad() {
    this.load()
  },

  load() {
    this.setData({ loading: !this.loaded, error: '' })
    return api.get('/api/calendar').then((res) => {
      this.loaded = true
      this.apply(res)
    }).catch((err) => {
      if (this.loaded) wx.showToast({ title: err.message, icon: 'none' })
      else this.setData({ loading: false, error: err.message })
    })
  },

  apply(res) {
    this.setData({
      loading: false,
      enabled: !!(res && res.enabled && res.url),
      url: (res && res.url) || '',
      webcal: (res && res.webcal) || ''
    })
    navtint.tint(this, 'tone-persimmon')
  },

  onToggle(e) {
    const on = !!e.detail.value
    this.setData({ busy: true })
    const req = on ? api.post('/api/calendar', {}) : api.del('/api/calendar').then(() => ({ enabled: false }))
    req.then((res) => {
      this.setData({ busy: false })
      this.apply(res)
      wx.showToast({ title: on ? '开好了，按下面的步骤加到手机日历' : '关掉了，旧链接已失效', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: false, enabled: !on })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onGuide(e) {
    this.setData({ guide: e.currentTarget.dataset.key })
  },

  onCopy(e) {
    const which = e.currentTarget.dataset.which
    const data = which === 'webcal' ? this.data.webcal : this.data.url
    if (!data) return
    wx.setClipboardData({ data, success: () => wx.showToast({ title: '链接已复制', icon: 'none' }) })
  },

  onReset() {
    wx.showModal({
      title: '换一个新链接？',
      content: '旧链接会立刻失效，已经订阅的日历要用新链接重新订阅一次。链接被别人拿到时用这个。',
      confirmText: '换新链接',
      success: (m) => {
        if (!m.confirm) return
        api.post('/api/calendar', {}).then((res) => {
          this.apply(res)
          wx.showToast({ title: '换好了，重新订阅一次', icon: 'none' })
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  }
})
