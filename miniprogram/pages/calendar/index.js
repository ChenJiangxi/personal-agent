// 日历：月历视图（聚合提醒、待办、目标截止、生日纪念日、固定账单与日记）+ 手机日历 .ics 订阅。
const api = require('../../utils/api')

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']
const WEEK_FULL = ['日', '一', '二', '三', '四', '五', '六']

const KIND_META = {
  remind: { label: '提醒', dot: 'dot-remind', tag: 'tag-remind' },
  todo: { label: '待办', dot: 'dot-todo', tag: 'tag-todo' },
  date: { label: '纪念日', dot: 'dot-date', tag: 'tag-date' },
  bill: { label: '账单', dot: 'dot-bill', tag: 'tag-bill' },
  goal: { label: '目标', dot: 'dot-goal', tag: 'tag-goal' },
  journal: { label: '日记', dot: 'dot-journal', tag: 'tag-journal' }
}

const GUIDES = [
  { key: 'ios', name: 'iPhone', steps: ['复制下面的 webcal 链接', '打开「设置」→「日历」→「账户」→「添加账户」→「其他」', '选「添加已订阅的日历」，粘贴链接，点「下一步」再「存储」'] },
  { key: 'mi', name: '小米', steps: ['复制下面的 https 链接', '打开「日历」→ 右上角「…」→「设置」→「日历账户」或「订阅日历」', '选「添加订阅」，粘贴链接'] },
  { key: 'huawei', name: '华为', steps: ['复制下面的 https 链接', '打开「日历」→ 右上角「…」→「设置」→「订阅日历」或「管理日历账户」', '粘贴链接添加；部分机型没有订阅入口，可以在电脑上用 Outlook 订阅后同步'] },
  { key: 'outlook', name: 'Outlook', steps: ['复制下面的 https 链接', '网页版 Outlook → 日历 →「添加日历」→「从 Internet 订阅」', '粘贴链接，起个名字，保存'] }
]

function pad2(n) {
  return n < 10 ? '0' + n : String(n)
}

function isoDate(y, m, d) {
  return y + '-' + pad2(m) + '-' + pad2(d)
}

function shiftMonth(y, m, delta) {
  let ny = y
  let nm = m + delta
  while (nm < 1) { nm += 12; ny -= 1 }
  while (nm > 12) { nm -= 12; ny += 1 }
  return { year: ny, month: nm }
}

function dayHeaderText(dayStr, todayStr) {
  if (!dayStr) return ''
  const parts = dayStr.split('-').map(Number)
  const dt = new Date(parts[0], parts[1] - 1, parts[2])
  const suffix = dayStr === todayStr ? ' · 今天' : ''
  return parts[1] + ' 月 ' + parts[2] + ' 日 · 周' + WEEK_FULL[dt.getDay()] + suffix
}

function decorateItems(rawList) {
  return (rawList || []).map((it) => {
    const meta = KIND_META[it.kind] || KIND_META.remind
    return Object.assign({}, it, {
      kindLabel: meta.label,
      dotCls: meta.dot,
      tagCls: meta.tag
    })
  })
}

function buildCells(year, month, todayStr, selectedDay, daysMap, lunarMap) {
  const firstDow = (new Date(year, month - 1, 1).getDay() + 6) % 7 // 周一=0 .. 周日=6
  const totalDays = new Date(year, month, 0).getDate()
  const prev = shiftMonth(year, month, -1)
  const prevTotal = new Date(prev.year, prev.month, 0).getDate()
  const next = shiftMonth(year, month, 1)
  const totalCells = Math.ceil((firstDow + totalDays) / 7) * 7
  const cells = []

  for (let i = 0; i < totalCells; i++) {
    let cy = year
    let cm = month
    let cd = 0
    let inMonth = true
    if (i < firstDow) {
      cy = prev.year
      cm = prev.month
      cd = prevTotal - firstDow + i + 1
      inMonth = false
    } else if (i >= firstDow + totalDays) {
      cy = next.year
      cm = next.month
      cd = i - firstDow - totalDays + 1
      inMonth = false
    } else {
      cd = i - firstDow + 1
    }
    const key = isoDate(cy, cm, cd)
    const items = inMonth ? (daysMap[key] || []) : []
    const dotSeen = {}
    const dots = []
    for (let j = 0; j < items.length && dots.length < 3; j++) {
      const k = items[j].kind || 'remind'
      if (!dotSeen[k]) {
        dotSeen[k] = true
        dots.push((KIND_META[k] || KIND_META.remind).dot)
      }
    }
    const lun = inMonth && lunarMap ? lunarMap[key] : null
    const col = i % 7
    cells.push({
      day: key,
      num: cd,
      inMonth,
      weekend: col >= 5,
      isToday: key === todayStr,
      selected: key === selectedDay,
      lunar: lun ? (lun.short || '') : '',
      lunarSpecial: !!(lun && lun.special),
      dots,
      count: items.length
    })
  }
  return cells
}

Page({
  data: {
    weekdays: WEEKDAYS,
    loading: true,
    monthLoading: false,
    error: '',
    year: 0,
    month: 0,
    monthValue: '',
    today: '',
    selectedDay: '',
    selectedTitle: '',
    selectedLunar: '',
    showBackToday: false,
    cells: [],
    dayItems: [],
    monthCount: 0,
    // 手机日历 .ics 订阅
    showSync: false,
    enabled: false,
    url: '',
    webcal: '',
    guides: GUIDES,
    guide: 'ios',
    busy: false
  },

  onLoad(options) {
    const now = new Date()
    const y = now.getFullYear()
    const m = now.getMonth() + 1
    const today = isoDate(y, m, now.getDate())
    this.daysMap = {}
    this.lunarMap = {}
    this.setData({
      year: y,
      month: m,
      monthValue: y + '-' + pad2(m),
      today,
      selectedDay: today,
      selectedTitle: dayHeaderText(today, today),
      showSync: !!(options && options.sync === '1')
    })
    this.loadMonth(y, m, today)
  },

  onShow() {
    if (this.loaded) {
      this.loadMonth(this.data.year, this.data.month, this.data.selectedDay)
    }
  },

  onPullDownRefresh() {
    this.loadMonth(this.data.year, this.data.month, this.data.selectedDay).then(() => wx.stopPullDownRefresh())
  },

  loadMonth(year, month, pickDay) {
    const first = !this.loaded
    this.setData({ loading: first, monthLoading: !first, error: '' })
    return api.get('/api/calendar/month?year=' + year + '&month=' + month).then((res) => {
      this.loaded = true
      const y = Number(res.year) || year
      const m = Number(res.month) || month
      const today = res.today || this.data.today
      const daysMap = res.days || {}
      const lunarMap = res.lunar || {}
      this.daysMap = daysMap
      this.lunarMap = lunarMap

      let sel = pickDay
      const prefix = y + '-' + pad2(m) + '-'
      if (!sel || sel.indexOf(prefix) !== 0) {
        sel = today && today.indexOf(prefix) === 0 ? today : prefix + '01'
      }
      const sync = res.calendar_sync || {}
      this.renderMonth(y, m, today, sel, sync)
    }).catch((err) => {
      if (this.loaded) {
        this.setData({ monthLoading: false })
        wx.showToast({ title: err.message || '加载失败', icon: 'none' })
      } else {
        this.setData({ loading: false, error: err.message || '加载失败' })
      }
    })
  },

  renderMonth(y, m, today, sel, sync) {
    const cells = buildCells(y, m, today, sel, this.daysMap, this.lunarMap)
    const dayItems = decorateItems(this.daysMap[sel] || [])
    const lun = this.lunarMap[sel]
    const monthCount = Object.keys(this.daysMap).reduce((n, k) => n + (this.daysMap[k] || []).length, 0)
    const patch = {
      loading: false,
      monthLoading: false,
      error: '',
      year: y,
      month: m,
      monthValue: y + '-' + pad2(m),
      today,
      selectedDay: sel,
      selectedTitle: dayHeaderText(sel, today),
      selectedLunar: lun ? (lun.full || '') : '',
      showBackToday: sel !== today,
      cells,
      dayItems,
      monthCount
    }
    if (sync) {
      patch.enabled = !!(sync.enabled && sync.url)
      patch.url = sync.url || ''
      patch.webcal = sync.webcal || ''
    }
    this.setData(patch)
  },

  onRetry() {
    this.loadMonth(this.data.year, this.data.month, this.data.selectedDay)
  },

  onPrevMonth() {
    const p = shiftMonth(this.data.year, this.data.month, -1)
    this.loadMonth(p.year, p.month, '')
  },

  onNextMonth() {
    const n = shiftMonth(this.data.year, this.data.month, 1)
    this.loadMonth(n.year, n.month, '')
  },

  onMonthPick(e) {
    const val = String((e.detail && e.detail.value) || '')
    const parts = val.split('-').map(Number)
    if (parts.length >= 2 && parts[0] && parts[1]) {
      this.loadMonth(parts[0], parts[1], '')
    }
  },

  onBackToday() {
    const today = this.data.today
    if (!today) return
    const parts = today.split('-').map(Number)
    if (parts[0] === this.data.year && parts[1] === this.data.month) {
      this.renderMonth(this.data.year, this.data.month, today, today, null)
    } else {
      this.loadMonth(parts[0], parts[1], today)
    }
  },

  onSelectDay(e) {
    const { day, inmonth } = e.currentTarget.dataset
    if (!day) return
    if (!inmonth) {
      const parts = day.split('-').map(Number)
      this.loadMonth(parts[0], parts[1], day)
      return
    }
    if (day === this.data.selectedDay) return
    this.renderMonth(this.data.year, this.data.month, this.data.today, day, null)
  },

  onItemTap(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.navigateTo({ url })
  },

  onTodoToggle(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const item = this.data.dayItems[idx]
    if (!item || !item.todo_id) return
    const nextDone = !item.done
    const sel = this.data.selectedDay
    const prevRaw = (this.daysMap[sel] || []).slice()
    const nextRaw = prevRaw.map((x) => (x.todo_id === item.todo_id ? Object.assign({}, x, { done: nextDone }) : x))
    this.daysMap[sel] = nextRaw
    this.setData({ dayItems: decorateItems(nextRaw) })
    api.patch('/api/lists/items/' + item.todo_id, { done: nextDone }).catch((err) => {
      this.daysMap[sel] = prevRaw
      this.setData({ dayItems: decorateItems(prevRaw) })
      wx.showToast({ title: (err && err.message) || '没改成功', icon: 'none' })
    })
  },

  onAddForDay() {
    const sel = this.data.selectedDay || this.data.today
    const parts = sel.split('-').map(Number)
    const label = parts.length === 3 ? (parts[1] + '月' + parts[2] + '日') : ''
    getApp().globalData.chatDraft = label ? label + ' ' : ''
    wx.switchTab({ url: '/pages/chat/index' })
  },

  // ---------- 手机日历 .ics 订阅 ----------
  toggleSync() {
    this.setData({ showSync: !this.data.showSync })
  },

  onToggleSync(e) {
    const on = !!e.detail.value
    this.setData({ busy: true })
    const req = on ? api.post('/api/calendar', {}) : api.del('/api/calendar').then(() => ({ enabled: false }))
    req.then((res) => {
      this.setData({
        busy: false,
        enabled: !!(res && res.enabled && res.url),
        url: (res && res.url) || '',
        webcal: (res && res.webcal) || ''
      })
      wx.showToast({ title: on ? '已开启，按下方步骤添加到手机日历' : '已关闭，旧链接已失效', icon: 'none' })
    }).catch((err) => {
      this.setData({ busy: false, enabled: !on })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  onGuide(e) {
    this.setData({ guide: e.currentTarget.dataset.key })
  },

  onCopy(e) {
    const which = e.currentTarget.dataset.which
    const data = which === 'webcal' ? this.data.webcal : this.data.url
    if (!data) return
    wx.setClipboardData({ data, success: () => wx.showToast({ title: '链接已复制', icon: 'none' }) })
  },

  onReset() {
    wx.showModal({
      title: '换一个新链接？',
      content: '旧链接会立刻失效，已经订阅的日历要用新链接重新订阅一次。',
      confirmText: '换新链接',
      success: (m) => {
        if (!m.confirm) return
        api.post('/api/calendar', {}).then((res) => {
          this.setData({
            enabled: !!(res && res.enabled && res.url),
            url: (res && res.url) || '',
            webcal: (res && res.webcal) || ''
          })
          wx.showToast({ title: '换好了，重新订阅一次', icon: 'none' })
        }).catch((err) => wx.showToast({ title: err.message, icon: 'none' }))
      }
    })
  }
})
