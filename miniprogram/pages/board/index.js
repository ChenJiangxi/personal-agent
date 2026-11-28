const api = require('../../utils/api')
const cal = require('../../utils/calendar')
const subscribe = require('../../utils/subscribe')
const {
  decorateOccurrence, decorateReminder, decorateWatch, decorateTask, decorateProposal, decorateGoal, groupByDay
} = require('../../utils/format')
const { identity } = require('../../utils/avatar')
const { todayText, offsetOf, toEpoch } = require('../../utils/time')
const { updateBoardBadge } = require('../../utils/badge')

const TASK_POLL_MS = 10000
const TASK_RECENT_MS = 24 * 3600 * 1000
const USAGE_HOT = 0.8
const GOALS_SHOWN = 3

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

function templateId() {
  const cfg = getApp().globalData.config
  return (cfg && cfg.reminder_template_id) || ''
}

function openProposals(proposals) {
  return proposals.filter((p) => p.status === 'pending')
}

// 页头那句话：先说要你点头的，再说要你确认的，再说后台在办的
function summarize(proposals, pending, tasks) {
  const ask = openProposals(proposals).length
  if (ask) return '有 ' + ask + ' 件事等你点头'
  if (pending.length) return '有 ' + pending.length + ' 件事等你确认'
  const live = tasks.filter((t) => t.live).length
  if (live) return '后台在办 ' + live + ' 件事'
  return '今天都安排好了'
}

function usageLine(usage) {
  if (!usage || !usage.limit) return { usageText: '', usageHot: false }
  const calls = usage.calls || 0
  return { usageText: '今天用了 ' + calls + '/' + usage.limit + ' 次', usageHot: calls / usage.limit > USAGE_HOT }
}

Page({
  data: {
    loading: true,
    loaded: false,
    error: '',
    todayText: todayText(),
    summary: '',
    needsYou: false,
    proposals: [],
    pending: [],
    tasks: [],
    watches: [],
    upcoming: [],
    todayItems: [],
    laterGroups: [],
    laterCount: 0,
    recent: [],
    goals: [],
    showLater: false,
    showRecent: false,
    busyId: null,
    usageText: '',
    usageHot: false,
    avatar: '/assets/avatars/persimmon.png',
    avatarHappy: '/assets/avatars/persimmon-happy.png'
  },

  onShow() {
    getApp().guardOnboarding()
    subscribe.refresh()
    this.visible = true
    // 这次打开页面期间点过的确认卡片留着看结果，下次进来再收掉
    this.decided = {}
    this.setData(identity())
    this.load()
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
    this.load().then(() => wx.stopPullDownRefresh())
  },

  // 第一次显示整页加载；之后静默刷新，不清空已有内容
  load() {
    if (!this.data.loaded) this.setData({ loading: true, error: '' })
    return api.get('/api/board').then((res) => {
      const prevCards = {}
      this.data.proposals.forEach((p) => { prevCards[p.id] = p })
      const proposals = (res.proposals || []).filter((p) => !this.decided[p.id])
        .map((p) => {
          const card = decorateProposal(p, prevCards[p.id])
          if (prevCards[p.id] && prevCards[p.id].busy) card.busy = true // 轮询刷新时，点了还没回来的别又能点
          return card
        })
      Object.keys(this.decided || {}).forEach((id) => proposals.push(this.decided[id]))
      const sample = (res.upcoming && res.upcoming[0] && res.upcoming[0].next_fire_at) ||
        (res.pending && res.pending[0] && res.pending[0].scheduled_at)
      this.applyLists({
        proposals,
        pending: (res.pending || []).map(decorateOccurrence),
        upcoming: (res.upcoming || []).map(decorateReminder),
        recent: (res.recent || []).map(decorateOccurrence),
        tasks: visibleTasks(res.tasks, this.data.tasks)
      })
      this.setData(Object.assign({
        watches: (res.watches || []).map(decorateWatch),
        goals: (res.goals || []).slice(0, GOALS_SHOWN).map(decorateGoal),
        loading: false,
        loaded: true,
        error: '',
        todayText: todayText(sample ? offsetOf(sample) : null)
      }, usageLine(res.usage)))
      this.syncPoll()
    }).catch((err) => {
      if (this.data.loaded) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
      this.syncPoll()
    })
  },

  // 只传要改的那几样；页头、今天/之后的拆分、角标跟着重算
  applyLists(patch) {
    const next = Object.assign({
      proposals: this.data.proposals,
      pending: this.data.pending,
      upcoming: this.data.upcoming,
      recent: this.data.recent,
      tasks: this.data.tasks
    }, patch)
    const later = next.upcoming.filter((r) => !r.today)
    const asks = openProposals(next.proposals).length
    this.setData(Object.assign(next, {
      todayItems: next.upcoming.filter((r) => r.today),
      laterGroups: groupByDay(later),
      laterCount: later.length,
      summary: summarize(next.proposals, next.pending, next.tasks),
      needsYou: !!(asks || next.pending.length)
    }))
    updateBoardBadge(asks + next.pending.length)
  },

  // ---------- 后台任务：有排队或进行中的、页面在前台时，每 10 秒刷一次 ----------

  syncPoll() {
    const live = this.data.tasks.some((t) => t.live)
    if (live && this.visible) {
      if (!this.pollTimer) this.pollTimer = setInterval(() => this.load(), TASK_POLL_MS)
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
      this.applyLists({ tasks: this.data.tasks.filter((t) => t.id !== id) })
      this.syncPoll()
      wx.showToast({ title: '已取消', icon: 'none' })
    }).catch((err) => {
      const j = this.data.tasks.findIndex((t) => t.id === id)
      if (j >= 0) this.setData({ ['tasks[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 确认卡片：和聊天里同一套 ----------

  proposalIndex(id) {
    return this.data.proposals.findIndex((p) => p.id === id)
  },

  // 卡片换成服务器返回的新状态，并记下来，刷新时不被收掉
  replaceProposal(i, proposal) {
    const next = decorateProposal(proposal, this.data.proposals[i])
    if (!next) return
    if (next.status !== 'pending') this.decided[next.id] = next
    const list = this.data.proposals.slice()
    list[i] = next
    this.applyLists({ proposals: list })
  },

  onProposalToggle(e) {
    const i = this.proposalIndex(e.currentTarget.dataset.id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    const item = e.currentTarget.dataset.item
    const items = card.items.map((it, k) => (k === item ? Object.assign({}, it, { checked: !it.checked }) : it))
    const base = 'proposals[' + i + ']'
    this.setData({ [base + '.items']: items, [base + '.anyChecked']: items.some((it) => it.checked) })
  },

  onProposalReject(e) {
    const id = e.currentTarget.dataset.id
    const i = this.proposalIndex(id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    this.setData({ ['proposals[' + i + '].busy']: true })
    api.post('/api/proposals/' + id + '/reject').then((res) => {
      this.replaceProposal(this.proposalIndex(id), res && res.proposal)
    }).catch((err) => {
      const j = this.proposalIndex(id)
      if (j >= 0) this.setData({ ['proposals[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onProposalApprove(e) {
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用：办完多半会有提醒要发
    const id = e.currentTarget.dataset.id
    const i = this.proposalIndex(id)
    const card = this.data.proposals[i]
    if (!card || card.status !== 'pending' || card.busy) return
    const indexes = card.items.filter((it) => it.checked).map((it) => it.index)
    if (!indexes.length) {
      wx.showToast({ title: '至少勾一项', icon: 'none' })
      return
    }
    this.setData({ ['proposals[' + i + '].busy']: true })
    api.post('/api/proposals/' + id + '/approve', { indexes }).then((res) => {
      this.replaceProposal(this.proposalIndex(id), res && res.proposal)
      this.load() // 新设的提醒、记下的事出现在下面
    }).catch((err) => {
      const j = this.proposalIndex(id)
      if (j >= 0) this.setData({ ['proposals[' + j + '].busy']: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 其他 ----------

  onRetry() {
    this.load()
  },

  toggleLater() {
    this.setData({ showLater: !this.data.showLater })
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

  openGoal(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/goal/index?id=' + id })
  },

  onConfirm(e) {
    const id = e.currentTarget.dataset.id
    subscribe.askBank(templateId()) // 必须在点击处理的第一步同步调用
    const prev = { pending: this.data.pending, recent: this.data.recent }
    const item = prev.pending.find((p) => p.id === id)
    if (!item) return
    const optimistic = decorateOccurrence(Object.assign({}, item, { status: 'confirmed' }))
    this.applyLists({ pending: prev.pending.filter((p) => p.id !== id), recent: [optimistic].concat(prev.recent) })

    api.post('/api/occurrences/' + id + '/confirm').then((occ) => {
      const fresh = decorateOccurrence(occ)
      this.setData({ recent: this.data.recent.map((r) => (r.id === id ? fresh : r)) })
    }).catch((err) => {
      this.applyLists(prev)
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
    const reminder = (this.data.upcoming || []).find((u) => u.id === id)
    wx.showActionSheet({
      itemList: ['加到手机日历', kind === 'followup' ? '不用来问了' : '删除这个提醒'],
      success: (r) => {
        if (r.tapIndex === 0) {
          cal.addReminder(reminder)
          return
        }
        if (r.tapIndex !== 1) return
        const prev = this.data.upcoming
        this.applyLists({ upcoming: prev.filter((u) => u.id !== id) })
        api.del('/api/reminders/' + id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
        }).catch((err) => {
          this.applyLists({ upcoming: prev })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
