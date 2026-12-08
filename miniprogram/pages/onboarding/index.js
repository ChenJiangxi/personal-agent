// 首次使用：说明与同意 → 助手 → 城市与早报 → 通知/服务号 → 第一条示例。
// ?edit=1 保留「我的」里的身份编辑，不重新走首次引导。
const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const { AVATARS, DEFAULT_NAME, avatarSrc, validKey } = require('../../utils/avatar')

const CONSENT_VERSION = '2026-11-30'
const DRAFT_KEY = 'pa_onboarding_draft_v1'
const STYLES = [
  { key: 'gentle', label: '温柔体贴', sample: '明早 8 点叫你，记得别熬夜哦' },
  { key: 'crisp', label: '干脆利落', sample: '明早 8 点，已设' },
  { key: 'witty', label: '有点损', sample: '8 点？行吧，这次别再赖床了' }
]
const NAME_IDEAS = {
  persimmon: ['小盯', '阿柿', '柿柿'],
  greengage: ['小盯', '青青', '梅子'],
  blueberry: ['小盯', '莓莓', '蓝蓝'],
  pomelo: ['小盯', '柚柚', '团团']
}
const STEP_TITLES = ['先了解，再开始', '认识一下', '默认城市和早报', '提醒怎么找到你', '试着说第一句']
const MAX_NAME = 12

function avatarList(selected) {
  return AVATARS.map((a) => ({ key: a.key, label: a.label, src: avatarSrc(a.key), on: a.key === selected }))
}

function progress(step) {
  return [1, 2, 3, 4].map((n) => ({ key: n, on: step >= n }))
}

Page({
  data: {
    ready: false,
    loginPending: false,
    loginError: '',
    edit: false,
    needsConsent: false,
    agreed: false,
    policyExpanded: false,
    step: 0,
    stepTitle: STEP_TITLES[0],
    nextText: '同意并继续',
    progress: progress(0),
    avatars: avatarList('persimmon'),
    avatarKey: 'persimmon',
    avatarSrc: avatarSrc('persimmon'),
    avatarHappy: avatarSrc('persimmon', true),
    avatarLabel: '柿子',
    avatarDesc: '圆眼睛一直盯着你的事',
    ideas: NAME_IDEAS.persimmon,
    name: '',
    styles: STYLES,
    style: 'gentle',
    city: '',
    briefing: true,
    briefingTime: '07:30',
    templateId: '',
    noticePending: false,
    noticeText: '还没有选择。可以跳过，之后再到「我的」里设置。',
    oaName: '服务号',
    hasOa: false,
    oaChecking: false,
    oaText: '关注后，聊天和提醒也能发到服务号；不是必须开启。',
    saving: false,
    saveError: '',
    done: false,
    savedName: '',
    abilities: [
      { clay: 'saved', tone: 'tone-amber', title: '存资料', text: '截图、文章和文件，整理好以后能找回来' },
      { clay: 'money', tone: 'tone-mint', title: '记账和回顾', text: '多笔账单逐笔确认，金额和方向不清楚会先问' },
      { clay: 'calendar', tone: 'tone-persimmon', title: '安排和提醒', text: '聊天里设提醒，在今天页完成、改期或删除' }
    ],
    samples: ['明天早上 8 点提醒我带伞', '帮我查一下今天的天气', '把这张截图整理成备忘']
  },

  onLoad(query) {
    const app = getApp()
    const edit = !!(query && query.edit === '1')
    let draft = {}
    if (!edit) {
      try { draft = wx.getStorageSync(DRAFT_KEY) || {} } catch (e) { draft = {} }
    }
    this._draft = draft
    const needs = !edit && app.needsConsent()
    this.setData({
      edit,
      ready: true,
      needsConsent: needs,
      agreed: !needs,
      step: needs ? 0 : 1,
      name: draft.name || '',
      city: draft.city || '',
      briefing: draft.briefing !== undefined ? !!draft.briefing : true,
      briefingTime: draft.briefingTime || '07:30'
    })
    wx.setNavigationBarTitle({ title: edit ? '改名字和性格' : '开始使用' })
    if (needs) {
      this.goStep(0)
    } else {
      this.bootLogin()
    }
  },

  onShow() {
    if (!this.data.edit && wx.hideHomeButton) wx.hideHomeButton({ fail() {} })
    subscribe.refresh()
  },

  bootLogin() {
    if (this.data.loginPending) return
    this.setData({ loginPending: true, loginError: '', ready: true })
    getApp().ensureLogin().then((g) => {
      this.applyLogin(g)
      this.setData({ loginPending: false })
      this.goStep(this.data.edit ? 1 : Math.max(1, this.data.step || 1))
    }).catch((err) => {
      this.setData({ loginPending: false, loginError: err.message || '登录没成功，请重试' })
    })
  },

  applyLogin(g) {
    const u = g.user || {}
    const cfg = g.config || {}
    const d = this._draft || {}
    this._formLoaded = true
    this.applyAvatar(validKey(d.avatarKey || u.avatar))
    this.setData({
      name: d.name || u.agent_name || cfg.agent_name || DEFAULT_NAME,
      style: d.style || (STYLES.some((s) => s.key === u.agent_style) ? u.agent_style : 'gentle'),
      city: d.city !== undefined ? d.city : (u.city || ''),
      briefing: d.briefing !== undefined ? !!d.briefing : u.briefing !== false,
      briefingTime: d.briefingTime || u.briefing_time || '07:30',
      templateId: cfg.reminder_template_id || '',
      oaName: cfg.oa_name || '服务号',
      hasOa: !!u.has_oa,
      oaText: u.has_oa ? '服务号已连接，不需要再设置。' : '关注后，聊天和提醒也能发到服务号；不是必须开启。'
    })
  },

  saveDraft() {
    // 登录前表单里只是默认值：这时存草稿，下次会拿默认值盖掉账号里已有的设置
    if (this.data.edit || this.data.done || !this._formLoaded) return
    const d = this.data
    try {
      wx.setStorageSync(DRAFT_KEY, {
        step: d.step,
        avatarKey: d.avatarKey,
        name: d.name,
        style: d.style,
        city: d.city,
        briefing: d.briefing,
        briefingTime: d.briefingTime
      })
    } catch (e) { /* 存储不可用时仍能完成本次设置 */ }
  },

  goStep(step) {
    const nextText = step === 0 ? '同意并继续' : (step === 3 ? '保存并完成' : '下一步')
    this.setData({ step, stepTitle: STEP_TITLES[step], nextText, progress: progress(step), saveError: '' })
    this.saveDraft()
  },

  onToggleAgreement() {
    this.setData({ agreed: !this.data.agreed })
  },

  onTogglePolicy() {
    this.setData({ policyExpanded: !this.data.policyExpanded })
  },

  onAccept() {
    if (!this.data.agreed || this.data.loginPending) return
    this.setData({ loginPending: true, loginError: '' })
    getApp().acceptConsent()
    getApp().login().then(() => {
      // 服务端以收到这个版本的时间为准记录同意，不信任设备时间。
      return api.patch('/api/me', { privacy_version: CONSENT_VERSION })
    }).then((res) => {
      getApp().setUser(res.user, res.config)
      if (res.user && res.user.onboarded) {
        // 老用户只是确认新版说明：不重走设置，免得用默认值盖掉已有的名字、城市和早报
        try { wx.removeStorageSync(DRAFT_KEY) } catch (e) { /* 不影响继续 */ }
        this.setData({ loginPending: false, needsConsent: false })
        wx.switchTab({ url: '/pages/chat/index' })
        return
      }
      this.applyLogin(getApp().globalData)
      this.setData({ loginPending: false, needsConsent: false })
      this.goStep(1)
    }).catch((err) => {
      this.setData({ loginPending: false, loginError: err.message || '登录没成功，请重试' })
    })
  },

  onDecline() {
    if (wx.exitMiniProgram) wx.exitMiniProgram()
  },

  onRetryLogin() {
    if (this.data.needsConsent) this.onAccept()
    else this.bootLogin()
  },

  applyAvatar(key) {
    const a = AVATARS.find((x) => x.key === key) || AVATARS[0]
    this.setData({
      avatarKey: a.key,
      avatars: avatarList(a.key),
      avatarSrc: avatarSrc(a.key),
      avatarHappy: avatarSrc(a.key, true),
      avatarLabel: a.label,
      avatarDesc: a.desc || '',
      ideas: NAME_IDEAS[a.key] || NAME_IDEAS.persimmon
    })
  },

  onPickAvatar(e) {
    const key = e.currentTarget.dataset.key
    if (key && key !== this.data.avatarKey) {
      this.applyAvatar(key)
      this.saveDraft()
    }
  },

  onName(e) {
    this.setData({ name: (e.detail.value || '').slice(0, MAX_NAME) })
    this.saveDraft()
  },

  onIdea(e) {
    this.setData({ name: e.currentTarget.dataset.name || '' })
    this.saveDraft()
  },

  onPickStyle(e) {
    const key = e.currentTarget.dataset.key
    if (key) {
      this.setData({ style: key })
      this.saveDraft()
    }
  },

  onCity(e) {
    this.setData({ city: (e.detail.value || '').slice(0, 32) })
    this.saveDraft()
  },

  onBriefing(e) {
    this.setData({ briefing: !!e.detail.value })
    this.saveDraft()
  },

  onBriefingTime(e) {
    this.setData({ briefingTime: e.detail.value || '07:30' })
    this.saveDraft()
  },

  onSkipCity() {
    this.setData({ city: '' })
    this.goStep(3)
  },

  onBack() {
    if (this.data.step > 1 && !this.data.saving) this.goStep(this.data.step - 1)
  },

  onNext() {
    if (this.data.step === 0) {
      this.onAccept()
      return
    }
    if (this.data.step === 1 && !this.data.name.trim()) {
      wx.showToast({ title: '起个名字，或用默认的小盯', icon: 'none' })
      return
    }
    if (this.data.step < 3) {
      this.goStep(this.data.step + 1)
      return
    }
    if (this.data.step === 3) this.save()
  },

  onAskNotice() {
    const request = subscribe.askBank(this.data.templateId) // 必须是点击处理的第一句同步调用
    if (this.data.noticePending) return
    this.setData({ noticePending: true, noticeText: '正在等待你的选择…' })
    request.then((r) => {
      this.setData({
        noticePending: false,
        noticeText: r.accepted
          ? '已存 1 次小程序通知额度。一次同意只对应一次发送，不是永久通知。'
          : '这次没有开启通知。基本聊天仍可使用，也可以稍后到「我的」里重试。'
      })
    })
  },

  onCopyOa() {
    wx.setClipboardData({ data: this.data.oaName })
  },

  onRefreshOa() {
    if (this.data.oaChecking) return
    this.setData({ oaChecking: true, oaText: '正在刷新服务号状态…' })
    api.get('/api/me').then((res) => {
      getApp().setUser(res.user, res.config)
      const connected = !!(res.user && res.user.has_oa)
      this.setData({
        oaChecking: false,
        hasOa: connected,
        oaText: connected ? '服务号已连接。' : '还没有检测到关注。可以先跳过，或关注后再点一次刷新。'
      })
    }).catch((err) => {
      this.setData({ oaChecking: false, oaText: err.message || '状态刷新失败，可以稍后重试或先跳过。' })
    })
  },

  onSkipNotice() {
    this.setData({ noticeText: '本次未开启通知或服务号，之后可到「我的」里设置。' })
    this.save()
  },

  onSkipSetup() {
    // 使用默认值并明确不宣称开启可选权限；仍进入第一条示例，不自动执行任何操作。
    if (!this.data.name.trim()) this.setData({ name: DEFAULT_NAME })
    this.setData({ city: '', briefing: false, noticeText: '未设置通知或服务号。' })
    this.save()
  },

  save() {
    const name = this.data.name.trim() || DEFAULT_NAME
    if (this.data.saving) return
    this.setData({ saving: true, saveError: '' })
    const edit = this.data.edit
    const payload = edit ? {
      agent_name: name,
      agent_style: this.data.style,
      avatar: this.data.avatarKey,
      onboarded: true
    } : {
      agent_name: name,
      agent_style: this.data.style,
      avatar: this.data.avatarKey,
      city: this.data.city.trim(),
      briefing: this.data.briefing,
      briefing_time: this.data.briefingTime,
      privacy_version: CONSENT_VERSION,
      onboarded: true
    }
    api.patch('/api/me', payload).then((res) => {
      getApp().setUser(res.user, res.config)
      if (edit) {
        this.setData({ saving: false })
        wx.showToast({ title: '改好了', icon: 'none' })
        setTimeout(() => this.leave(), 400)
        return
      }
      try { wx.removeStorageSync(DRAFT_KEY) } catch (e) { /* 已完成，不影响继续 */ }
      this.setData({
        saving: false,
        done: true,
        savedName: (res.user && res.user.agent_name) || name
      })
      this.goStep(4)
    }).catch((err) => {
      this.setData({ saving: false, saveError: err.message || '保存没成功，请重试' })
    })
  },

  leave() {
    if (getCurrentPages().length > 1) wx.navigateBack()
    else wx.switchTab({ url: '/pages/me/index' })
  },

  onSample(e) {
    const text = e.currentTarget.dataset.text || ''
    getApp().draftToChat(text, false)
  },

  onStart() {
    getApp().draftToChat('', false)
  }
})
