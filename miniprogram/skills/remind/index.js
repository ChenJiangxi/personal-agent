// 小微调用：设提醒、看安排。接口声明在同目录的 mcp.json，说明在 SKILL.md
const { call, ok, fail } = require('../common')

const skill = wx.modelContext.createSkill('skills/remind')

skill.registerAPI('create_reminder', async (input) => {
  try {
    return ok(await call('POST', '/api/skill/reminder', input || {}))
  } catch (e) {
    return fail(e)
  }
})

skill.registerAPI('list_agenda', async (input) => {
  try {
    const days = Math.max(1, Math.min(7, Number((input && input.days) || 1)))
    return ok(await call('GET', '/api/skill/agenda?days=' + days))
  } catch (e) {
    return fail(e)
  }
})
