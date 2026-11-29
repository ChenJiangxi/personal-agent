// 首次设置：选样子 → 起名字 → 选性格。?edit=1 从「我的」进来时三步合在一页，带「保存」。
const api = require('../../utils/api')
const { AVATARS, DEFAULT_NAME, avatarSrc, validKey } = require('../../utils/avatar')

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
const STEP_TITLES = ['先选个样子', '给它起个名字', '它说话的样子']
const MAX_NAME = 12

function avatarList(selected) {
  return AVATARS.map((a) => ({ key: a.key, label: a.label, src: avatarSrc(a.key), on: a.key === selected }))
}

Page({
  data: {
    ready: false,
    edit: false,
    step: 0,
    // 设置完成那屏：它能做什么。故意把日程放最后，它不只是提醒工具
    abilities: [
      { clay: 'saved', tone: 'tone-amber', title: '帮你存东西', text: '转发给我的文章、截图、文件，以后问我就能找到' },
      { clay: 'people', tone: 'tone-coral', title: '记住身边的人', text: '家人朋友的生日（农历也行）、喜好，到日子前提醒你' },
      { clay: 'docs', tone: 'tone-sky', title: '替你写、替你做', text: '请假条、邮件、纪要、生日贺卡，写好做好给你' },
      { clay: 'calendar', tone: 'tone-persimmon', title: '盯着要办的事', text: '提醒、追问、记账、查资料，没办完我会再问' }
    ],
    stepTitle: STEP_TITLES[0],
    nextText: '下一步',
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
    saving: false,
    done: false,
    savedName: ''
  },

  onLoad(query) {
    const edit = !!(query && query.edit === '1')
    this.setData({ edit })
    wx.setNavigationBarTitle({ title: edit ? '改名字和性格' : '认识一下' })
    getApp().ensureLogin().then((g) => {
      const u = g.user || {}
      this.applyAvatar(validKey(u.avatar))
      this.setData({
        name: u.agent_name || (g.config && g.config.agent_name) || DEFAULT_NAME,
        style: STYLES.some((s) => s.key === u.agent_style) ? u.agent_style : 'gentle',
        ready: true
      })
    }).catch(() => {
      this.setData({ name: DEFAULT_NAME, ready: true })
    })
  },

  onShow() {
    // 从启动时直接跳进来的：不给「回首页」，先把设置走完
    if (!this.data.edit && wx.hideHomeButton) wx.hideHomeButton({ fail() {} })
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
    if (key && key !== this.data.avatarKey) this.applyAvatar(key)
  },

  onName(e) {
    this.setData({ name: (e.detail.value || '').slice(0, MAX_NAME) })
  },

  onIdea(e) {
    this.setData({ name: e.currentTarget.dataset.name || '' })
  },

  onPickStyle(e) {
    const key = e.currentTarget.dataset.key
    if (key) this.setData({ style: key })
  },

  goStep(step) {
    this.setData({ step, stepTitle: STEP_TITLES[step], nextText: step >= 2 ? '就这样' : '下一步' })
  },

  onBack() {
    if (this.data.step > 0 && !this.data.saving) this.goStep(this.data.step - 1)
  },

  onNext() {
    if (this.data.step === 1 && !this.data.name.trim()) {
      wx.showToast({ title: '起个名字吧', icon: 'none' })
      return
    }
    if (this.data.step < 2) {
      this.goStep(this.data.step + 1)
      return
    }
    this.save()
  },

  save() {
    const name = this.data.name.trim()
    if (!name) {
      wx.showToast({ title: '起个名字吧', icon: 'none' })
      return
    }
    if (this.data.saving) return
    this.setData({ saving: true })
    api.patch('/api/me', {
      agent_name: name,
      agent_style: this.data.style,
      avatar: this.data.avatarKey,
      onboarded: true
    }).then((res) => {
      getApp().setUser(res.user, res.config)
      const saved = (res.user && res.user.agent_name) || name
      if (this.data.edit) {
        this.setData({ saving: false })
        wx.showToast({ title: '改好了', icon: 'none' })
        setTimeout(() => this.leave(), 500)
        return
      }
      this.setData({ saving: false, done: true, savedName: saved })
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  leave() {
    if (getCurrentPages().length > 1) wx.navigateBack()
    else wx.switchTab({ url: '/pages/me/index' })
  },

  onStart() {
    wx.switchTab({ url: '/pages/chat/index' })
  }
})
