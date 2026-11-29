// 第三版视觉：功能 → 颜色、软陶图标；天色；名字 → 头像颜色。规则见 docs/DESIGN.md「第三版视觉」。

const FEATURES = {
  saved: { tone: 'amber', clay: 'saved', label: '收藏' },
  people: { tone: 'coral', clay: 'people', label: '人' },
  docs: { tone: 'sky', clay: 'docs', label: '文档' },
  goals: { tone: 'sage', clay: 'goals', label: '目标' },
  money: { tone: 'mint', clay: 'money', label: '钱' },
  family: { tone: 'lilac', clay: 'family', label: '家庭' },
  remind: { tone: 'persimmon', clay: 'calendar', label: '提醒' },
  calendar: { tone: 'persimmon', clay: 'calendar', label: '日历' },
  mail: { tone: 'sky', clay: 'mail', label: '邮箱' },
  lists: { tone: 'berry', clay: 'lists', label: '清单' },
  habits: { tone: 'sage', clay: 'habits', label: '习惯' },
  memory: { tone: 'berry', clay: 'memory', label: '它了解的你' },
  spaces: { tone: 'persimmon', clay: 'spaces', label: '专属页面' },
  // 第十一批：它会做的事、自动化
  code: { tone: 'lilac', clay: 'code', label: '算一算' },
  web: { tone: 'sky', clay: 'web', label: '查资料' },
  auto: { tone: 'amber', clay: 'auto', label: '自动化' },
  core: { tone: 'persimmon', clay: 'calendar', label: '基础' }
}

// 专属页面的 icon → 颜色
const SPACE_TONES = {
  home: 'amber', travel: 'sky', school: 'lilac', heart: 'coral', money: 'mint',
  list: 'berry', star: 'persimmon', work: 'sky', health: 'sage'
}

const NAME_TONES = ['coral', 'amber', 'sage', 'sky', 'lilac', 'mint', 'berry']

function feature(key) {
  const f = FEATURES[key] || FEATURES.spaces
  return { tone: 'tone-' + f.tone, clay: '/assets/clay/' + f.clay + '.png', label: f.label }
}

function spaceTone(icon) {
  return 'tone-' + (SPACE_TONES[icon] || 'persimmon')
}

// 名字 → 固定的一种颜色（同一个人每次一样）
function nameTone(name) {
  let h = 0
  const s = String(name || '')
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0
  return 'tone-' + NAME_TONES[h % NAME_TONES.length]
}

// 天色和问候：按本地小时
function skyOf(date) {
  const h = (date || new Date()).getHours()
  if (h >= 5 && h < 11) return { sky: 'sky-dawn', hello: '早上好' }
  if (h >= 11 && h < 17) return { sky: 'sky-day', hello: h < 13 ? '中午好' : '下午好' }
  if (h >= 17 && h < 21) return { sky: 'sky-dusk', hello: '晚上好' }
  return { sky: 'sky-night', hello: h >= 21 ? '夜深了' : '还没睡呀' }
}

module.exports = { FEATURES, feature, spaceTone, nameTone, skyOf }
