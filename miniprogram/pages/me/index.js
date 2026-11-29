const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { updateBoardBadge } = require('../../utils/badge')
const { identity } = require('../../utils/avatar')
const navtint = require('../../utils/navtint')

// 页头性格小标签
const STYLE_TEXT = { gentle: '温柔体贴', crisp: '干脆利落', witty: '有点损' }

const INTERVALS = [5, 10, 15, 30]
// 每天步数目标：0 = 不设，4000–20000 每档 1000
const STEP_GOALS = [0].concat(Array.from({ length: 17 }, (_, i) => 4000 + i * 1000))
const STEP_GOAL_LABELS = STEP_GOALS.map((n) => (n ? String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + ' 步' : '不设'))
const MAX_NAGS = [0, 1, 2, 3]
const TIMEZONES = [
  { value: 'Asia/Shanghai', label: '北京时间' },
  { value: 'Asia/Tokyo', label: '东京' },
  { value: 'Asia/Hong_Kong', label: '香港' },
  { value: 'Asia/Singapore', label: '新加坡' },
  { value: 'Europe/London', label: '伦敦' },
  { value: 'America/Los_Angeles', label: '洛杉矶' },
  { value: 'America/New_York', label: '纽约' }
]

function timezoneList(current) {
  const list = TIMEZONES.slice()
  if (current && !list.some((t) => t.value === current)) list.push({ value: current, label: current })
  return list
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    user: null,
    config: null,
    error: '',
    saving: '',
    intervalLabels: INTERVALS.map((n) => n + ' 分钟'),
    intervalIndex: 1,
    maxLabels: MAX_NAGS.map((n) => (n === 0 ? '不追问' : n + ' 次')),
    maxIndex: 2,
    timezones: TIMEZONES,
    tzLabels: TIMEZONES.map((t) => t.label),
    tzIndex: 0,
    memoryCount: null,
    intentCount: null,
    skillCount: null,
    autoCount: null,
    toolCount: null,
    topicCount: null,
    stepGoalLabels: STEP_GOAL_LABELS,
    stepGoalIndex: 0,
    activeCount: null,
    mailText: '连上后每天帮你挑出要处理的邮件',
    mailTone: 'c-2',
    invLoading: true,
    invites: [],
    agentName: '',
    avatar: '/assets/avatars/persimmon.png'
  },

  onShow() {
    getApp().guardOnboarding()
    this.setData(identity())
    subscribe.refresh()
    this.loadMe()
    this.loadCounts()
    this.loadSideCounts()
    this.loadInvites()
  },

  onPullDownRefresh() {
    Promise.all([this.loadMe(), this.loadCounts(), this.loadSideCounts(), this.loadInvites()]).then(() => wx.stopPullDownRefresh())
  },

  // 入口行上的数字：记了几条、几个约定在生效、几个技能。失败就不显示数字
  loadSideCounts() {
    return Promise.all([
      api.get('/api/memories').then((res) => {
        this.setData({ memoryCount: (res.items || []).length })
      }).catch(() => {}),
      api.get('/api/intents').then((res) => {
        this.setData({ intentCount: (res.items || []).filter((i) => i.state === 'armed').length })
      }).catch(() => {}),
      api.get('/api/skills').then((res) => {
        this.setData({ skillCount: (res.items || []).length })
      }).catch(() => {}),
      api.get('/api/automations').then((res) => {
        this.setData({ autoCount: (res.items || []).filter((a) => a.enabled).length })
      }).catch(() => {}),
      api.get('/api/capabilities').then((res) => {
        const st = res.stats || {}
        this.setData({ toolCount: st.tools || (res.groups || []).reduce((n, g) => n + (g.tools || []).length, 0) })
      }).catch(() => {}),
      api.get('/api/topics').then((res) => {
        this.setData({ topicCount: (res.items || []).length })
      }).catch(() => {}),
      api.get('/api/mail').then((res) => {
        const acc = res.account
        if (!acc) this.setData({ mailText: '连上后每天帮你挑出要处理的邮件', mailTone: 'c-2' })
        else if (acc.status === 'error') this.setData({ mailText: acc.address + ' · 连不上了', mailTone: 'c-warn' })
        else this.setData({ mailText: acc.address, mailTone: 'c-2' })
      }).catch(() => {})
    ])
  },

  openMail() {
    wx.navigateTo({ url: '/pages/mail/index' })
  },

  openCalendar() {
    wx.navigateTo({ url: '/pages/calendar/index' })
  },

  openFamily() {
    wx.navigateTo({ url: '/pages/family/index' })
  },

  openMemory() {
    wx.navigateTo({ url: '/pages/memory/index' })
  },

  openIntents() {
    wx.navigateTo({ url: '/pages/intents/index' })
  },

  openJournal() {
    wx.navigateTo({ url: '/pages/journal/index' })
  },

  openTopics() {
    wx.navigateTo({ url: '/pages/topics/index' })
  },

  openExport() {
    wx.navigateTo({ url: '/pages/account/index' })
  },

  openDelete() {
    wx.navigateTo({ url: '/pages/account/index?focus=delete' })
  },

  // 微信运动：打开时先要授权、同步一次（服务端同步成功才算开了）；关掉只是不再同步，步数保留
  onWerun(e) {
    const on = !!e.detail.value
    const prevUser = this.data.user
    this.applyUser(Object.assign({}, prevUser, { werun: on }))
    this.setData({ saving: 'werun' })
    let werun = null
    try { werun = require('../../utils/werun') } catch (err) { werun = null }
    const req = werun
      ? (on ? werun.enable() : werun.disable())
      : api.patch('/api/me', { werun: on })
    req.then((res) => {
      const u = getApp().globalData.user
      this.applyUser(Object.assign({}, this.data.user, u || {}, { werun: on }))
      this.setData({ saving: '' })
      const today = res && typeof res.today === 'number' ? res.today : null
      wx.showToast({ title: on ? (today !== null ? '同步好了，今天走了 ' + today + ' 步' : '打开了') : '关掉了，记过的步数还在', icon: 'none' })
    }).catch((err) => {
      this.applyUser(prevUser)
      this.setData({ saving: '' })
      wx.showToast({ title: (err && err.message) || '没打开', icon: 'none' })
    })
  },

  onStepGoal(e) {
    const v = STEP_GOALS[+e.detail.value] || 0
    if (v !== (Number(this.data.user && this.data.user.step_goal) || 0)) this.save('step_goal', v)
  },

  onReflection(e) {
    this.save('reflection', !!e.detail.value)
  },

  onReflectionTime(e) {
    const v = e.detail.value
    if (v && v !== (this.data.user && this.data.user.reflection_time)) this.save('reflection_time', v)
  },

  openAutomations() {
    wx.navigateTo({ url: '/pages/automations/index' })
  },

  openAbilities() {
    wx.navigateTo({ url: '/pages/abilities/index' })
  },

  openSkills() {
    wx.navigateTo({ url: '/pages/skills/index' })
  },

  onProactive(e) {
    this.save('proactive', !!e.detail.value)
  },

  onQuietStart(e) {
    const v = e.detail.value
    if (v && v !== (this.data.user && this.data.user.quiet_start)) this.save('quiet_start', v)
  },

  onQuietEnd(e) {
    const v = e.detail.value
    if (v && v !== (this.data.user && this.data.user.quiet_end)) this.save('quiet_end', v)
  },

  // 帮家人设的提醒：对方接受没有、最近一次确认了没有
  loadInvites() {
    return api.get('/api/invites').then((res) => {
      const items = (res.items || []).map((i) => Object.assign({}, i, {
        statusLine: i.status === 'pending'
          ? '等对方接受'
          : i.status === 'expired' ? '已失效' : (i.last_status || '已接受'),
        tone: i.status === 'pending' ? 'c-2' : i.status === 'expired' ? 'c-3' : (/没|错过/.test(i.last_status || '') ? 'c-warn' : 'c-ok')
      }))
      this.setData({ invites: items, invLoading: false })
    }).catch(() => {
      this.setData({ invLoading: false })
    })
  },

  onCity() {
    const current = (this.data.user && this.data.user.city) || ''
    wx.showModal({
      title: '你在哪个城市',
      content: current,
      editable: true,
      placeholderText: '比如：上海',
      confirmText: '保存',
      success: (r) => {
        if (!r.confirm) return
        const city = ((r.content || '').trim()).slice(0, 20)
        if (city === current) return
        this.save('city', city)
      }
    })
  },

  onBriefing(e) {
    this.save('briefing', !!e.detail.value)
  },

  onBriefingTime(e) {
    const v = e.detail.value
    if (v && v !== (this.data.user && this.data.user.briefing_time)) this.save('briefing_time', v)
  },

  onFollowups(e) {
    this.save('followups', !!e.detail.value)
  },

  onWeekly(e) {
    this.save('weekly_preview', !!e.detail.value)
  },

  applyUser(user, config) {
    // 免打扰没返回时按默认 23:00–08:00 显示
    user = Object.assign({ quiet_start: '23:00', quiet_end: '08:00', proactive: true, briefing: true, briefing_time: '07:30',
      werun: false, step_goal: 0, reflection: false, reflection_time: '21:30' }, user)
    const tzs = timezoneList(user.timezone)
    const i = INTERVALS.indexOf(user.nag_interval_min)
    const m = MAX_NAGS.indexOf(user.nag_max)
    const t = tzs.findIndex((z) => z.value === user.timezone)
    this.setData({
      user,
      config: config || this.data.config,
      timezones: tzs,
      tzLabels: tzs.map((z) => z.label),
      intervalIndex: i >= 0 ? i : 1,
      maxIndex: m >= 0 ? m : 2,
      tzIndex: t >= 0 ? t : 0,
      stepGoalIndex: Math.max(0, STEP_GOALS.indexOf(Number(user.step_goal) || 0))
    })
  },

  loadMe() {
    return api.get('/api/me').then((res) => {
      getApp().setUser(res.user, res.config)
      this.applyUser(res.user, res.config)
      this.setData(Object.assign({ error: '', styleText: STYLE_TEXT[res.user && res.user.agent_style] || '' }, identity()))
      navtint.tint(this, 'tone-persimmon')
    }).catch((err) => {
      if (!this.data.user) this.setData({ error: err.message })
    })
  },

  // 页头的「N 个提醒在跑」用看板里还在生效的提醒数
  loadCounts() {
    return api.get('/api/board').then((res) => {
      this.setData({ activeCount: (res.upcoming || []).length })
      updateBoardBadge((res.pending || []).length + (res.proposals || []).length)
    }).catch(() => {})
  },

  onRetry() {
    this.loadMe()
    this.loadCounts()
    this.loadSideCounts()
    this.loadInvites()
  },

  // 改设置：先更新界面，失败再改回去
  save(field, value) {
    const prevUser = this.data.user
    const nextUser = Object.assign({}, prevUser, { [field]: value })
    this.applyUser(nextUser)
    this.setData({ saving: field })
    api.patch('/api/me', { [field]: value }).then((res) => {
      getApp().setUser(res.user, res.config)
      this.applyUser(res.user, res.config)
      this.setData({ saving: '' })
    }).catch((err) => {
      this.applyUser(prevUser)
      this.setData({ saving: '' })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onIntervalChange(e) {
    this.save('nag_interval_min', INTERVALS[+e.detail.value])
  },

  onMaxChange(e) {
    this.save('nag_max', MAX_NAGS[+e.detail.value])
  },

  onTzChange(e) {
    const tz = this.data.timezones[+e.detail.value]
    if (tz) this.save('timezone', tz.value)
  },

  onEditIdentity() {
    wx.navigateTo({ url: '/pages/onboarding/index?edit=1' })
  },

  openActivity() {
    wx.navigateTo({ url: '/pages/activity/index' })
  },

  onAddCredit() {
    const cfg = this.data.config
    const tmpl = cfg && cfg.reminder_template_id
    if (!tmpl) {
      wx.showToast({ title: '提醒模板还没配置', icon: 'none' })
      return
    }
    subscribe.askBank(tmpl).then((r) => {
      if (r.accepted && typeof r.credits === 'number') {
        this.setData({ 'user.credits': r.credits })
        wx.showToast({ title: '多存了一次', icon: 'none' })
      }
    })
  }
})
