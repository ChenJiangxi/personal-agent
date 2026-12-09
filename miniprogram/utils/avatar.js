// 助理的样子和名字。所有出现助理头像和名字的地方都从这里取。
// 样子只有品牌形象记事柴一种（便签头柴犬，右耳是折角）；名字用户可以改。
// 以前存的柿子、青梅等旧样子一律按记事柴显示。
const AVATARS = [
  { key: 'shiba', label: '记事柴', desc: '耳朵折个角，事就记下了' }
]
const DEFAULT_KEY = 'shiba'
const DEFAULT_NAME = '记事柴'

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
