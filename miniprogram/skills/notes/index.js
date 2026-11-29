// 小微调用：记清单、记账
const { call, ok, fail } = require('../common')

const skill = wx.modelContext.createSkill('skills/notes')

skill.registerAPI('add_to_list', async (input) => {
  try {
    return ok(await call('POST', '/api/skill/list', { list: (input && input.list) || '待办', items: (input && input.items) || [] }))
  } catch (e) {
    return fail(e)
  }
})

skill.registerAPI('log_expense', async (input) => {
  try {
    return ok(await call('POST', '/api/skill/expense', input || {}))
  } catch (e) {
    return fail(e)
  }
})
