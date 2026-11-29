// 录音纪要：开会、上课、和人聊事时录下来，它转成文字，整理成要点、定下来的事、待办。
// 录音分段：每段最长 10 分钟（小程序录音的上限），到点自动停，上传这一段，马上接着录下一段，听起来是连续的。
// 点「录完了」：停下、传完最后一段，通知服务端开始整理；整理在后台，几分钟内好，好了会推一条，纪要存成文档。
const api = require('../../utils/api')
const { upload } = require('../../utils/upload')
const { formatDay } = require('../../utils/time')
const recorderUtil = require('../../utils/recorder')
const navtint = require('../../utils/navtint')

const SEGMENT_MS = 600000
const POLL_MS = 5000
const STATUS = {
  recording: { text: '没录完', tone: 'c-3' },
  processing: { text: '整理中', tone: 'c-3' },
  done: { text: '好了', tone: 'c-ok' },
  failed: { text: '没成功', tone: 'c-warn' }
}

function pad(n) {
  return n < 10 ? '0' + n : String(n)
}

function clock(sec) {
  const s = Math.max(0, Math.floor(sec))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return (h ? h + ':' + pad(m) : pad(m)) + ':' + pad(s % 60)
}

function decorate(r) {
  const st = STATUS[r.status] || STATUS.processing
  const sum = r.summary || null
  return Object.assign({}, r, {
    statusText: st.text,
    statusTone: st.tone,
    dayText: formatDay(r.created_at),
    points: (sum && sum.points) || [],
    decisions: (sum && sum.decisions) || [],
    todos: (sum && sum.todos) || []
  })
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    phase: 'idle', // idle | starting | recording | paused | saving
    clockText: '00:00',
    segText: '',
    items: [],
    loading: true,
    openId: 0
  },

  onLoad() {
    this.recId = null
    this.elapsedDone = 0 // 已经录完的段加起来几秒
    this.segStart = 0 // 当前这段开始（或继续）的时刻
    this.segAccum = 0 // 当前这段暂停前录了几毫秒
    this.uploads = Promise.resolve()
    this.uploaded = 0
    this.finishing = false
    navtint.title(this, '录音纪要')
    this.setupRecorder()
    this.loadList()
  },

  onShow() {
    if (this.hasProcessing) this.startPoll()
  },

  onHide() {
    this.stopPoll()
  },

  onUnload() {
    this.stopPoll()
    this.stopTick()
    if (this.data.phase === 'recording' || this.data.phase === 'paused') {
      // 离开页面：把已经录的存下来，交给后台整理，不丢
      this.finishing = true
      try { this.rm.stop() } catch (e) { /* 没在录 */ }
    }
    wx.setKeepScreenOn({ keepScreenOn: false })
  },

  // ---------- 录音 ----------

  // 录音事件经 utils/recorder 转过来（和聊天页共用一个录音管理器）；开始、继续之前都重新接一次
  setupRecorder() {
    this.handlers = {
      onStart: () => {
        this.segStart = Date.now()
        this.setData({ phase: 'recording' })
        this.startTick()
      },
      onPause: () => this.markPaused(),
      onResume: () => {
        this.segStart = Date.now()
        this.setData({ phase: 'recording' })
        this.startTick()
      },
      // 来电、切到后台：系统会暂停录音，回来后由用户点「继续」
      onInterruptionBegin: () => {
        if (this.data.phase === 'recording') this.markPaused()
      },
      onStop: (res) => {
        this.stopTick()
        const secs = Math.max(1, Math.round((res && res.duration ? res.duration : this.segAccum) / 1000))
        this.elapsedDone += secs
        this.segAccum = 0
        if (res && res.tempFilePath) this.queueUpload(res.tempFilePath, secs)
        if (this.finishing) {
          this.finishUp()
        } else {
          // 10 分钟到点自动停的：马上接着录下一段
          this.startSegment()
        }
      },
      onError: (err) => {
        this.stopTick()
        const msg = (err && err.errMsg) || ''
        wx.showToast({ title: /auth|permission/.test(msg) ? '没有录音权限' : '录音出错了，已录的会保存', icon: 'none' })
        if (this.recId && this.elapsedDone) {
          this.finishing = true
          this.finishUp()
        } else {
          this.resetRecorder()
        }
      }
    }
    this.rm = recorderUtil.use(this.handlers)
  },

  markPaused() {
    this.segAccum += Date.now() - this.segStart
    this.stopTick()
    this.setData({ phase: 'paused' })
  },

  startTick() {
    this.stopTick()
    this.tick = setInterval(() => this.renderClock(), 500)
    this.renderClock()
  },

  stopTick() {
    if (this.tick) clearInterval(this.tick)
    this.tick = null
  },

  renderClock() {
    const live = this.data.phase === 'recording' ? Date.now() - this.segStart : 0
    const total = this.elapsedDone + (this.segAccum + live) / 1000
    this.setData({ clockText: clock(total) })
  },

  ensurePermission() {
    return new Promise((resolve) => {
      wx.authorize({
        scope: 'scope.record',
        success: () => resolve(true),
        fail: () => {
          wx.showModal({
            title: '需要麦克风权限',
            content: '录音纪要要用麦克风。去设置里打开「麦克风」就能录。',
            confirmText: '去设置',
            success: (r) => {
              if (!r.confirm) return resolve(false)
              wx.openSetting({ success: (s) => resolve(!!(s.authSetting && s.authSetting['scope.record'])), fail: () => resolve(false) })
            }
          })
        }
      })
    })
  },

  onStart() {
    if (this.data.phase !== 'idle') return
    this.setData({ phase: 'starting' })
    this.ensurePermission().then((ok) => {
      if (!ok) {
        this.setData({ phase: 'idle' })
        return null
      }
      return api.post('/api/recordings', {}).then((r) => {
        this.recId = r.id
        this.elapsedDone = 0
        this.segAccum = 0
        this.uploaded = 0
        this.finishing = false
        this.uploads = Promise.resolve()
        wx.setKeepScreenOn({ keepScreenOn: true })
        this.startSegment()
      })
    }).catch((err) => {
      this.setData({ phase: 'idle' })
      wx.showToast({ title: (err && err.message) || '没开始成，再试一次', icon: 'none' })
    })
  },

  startSegment() {
    this.rm = recorderUtil.use(this.handlers)
    this.rm.start({ format: 'mp3', sampleRate: 16000, numberOfChannels: 1, encodeBitRate: 48000, duration: SEGMENT_MS })
  },

  onPause() {
    if (this.data.phase === 'recording') this.rm.pause()
  },

  onResume() {
    if (this.data.phase !== 'paused') return
    this.rm = recorderUtil.use(this.handlers)
    this.rm.resume()
  },

  onFinish() {
    if (this.data.phase !== 'recording' && this.data.phase !== 'paused') return
    this.finishing = true
    this.setData({ phase: 'saving' })
    this.rm.stop()
  },

  // 一段一段按顺序传；传失败的段记下来，整理时少那一段，不拖住后面的
  queueUpload(path, secs) {
    const id = this.recId
    this.uploads = this.uploads.then(() => upload('/api/recordings/' + id + '/segments', path, { formData: { seconds: String(secs) } })
      .then((res) => {
        this.uploaded = (res && res.segments) || this.uploaded + 1
        this.setData({ segText: '已存 ' + this.uploaded + ' 段' })
      })
      .catch(() => wx.showToast({ title: '有一段没传上去', icon: 'none' })))
  },

  finishUp() {
    this.setData({ phase: 'saving' })
    const id = this.recId
    this.uploads.then(() => api.post('/api/recordings/' + id + '/finish', {}))
      .then(() => {
        wx.showToast({ title: '录好了，正在整理', icon: 'none' })
        this.resetRecorder()
        this.loadList()
      })
      .catch((err) => {
        wx.showToast({ title: (err && err.message) || '没交上去，稍后在列表里看', icon: 'none' })
        this.resetRecorder()
        this.loadList()
      })
  },

  resetRecorder() {
    this.recId = null
    this.finishing = false
    this.elapsedDone = 0
    this.segAccum = 0
    wx.setKeepScreenOn({ keepScreenOn: false })
    this.setData({ phase: 'idle', clockText: '00:00', segText: '' })
  },

  // ---------- 之前的录音 ----------

  loadList() {
    return api.get('/api/recordings').then((res) => {
      const items = (res.items || []).filter((r) => r.id !== this.recId).map(decorate)
      this.hasProcessing = items.some((r) => r.status === 'processing')
      this.setData({ items, loading: false })
      if (this.hasProcessing) this.startPoll()
      else this.stopPoll()
    }).catch((err) => {
      this.setData({ loading: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  startPoll() {
    if (this.poll) return
    this.poll = setInterval(() => this.loadList(), POLL_MS)
  },

  stopPoll() {
    if (this.poll) clearInterval(this.poll)
    this.poll = null
  },

  onToggle(e) {
    const id = e.currentTarget.dataset.id
    const r = this.data.items.find((x) => x.id === id)
    if (!r || r.status !== 'done') return
    this.setData({ openId: this.data.openId === id ? 0 : id })
  },

  openDoc(e) {
    const id = e.currentTarget.dataset.id
    if (id) wx.navigateTo({ url: '/pages/doc/index?id=' + id })
  },

  onItemMore(e) {
    const id = e.currentTarget.dataset.id
    const r = this.data.items.find((x) => x.id === id)
    if (!r || r.status === 'processing') return
    // 没整理成的多一个「再整理一次」（录音文件还在，重新转文字）
    const list = r.status === 'failed' ? ['再整理一次', '删掉这段录音'] : ['删掉这段录音']
    wx.showActionSheet({
      itemList: list,
      success: (res) => {
        if (list[res.tapIndex] === '再整理一次') {
          api.post('/api/recordings/' + id + '/retry').then(() => {
            this.loadList()
            this.startPoll()
          }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
          return
        }
        if (list[res.tapIndex] !== '删掉这段录音') return
        api.del('/api/recordings/' + id).then(() => {
          this.setData({ items: this.data.items.filter((x) => x.id !== id) })
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  }
})
