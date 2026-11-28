// 生日表单用：公历和农历的月、日写法。只管显示和拼成 MM-DD，换算公历由服务端做。

const LUNAR_MONTHS = ['正月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '冬月', '腊月']
const DIGITS = ['', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十']

function lunarDay(d) {
  if (d <= 10) return '初' + DIGITS[d]
  if (d < 20) return '十' + DIGITS[d - 10]
  if (d === 20) return '二十'
  if (d < 30) return '廿' + DIGITS[d - 20]
  return '三十'
}

function range(n, fn) {
  const out = []
  for (let i = 1; i <= n; i++) out.push(fn(i))
  return out
}

// 下拉选项：lunar=true 时 12 个农历月、30 天；否则 12 个月、31 天
function monthNames(lunar) {
  return lunar ? LUNAR_MONTHS.slice() : range(12, (m) => m + '月')
}

function dayNames(lunar) {
  return lunar ? range(30, lunarDay) : range(31, (d) => d + '日')
}

function pad(n) {
  return n < 10 ? '0' + n : '' + n
}

// 选中的下标 → 接口要的 date：MM-DD，或者带年份 YYYY-MM-DD
function toDate(monthIndex, dayIndex, year) {
  const md = pad(monthIndex + 1) + '-' + pad(dayIndex + 1)
  const y = String(year || '').trim()
  return /^\d{4}$/.test(y) ? y + '-' + md : md
}

module.exports = { monthNames, dayNames, lunarDay, toDate }
