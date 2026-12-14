// 服务端地址（HTTPS，不带结尾的 /），按小程序版本自动选：
//   develop 开发版（开发者工具、真机调试）、trial 体验版、release 正式版。
// 每个域名都要在小程序后台「开发管理 → 开发设置 → 服务器域名」里加进
// request、uploadFile、downloadFile 三类合法域名。
// 独立分包 skills/ 不能引用这里，改地址时 skills/config.js 要一起改。
const API_BASES = {
  develop: 'https://foldie.yuhexi.tech',
  trial: 'https://foldie.yuhexi.tech',
  release: 'https://foldie.yuhexi.tech'
}

function envVersion() {
  try {
    return wx.getAccountInfoSync().miniProgram.envVersion || 'release'
  } catch (e) {
    return 'release'
  }
}

module.exports = {
  ENV: envVersion(),
  API_BASE: API_BASES[envVersion()] || API_BASES.release
}
