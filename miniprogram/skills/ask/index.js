// 小微调用：整句话交给记事柴（它的 agent 有用户的记忆、工具和偏好），回答也记进和记事柴的聊天记录
const { call, ok, fail } = require('../common')

const skill = wx.modelContext.createSkill('skills/ask')

skill.registerAPI('ask_assistant', async (input) => {
  try {
    const text = String((input && input.text) || '').trim()
    if (!text) return fail(new Error('要办什么？'))
    return ok(await call('POST', '/api/skill/ask', { text }))
  } catch (e) {
    return fail(e)
  }
})
