// 首次使用：说明与同意 → 助手 → 城市与早报 → 通知/服务号 → 第一条示例。
// ?edit=1 保留「我的」里的身份编辑，不重新走首次引导。
const api = require('../../utils/api')
const subscribe = require('../../utils/subscribe')
const oa = require('../../utils/oa')
const { AVATARS, DEFAULT_NAME, avatarSrc, validKey } = require('../../utils/avatar')

const CONSENT_VERSION = '2026-11-30'
const DRAFT_KEY = 'pa_onboarding_draft_v1'
const STYLES = [
  { key: 'gentle', label: '温柔体贴', sample: '明早 8 点叫你，记得别熬夜哦' },
  { key: 'crisp', label: '干脆利落', sample: '明早 8 点，已设' },
  { key: 'witty', label: '有点损', sample: '8 点？行吧，这次别再赖床了' }
]
const NAME_IDEAS = ['记事柴', '柴柴', '小折']
// 它怎么称呼用户；空着就不加称呼
const TITLE_IDEAS = ['老大', '老板', '同学']
const MAX_TITLE = 8
const STEP_TITLES = ['先了解，再开始', '认识一下', '默认城市和早报', '提醒怎么找到你', '试着说第一句']
const MAX_NAME = 12

function progress(step) {
  return [1, 2, 3, 4].map((n) => ({ key: n, on: step >= n, cur: step === n }))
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
    avatarKey: 'shiba',
    avatarSrc: avatarSrc('shiba'),
    avatarHappy: avatarSrc('shiba', true),
    ideas: NAME_IDEAS,
    name: '',
    titleIdeas: TITLE_IDEAS,
    title: '',
    styles: STYLES,
    style: 'gentle',
    city: '',
    briefing: true,
    briefingTime: '07:30',
    templateId: '',
    noticePending: false,
    noticeText: '还没有选择。可以跳过，之后再到「我的」里设置。',
    oaName: 'Foldie记事柴',
    oaUsername: '',
    hasOa: false,
    oaChecking: false,
    oaText: '关注后，聊天和提醒也能发到服务号；不是必须开启。',
    saving: false,
    saveError: '',
    done: false,
    savedName: '',
    // 展示最打动人的六大核心能力：邮箱账单、提醒追问、自动化调研、收藏导 Word、早报记账、身边的人与健康
    abilities: [
      { clay: 'mail', tone: 'tone-sky', title: '邮箱与账单', text: '连上 QQ/163/企业微信邮箱，自动挑重点邮件、记账单设还款提醒、代写回信' },
      { clay: 'remind', tone: 'tone-persimmon', title: '提醒与帮家人', text: '自动跳过法定节假日、没回按节奏追问，还能生成卡片帮家人设提醒' },
      { clay: 'auto', tone: 'tone-amber', title: '自动化与盯变化', text: '设「当……就……」后台自动跑，盯降价、做调研整理成带来源的文档' },
      { clay: 'saved', tone: 'tone-berry', title: '收藏与 Word 导出', text: '转发文章、截图、PDF/Word 自动提要点；起草纪要与请假条一键导 Word' },
      { clay: 'money', tone: 'tone-mint', title: '记账、清单与早报', text: '随口记账加清单，每天早报汇总天气、日程、账单和关注的话题' },
      { clay: 'people', tone: 'tone-coral', title: '身边的人与健康', text: '记住家人农历生日与喜好、共享家庭清单，还能记体检单和录音纪要' }
    ],
    // 第一句是 2 分钟后的提醒：当场就能看到提醒怎么到你手上，送不到它会直接说
    samples: ['2 分钟后提醒我喝口水', '把买牛奶、交水费加到清单', '午饭花了 38', '妈妈生日是农历十月初八，记一下']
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
      title: draft.title || '',
      city: draft.city || '',
      briefing: draft.briefing !== undefined ? !!draft.briefing : true,
      briefingTime: draft.briefingTime || '07:30'
    })
    wx.setNavigationBarTitle({ title: edit ? '名字、称呼和性格' : '开始使用' })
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
      title: d.title !== undefined ? d.title : (u.user_title || ''),
      style: d.style || (STYLES.some((s) => s.key === u.agent_style) ? u.agent_style : 'gentle'),
      city: d.city !== undefined ? d.city : (u.city || ''),
      briefing: d.briefing !== undefined ? !!d.briefing : u.briefing !== false,
      briefingTime: d.briefingTime || u.briefing_time || '07:30',
      templateId: cfg.reminder_template_id || '',
      oaName: cfg.oa_name || 'Foldie记事柴',
      oaUsername: cfg.oa_username || '',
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
        title: d.title,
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
      avatarSrc: avatarSrc(a.key),
      avatarHappy: avatarSrc(a.key, true)
    })
  },

  onName(e) {
    this.setData({ name: (e.detail.value || '').slice(0, MAX_NAME) })
    this.saveDraft()
  },

  onIdea(e) {
    this.setData({ name: e.currentTarget.dataset.name || '' })
    this.saveDraft()
  },

  onTitle(e) {
    this.setData({ title: (e.detail.value || '').slice(0, MAX_TITLE) })
    this.saveDraft()
  },

  // 再点一次选中的称呼就是不用称呼
  onTitleIdea(e) {
    const t = e.currentTarget.dataset.title || ''
    this.setData({ title: this.data.title === t ? '' : t })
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
      wx.showToast({ title: '起个名字，或用默认的记事柴', icon: 'none' })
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

  onOpenOa() {
    oa.openProfile({
      username: this.data.oaUsername,
      name: this.data.oaName
    })
  },

  onCopyOa() {
    this.onOpenOa()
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
      user_title: this.data.title.trim(),
      avatar: this.data.avatarKey,
      onboarded: true
    } : {
      agent_name: name,
      agent_style: this.data.style,
      user_title: this.data.title.trim(),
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

  openIntro() {
    wx.navigateTo({ url: '/pages/intro/index' })
  },

  onSample(e) {
    const text = e.currentTarget.dataset.text || ''
    getApp().draftToChat(text, false)
  },

  onStart() {
    getApp().draftToChat('', false)
  }
})
