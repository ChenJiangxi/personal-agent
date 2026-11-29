// 「它想到的」：它根据记着的事主动想到、可以替你办的点子（第十批）。今天页、早报、聊天空状态共用。
const api = require('./api')
const { feature } = require('./tones')

function decorateIdea(i) {
  const f = feature(i.feature || 'spaces')
  return Object.assign({}, i, { tone: f.tone, clay: f.clay, busy: false })
}

// 点了「好，帮我做」：kind=task 放到后台办并打开过程页；kind=chat 带着那句话去聊天并发出
// fromChat：在聊天页里点的，由聊天页自己发，不再跳转
function acceptIdea(idea, fromChat) {
  return api.post('/api/ideas/' + idea.id + '/accept').then((res) => {
    if (res && res.task) {
      wx.showToast({ title: '放到后台办了', icon: 'none' })
      setTimeout(() => wx.navigateTo({ url: '/pages/task/index?id=' + res.task.id }), 400)
      return { kind: 'task', task: res.task }
    }
    if (res && res.chat_text) {
      if (!fromChat) getApp().draftToChat(res.chat_text, true)
      return { kind: 'chat', text: res.chat_text }
    }
    return { kind: '' }
  })
}

function dismissIdea(idea) {
  return api.post('/api/ideas/' + idea.id + '/dismiss').catch(() => null)
}

module.exports = { decorateIdea, acceptIdea, dismissIdea }
