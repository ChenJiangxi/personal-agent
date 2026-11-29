// 办事过程（第十批）：后台任务的计划、每一步、查过的地方和最后交出的东西。
// 进行中每 3 秒刷新一次，离开页面就停。
const api = require('../../utils/api')
const { parse: parseMd } = require('../../utils/markdown')
const { openDocx } = require('../../utils/docfile')
const { identity } = require('../../utils/avatar')
const { toEpoch, formatClock } = require('../../utils/time')
const { nameTone } = require('../../utils/tones')
const navtint = require('../../utils/navtint')

const POLL_MS = 3000

const STATUS = {
  queued: { text: '排队中', tone: 'tone-amber', live: true },
  running: { text: '正在办', tone: 'tone-persimmon', live: true },
  done: { text: '办完了', tone: 'tone-sage', live: false },
  failed: { text: '没办成', tone: 'tone-coral', live: false },
  cancelled: { text: '已取消', tone: 'tone-lilac', live: false }
}

// 每一步的种类 → 图标和颜色
const KINDS = {
  search: { icon: '/assets/icons/search.svg', tone: 'tone-sky' },
  read: { icon: '/assets/icons/link.svg', tone: 'tone-amber' },
  think: { icon: '/assets/icons/sparkle.svg', tone: 'tone-lilac' },
  write: { icon: '/assets/icons/note.svg', tone: 'tone-sage' },
  tool: { icon: '/assets/icons/layout.svg', tone: 'tone-berry' },
  // 第十一批：拆成几条线、用浏览器看、写段代码算
  plan: { icon: '/assets/icons/branch.svg', tone: 'tone-persimmon' },
  browse: { icon: '/assets/icons/browser.svg', tone: 'tone-sky' },
  code: { icon: '/assets/icons/code.svg', tone: 'tone-lilac' }
}

// 分头查的每条线一种颜色（按顺序），步骤上的小号码跟着线的颜色
const BRANCH_TONES = ['tone-sky', 'tone-amber', 'tone-sage', 'tone-lilac', 'tone-berry', 'tone-coral']
const BRANCH_STATUS = {
  queued: { text: '排队', live: false, waiting: true },
  running: { text: '在查', live: true },
  done: { text: '查完了', live: false },
  failed: { text: '没查到', live: false }
}

function decorateBranches(plan) {
  const list = (plan && plan.branches) || []
  if (list.length < 2) return null // 不拆的任务照旧一条线
  return list.map((b, i) => {
    const st = BRANCH_STATUS[b.status] || BRANCH_STATUS.queued
    return {
      id: b.id,
      no: i + 1,
      title: b.title || '',
      status: b.status,
      statusText: st.text,
      live: st.live,
      waiting: !!st.waiting,
      failed: b.status === 'failed',
      tone: BRANCH_TONES[i % BRANCH_TONES.length],
      stepsText: b.steps_count ? b.steps_count + ' 步' : '',
      summary: b.summary || ''
    }
  })
}

function ago(iso, now) {
  const t = toEpoch(iso)
  if (!t) return ''
  const s = Math.max(0, Math.round((now - t) / 1000))
  if (s < 45) return '刚刚'
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + ' 分钟前'
  return formatClock(iso)
}

function hostOf(url) {
  const m = /^https?:\/\/([^/?#]+)/i.exec(url || '')
  return m ? m[1].replace(/^www\./i, '') : ''
}

// 来源方块上的字：站点名第一个字母或汉字
function initialOf(site) {
  const m = /[A-Za-z0-9一-鿿]/.exec(site || '')
  return m ? m[0].toUpperCase() : '·'
}

function decorate(t, now, filter) {
  const st = STATUS[t.status] || STATUS.running
  const raw = t.steps || []
  const branches = decorateBranches(t.plan)
  const byId = {}
  ;(branches || []).forEach((b) => { byId[b.id] = b })
  const steps = raw.map((s, i) => {
    const k = KINDS[s.kind] || KINDS.tool
    const b = s.branch != null ? byId[s.branch] : null
    return {
      key: i,
      label: s.label || '',
      detail: s.detail || '',
      ago: ago(s.at, now),
      icon: k.icon,
      tone: k.tone,
      latest: i === raw.length - 1,
      branchNo: b ? b.no : 0,
      branchTone: b ? b.tone : '',
      // 只看某条线时：别的线的步骤藏起来，总的（拆分、汇总）留着
      hidden: !!(filter && b && b.id !== filter)
    }
  })
  const sources = (t.sources || []).map((s, i) => {
    const site = s.site || hostOf(s.url)
    return { key: i, title: s.title || site || s.url, url: s.url || '', site, initial: initialOf(site), tone: nameTone(site) }
  })
  const result = t.result || ''
  return {
    id: t.id,
    goal: t.goal || '',
    status: t.status,
    statusText: st.text,
    statusTone: st.tone,
    live: st.live,
    progress: t.progress || '',
    elapsedText: t.elapsed_text || '',
    steps,
    sources,
    hasResult: !!result.trim(),
    blocks: parseMd(result),
    docId: t.doc_id || null,
    failed: t.status === 'failed',
    cancelled: t.status === 'cancelled',
    branches,
    filterNo: filter && byId[filter] ? byId[filter].no : 0,
    shownSteps: steps.filter((x) => !x.hidden).length
  }
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    task: null,
    avatar: '/assets/avatars/persimmon.png',
    avatarHappy: '/assets/avatars/persimmon-happy.png',
    cheer: false, // 刚办完的那一下：小盯跳一下
    busy: false,
    filter: null // 只看哪条线（branch id）
  },

  onLoad(options) {
    this.id = options && options.id
    this.setData(identity())
    if (!this.id) {
      this.setData({ loading: false, error: '没有指定是哪件事' })
      return
    }
    this.load()
  },

  onShow() {
    if (this.data.task && this.data.task.live) this.schedule()
  },

  onHide() {
    this.stop()
  },

  onUnload() {
    this.stop()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    if (!this.id) return Promise.resolve()
    return api.get('/api/tasks/' + this.id).then((t) => {
      const wasLive = !!(this.data.task && this.data.task.live)
      this.raw = t
      const task = decorate(t, Date.now(), this.data.filter)
      this.setData({ task, loading: false, error: '' })
      navtint.tint(this, task.statusTone)
      if (task.live) {
        this.schedule()
      } else {
        this.stop()
        if (wasLive && task.status === 'done') this.celebrate()
      }
    }).catch((err) => {
      this.stop()
      if (this.data.task) return // 刷新失败不打断已有内容
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  schedule() {
    this.stop()
    this.timer = setTimeout(() => this.load(), POLL_MS)
  },

  stop() {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  },

  celebrate() {
    this.setData({ cheer: true })
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light', fail() {} })
    setTimeout(() => this.setData({ cheer: false }), 1200)
  },

  onRetryLoad() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  // 点一条线：过程里只看这条线；再点一次（或点「全部」）恢复
  onBranch(e) {
    const id = e.currentTarget.dataset.id
    const filter = this.data.filter === id ? null : id
    this.setData({ filter })
    if (this.raw) this.setData({ task: decorate(this.raw, Date.now(), filter) })
  },

  onAllBranches() {
    this.setData({ filter: null })
    if (this.raw) this.setData({ task: decorate(this.raw, Date.now(), null) })
  },

  onCopySource(e) {
    const url = e.currentTarget.dataset.url
    if (!url) return
    wx.setClipboardData({
      data: url,
      success: () => wx.showToast({ title: '链接已复制，到浏览器里打开', icon: 'none' })
    })
  },

  onOpenDoc() {
    const id = this.data.task && this.data.task.docId
    if (id) wx.navigateTo({ url: '/pages/doc/index?id=' + id })
  },

  onWord() {
    const t = this.data.task
    if (t && t.docId) openDocx(t.docId, t.goal)
  },

  onFollowUp() {
    const t = this.data.task
    if (!t) return
    getApp().draftToChat('关于「' + t.goal.slice(0, 24) + '」，')
  },

  onRetryTask() {
    const t = this.data.task
    if (!t) return
    getApp().draftToChat('再帮我试一次：' + t.goal)
  },

  onCancel() {
    const t = this.data.task
    if (!t || !t.live || this.data.busy) return
    wx.showModal({
      title: '不用办了？',
      content: '它会停下来，已经查到的不会再推给你。',
      confirmText: '不用了',
      cancelText: '接着办',
      success: (r) => {
        if (!r.confirm) return
        this.setData({ busy: true })
        api.del('/api/tasks/' + t.id).then(() => {
          this.setData({ busy: false })
          return this.load()
        }).catch((err) => {
          this.setData({ busy: false })
          wx.showToast({ title: (err && err.message) || '没取消成功', icon: 'none' })
        })
      }
    })
  }
})
