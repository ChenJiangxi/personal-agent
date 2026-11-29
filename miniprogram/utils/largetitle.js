// 大标题页（第四版：功能、我的）：自定义导航，大标题从胶囊按钮下面开始；
// 往下滑过大标题后，顶上淡入一条纸色顶栏，写小一号的标题（和系统设置一样）。
//
// 用法：data 里放 lt: largetitle.metrics()（onLoad 时再 setData 一次真实尺寸），
// onPageScroll(e) { largetitle.scroll(this, e.scrollTop) }；
// wxml 顶部放 .lt-bar（见 pages/library/index.wxml），大标题区 style="padding-top: {{lt.top}}px"。

const SHOW_AFTER = 56 // 大标题差不多滚出去了（px）

function metrics() {
  let m = null
  try { m = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null } catch (e) { /* 用默认值 */ }
  if (!m || !m.bottom) m = { top: 48, bottom: 80, height: 32 }
  return { top: m.bottom + 12, barHeight: m.bottom + 8, titleTop: m.top, titleHeight: m.height, on: false }
}

function scroll(page, top) {
  const on = top > SHOW_AFTER
  if (on !== page.data.lt.on) page.setData({ 'lt.on': on })
}

module.exports = { metrics, scroll }
