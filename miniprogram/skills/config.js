// 独立分包不能引用主包的代码：服务端地址在这里再写一遍，和 miniprogram/config.js 的 API_BASES 保持一致
const API_BASES = {
  develop: 'https://api.example.com',
  trial: 'https://api.example.com',
  release: 'https://api.example.com'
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
