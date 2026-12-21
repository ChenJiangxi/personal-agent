// 功能介绍（玩法指南）：品牌 Hero + 6 张场景图解画廊 + 2×3 软陶 Bento 能力卡 + 一键试用例句 + 安全可撤说明。
const config = require('../../config')
const { identity } = require('../../utils/avatar')

const FLOW_STEPS = [
  { num: '01', title: '开口或转图', sub: '语音 · 截图 · 文章' },
  { num: '02', title: '理清并提醒', sub: '日历 · 账单 · 邮件' },
  { num: '03', title: '点头才执行', sub: '每步均可撤销' }
]

const BENTO = [
  {
    key: 'mail',
    clay: 'mail',
    tone: 'tone-sky',
    badge: '王牌',
    title: '邮箱与账单',
    desc: '早报汇总与定时挑信，账单截止一键转待办',
    actionLabel: '去连接邮箱',
    actionUrl: '/pages/mail/index'
  },
  {
    key: 'auto',
    clay: 'auto',
    tone: 'tone-amber',
    badge: '自动',
    title: '自动化巡检',
    desc: '定时或来信自动触发，还能联网深度调研',
    actionLabel: '看自动化',
    actionUrl: '/pages/automations/index'
  },
  {
    key: 'saved',
    clay: 'saved',
    tone: 'tone-berry',
    badge: '办公',
    title: '收藏与文档',
    desc: '转文章截图提要点，纪要请假一键导 Word',
    actionLabel: '打开收藏',
    actionUrl: '/pages/saved/index'
  },
  {
    key: 'remind',
    clay: 'remind',
    tone: 'tone-persimmon',
    badge: '双端',
    title: '聪明提醒',
    desc: '懂调休、会前提前叫，还能帮家人设提醒',
    actionLabel: '订阅日历',
    actionUrl: '/pages/calendar/index'
  },
  {
    key: 'briefing',
    clay: 'calendar',
    tone: 'tone-coral',
    badge: '每日',
    title: '早报与看板',
    desc: '每日早报与晚间小结，一句话搭专属看板',
    actionLabel: '看看早报',
    actionUrl: '/pages/briefing/index'
  },
  {
    key: 'life',
    clay: 'people',
    tone: 'tone-sage',
    badge: '全能',
    title: '生活与亲友',
    desc: '农历生日提醒、体检饮食与长会议录音纪要',
    actionLabel: '全部工具',
    actionUrl: '/pages/abilities/index'
  }
]

const TRY_PROMPTS = [
  { key: 'mail', tag: '邮箱', tone: 'tone-sky', text: '帮我看今天邮箱有没有新账单' },
  { key: 'remind', tag: '提醒', tone: 'tone-persimmon', text: '工作日早上 8:55 提醒我打卡' },
  { key: 'auto', tag: '自动', tone: 'tone-amber', text: '每周五 17:00 汇总本周花销和待办' },
  { key: 'doc', tag: '文档', tone: 'tone-berry', text: '帮我起草一份周五下午请假条' },
  { key: 'people', tag: '亲友', tone: 'tone-sage', text: '妈妈生日是农历十月初八，帮我记下' }
]

Page({
  data: {
    agentName: '记事柴',
    avatarHappy: '/assets/avatars/shiba-happy.png',
    flow: FLOW_STEPS,
    bento: BENTO,
    prompts: TRY_PROMPTS,
    shots: [1, 2, 3, 4, 5, 6].map((n) => config.API_BASE + '/static/intro/' + n + '.jpg')
  },

  onLoad() {
    this.setData(identity())
  },

  onTryPrompt(e) {
    const prompt = e.currentTarget.dataset.prompt || ''
    getApp().draftToChat(prompt, false)
  },

  onAction(e) {
    const { url, tab } = e.currentTarget.dataset
    if (tab) wx.switchTab({ url: tab })
    else if (url) wx.navigateTo({ url })
  },

  onPreview(e) {
    wx.previewImage({ current: e.currentTarget.dataset.src, urls: this.data.shots })
  },

  openActivity() {
    wx.navigateTo({ url: '/pages/activity/index' })
  },

  goChat() {
    wx.switchTab({ url: '/pages/chat/index' })
  },

  goMail() {
    wx.navigateTo({ url: '/pages/mail/index' })
  },

  goLibrary() {
    wx.switchTab({ url: '/pages/library/index' })
  }
})
