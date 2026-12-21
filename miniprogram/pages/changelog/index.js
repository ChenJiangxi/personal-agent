const changelog = require('../../utils/changelog')
const { identity } = require('../../utils/avatar')

Page({
  data: {
    agentName: '记事柴',
    avatarHappy: '/assets/avatars/shiba-happy.png',
    entries: changelog.ENTRIES
  },
  onShow() {
    this.setData(identity())
    changelog.markSeen()
  }
})
