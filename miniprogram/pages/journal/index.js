// 日记（第十二批，晚间复盘）：今天一篇，选心情、写几句；它从聊天里挑的要点；最近五周的心情；以前的日记。
// 晚上它在服务号里问一句，用户在聊天里回答的也记到这里（source = chat）。
const api = require('../../utils/api')
const navtint = require('../../utils/navtint')
const { MOODS, moodOf } = require('../../utils/mood')
const { identity } = require('../../utils/avatar')

const WEEK = ['日', '一', '二', '三', '四', '五', '六']
const EDIT_DAYS = 7 // 今天和过去 7 天能改

function pad(n) {
  return (n < 10 ? '0' : '') + n
}

function dayStr(d) {
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
}

function parseDay(s) {
  const [y, m, d] = String(s).split('-').map(Number)
  return new Date(y, (m || 1) - 1, d || 1)
}

function addDays(d, n) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  x.setDate(x.getDate() + n)
  return x
}

function dayText(s) {
  const d = parseDay(s)
  return (d.getMonth() + 1) + '月' + d.getDate() + '日 周' + WEEK[d.getDay()]
}

function decorateEntry(e, today) {
  const m = moodOf(e.mood)
  const text = (e.text || '').trim()
  const oldest = dayStr(addDays(parseDay(today), -EDIT_DAYS))
  return {
    day: e.day,
    dayText: e.day_text || dayText(e.day),
    mood: m ? m.v : null,
    moodLabel: m ? m.label : '',
    tone: m ? m.tone : '',
    text,
    preview: text || (m ? '只选了心情' : ''),
    highlights: e.highlights || [],
    fromChat: e.source === 'chat',
    editable: e.day >= oldest && e.day <= today,
    open: false
  }
}

// 最近五周：周一开头，最后一行是这一周；以后的日子淡掉
function calendar(byDay, today) {
  const t = parseDay(today)
  const mondayOffset = (t.getDay() + 6) % 7
  const start = addDays(t, -mondayOffset - 28)
  const weeks = []
  let count = 0
  for (let w = 0; w < 5; w++) {
    const row = []
    for (let i = 0; i < 7; i++) {
      const d = addDays(start, w * 7 + i)
      const key = dayStr(d)
      const e = byDay[key]
      const m = e ? moodOf(e.mood) : null
      if (e) count += 1
      row.push({
        key,
        day: key,
        num: d.getDate(),
        tone: m ? m.tone : '',
        mood: m ? m.v : 0,
        written: !!e,
        today: key === today,
        future: key > today
      })
    }
    weeks.push(row)
  }
  return { weeks, count, heads: ['一', '二', '三', '四', '五', '六', '日'] }
}

// 连续写了几天：从今天（今天还没写就从昨天）往回数
function streakOf(byDay, today) {
  let d = parseDay(today)
  if (!byDay[today]) d = addDays(d, -1)
  let n = 0
  while (byDay[dayStr(d)]) {
    n += 1
    d = addDays(d, -1)
  }
  return n
}

Page({
  // 导航栏颜色跟着顶部色块走（utils/navtint.js）
  onPageScroll(e) {
    navtint.scroll(this, e.scrollTop)
  },

  data: {
    loading: true,
    error: '',
    moods: MOODS,
    today: '',
    todayText: '',
    // 编辑器：默认今天；点以前某篇的「改一改」会换成那天
    day: '',
    dayText: '',
    isToday: true,
    mood: null,
    heroTone: 'tone-lilac',
    text: '',
    highlights: [],
    saveText: '',
    months: [],
    cal: null,
    streak: 0,
    hasMore: false,
    loadingMore: false,
    reflection: true,
    reflectionTime: '21:30',
    agentName: ''
  },

  onLoad(options) {
    const today = dayStr(new Date())
    this.entries = {}
    this.wantDay = options && options.day
    const u = getApp().globalData.user || {}
    this.setData(Object.assign({
      today,
      todayText: dayText(today),
      day: today,
      dayText: dayText(today),
      reflection: u.reflection !== false,
      reflectionTime: u.reflection_time || '21:30'
    }, identity()))
    this.load()
  },

  onHide() {
    this.flush()
  },

  onUnload() {
    this.flush()
  },

  onPullDownRefresh() {
    this.flush()
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return api.get('/api/journal', { limit: 40 }).then((res) => {
      const items = res.items || []
      if (res.today) items.unshift(res.today)
      // 「今天」以服务端（按账号时区）为准：今天还没写时也要校正，否则手机时区不同会写到别的日期
      const serverToday = res.today_day || (res.today && res.today.day)
      if (serverToday && serverToday !== this.data.today) {
        this.setData({ today: serverToday, todayText: dayText(serverToday) })
        if (this.data.isToday) this.setData({ day: serverToday, dayText: dayText(serverToday) })
      }
      this.entries = {}
      items.forEach((e) => { if (e && e.day && !this.entries[e.day]) this.entries[e.day] = e })
      this.oldest = items.length ? items[items.length - 1].day : ''
      this.setData({ loading: false, error: '', hasMore: !!res.has_more })
      this.refreshLists()
      const want = this.wantDay && this.entries[this.wantDay] ? this.wantDay : this.data.today
      this.wantDay = null
      this.openEditor(want)
      navtint.tint(this, this.data.heroTone)
    }).catch((err) => {
      if (Object.keys(this.entries).length) {
        wx.showToast({ title: (err && err.message) || '网络不太好', icon: 'none' })
        return
      }
      this.setData({ loading: false, error: (err && err.message) || '网络不太好，请稍后再试' })
    })
  },

  // 以前的日记（今天那篇在编辑器里，不重复）按月分组；日历和连续天数
  refreshLists() {
    const today = this.data.today
    const days = Object.keys(this.entries).sort().reverse()
    const months = []
    days.filter((d) => d !== today).forEach((d) => {
      const key = d.slice(0, 7)
      let g = months[months.length - 1]
      if (!g || g.key !== key) {
        const [y, m] = key.split('-').map(Number)
        g = { key, label: (y === parseDay(today).getFullYear() ? '' : y + ' 年 ') + m + ' 月', items: [] }
        months.push(g)
      }
      const old = this.openDays && this.openDays[d]
      const e = decorateEntry(this.entries[d], today)
      e.open = !!old
      g.items.push(e)
    })
    this.setData({ months, cal: calendar(this.entries, today), streak: streakOf(this.entries, today) })
  },

  openEditor(day) {
    const e = this.entries[day]
    const m = e ? moodOf(e.mood) : null
    this.dirty = false
    this.setData({
      day,
      dayText: dayText(day),
      isToday: day === this.data.today,
      mood: m ? m.v : null,
      text: (e && e.text) || '',
      highlights: (e && e.highlights) || [],
      saveText: e ? (e.source === 'chat' ? '从聊天里记的' : '') : '',
      heroTone: day === this.data.today && m ? m.tone : this.data.heroTone
    })
  },

  onMood(e) {
    const v = Number(e.currentTarget.dataset.v)
    const mood = this.data.mood === v ? null : v
    const m = moodOf(mood)
    this.setData({ mood })
    if (this.data.isToday && m) {
      this.setData({ heroTone: m.tone })
      navtint.tint(this, m.tone)
    }
    this.save()
  },

  onInput(e) {
    this.dirty = true
    this.setData({ text: e.detail.value })
  },

  onBlur() {
    this.flush()
  },

  flush() {
    if (this.dirty) this.save()
  },

  save() {
    const day = this.data.day
    const body = { mood: this.data.mood, text: this.data.text }
    if (!this.entries[day] && !body.mood && !String(body.text || '').trim()) return Promise.resolve()
    this.dirty = false
    this.setData({ saveText: '保存中…' })
    return api.put('/api/journal/' + day, body).then((entry) => {
      this.entries[day] = entry
      if (day === this.data.day) this.setData({ saveText: '已保存', highlights: entry.highlights || [] })
      this.refreshLists()
    }).catch((err) => {
      this.dirty = true
      if (day === this.data.day) this.setData({ saveText: '没保存上' })
      wx.showToast({ title: (err && err.message) || '没保存上，稍后再试', icon: 'none' })
    })
  },

  onBackToday() {
    this.flush()
    this.openEditor(this.data.today)
  },

  onEntry(e) {
    const day = e.currentTarget.dataset.day
    this.openDays = this.openDays || {}
    this.openDays[day] = !this.openDays[day]
    const months = this.data.months
    for (let gi = 0; gi < months.length; gi++) {
      const ii = months[gi].items.findIndex((x) => x.day === day)
      if (ii >= 0) {
        this.setData({ ['months[' + gi + '].items[' + ii + '].open']: this.openDays[day] })
        return
      }
    }
  },

  onEditPast(e) {
    const day = e.currentTarget.dataset.day
    if (!day) return
    this.flush()
    this.openEditor(day)
    wx.pageScrollTo({ scrollTop: 0, duration: 260 })
  },

  onCalDay(e) {
    const day = e.currentTarget.dataset.day
    if (!day || day > this.data.today) return
    const oldest = dayStr(addDays(parseDay(this.data.today), -EDIT_DAYS))
    if (day >= oldest || this.entries[day]) {
      this.flush()
      if (day >= oldest) {
        this.openEditor(day)
        wx.pageScrollTo({ scrollTop: 0, duration: 260 })
      } else {
        this.onEntry({ currentTarget: { dataset: { day } } })
      }
    }
  },

  onEntryLong(e) {
    const day = e.currentTarget.dataset.day
    if (!day) return
    wx.showActionSheet({
      itemList: ['删除这天的日记'],
      itemColor: '#C2412D',
      success: (r) => {
        if (r.tapIndex !== 0) return
        wx.showModal({
          title: '删除' + dayText(day) + '的日记？',
          content: '删了就找不回来了',
          confirmText: '删除',
          confirmColor: '#C2412D',
          success: (m) => {
            if (!m.confirm) return
            api.del('/api/journal/' + day).then(() => {
              delete this.entries[day]
              this.refreshLists()
              if (this.data.day === day) this.openEditor(day)
            }).catch((err) => wx.showToast({ title: (err && err.message) || '没删掉', icon: 'none' }))
          }
        })
      }
    })
  },

  onMore() {
    if (this.data.loadingMore || !this.data.hasMore || !this.oldest) return
    this.setData({ loadingMore: true })
    api.get('/api/journal', { before: this.oldest, limit: 40 }).then((res) => {
      const items = res.items || []
      items.forEach((e) => { if (e && e.day && !this.entries[e.day]) this.entries[e.day] = e })
      if (items.length) this.oldest = items[items.length - 1].day
      this.setData({ loadingMore: false, hasMore: !!res.has_more && items.length > 0 })
      this.refreshLists()
    }).catch((err) => {
      this.setData({ loadingMore: false })
      wx.showToast({ title: (err && err.message) || '网络不太好', icon: 'none' })
    })
  },

  onRetry() {
    this.setData({ loading: true, error: '' })
    this.load()
  },

  // 晚间复盘：开关和时间
  patchMe(body, rollback) {
    api.patch('/api/me', body).then((res) => {
      const u = (res && res.user) || res
      if (u && u.id) getApp().setUser(u)
    }).catch((err) => {
      this.setData(rollback)
      wx.showToast({ title: (err && err.message) || '没改成', icon: 'none' })
    })
  },

  onReflection(e) {
    const on = !!e.detail.value
    this.setData({ reflection: on })
    this.patchMe({ reflection: on }, { reflection: !on })
  },

  onReflectionTime(e) {
    const t = e.detail.value
    const old = this.data.reflectionTime
    if (!t || t === old) return
    this.setData({ reflectionTime: t })
    this.patchMe({ reflection_time: t }, { reflectionTime: old })
  }
})
