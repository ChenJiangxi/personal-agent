// 用户给助理选的样子和名字。所有出现小盯头像和名字的地方都从这里取。
const AVATARS = [
  { key: 'persimmon', label: '柿子', desc: '圆眼睛一直盯着你的事' },
  { key: 'greengage', label: '青梅', desc: '安安静静，不催你也不慌' },
  { key: 'blueberry', label: '蓝莓', desc: '手脚麻利，说办就办' },
  { key: 'pomelo', label: '柚子', desc: '嘴上有点损，事一件不落' }
]
const DEFAULT_KEY = 'persimmon'
const DEFAULT_NAME = '小盯'

function validKey(key) {
  return AVATARS.some((a) => a.key === key) ? key : DEFAULT_KEY
}

// happy：笑眼版（全部做完、空状态、完成时）
function avatarSrc(key, happy) {
  return '/assets/avatars/' + validKey(key) + (happy ? '-happy' : '') + '.png'
}

function agentNameOf(globalData) {
  const u = globalData && globalData.user
  const c = globalData && globalData.config
  return (u && u.agent_name) || (c && c.agent_name) || DEFAULT_NAME
}

// 页面 setData 用：{ agentName, avatar, avatarHappy, avatarKey }
function identity() {
  const app = getApp()
  const g = (app && app.globalData) || {}
  const key = validKey(g.user && g.user.avatar)
  return {
    agentName: agentNameOf(g),
    avatar: avatarSrc(key),
    avatarHappy: avatarSrc(key, true),
    avatarKey: key
  }
}

function currentAgentName() {
  const app = getApp()
  return agentNameOf(app && app.globalData)
}

module.exports = { AVATARS, DEFAULT_NAME, validKey, avatarSrc, identity, currentAgentName }
