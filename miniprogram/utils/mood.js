// 心情（第十二批：日记、回顾）：1 很差 … 5 很好。颜色用功能色，脸在 app.wxss 的 .mood-face
const MOODS = [
  { v: 1, label: '很差', tone: 'tone-sky' },
  { v: 2, label: '不太好', tone: 'tone-lilac' },
  { v: 3, label: '一般', tone: 'tone-amber' },
  { v: 4, label: '不错', tone: 'tone-sage' },
  { v: 5, label: '很好', tone: 'tone-persimmon' }
]

function moodOf(v) {
  const n = Math.round(Number(v))
  return n >= 1 && n <= 5 ? MOODS[n - 1] : null
}

module.exports = { MOODS, moodOf }
