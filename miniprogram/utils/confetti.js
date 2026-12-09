// 记事柴完成时撒的一小把彩屑：生成每片的方向、旋转、颜色、延迟（px），页面用 style 里的 CSS 变量喂给动画
const COLORS = ['cf-amber', 'cf-coral', 'cf-sky', 'cf-sage', 'cf-lilac', 'cf-accent']

function burst(n) {
  const pieces = []
  const count = n || 14
  for (let i = 0; i < count; i++) {
    const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.5
    const dist = 46 + Math.random() * 40
    pieces.push({
      key: i,
      cls: COLORS[i % COLORS.length] + (i % 3 === 0 ? ' cf-round' : ''),
      style: '--dx:' + Math.round(Math.cos(angle) * dist) + 'px;--dy:' + Math.round(Math.sin(angle) * dist - 18) + 'px;' +
        '--rot:' + Math.round(Math.random() * 360) + 'deg;animation-delay:' + Math.round(Math.random() * 80) + 'ms'
    })
  }
  return pieces
}

module.exports = { burst }
