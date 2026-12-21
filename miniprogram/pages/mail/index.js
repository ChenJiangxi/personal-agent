const api = require('../../utils/api')
const { formatTime } = require('../../utils/time')
const navtint = require('../../utils/navtint')

// 接口没返回 providers 时用这份；「其他」要自己填服务器
const FALLBACK_PROVIDERS = [
  { id: 'qq', name: 'QQ 邮箱', domains: ['qq.com', 'foxmail.com'], help: 'QQ 邮箱网页版 → 设置 → 账号 → 开启 IMAP/SMTP 服务，按提示发短信后生成授权码' },
  { id: '163', name: '163 邮箱', domains: ['163.com'], help: '163 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码' },
  { id: '126', name: '126 邮箱', domains: ['126.com'], help: '126 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码' },
  { id: 'exmail', name: '企业微信邮箱', domains: [], help: '企业微信邮箱网页版 → 设置 → 客户端设置 → 开启 IMAP/SMTP，生成客户端专用密码' },
  { id: 'outlook', name: 'Outlook', domains: ['outlook.com', 'hotmail.com', 'live.com'], help: '微软账户 → 安全 → 高级安全选项 → 应用密码（需先开两步验证）' }
]
const OTHER = { id: 'other', name: '其他', domains: [], help: '在邮箱网页版的设置里开启 IMAP/SMTP 服务，拿到授权码或应用密码；服务器地址一般在邮箱的帮助页能查到' }

function emptyForm() {
  return { address: '', secret: '', imap_host: '', imap_port: '993', smtp_host: '', smtp_port: '465', can_send: false }
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    account: null,
    checkedText: '',
    editing: false,
    providers: [],
    provider: 'qq',
    helpText: '',
    domainHint: 'qq.com',
    form: emptyForm(),
    canConnect: false,
    connecting: false,
    connectError: '',
    saving: false
  },

  onLoad() {
    this.load()
  },

  load() {
    this.setData({ loading: !this.loaded, error: '' })
    return api.get('/api/mail').then((res) => {
      this.loaded = true
      const providers = ((res.providers && res.providers.length) ? res.providers : FALLBACK_PROVIDERS).concat([OTHER])
      this.setData({ providers, loading: false })
      navtint.tint(this, 'tone-sky')
      this.applyAccount(res.account)
      this.pickProvider(this.data.provider)
    }).catch((err) => {
      this.setData({ loading: false, error: err.message })
    })
  },

  applyAccount(acc) {
    this.setData({
      account: acc || null,
      checkedText: acc && acc.last_checked_at ? formatTime(acc.last_checked_at) : ''
    })
  },

  // ---------- 填表 ----------

  pickProvider(id) {
    const p = this.data.providers.find((x) => x.id === id) || this.data.providers[0]
    if (!p) return
    this.setData({
      provider: p.id,
      helpText: p.help || '',
      domainHint: (p.domains && p.domains[0]) || 'example.com'
    }, () => this.check())
  },

  onProvider(e) {
    this.manualProvider = true
    this.pickProvider(e.currentTarget.dataset.id)
  },

  onAddress(e) {
    const address = e.detail.value.trim()
    this.setData({ 'form.address': address, connectError: '' })
    // 按域名自动选邮箱类型；用户手动选过「其他」就不改
    const domain = (address.split('@')[1] || '').toLowerCase()
    if (domain && !(this.manualProvider && this.data.provider === 'other')) {
      const hit = this.data.providers.find((p) => (p.domains || []).indexOf(domain) >= 0)
      if (hit && hit.id !== this.data.provider) this.pickProvider(hit.id)
    }
    this.check()
  },

  onSecret(e) {
    this.setData({ 'form.secret': e.detail.value.trim(), connectError: '' }, () => this.check())
  },

  onField(e) {
    this.setData({ ['form.' + e.currentTarget.dataset.field]: e.detail.value.trim(), connectError: '' }, () => this.check())
  },

  check() {
    const f = this.data.form
    let ok = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.address) && !!f.secret
    if (this.data.provider === 'other') ok = ok && !!f.imap_host && !!f.smtp_host
    if (ok !== this.data.canConnect) this.setData({ canConnect: ok })
  },

  onConnect() {
    if (!this.data.canConnect || this.data.connecting) return
    const f = this.data.form
    const body = {
      address: f.address,
      secret: f.secret,
      can_send: !!f.can_send,
      provider: this.data.provider === 'other' ? '' : this.data.provider
    }
    if (this.data.provider === 'other') {
      Object.assign(body, {
        imap_host: f.imap_host,
        imap_port: Number(f.imap_port) || 993,
        smtp_host: f.smtp_host,
        smtp_port: Number(f.smtp_port) || 465
      })
    }
    this.setData({ connecting: true, connectError: '' })
    api.post('/api/mail', body).then((res) => {
      this.setData({ connecting: false, editing: false, form: emptyForm(), canConnect: false })
      this.applyAccount(res.account)
      wx.showToast({ title: '连上了', icon: 'none' })
    }).catch((err) => {
      this.setData({ connecting: false, connectError: err.message })
    })
  },

  onReconnect() {
    const acc = this.data.account
    this.setData({ editing: true, form: Object.assign(emptyForm(), { address: acc ? acc.address : '' }), connectError: '' }, () => this.check())
  },

  onCancelEdit() {
    this.setData({ editing: false, connectError: '' })
  },

  // ---------- 已连接 ----------

  patch(body) {
    this.setData({ saving: true })
    return api.patch('/api/mail', body).then((res) => {
      this.setData({ saving: false })
      this.applyAccount(res.account)
      return true
    }).catch((err) => {
      this.setData({ saving: false })
      this.applyAccount(this.data.account) // 开关弹回原来的状态
      wx.showToast({ title: err.message, icon: 'none' })
      return false
    })
  },

  onDigest(e) {
    this.patch({ digest: !!e.detail.value })
  },

  onCanSend(e) {
    const on = !!e.detail.value
    this.patch({ can_send: on }).then((ok) => {
      if (ok) wx.showToast({ title: on ? '可以发信了，每封都会先问你' : '改成只读了', icon: 'none' })
    })
  },

  onFormCanSend(e) {
    this.setData({ 'form.can_send': !!e.detail.value })
  },

  onDigestTime(e) {
    this.patch({ digest_time: e.detail.value })
  },

  onDisconnect() {
    wx.showModal({
      title: '断开邮箱？',
      content: '授权码会被删掉，它不会再读这个邮箱。之后想用可以重新连。',
      confirmText: '断开',
      confirmColor: '#C8553D',
      success: (m) => {
        if (!m.confirm) return
        this.setData({ saving: true })
        api.del('/api/mail').then(() => {
          this.setData({ saving: false, account: null, editing: false })
          wx.showToast({ title: '已断开', icon: 'none' })
        }).catch((err) => {
          this.setData({ saving: false })
          wx.showToast({ title: err.message, icon: 'none' })
        })
      }
    })
  }
})
