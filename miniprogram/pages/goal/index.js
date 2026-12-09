const member = require('../../utils/member')
const api = require('../../utils/api')
const cal = require('../../utils/calendar')
const { decorateGoal } = require('../../utils/format')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

// 勾选后本地先算好进度和下一步，服务器返回后再以服务器为准
function withToggled(raw, stepId) {
  const steps = (raw.steps || []).map((s) => (s.id === stepId ? Object.assign({}, s, { done: !s.done }) : s))
  const done = steps.filter((s) => s.done).length
  return Object.assign({}, raw, {
    steps,
    done,
    total: steps.length,
    next_step: steps.find((s) => !s.done) || null
  })
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    id: null,
    loading: true,
    error: '',
    goal: null,
    draft: '',
    adding: false,
    busy: false,
    agentName: ''
  },

  onLoad(options) {
    const id = Number(options && options.id) || null
    this.raw = null
    this.setData({ id })
    if (!id) {
      this.setData({ loading: false, error: '没找到这个目标' })
      return
    }
    this.load()
  },

  onShow() {
    this.setData({ agentName: identity().agentName })
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.raw) this.setData({ loading: true, error: '' })
    return api.get('/api/goals/' + this.data.id).then((g) => this.apply(g)).catch((err) => {
      if (this.raw) {
        wx.showToast({ title: err.message, icon: 'none' })
        this.setData({ loading: false })
      } else {
        this.setData({ loading: false, error: err.message })
      }
    })
  },

  apply(g) {
    if (!g) return
    this.raw = g
    this.setData({ goal: decorateGoal(g), loading: false, error: '' })
    navtint.tint(this, 'tone-sage')
  },

  // ---------- 步骤 ----------

  onToggleStep(e) {
    const stepId = e.currentTarget.dataset.id
    if (!this.raw || this.data.busy) return
    const step = (this.raw.steps || []).find((s) => s.id === stepId)
    if (!step) return
    const prev = this.raw
    this.apply(withToggled(prev, stepId))
    api.patch('/api/goals/' + this.data.id + '/steps/' + stepId, { done: !step.done }).then((g) => {
      this.apply(g)
      if (g && g.status === 'active' && g.total && g.done === g.total) {
        wx.showToast({ title: '步骤都做完了，可以标为完成', icon: 'none' })
      }
    }).catch((err) => {
      this.apply(prev)
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onStepMore(e) {
    const stepId = e.currentTarget.dataset.id
    const step = this.raw && (this.raw.steps || []).find((s) => s.id === stepId)
    if (!step) return
    // 有日期的步骤可以加到手机日历
    const items = step.due ? ['改一下', '加到手机日历', '删除这一步'] : ['改一下', '删除这一步']
    wx.showActionSheet({
      itemList: items,
      success: (r) => {
        const what = items[r.tapIndex]
        if (what === '改一下') this.renameStep(step)
        else if (what === '加到手机日历') cal.addStep(this.raw.title, step)
        else if (what === '删除这一步') this.deleteStep(step)
      }
    })
  },

  renameStep(step) {
    wx.showModal({
      title: '改这一步',
      editable: true,
      content: step.title,
      placeholderText: '这一步要做什么',
      confirmText: '保存',
      success: (r) => {
        const title = ((r && r.content) || '').trim()
        if (!r.confirm || !title || title === step.title) return
        api.patch('/api/goals/' + this.data.id + '/steps/' + step.id, { title })
          .then((g) => this.apply(g))
          .catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  deleteStep(step) {
    const prev = this.raw
    const steps = (prev.steps || []).filter((s) => s.id !== step.id)
    this.apply(Object.assign({}, prev, {
      steps,
      done: steps.filter((s) => s.done).length,
      total: steps.length,
      next_step: steps.find((s) => !s.done) || null
    }))
    api.del('/api/goals/' + this.data.id + '/steps/' + step.id).then((g) => this.apply(g)).catch((err) => {
      this.apply(prev)
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onDraft(e) {
    this.setData({ draft: e.detail.value })
  },

  onAddStep() {
    const title = (this.data.draft || '').trim()
    if (!title || this.data.adding) return
    this.setData({ adding: true })
    api.post('/api/goals/' + this.data.id + '/steps', { title }).then((g) => {
      this.setData({ draft: '', adding: false })
      this.apply(g)
    }).catch((err) => {
      this.setData({ adding: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // ---------- 整个目标 ----------

  setStatus(status, toast) {
    if (this.data.busy) return
    this.setData({ busy: true })
    api.patch('/api/goals/' + this.data.id, { status }).then((g) => {
      this.setData({ busy: false })
      this.apply(g)
      if (toast) wx.showToast({ title: toast, icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  // 卡住了：后台查资料、拆小步；想好了带确认卡片发到聊天里
  onUnstick() {
    if (this.data.unsticking) return
    this.setData({ unsticking: true })
    api.post('/api/goals/' + this.data.id + '/unstick', {}).then(() => {
      wx.showToast({ title: '在想了，想好发到聊天里', icon: 'none' })
    }).catch((err) => {
      this.setData({ unsticking: false })
      if (err && err.statusCode === 403 && member.enabled()) {
        wx.showModal({ title: '会员功能', content: err.message, confirmText: '看看会员', success: (r) => { if (r.confirm) member.open() } })
        return
      }
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onComplete() {
    this.setStatus('done', '目标完成了')
  },

  onDrop() {
    wx.showModal({
      title: '放弃这个目标？',
      content: '放弃后' + (this.data.agentName || '它') + '不再来问进展，记录还留着，随时可以重新开始。',
      confirmText: '放弃',
      confirmColor: '#C8553D',
      success: (r) => { if (r.confirm) this.setStatus('dropped', '放弃了') }
    })
  },

  onReopen() {
    this.setStatus('active', '重新开始了')
  },

  onDelete() {
    wx.showModal({
      title: '删除这个目标？',
      content: '步骤和进展记录会一起删掉，删了找不回来。',
      confirmText: '删除',
      confirmColor: '#C8553D',
      success: (r) => {
        if (!r.confirm) return
        api.del('/api/goals/' + this.data.id).then(() => {
          wx.showToast({ title: '已删除', icon: 'none' })
          setTimeout(() => wx.navigateBack(), 400)
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  },

  onRetry() {
    this.load()
  }
})
