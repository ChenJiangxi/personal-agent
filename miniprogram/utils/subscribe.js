// 订阅消息额度：用户每在小程序里点一次，就申请一次授权，服务端额度 +1。
//
// 重要：wx.requestSubscribeMessage 只能在用户点击（tap）的同步调用链里调起，
// 前面不能有 wx.request、wx.getSetting 之类的异步等待，否则会报
// "can only be invoked by user TAP gesture"。所以这里的 silentBank / askBank
// 必须放在 tap 处理函数的第一行同步调用；订阅设置提前用 refresh() 缓存好。
const api = require('./api')

let cache = { loaded: false, mainSwitch: true, items: {} }

// 读取「总是保持以上选择」的结果。页面 onShow 时调用。
function refresh() {
  if (!wx.getSetting) return
  wx.getSetting({
    withSubscriptions: true,
    success(res) {
      const s = res.subscriptionsSetting || {}
      cache = {
        loaded: true,
        mainSwitch: s.mainSwitch !== false,
        items: s.itemSettings || {}
      }
    }
  })
}

function report(templateId) {
  return api.post('/api/subscriptions', { template_id: templateId, accepted: true })
    .then((res) => {
      const credits = res && typeof res.credits === 'number' ? res.credits : undefined
      getApp().setCredits(credits)
      return { accepted: true, credits }
    })
    .catch(() => ({ accepted: true }))
}

// 调起授权；返回的 Promise 永远 resolve：{ accepted, credits? }
function requestOnce(templateId) {
  return new Promise((resolve) => {
    wx.requestSubscribeMessage({
      tmplIds: [templateId],
      success(res) {
        refresh()
        if (res && res[templateId] === 'accept') {
          report(templateId).then(resolve)
        } else {
          resolve({ accepted: false })
        }
      },
      fail() {
        resolve({ accepted: false })
      }
    })
  })
}

// 用户之前勾过「总是保持」并且同意 → 调用不会弹窗，直接多攒一次额度。其他情况什么都不做。
function silentBank(templateId) {
  if (!templateId || !cache.mainSwitch) return Promise.resolve({ accepted: false })
  if (cache.items[templateId] !== 'accept') return Promise.resolve({ accepted: false })
  return requestOnce(templateId)
}

// 明确的按钮（「完成」「到点通知我」）上用：可能弹授权窗。总开关关了或已永久拒绝就不调。
function askBank(templateId) {
  if (!templateId || !cache.mainSwitch) return Promise.resolve({ accepted: false })
  if (cache.items[templateId] === 'reject') return Promise.resolve({ accepted: false })
  return requestOnce(templateId)
}

module.exports = { refresh, silentBank, askBank }
