// 第四版起页头不再铺功能色（.sky-tone 是透明的），导航栏一律纸色：tint() 只把导航栏设回纸色。
// 下面按色块调导航栏颜色的逻辑先留着（SOFT 全是纸色），以后哪个页面要铺颜色，把它的颜色加回 SOFT 即可。
//
// 原说明：顶部有功能色色块（.sky-tone）的页面：系统导航栏的颜色跟着色块走，交界处不出现硬线。
//
// 色块是从功能浅色竖向渐变到纸色。导航栏取「此刻贴着导航栏底边的那一行」的颜色：
// 停在顶上时就是功能浅色，和色块顶端连成一片；往下滑就跟着变浅，滑过色块后变回纸色。
// 下拉回弹时露出的顶部底色也换成同一个颜色，不会在中间闪出一条纸色。
//
// 用法：色块显示出来以后调 tint(this, 'tone-mint')（色调会变的页面，变了再调一次）；
// onPageScroll(e) 里调 scroll(this, e.scrollTop)。色块不在了（如重新加载）调 tint(this, null)。

const PAPER = '#F5F4F1'
// 和 app.wxss 里各功能色的 --xxx-soft 保持一致
const SOFT = {}
// 大标题页：页头的大标题就是导航栏标题时，停在顶上导航栏不写字（同一个词不出现两遍），滑过页头再写上（系统设置的做法）。
// 只列标题固定的页；标题跟着内容变的页（人、目标、专属页面……）不在这里
const LARGE = {
  'pages/saved/index': '收藏', 'pages/memory/index': '它了解的你', 'pages/intents/index': '约定',
  'pages/skills/index': '技能', 'pages/mail/index': '邮箱', 'pages/journal/index': '日记'
}
const TITLE_AFTER = 64 // 滑过这么多（px），大标题差不多出去了
const STEPS = 12 // 颜色分 12 档变，不在每次滚动都调系统接口
const DEFAULT_FADE = 260 // 量不到色块高度时，按这么高算（px）

function rgb(hex) {
  const n = parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

function mix(a, b, t) {
  const x = rgb(a)
  const y = rgb(b)
  return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, '0')).join('')
}

function apply(page, color) {
  if (page.__navColor === color) return
  page.__navColor = color
  try {
    wx.setNavigationBarColor({ frontColor: '#000000', backgroundColor: color, animation: { duration: 0 } })
  } catch (e) { /* 老版本基础库没有这个接口就算了 */ }
}

function setBounce(top) {
  try {
    if (wx.setBackgroundColor) wx.setBackgroundColor({ backgroundColorTop: top, backgroundColor: PAPER })
  } catch (e) { /* 同上 */ }
}

function measure(page) {
  const q = page.createSelectorQuery ? page.createSelectorQuery() : (wx.createSelectorQuery && wx.createSelectorQuery())
  if (!q) return
  try {
    q.select('.sky-tone').boundingClientRect((r) => {
      if (r && r.height > 40) {
        page.__navFade = r.height
        page.__navOffset = r.top + (page.__navScroll || 0) // 色块离页面顶端多远（正常是 0）
        scroll(page, page.__navScroll || 0, true)
      }
    }).exec()
  } catch (e) { /* 量不到就用默认高度 */ }
}

function setTitle(page, show) {
  const title = LARGE[page.route] || page.__largeTitle
  if (!title) return
  const want = show ? title : ''
  if (page.__navTitle === want) return
  page.__navTitle = want
  try { wx.setNavigationBarTitle({ title: want }) } catch (e) { /* 拿不到就保持原标题 */ }
}

// 标题跟着内容变的大标题页（人、专属页面、做过的事）：拿到标题后调这个，代替 wx.setNavigationBarTitle
function title(page, text) {
  page.__largeTitle = text || ''
  page.__navTitle = undefined
  setTitle(page, (page.__navScroll || 0) > TITLE_AFTER)
}

function tint(page, tone) {
  setTitle(page, (page.__navScroll || 0) > TITLE_AFTER)
  const key = String(tone || '').replace(/^tone-/, '')
  page.__navTone = SOFT[key] || null
  page.__navStep = -1
  if (!page.__navTone) {
    apply(page, PAPER)
    setBounce(PAPER)
    return
  }
  setBounce(page.__navTone)
  scroll(page, page.__navScroll || 0, true)
  // 等这次 setData 画完再量色块高度
  if (wx.nextTick) wx.nextTick(() => measure(page))
  else setTimeout(() => measure(page), 0)
}

function scroll(page, top, force) {
  page.__navScroll = top
  if (page.__navTitle !== undefined) setTitle(page, top > TITLE_AFTER)
  if (!page.__navTone) return
  const fade = page.__navFade || DEFAULT_FADE
  const step = Math.round(Math.max(0, Math.min(1, (top - (page.__navOffset || 0)) / fade)) * STEPS)
  if (step === page.__navStep && !force) return
  page.__navStep = step
  apply(page, mix(page.__navTone, PAPER, step / STEPS))
}

module.exports = { tint, scroll, title, PAPER }
