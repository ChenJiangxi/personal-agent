const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { decorateOccurrence, decorateReminder, decorateWatch, decorateTask, groupByDay } = require('../../utils/format')
const { identity } = require('../../utils/avatar')
const { todayText, offsetOf, toEpoch } = require('../../utils/time')

const TASK_POLL_MS = 10000
const TASK_RECENT_MS = 24 * 3600 * 1000

// 后台任务：排队中、进行中的都显示；办完和没办成的只留 24 小时内的
function visibleTasks(items, prevList) {
  const prev = {}
  ;(prevList || []).forEach((t) => { prev[t.id] = t })
  const now = Date.now()
  return (items || []).filter((t) => {
    if (t.status === 'queued' || t.status === 'running') return true
    if (t.status !== 'done' && t.status !== 'failed') return false
    const at = toEpoch(t.finished_at || t.created_at)
    return !at || now - at < TASK_RECENT_MS
  }).map((t) => decorateTask(t, prev[t.id]))
}
const { updateBoardBadge } = require('../../utils/badge')

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

// 页头那句话：先说要你处理的，再说今天还剩的
function summarize(pending, upcoming) {
  if (pending.length) return '有 ' + pending.length + ' 件事等你确认'
  const today = upcoming.filter((r) => r.today).length
  if (today) return '今天还有 ' + today + ' 件事'
  if (upcoming.length) return '今天都安排好了'
  return '还没有提醒'
}

Page({
  data: {
    loading: true,
    loaded: false,
    error: '',
    todayText: todayText(),
    summary: '',
    pending: [],
    upcoming: [],
    groups: [],
    recent: [],
    watches: [],
    tasks: [],
    showRecent: false,
    busyId: null,
    avatar: '/assets/avatars/persimmon.png',
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onShow() {
    getApp().guardOnboarding()
    subscribe.refresh()
    this.visible = true
    this.setData(identity())
    this.load()
    this.loadTasks()
  },

  onHide() {
    this.visible = false
    this.stopPoll()
  },

  onUnload() {
    this.visible = false
    this.stopPoll()
  },

  onPullDownRefresh() {
    Promise.all([this.load(), this.loadTasks()]).then(() => wx.stopPullDownRefresh())
  },

  // ---------- 后台任务 ----------

  loadTasks() {
    return api.get('/api/tasks').then((res) => {
      this.setData({ tasks: visibleTasks(res.items, this.data.tasks) })
      this.syncPoll()
    }).catch(() => {
      this.syncPoll()
    })
  },

  // 有排队或进行中的任务、页面在前台时，每 10 秒刷一次进度
  syncPoll() {
    const live = this.data.tasks.some((t) => t.live)
    if (live && this.visible) {
      if (!this.pollTimer) this.pollTimer = setInterval(() => this.loadTasks(), TASK_POLL_MS)
    } else {
      this.stopPoll()
    }
  },

  stopPoll() {
    if (this.pollTimer) clearInterval(this.pollTimer)
    this.pollTimer = null
  },

  onExpandTask(e) {
    const id = e.currentTarget.dataset.id
    const i = this.data.tasks.findIndex((t) => t.id === id)
    if (i >= 0) this.setData({ ['tasks[' + i + '].expanded']: !this.data.tasks[i].expanded })
  },

  onCancelTask(e) {
    const id = e.currentTarget.dataset.id
    const i = this.data.tasks.findIndex((t) => t.id === id)
    if (i < 0 || this.data.tasks[i].busy) return
    this.setData({ ['tasks[' + i + '].busy']: true })
    api.del('/api/tasks/' + id).then(() => {
      this.setData({ tasks: this.data.tasks.filter((t) => t.id !== id) })
      this.syncPoll()
      wx.showToast({ title: '已取消', icon: 'none' })
    }).catch((err) => {
      const j = this.data.tasks.findIndex((t) => t.id === id)
      if (j >= 0) this.setData({ ['tasks[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 第一次显示整页加载；之后静默刷新，不清空已有内容
  load() {
    if (!this.data.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/board').then((res) => {
      const pending = (res.pending || []).map(decorateOccurrence)
      const upcoming = (res.upcoming || []).map(decorateReminder)
      const sample = (res.upcoming && res.upcoming[0] && res.upcoming[0].next_fire_at) ||
        (res.pending && res.pending[0] && res.pending[0].scheduled_at)
      this.applyLists(pending, upcoming, (res.recent || []).map(decorateOccurrence))
      this.setData({
        watches: (res.watches || []).map(decorateWatch),
        loading: false,
        loaded: true,
        error: '',
        todayText: todayText(sample ? offsetOf(sample) : null)
      })
    }).catch((err) => {
      if (this.data.loaded) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  applyLists(pending, upcoming, recent) {
    this.setData({
      pending,
      upcoming,
      groups: groupByDay(upcoming),
      recent,
      summary: summarize(pending, upcoming)
    })
    updateBoardBadge(pending.length)
  },

  onRetry() {
    this.load()
  },

  toggleRecent() {
    this.setData({ showRecent: !this.data.showRecent })
  },

  openOccurrence(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/occurrence/index?id=' + id })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  onConfirm(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const prev = { pending: this.data.pending, upcoming: this.data.upcoming, recent: this.data.recent }
    const item = prev.pending.find((p) => p.id === id)
    if (!item) return
    const optimistic = decorateOccurrence(Object.assign({}, item, { status: 'confirmed' }))
    this.applyLists(prev.pending.filter((p) => p.id !== id), prev.upcoming, [optimistic].concat(prev.recent))

    api.post('/api/occurrences/' + id + '/confirm').then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ recent: this.data.recent.map((r) => (r.id === id ? fresh : r)) })
    }).catch((err) => {
      this.applyLists(prev.pending, prev.upcoming, prev.recent)
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onSnooze(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 稍后还要再发一次，顺便攒额度
    if (this.data.busyId) return
    this.setData({ busyId: id })
    api.post('/api/occurrences/' + id + '/snooze', { minutes: 10 }).then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({
        busyId: null,
        pending: this.data.pending.map((p) => (p.id === id ? fresh : p))
      })
      wx.showToast({ title: '10 分钟后再提醒你', icon: 'none' })
    }).catch((err) => {
      this.setData({ busyId: null })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 在盯着的：停止
  onWatchMore(e) {
    const id = e.currentTarget.dataset.id
    wx.showActionSheet({
      itemList: ['停止盯着'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = this.data.watches
        this.setData({ watches: prev.filter((w) => w.id !== id) })
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '不盯了', icon: 'none' })
        }).catch((err) => {
          this.setData({ watches: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  },

  onMore(e) {
    const { id, kind } = e.currentTarget.dataset
    wx.showActionSheet({
      itemList: [kind === 'followup' ? '不用来问了' : '删除这个提醒'],
      itemColor: '#C8553D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        const prev = { pending: this.data.pending, upcoming: this.data.upcoming, recent: this.data.recent }
        this.applyLists(prev.pending, prev.upcoming.filter((u) => u.id !== id), prev.recent)
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
        }).catch((err) => {
          this.applyLists(prev.pending, prev.upcoming, prev.recent)
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
