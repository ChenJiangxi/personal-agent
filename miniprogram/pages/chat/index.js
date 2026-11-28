const api = require('../../utils/api')
const { streamChat } = require('../../utils/sse')
const subscribe = require('../../utils/subscribe')
const { formatTime, toEpoch, offsetOf, isoFromEpoch } = require('../../utils/time')
const { reminderShort, clip, decorateOccurrence } = require('../../utils/format')
const { updateBoardBadge } = require('../../utils/badge')

const PAGE_SIZE = 30
const LOW_CREDITS = 3 // 额度少于这个数时，在新设的提醒下面露出「到点通知我」
const FLUSH_MS = 60
const SEPARATOR_GAP = 15 * 60 * 1000 // 隔 15 分钟以上显示一行时间

const SUGGESTIONS = [
  '明早 8 点叫我起床',
  '每个工作日 8:55 提醒我打卡',
  '记住：我对芒果过敏'
]

let seq = 0
function localKey(prefix) {
  seq += 1
  return prefix + Date.now().toString(36) + seq
}

function fromServer(m) {
  return {
    key: 'm' + m.id,
    id: m.id,
    role: m.role,
    channel: m.channel,
    text: m.text || '',
    createdAt: m.created_at || '',
    occ: m.channel === 'push' && m.occurrence ? decorateOccurrence(m.occurrence) : null,
    status: 'done',
    errorText: '',
    actions: []
  }
}

// 列表结构变化时重算：时间分隔、是否显示头像、同一次提醒只留最新一张卡片
function decorateList(messages, offset) {
  const seenOcc = {}
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    m.skip = false
    if (m.occ) {
      if (seenOcc[m.occ.id]) m.skip = true
      seenOcc[m.occ.id] = true
    }
  }
  let prevTs = 0
  let prevRole = ''
  let prevDay = ''
  messages.forEach((m) => {
    if (m.skip) return
    const ts = m.createdAt ? toEpoch(m.createdAt) : (m.ts || Date.now())
    m.ts = ts
    const iso = m.createdAt || isoFromEpoch(ts, offset)
    const day = iso.slice(0, 10)
    m.sepText = !prevTs || ts - prevTs > SEPARATOR_GAP || day !== prevDay ? formatTime(iso) : ''
    m.showAvatar = m.role === 'assistant' && (prevRole !== 'assistant' || !!m.sepText)
    m.fromOa = m.role === 'user' && m.channel === 'oa'
    prevTs = ts
    prevRole = m.role
    prevDay = day
  })
  return messages
}

function actionChip(a) {
  if (!a || !a.type) return null
  const r = a.reminder
  const o = a.occurrence
  const mem = a.memory
  switch (a.type) {
    case 'reminder_created':
      // 前面已有勾号，不再写「已设提醒」，把位置留给事项和时间
      return { label: clip(r && r.title, 10) + ' · ' + reminderShort(r), canNotify: true, notified: false }
    case 'reminder_updated':
      return { label: '已改 · ' + clip(r && r.title, 10) + ' ' + reminderShort(r), canNotify: true, notified: false }
    case 'reminder_cancelled':
      return { label: '已取消 · ' + clip(r && r.title, 14), canNotify: false }
    case 'occurrence_confirmed':
      return { label: '已完成 · ' + clip(o && o.title, 14), canNotify: false }
    case 'occurrence_snoozed':
      return { label: '稍后提醒 · ' + formatTime(o && o.scheduled_at), canNotify: true, notified: false }
    case 'memory_saved':
      return { label: '记住了 · ' + clip(mem && mem.content, 16), canNotify: false }
    case 'memory_forgotten':
      return { label: '已忘掉 · ' + clip(mem && mem.content, 16), canNotify: false }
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
    agentName: '小盯',
    templateId: '',
    lowCredits: false,
    suggestions: SUGGESTIONS,
    next: null // { text, pending }
  },

  onLoad() {
    this.offset = null
    this.skipNextShowRefresh = true
    this.loadLatest()
  },

  onShow() {
    subscribe.refresh()
    this.syncConfig()
    this.loadNext()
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
        agentName: cfg.agent_name || '小盯',
        templateId: cfg.reminder_template_id || '',
        lowCredits: (user.credits || 0) < LOW_CREDITS
      })
      if (cfg.agent_name) wx.setNavigationBarTitle({ title: cfg.agent_name })
    }).catch(() => {})
  },

  // ---------- 顶部「接下来」 ----------

  loadNext() {
    api.get('/api/board').then((res) => {
      const pending = (res.pending || []).length
      const first = (res.upcoming || [])[0]
      if (first && this.offset === null) this.offset = offsetOf(first.next_fire_at)
      const text = first ? formatTime(first.next_fire_at) + ' ' + first.title : ''
      this.setData({ next: pending || text ? { text: text || '没有别的安排了', pending } : null })
      updateBoardBadge(pending)
    }).catch(() => {})
  },

  openBoard() {
    wx.switchTab({ url: '/pages/board/index' })
  },

  // ---------- 历史 ----------

  applyServer(items) {
    if (items.length && this.offset === null) this.offset = offsetOf(items[items.length - 1].created_at)
  },

  loadLatest() {
    this.setData({ loading: true, loadError: '' })
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      const raw = res.items || []
      this.applyServer(raw)
      this.setData({
        messages: decorateList(raw.map(fromServer), this.offset),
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
    this.loadNext()
  },

  refreshLatest() {
    api.get('/api/messages', { limit: PAGE_SIZE }).then((res) => {
      if (this.data.streaming) return
      const raw = res.items || []
      const lastNew = raw.length ? raw[raw.length - 1].id : null
      const known = this.data.messages.filter((m) => m.id)
      const lastKnown = known.length ? known[known.length - 1].id : null
      // 没有新消息也刷新一遍：提醒卡片的状态可能在看板或服务号里改过
      this.applyServer(raw)
      const changed = lastNew !== lastKnown
      this.setData({
        messages: decorateList(raw.map(fromServer), this.offset),
        hasMore: !!res.has_more
      }, () => { if (changed) this.scrollToBottom() })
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
        messages: decorateList(older.concat(this.data.messages), this.offset),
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

  onSuggest(e) {
    const text = e.currentTarget.dataset.text || ''
    this.setData({ input: text, hasInput: !!text })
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
    this.setData({ messages: decorateList(messages, this.offset) }, () => this.startStream(text))
  },

  startStream(text) {
    const now = Date.now()
    const userMsg = { key: localKey('u'), id: null, role: 'user', channel: 'mp', text, ts: now, occ: null, status: 'done', errorText: '', actions: [] }
    const botMsg = { key: localKey('a'), id: null, role: 'assistant', channel: 'mp', text: '', ts: now, occ: null, status: 'streaming', errorText: '', actions: [] }
    const messages = decorateList(this.data.messages.concat([userMsg, botMsg]), this.offset)
    this.botIndex = messages.length - 1
    this.botText = ''
    this.blockedText = null
    this.setData({
      messages,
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
    this.actionsChanged = true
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
      if (payload && payload.user_message_id) update['messages[' + (i - 1) + '].id'] = payload.user_message_id
    } else {
      update['messages[' + i + '].text'] = this.botText
      update['messages[' + i + '].status'] = 'error'
      update['messages[' + i + '].errorText'] = (payload && payload.message) || '没有回复成功'
    }
    this.setData(update, () => this.scrollToBottom())
    if (this.actionsChanged) {
      this.actionsChanged = false
      this.loadNext()
    }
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
  },

  // ---------- 聊天里的提醒卡片 ----------

  onCardConfirm(e) {
    const i = e.currentTarget.dataset.index
    subscribe.askBank(this.data.templateId) // 必须在点击处理的第一步同步调用
    const m = this.data.messages[i]
    if (!m || !m.occ || m.occ.busy) return
    const prev = m.occ
    const optimistic = decorateOccurrence(Object.assign({}, prev, { status: 'confirmed' }))
    optimistic.busy = true
    this.setData({ ['messages[' + i + '].occ']: optimistic })
    api.post('/api/occurrences/' + prev.id + '/confirm').then((occ) => {
      this.setData({ ['messages[' + i + '].occ']: decorateOccurrence(occ) })
      this.loadNext()
    }).catch((err) => {
      this.setData({ ['messages[' + i + '].occ']: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onCardSnooze(e) {
    const i = e.currentTarget.dataset.index
    subscribe.askBank(this.data.templateId) // 稍后还要再发一次，顺便攒额度
    const m = this.data.messages[i]
    if (!m || !m.occ || m.occ.busy) return
    const prev = m.occ
    this.setData({ ['messages[' + i + '].occ.busy']: true })
    api.post('/api/occurrences/' + prev.id + '/snooze', { minutes: 10 }).then((occ) => {
      this.setData({ ['messages[' + i + '].occ']: decorateOccurrence(occ) })
      wx.showToast({ title: '10 分钟后再提醒你', icon: 'none' })
      this.loadNext()
    }).catch((err) => {
      this.setData({ ['messages[' + i + '].occ']: prev })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  openOccurrence(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/occurrence/index?id=' + id })
  }
})
