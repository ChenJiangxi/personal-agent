// 功能介绍：突出邮箱账单、自动化盯变化、多模态收藏与 Word 导出、双端提醒/帮家人、早报看板及健康/录音等王牌能力，
// 每张卡可直接带例句去聊天试用或跳到对应配置页；下方保留 6 张场景图解可滑动放大。
const config = require('../../config')
const { identity } = require('../../utils/avatar')

const HIGHLIGHTS = [
  {
    key: 'mail',
    clay: 'mail',
    tone: 'tone-sky',
    badge: '王牌能力',
    badgeAccent: true,
    title: '连上邮箱，自动看账单、代写回信',
    subtitle: '支持 QQ / 163 / 企业微信等 IMAP 邮箱',
    points: [
      '早报顺手汇总、白天每 30 分钟自动挑出重点邮件，含账单或截止日的支持一键转待办和提醒',
      '收到招行等信用卡/水电账单自动记固定支出，并提前设还款提醒',
      '需要回信时帮你起草内容，弹确认卡由你点头才发出'
    ],
    prompt: '帮我看看今天邮箱里有没有要处理的邮件或账单',
    actionLabel: '去连接邮箱',
    actionUrl: '/pages/mail/index'
  },
  {
    key: 'auto',
    clay: 'auto',
    tone: 'tone-amber',
    badge: '后台自动跑',
    badgeAccent: true,
    title: '自动化规则 & 后台深度调研',
    subtitle: '说一句「当……就……」，交给后台按时巡检',
    points: [
      '支持定时与来新邮件触发，到点或来信自动按规则帮你处理',
      '支持联网搜索实时信息，关注的话题每天自动整理进早报',
      '复杂问题交给后台深度调研，整理成带来源的结构化文档'
    ],
    prompt: '每周五下午 5 点帮我汇总这周花销和没做完的待办',
    actionLabel: '看自动化',
    actionUrl: '/pages/automations/index'
  },
  {
    key: 'saved',
    clay: 'saved',
    tone: 'tone-berry',
    badge: '多模态整理',
    title: '转发文章、截图、PDF/Word，一键导 Word',
    subtitle: '看到的资料随手丢给它，用得上时一问就找到',
    points: [
      '服务号转发文章、通知截图、PDF/Word 说「存一下」，自动提要点与待办',
      '随时按意思模糊提问，不用记住原文件名或发过哪句',
      '请假条、会议纪要、调研报告起草完一键导出 Word 发给同事'
    ],
    prompt: '帮我起草一份周五下午请假半天的说明，存成文档',
    actionLabel: '打开收藏',
    actionUrl: '/pages/saved/index'
  },
  {
    key: 'remind',
    clay: 'remind',
    tone: 'tone-persimmon',
    badge: '双端触达',
    title: '聪明提醒、追着问 & 帮家人设提醒',
    subtitle: '懂调休工作日，微信服务号与小程序双通道叫你',
    points: [
      '自动跳过法定节假日与调休，截止日倒推提醒，会前提前叫准备',
      '重要事项没回复「好了」会按你设定的节奏追问，防遗忘',
      '一句话生成转发卡发给父母/伴侣，对方点接受即生效；支持同步手机日历'
    ],
    prompt: '工作日早上 8:55 提醒我打卡',
    actionLabel: '订阅手机日历',
    actionUrl: '/pages/calendar/index'
  },
  {
    key: 'briefing',
    clay: 'calendar',
    tone: 'tone-coral',
    badge: '每天省心',
    title: '早报、晚间小结与专属看板',
    subtitle: '每天一页总览，大事拆步跟进',
    points: [
      '每天早报汇总天气、今日日程、到期账单与你关注的话题动态',
      '晚上陪你复盘做完几件、还剩什么、明天怎么排',
      '搬家、旅行、装修、考证等大事，一句话帮你搭好专属管理页面'
    ],
    prompt: '帮我做一个周末短途旅行的专属页面',
    actionLabel: '看看早报',
    actionUrl: '/pages/briefing/index'
  },
  {
    key: 'life',
    clay: 'people',
    tone: 'tone-sage',
    badge: '全能生活',
    title: '身边的人、健康、记账与录音纪要',
    subtitle: '从人情往来到日常记录，一套助理全包',
    points: [
      '记下家人的农历生日、忌口与喜好，生日前一周和前一天提醒并帮想礼物',
      '同步微信运动、记录吃药/饮食/体检单，长会议录音自动出纪要',
      '账本预算、固定账单提醒与家庭共享清单，日常开销一目了然'
    ],
    prompt: '妈妈生日是农历十月初八，她膝盖不好，帮我记一下',
    actionLabel: '查看全部工具',
    actionUrl: '/pages/abilities/index'
  }
]

Page({
  data: {
    agentName: '记事柴',
    avatarHappy: '/assets/avatars/shiba-happy.png',
    highlights: HIGHLIGHTS,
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
