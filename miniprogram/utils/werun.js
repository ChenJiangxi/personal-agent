// 微信运动同步（第十二批）
//
//   werun.enabled() → boolean                    用户开了同步没有（看 globalData.user.werun）
//   werun.sync({ force }) → Promise<Steps|null>  开了才同步；30 分钟内同步过就跳过（force 除外）。失败返回 null，不打扰用户
//   werun.enable() → Promise<Steps>              「我的」页开关、「今天」页邀请块调用：先要授权（拒绝过就引导去设置页），
//                                                再同步一次；服务端同步成功后会把 werun 设为 true。用户不给权限时 reject(Error)
//   werun.disable() → Promise<user>              关掉同步（PATCH /api/me {werun: false}），已同步的步数保留
//
// 顺序有讲究：先 wx.login 拿 code，再 wx.getWeRunData。wx.login 可能换掉会话密钥，
// 反过来的话加密数据用的是旧密钥，服务端解不开。

const api = require('./api')

const SYNCED_KEY = 'werunSyncedAt'
const GAP = 30 * 60 * 1000

function user() {
  const app = getApp()
  return app && app.globalData ? app.globalData.user : null
}

function enabled() {
  const u = user()
  return !!(u && u.werun)
}

function denied() {
  return new Promise((resolve, reject) => {
    wx.showModal({
      title: '要打开微信运动权限',
      content: '在设置里打开「微信运动步数」，每天的步数会自动记进习惯和回顾。',
      confirmText: '去设置',
      cancelText: '先不用',
      success: (r) => {
        if (!r.confirm) {
          reject(new Error('没有打开微信运动权限'))
          return
        }
        wx.openSetting({
          success: (o) => (o.authSetting && o.authSetting['scope.werun'] ? resolve() : reject(new Error('没有打开微信运动权限'))),
          fail: () => reject(new Error('没有打开微信运动权限'))
        })
      },
      fail: () => reject(new Error('没有打开微信运动权限'))
    })
  })
}

function authorize() {
  return new Promise((resolve, reject) => {
    const ask = () => wx.authorize({
      scope: 'scope.werun',
      success: () => resolve(),
      fail: () => denied().then(resolve, reject)
    })
    wx.getSetting({
      success: (res) => {
        const s = res.authSetting ? res.authSetting['scope.werun'] : undefined
        if (s === true) resolve()
        else if (s === false) denied().then(resolve, reject) // 拒绝过一次，wx.authorize 不会再弹窗
        else ask()
      },
      fail: ask
    })
  })
}

function encrypted() {
  return new Promise((resolve, reject) => {
    wx.login({
      success: (l) => {
        if (!l.code) {
          reject(new Error('登录没成功，稍后再试'))
          return
        }
        wx.getWeRunData({
          success: (r) => resolve({ code: l.code, encrypted_data: r.encryptedData, iv: r.iv }),
          fail: () => reject(new Error('读不到微信运动的步数'))
        })
      },
      fail: () => reject(new Error('登录没成功，稍后再试'))
    })
  })
}

function upload() {
  return encrypted().then((body) => api.post('/api/werun', body)).then((steps) => {
    wx.setStorageSync(SYNCED_KEY, Date.now())
    const u = user()
    if (u) u.werun = true
    return steps
  })
}

function sync(opts) {
  if (!enabled()) return Promise.resolve(null)
  const last = Number(wx.getStorageSync(SYNCED_KEY)) || 0
  if (!(opts && opts.force) && Date.now() - last < GAP) return Promise.resolve(null)
  return upload().catch(() => null)
}

function enable() {
  return authorize().then(upload)
}

function disable() {
  return api.patch('/api/me', { werun: false }).then((res) => {
    const u = (res && res.user) || res
    const app = getApp()
    if (u && u.id) app.setUser(u)
    else if (app.globalData.user) app.globalData.user.werun = false
    wx.removeStorageSync(SYNCED_KEY)
    return app.globalData.user
  })
}

// 「今天」页和回顾共用：步数 → 显示用的数据
function decorateSteps(st) {
  if (!st || st.today === null || st.today === undefined) return null
  const goal = Number(st.goal) || 0
  const days = st.days || []
  const max = Math.max(goal, ...days.map((d) => Number(d.steps) || 0), 1)
  const fmt = (n) => String(Math.round(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const today = Number(st.today) || 0
  const left = goal ? goal - today : 0
  return {
    today,
    todayText: fmt(today),
    goal,
    goalText: goal ? fmt(goal) : '',
    pct: goal ? Math.min(100, Math.round((today * 100) / goal)) : 0,
    hit: goal > 0 && today >= goal,
    meta: goal ? (left > 0 ? '目标 ' + fmt(goal) + ' · 还差 ' + fmt(left) : '目标 ' + fmt(goal) + ' · 达标了') : '还没设每天的目标',
    streak: st.streak || 0,
    syncedText: st.synced_at_text || '',
    goalLine: goal ? Math.round((goal * 100) / max) : 0,
    bars: days.map((d, i) => ({
      key: d.day || i,
      label: d.label || '',
      h: d.steps ? Math.max(4, Math.round(((Number(d.steps) || 0) * 100) / max)) : 0,
      hit: !!d.hit,
      last: i === days.length - 1
    }))
  }
}

module.exports = { enabled, sync, enable, disable, decorateSteps }
