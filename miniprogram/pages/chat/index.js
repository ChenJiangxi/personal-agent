const api = require('../../utils/api')
const { streamChat } = require('../../utils/sse')
const subscribe = require('../../utils/subscribe')
const { formatTime } = require('../../utils/time')
const { reminderShort, clip } = require('../../utils/format')

const PAGE_SIZE = 30
const LOW_CREDITS = 3 // 额度少于这个数时，在新设的提醒下面露出「到点通知我」
const FLUSH_MS = 60

let seq = 0
function localKey(prefix) {
  seq += 1
  return prefix + Date.now().toString(36) + seq
}

const CHANNEL_TAG = { oa: '服务号', push: '提醒' }

function fromServer(m) {
  return {
    key: 'm' + m.id,
    id: m.id,
    role: m.role,
    text: m.text || '',
    tagText: CHANNEL_TAG[m.channel] || '',
    status: 'done',
    errorText: '',
    actions: []
  }
}

function actionChip(a) {
  if (!a || !a.type) return null
  const r = a.reminder
  const o = a.occurrence
  const mem = a.memory
  switch (a.type) {
    case 'reminder_created':
      return { label: '已设提醒 · ' + clip(r && r.title, 12) + ' ' + reminderShort(r), canNotify: true, notified: false }
    case 'reminder_updated':
      return { label: '已改提醒 · ' + clip(r && r.title, 12) + ' ' + reminderShort(r), canNotify: true, notified: false }
    case 'reminder_cancelled':
      return { label: '已取消 · ' + clip(r && r.title, 16), canNotify: false }
    case 'occurrence_confirmed':
      return { label: '已完成 · ' + clip(o && o.title, 16), canNotify: false }
    case 'occurrence_snoozed':
      return { label: '稍后提醒 · ' + formatTime(o && o.scheduled_at), canNotify: true, notified: false }
    case 'memory_saved':
      return { label: '记住了 · ' + clip(mem && mem.content, 20), canNotify: false }
    case 'memory_forgotten':
      return { label: '已忘记 · ' + clip(mem && mem.content, 20), canNotify: false }
    default:
      return null
  }
}

Page({
  data: {
    messages: [],
    loading: true,
    loadError: '',
    hasMore: false,
    loadingMore: false,
    input: '',
    hasInput: false,
    streaming: false,
    scrollTop: 0,
    scrollIntoView: '',
    agentName: '',
    templateId: '',
    lowCredits: false
  },

  onLoad() {
    this.skipNextShowRefresh = true
    this.loadLatest()
  },

  onShow() {
    subscribe.refresh()
    this.syncConfig()
    if (this.skipNextShowRefresh) {
      this.skipNextShowRefresh = false
      return
    }
    // 从别的页面回来：服务号或主动推送可能有新消息
    if (!this.data.streaming && !this.data.loading && !this.data.loadError) this.refreshLatest()
  },

  onUnload() {
    if (this.stream) this.stream.abort()
    clearTimeout(this.flushTimer)
  },

  syncConfig() {
    getApp().ensureLogin().then((g) => {
      const cfg = g.config || {}
      const user = g.user || {}
      this.setData({
        agentName: cfg.agent_name || '',
        templateId: cfg.reminder_template_id || '',
        lowCredits: (user.credits || 0) < LOW_CREDITS
      })
      if (cfg.agent_name) wx.setNavigationBarTitle({ title: cfg.agent_name })
    }).catch(() => {})
  },

  // ---------- 历史 ----------

  loadLatest() {
    this.setData({ loading: true, loadError: '' })
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      const items = (res.items || []).map(fromServer)
      this.setData({
        messages: items,
        hasMore: !!res.has_more,
        loading: false
      }, () => this.scrollToBottom())
    }).catch((err) => {
      this.setData({ loading: false, loadError: err.message })
    })
  },

  onReload() {
    this.loadLatest()
    this.syncConfig()
  },

  refreshLatest() {
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      if (this.data.streaming) return
      const items = res.items || []
      const lastNew = items.length ? items[items.length - 1].id : null
      const known = this.data.messages.filter((m) => m.id)
      const lastKnown = known.length ? known[known.length - 1].id : null
      if (lastNew === lastKnown) return
      this.setData({
        messages: items.map(fromServer),
        hasMore: !!res.has_more
      }, () => this.scrollToBottom())
    }).catch(() => {})
  },

  loadOlder() {
    if (!this.data.hasMore || this.data.loadingMore || this.data.loading || this.data.streaming) return
    const first = this.data.messages.find((m) => m.id)
    if (!first) return
    this.setData({ loadingMore: true })
    api.get('/api/messages', { before_id: first.id, limit: PAGE_SIZE }).then((res) => {
      const older = (res.items || []).map(fromServer)
      this.setData({
        messages: older.concat(this.data.messages),
        hasMore: !!res.has_more,
        loadingMore: false,
        scrollIntoView: first.key // 保持在原来看的位置
      })
    }).catch(() => {
      this.setData({ loadingMore: false })
    })
  },

  scrollToBottom() {
    this.setData({ scrollIntoView: '', scrollTop: 10000000 + (seq += 1) })
  },

  // ---------- 发送 ----------

  onInput(e) {
    const value = e.detail.value
    this.setData({ input: value, hasInput: !!value.trim() })
  },

  onSend() {
    const text = (this.data.input || '').trim()
    if (!text || this.data.streaming) return
    subscribe.silentBank(this.data.templateId) // 必须在点击处理的第一步同步调用
    this.startStream(text)
  },

  onRetry(e) {
    const index = e.currentTarget.dataset.index
    if (this.data.streaming) return
    subscribe.silentBank(this.data.templateId)
    const messages = this.data.messages.slice()
    const failed = messages[index]
    const prev = messages[index - 1]
    if (!failed || !prev || prev.role !== 'user') return
    const text = prev.text
    messages.splice(index - 1, 2)
    this.setData({ messages }, () => this.startStream(text))
  },

  startStream(text) {
    const messages = this.data.messages
    const userMsg = { key: localKey('u'), id: null, role: 'user', text, tagText: '', status: 'done', errorText: '', actions: [] }
    const botMsg = { key: localKey('a'), id: null, role: 'assistant', text: '', tagText: '', status: 'streaming', errorText: '', actions: [] }
    this.botIndex = messages.length + 1
    this.botText = ''
    this.blockedText = null
    this.setData({
      messages: messages.concat([userMsg, botMsg]),
      input: '',
      hasInput: false,
      streaming: true
    }, () => this.scrollToBottom())

    this.stream = streamChat(text, {
      delta: (d) => {
        this.botText += (d && d.text) || ''
        this.scheduleFlush()
      },
      action: (a) => this.addAction(a),
      blocked: (b) => {
        this.blockedText = (b && b.text) || '这条回复不便显示'
        this.flushNow()
      },
      done: (d) => this.finishStream(true, d),
      error: (e) => this.finishStream(false, e)
    })
  },

  scheduleFlush() {
    if (this.flushTimer) return
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null
      this.flushNow()
    }, FLUSH_MS)
  },

  flushNow() {
    clearTimeout(this.flushTimer)
    this.flushTimer = null
    const i = this.botIndex
    const text = this.blockedText !== null ? this.blockedText : this.botText
    this.setData({
      ['messages[' + i + '].text']: text,
      ['messages[' + i + '].status']: this.blockedText !== null ? 'blocked' : 'streaming',
      scrollIntoView: '',
      scrollTop: 10000000 + (seq += 1)
    })
  },

  addAction(a) {
    const chip = actionChip(a)
    if (!chip) return
    const i = this.botIndex
    const current = (this.data.messages[i] && this.data.messages[i].actions) || []
    this.setData({ ['messages[' + i + '].actions']: current.concat([chip]) }, () => this.scrollToBottom())
  },

  finishStream(ok, payload) {
    clearTimeout(this.flushTimer)
    this.flushTimer = null
    this.stream = null
    const i = this.botIndex
    const update = { streaming: false }
    if (ok) {
      const blocked = this.blockedText !== null
      const text = blocked
        ? this.blockedText
        : (payload && typeof payload.text === 'string' ? payload.text : this.botText)
      update['messages[' + i + '].text'] = text
      update['messages[' + i + '].status'] = blocked ? 'blocked' : 'done'
      if (payload && payload.message_id) update['messages[' + i + '].id'] = payload.message_id
    } else {
      update['messages[' + i + '].text'] = this.botText
      update['messages[' + i + '].status'] = 'error'
      update['messages[' + i + '].errorText'] = (payload && payload.message) || '没有回复成功'
    }
    this.setData(update, () => this.scrollToBottom())
  },

  // 「到点通知我」：明确的按钮，可以弹授权窗
  onNotifyMe(e) {
    const { msg, act } = e.currentTarget.dataset
    if (!this.data.templateId) {
      wx.showToast({ title: '提醒模板还没配置', icon: 'none' })
      return
    }
    subscribe.askBank(this.data.templateId).then((r) => {
      if (!r.accepted) return
      const credits = getApp().globalData.user ? getApp().globalData.user.credits : 0
      this.setData({
        ['messages[' + msg + '].actions[' + act + '].notified']: true,
        lowCredits: (credits || 0) < LOW_CREDITS
      })
    })
  }
})
