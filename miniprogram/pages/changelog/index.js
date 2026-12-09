const changelog = require('../../utils/changelog')

Page({
  data: { entries: changelog.ENTRIES },
  onShow() {
    changelog.markSeen()
  }
})
