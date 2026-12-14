// 独立分包不能引用主包的代码：服务端地址在这里再写一遍，和 miniprogram/config.js 的 API_BASES 保持一致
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
  API_BASE: API_BASES[envVersion()] || API_BASES.release
}
