// 录音纪要：开会、上课、和人聊事时录下来，它转成文字，整理成要点、定下来的事、待办。
// 录音分段：每段最长 10 分钟（小程序录音的上限），到点自动停，上传这一段，马上接着录下一段，听起来是连续的。
// 点「录完了」：停下、传完最后一段，通知服务端开始整理；整理在后台，几分钟内好，好了会推一条，纪要存成文档。
const api = require('../../utils/api')
const { upload } = require('../../utils/upload')
const { formatDay } = require('../../utils/time')
const recorderUtil = require('../../utils/recorder')
const navtint = require('../../utils/navtint')
const member = require('../../utils/member')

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
    openId: 0,
    saveError: ''
  },

  onLoad() {
    this.recId = null
    this.elapsedDone = 0 // 已经录完的段加起来几秒
    this.segStart = 0 // 当前这段开始（或继续）的时刻
    this.segAccum = 0 // 当前这段暂停前录了几毫秒
    this.uploads = Promise.resolve()
    this.uploaded = 0
    this.parts = []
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
      // 离开页面：停下并交给后台整理。有段没传上去时不会自动整理，下次在列表里「再整理一次」确认后只用已传的段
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
    if (this.data.phase !== 'recording') return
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
    // 已知是免费用户：先说明是会员功能，不先弹麦克风授权（服务端仍会再拦一次）
    const u = getApp().globalData.user
    if (member.enabled() && u && u.is_member === false) {
      this.askMember()
      return
    }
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
        this.parts = []
        this.finishing = false
        this.uploads = Promise.resolve()
        this.setData({ saveError: '' })
        wx.setKeepScreenOn({ keepScreenOn: true })
        this.startSegment()
      })
    }).catch((err) => {
      this.setData({ phase: 'idle' })
      if (err && err.statusCode === 403) {
        this.askMember()
        return
      }
      wx.showToast({ title: (err && err.message) || '没开始成，再试一次', icon: 'none' })
    })
  },

  // 免费用户点开始：服务端回 403。开了会员制时给一个去开通的按钮
  askMember() {
    const can = member.enabled()
    wx.showModal({
      title: '录音纪要是会员功能',
      content: can ? '开通会员后就能录，录完自动整理成要点和待办。' : '现在用不了录音纪要。',
      showCancel: can,
      cancelText: '先不用',
      confirmText: can ? '开通会员' : '知道了',
      success: (r) => {
        if (can && r.confirm) member.open()
      }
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

  // 每段有稳定编号；失败只标记状态，文件路径和顺序保留，绝不带着缺段完成。
  queueUpload(path, secs) {
    const ordinal = this.parts.length + 1
    const part = {
      ordinal,
      path,
      secs,
      status: 'pending',
      clientId: 'seg-' + Date.now().toString(36) + '-' + ordinal + '-' + Math.random().toString(36).slice(2, 9)
    }
    this.parts.push(part)
    this.uploads = this.uploads.then(() => this.uploadPart(part))
  },

  uploadPart(part) {
    if (!part || part.status === 'done') return Promise.resolve()
    part.status = 'uploading'
    this.setData({ segText: '正在存第 ' + part.ordinal + ' 段', saveError: '' })
    return upload('/api/recordings/' + this.recId + '/segments', part.path, {
      formData: {
        seconds: String(part.secs),
        ordinal: String(part.ordinal),
        client_segment_id: part.clientId
      }
    }).then((res) => {
      part.status = 'done'
      this.uploaded = (res && res.segments) || this.uploaded + 1
      this.setData({ segText: '已存 ' + this.uploaded + ' 段' })
    }).catch((err) => {
      part.status = 'error'
      this.setData({ saveError: '第 ' + part.ordinal + ' 段没传上去。请重试，未传完整前不会生成纪要。' })
    })
  },

  finishUp() {
    this.setData({ phase: 'saving' })
    const id = this.recId
    this.uploads.then(() => {
      if (!this.parts.length) {
        if (id) api.del('/api/recordings/' + id).catch(() => {})
        this.resetRecorder()
        wx.showToast({ title: '录音时间太短，未保存', icon: 'none' })
        return null
      }
      const failed = this.parts.filter((p) => p.status !== 'done').length
      if (failed) {
        this.setData({ saveError: '还有 ' + failed + ' 段没传上去。请补传后再完成，录音仍保留在本页。' })
        return null
      }
      return api.post('/api/recordings/' + id + '/finish', { expected_parts: this.parts.length })
    }).then((res) => {
      if (!res) return
      wx.showToast({ title: '录好了，正在整理', icon: 'none' })
      this.resetRecorder()
      this.loadList()
    }).catch((err) => {
      this.setData({ saveError: (err && err.message) || '没交上去，请重试；本页录音和上传进度仍保留。' })
    })
  },

  onRetrySave() {
    if (!this.recId) {
      this.resetRecorder()
      return
    }
    const failed = this.parts.filter((p) => p.status === 'error')
    failed.forEach((part) => {
      this.uploads = this.uploads.then(() => this.uploadPart(part))
    })
    // 还在录（或暂停）时只补传失败的段，不能顺手把录音结束掉；已经在收尾时才重新提交完成
    if (this.data.phase === 'saving') {
      this.finishing = true
      this.finishUp()
    }
  },

  resetRecorder() {
    this.recId = null
    this.finishing = false
    this.elapsedDone = 0
    this.segAccum = 0
    this.parts = []
    wx.setKeepScreenOn({ keepScreenOn: false })
    this.setData({ phase: 'idle', clockText: '00:00', segText: '', saveError: '' })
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
          const retry = (partial) => api.post('/api/recordings/' + id + '/retry', { accept_partial: partial }).then(() => {
            this.loadList()
            this.startPoll()
          }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
          // 没完整提交过的（中途离开、旧版本录的）：说清楚只用已经传上来的段
          if (r.segments > 0 && !(r.expected_parts > 0)) {
            wx.showModal({
              title: '录音不完整',
              content: '这次录音没有完整提交，只传上来 ' + r.segments + ' 段。用这些段整理吗？纪要可能缺内容。',
              confirmText: '整理',
              success: (m) => { if (m.confirm) retry(true) }
            })
          } else {
            retry(false)
          }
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
