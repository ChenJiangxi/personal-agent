// 顶部有功能色色块（.sky-tone）的页面：系统导航栏的颜色跟着色块走，交界处不出现硬线。
//
// 色块是从功能浅色竖向渐变到纸色。导航栏取「此刻贴着导航栏底边的那一行」的颜色：
// 停在顶上时就是功能浅色，和色块顶端连成一片；往下滑就跟着变浅，滑过色块后变回纸色。
// 下拉回弹时露出的顶部底色也换成同一个颜色，不会在中间闪出一条纸色。
//
// 用法：色块显示出来以后调 tint(this, 'tone-mint')（色调会变的页面，变了再调一次）；
// onPageScroll(e) 里调 scroll(this, e.scrollTop)。色块不在了（如重新加载）调 tint(this, null)。

const PAPER = '#F4F1EA'
// 和 app.wxss 里各功能色的 --xxx-soft 保持一致
const SOFT = {
  persimmon: '#FCE9DF', amber: '#FCF0D9', coral: '#FCE6E0', sky: '#E3EDFC', sage: '#E1F1E7',
  mint: '#DCF2EF', lilac: '#E8E9FB', berry: '#F8E4EC'
}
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

function tint(page, tone) {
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
  if (!page.__navTone) return
  const fade = page.__navFade || DEFAULT_FADE
  const step = Math.round(Math.max(0, Math.min(1, (top - (page.__navOffset || 0)) / fade)) * STEPS)
  if (step === page.__navStep && !force) return
  page.__navStep = step
  apply(page, mix(page.__navTone, PAPER, step / STEPS))
}

module.exports = { tint, scroll, PAPER }
