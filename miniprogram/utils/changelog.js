// 更新日志：新的在最前。id 用日期，「我的」页比对看过的最新一条，没看过就显示「新」。
const ENTRIES = [
  {
    id: '2026-12-10',
    title: '记事柴来了',
    items: [
      '新名字、新样子：一只头是便签、右耳折了个角的柴犬',
      '「今天」页能按你的分组看今天要做的，上面一条日期条能翻到这周后几天',
      '从一件待办开始专注，到点问你做完没有，做完就帮你勾掉',
      '有开始时间的事会提前叫你一声，截止日会往前排几次提醒',
      '它会看场合发表情；还能告诉它你想被怎么称呼',
      '服务号里新加了上手教程，发「带柴上岗」就能开始',
      '「回顾」里多了一张这个月的完成热力图',
      '可以邀请朋友一起用'
    ]
  }
]

const SEEN_KEY = 'pa_changelog_seen'

function latestId() {
  return ENTRIES.length ? ENTRIES[0].id : ''
}

function hasNew() {
  try { return wx.getStorageSync(SEEN_KEY) !== latestId() } catch (e) { return false }
}

function markSeen() {
  try { wx.setStorageSync(SEEN_KEY, latestId()) } catch (e) { /* 存不了下次再显示 */ }
}

module.exports = { ENTRIES, hasNew, markSeen }
