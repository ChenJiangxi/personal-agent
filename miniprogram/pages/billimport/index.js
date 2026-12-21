// 导入账单（第十四批）：微信、支付宝导出的对账单（csv、xlsx，或带密码的 zip）上传上来，
// 服务端找出每月 / 每年悄悄扣钱的会员和订阅；勾上的加进固定支出，到期前 2 天提醒。
const api = require('../../utils/api')
const { upload, formatSize } = require('../../utils/upload')
const { formatMoney } = require('../../utils/format')
const navtint = require('../../utils/navtint')

const HOWTO = [
  { key: 'wechat', badge: '微信', tone: 'tone-sage', title: '微信账单怎么导出', steps: [
    '微信「我 → 服务 → 钱包 → 账单」，右上角「常见问题」',
    '选「下载账单 → 用于个人对账」，选时间范围（建议最近 3 个月），发到邮箱',
    '在微信里打开那封邮件的附件，「转发」给自己或文件传输助手',
    '回到这里点「选择账单文件」，从聊天记录里选它',
    '解压密码在「微信支付」服务通知里'
  ] },
  { key: 'alipay', badge: '支付宝', tone: 'tone-sky', title: '支付宝账单怎么导出', steps: [
    '支付宝「我的 → 账单」，右上角「…」',
    '选「开具交易流水证明 → 用于个人对账」，发到邮箱',
    '用微信打开邮件附件转给自己，再从这里选',
    '解压密码在支付宝发来的短信里'
  ] }
]

function money(n) {
  return formatMoney(n).replace(/\.00$/, '')
}

function shortDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || '')
  return m ? Number(m[2]) + '月' + Number(m[3]) + '日' : (s || '')
}

function decorateCandidate(c) {
  return {
    key: c.key,
    name: c.name,
    amountText: '¥' + money(c.amount),
    cycleText: c.cycle_text || '',
    nextText: c.next_due ? '下次 ' + shortDate(c.next_due) : '',
    why: c.why || '',
    already: !!c.already,
    checked: !c.already
  }
}

Page({
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    howto: HOWTO.map((h) => Object.assign({}, h, { open: false })),
    file: null, // { path, name, sizeText, isZip }
    password: '',
    showPwd: false,
    busy: false,
    error: '',
    result: null,
    candidates: [],
    pickedCount: 0,
    saving: false
  },

  onLoad() {
    navtint.title(this, '导入账单')
    navtint.tint(this, null)
  },

  toggleHowto(e) {
    const i = e.currentTarget.dataset.index
    this.setData({ ['howto[' + i + '].open']: !this.data.howto[i].open })
  },

  pickFile() {
    if (this.data.busy) return
    wx.chooseMessageFile({
      count: 1,
      type: 'file',
      extension: ['csv', 'xlsx', 'xls', 'zip'],
      success: (res) => {
        const f = res.tempFiles[0]
        const name = f.name || '账单'
        const isZip = /\.zip$/i.test(name)
        this.setData({
          file: { path: f.path, name, sizeText: formatSize(f.size), isZip },
          showPwd: isZip,
          password: isZip ? this.data.password : '',
          error: '',
          result: null,
          candidates: []
        })
      }
    })
  },

  onPassword(e) {
    this.setData({ password: e.detail.value })
  },

  onStart() {
    const f = this.data.file
    if (!f || this.data.busy) return
    this.setData({ busy: true, error: '' })
    upload('/api/bills/import', f.path, { formData: { password: this.data.password.trim() } }).then((r) => {
      const candidates = (r.candidates || []).map(decorateCandidate)
      this.setData({
        busy: false,
        result: {
          token: r.token,
          period: r.period || '',
          count: r.transactions || 0,
          spentText: money(r.spent || 0),
          top: (r.top_merchants || []).slice(0, 5).map((m, i) => ({
            key: i, name: m.name, countText: m.count + ' 笔', totalText: '¥' + money(m.total)
          }))
        },
        candidates,
        pickedCount: candidates.filter((c) => c.checked).length
      })
      wx.pageScrollTo({ selector: '#bi-result', duration: 300 })
    }).catch((err) => this.setData({ busy: false, error: err.message }))
  },

  toggle(e) {
    const i = e.currentTarget.dataset.index
    const c = this.data.candidates[i]
    if (!c || c.already) return
    const key = 'candidates[' + i + '].checked'
    const checked = !c.checked
    this.setData({ [key]: checked, pickedCount: this.data.pickedCount + (checked ? 1 : -1) })
  },

  onConfirm() {
    const keys = this.data.candidates.filter((c) => c.checked && !c.already).map((c) => c.key)
    if (!keys.length || this.data.saving) return
    this.setData({ saving: true })
    api.post('/api/bills/import/confirm', { token: this.data.result.token, keys }).then((res) => {
      this.setData({ saving: false })
      wx.showToast({ title: '加好了 ' + ((res.bills || []).length || keys.length) + ' 项', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 700)
    }).catch((err) => {
      this.setData({ saving: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  }
})
