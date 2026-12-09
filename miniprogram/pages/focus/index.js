// 专注：从一件待办开始，定好分钟数。按服务端给的结束时刻倒计时，切走再回来照样对；
// 到点震一下，问做完没有，做完就把那件待办勾掉。用户切走了，服务端到点会另发一条提醒。
const api = require('../../utils/api')

const OPTIONS = [15, 25, 45, 60]

function fmt(sec) {
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s
}

Page({
  data: {
    state: 'loading', // loading | idle | running | ask | done
    title: '',
    itemId: 0,
    minutes: 25,
    options: OPTIONS,
    left: fmt(25 * 60),
    pct: 0,
    sessionId: 0,
    spent: 0,
    checked: false,
    busy: false
  },

  onLoad(q) {
    this.setData({ title: q.title ? decodeURIComponent(q.title) : '', itemId: Number(q.item_id) || 0 })
    this.resume()
  },

  onShow() {
    if (this.data.state === 'running') this.tick()
  },

  onUnload() {
    this.stopTimer()
    wx.setKeepScreenOn({ keepScreenOn: false })
  },

  // 上次没结束的接着走（从别的入口进来也一样）
  resume() {
    getApp().ensureLogin().then(() => api.get('/api/focus/current')).then((res) => {
      const f = res && res.session
      if (!f || f.status !== 'running') {
        this.setData({ state: 'idle' })
        return
      }
      const asked = this.data.itemId
      if (!asked || asked === f.item_id) {
        this.run(f)
        return
      }
      // 上一个还没结束，这次点的是另一件：问一声，别悄悄换掉
      const wanted = { itemId: asked, title: this.data.title }
      wx.showModal({
        title: '上一个专注还没结束',
        content: '「' + f.title + '」还在计时。',
        confirmText: '继续上一个',
        cancelText: '换成这件',
        success: (r) => {
          if (r.confirm) {
            this.run(f)
            return
          }
          api.post('/api/focus/' + f.id + '/finish', { cancelled: true }).catch(() => {})
          this.setData(Object.assign({ state: 'idle' }, wanted))
        }
      })
    }).catch(() => this.setData({ state: 'idle' }))
  },

  onPickMinutes(e) {
    const m = Number(e.currentTarget.dataset.m)
    this.setData({ minutes: m, left: fmt(m * 60) })
  },

  onStart() {
    this.startWith(this.data.minutes)
  },

  startWith(minutes) {
    if (this.data.busy) return
    this.setData({ busy: true })
    api.post('/api/focus', { minutes, item_id: this.data.itemId || null, title: this.data.title })
      .then((f) => this.run(f))
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      .then(() => this.setData({ busy: false }))
  },

  run(f) {
    this.endAt = Date.now() + (f.ends_at_ms - f.now_ms)
    this.total = f.minutes * 60000
    this.setData({ state: 'running', sessionId: f.id, title: f.title, itemId: f.item_id || 0, minutes: f.minutes })
    wx.setKeepScreenOn({ keepScreenOn: true })
    this.stopTimer()
    this.tick()
    this.timer = setInterval(() => this.tick(), 1000)
  },

  tick() {
    const left = Math.max(0, this.endAt - Date.now())
    this.setData({ left: fmt(Math.ceil(left / 1000)), pct: Math.min(100, Math.round((1 - left / this.total) * 100)) })
    if (left <= 0) this.ask(true)
  },

  stopTimer() {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  },

  ask(timeUp) {
    this.stopTimer()
    wx.setKeepScreenOn({ keepScreenOn: false })
    if (timeUp) wx.vibrateLong({ fail() {} })
    this.setData({ state: 'ask' })
  },

  // 提前结束：也问一句做完没有
  onStopEarly() {
    this.ask(false)
  },

  onGiveUp() {
    wx.showModal({
      title: '不专注了？',
      content: '这次不算进专注时长。',
      confirmText: '不专注了',
      success: (r) => {
        if (!r.confirm) return
        this.stopTimer()
        this.finish({ cancelled: true }).then((res) => {
          if (!res) { // 没结束成功：留在这页，接着计时
            this.timer = setInterval(() => this.tick(), 1000)
            return
          }
          wx.navigateBack({ fail: () => wx.switchTab({ url: '/pages/board/index' }) })
        })
      }
    })
  },

  onDone() {
    this.finish({ done_item: !!this.data.itemId }).then((res) => {
      if (!res) return
      this.setData({ state: 'done', spent: res.session.actual_min, checked: !!res.item })
    })
  },

  onNotYet() {
    this.finish({}).then((res) => {
      if (res) this.setData({ state: 'done', spent: res.session.actual_min, checked: false })
    })
  },

  // 还没做完，再来 10 分钟
  onMore() {
    this.finish({}).then((res) => { if (res) this.startWith(10) })
  },

  finish(body) {
    if (!this.data.sessionId) return Promise.resolve(null)
    this.setData({ busy: true })
    return api.post('/api/focus/' + this.data.sessionId + '/finish', body).then((res) => {
      this.setData({ busy: false })
      return res
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
      return null
    })
  },

  onBack() {
    wx.navigateBack({ fail: () => wx.switchTab({ url: '/pages/board/index' }) })
  }
})
