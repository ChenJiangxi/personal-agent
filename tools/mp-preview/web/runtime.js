/*
 * 浏览器里的极简小程序运行层：原样加载 app.json / WXML / WXSS / JS，用来在本地看界面。
 * 只实现了本项目用到的那部分：wx:if/elif/else、wx:for、{{ }} 表达式、rpx、常用组件和 wx.* 接口。
 * 和微信真实渲染的差别：原生控件外观、字体渲染、安全区按 iPhone 14 估算。
 */
(function () {
  const BASE = location.pathname.replace(/[^/]*$/, '')
  const MP = BASE + 'mp/'
  const frame = document.getElementById('pageframe')
  const sources = {}
  const modules = {}
  let appJson = null
  let appInstance = null
  let appCss = ''
  let fontCss = '' // wx.loadFontFace 载入的字体，每次渲染页面时放在样式最前面
  let pendingPageDef = null
  const pageStack = []
  const tabPages = {}
  const badges = {}
  const SAFE_BOTTOM = 34
  const KB_HEIGHT = 336
  const kbListeners = []
  let kbOpen = false
  let emptyMessages = false
  let suppressFocus = false

  // ---------- 工具 ----------
  const fetchText = (p) => fetch(MP + p).then((r) => (r.ok ? r.text() : ''))
  const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)))
  const dirname = (p) => { const i = p.lastIndexOf('/'); return i < 0 ? '' : p.slice(0, i) }
  function resolvePath(from, rel, ext) {
    const parts = rel.startsWith('/') ? [] : dirname(from).split('/').filter(Boolean)
    rel.replace(/^\//, '').split('/').forEach((seg) => {
      if (seg === '..') parts.pop()
      else if (seg !== '.' && seg) parts.push(seg)
    })
    let p = parts.join('/')
    if (ext && !p.endsWith(ext)) p += ext
    return p
  }
  const isTabRoute = (route) => ((appJson.tabBar && appJson.tabBar.list) || []).some((t) => t.pagePath === route)

  // ---------- 模块 ----------
  function requireModule(path) {
    if (modules[path]) return modules[path].exports
    const src = sources[path]
    if (src === undefined) throw new Error('模块不存在 ' + path)
    const module = { exports: {} }
    modules[path] = module
    const fn = new Function('module', 'exports', 'require', 'wx', 'getApp', 'App', 'Page', 'Component', 'getCurrentPages',
      src + '\n//# sourceURL=' + path)
    fn(module, module.exports, (rel) => requireModule(resolvePath(path, rel, '.js')), wx, getApp, App, Page, Component, getCurrentPages)
    return module.exports
  }
  function App(def) {
    appInstance = {}
    Object.keys(def).forEach((k) => { appInstance[k] = typeof def[k] === 'function' ? def[k].bind(appInstance) : clone(def[k]) })
  }
  function Page(def) { pendingPageDef = def }
  // 自定义组件只支持自定义 tabBar（custom-tab-bar）：data、methods、lifetimes.attached
  function Component(def) { pendingPageDef = def }
  const customTab = () => !!(appJson.tabBar && appJson.tabBar.custom)
  let tabBarProto = null
  async function loadTabBarProto() {
    if (tabBarProto) return tabBarProto
    const route = 'custom-tab-bar/index'
    const [wxml, wxss] = await Promise.all([fetchText(route + '.wxml'), fetchText(route + '.wxss')])
    const path = route + '.js'
    if (sources[path] === undefined) sources[path] = await fetchText(path)
    pendingPageDef = null
    delete modules[path]
    requireModule(path)
    tabBarProto = { def: pendingPageDef || {}, tpl: parseWxml(wxml), css: convertCss(wxss, route) }
    pendingPageDef = null
    return tabBarProto
  }
  function makeTabBar(page) {
    const { def, tpl, css } = tabBarProto
    const bar = { __tpl: tpl, __css: css }
    Object.keys(def.methods || {}).forEach((k) => { bar[k] = def.methods[k].bind(bar) })
    bar.data = clone(def.data || {}) || {}
    bar.setData = (obj) => {
      Object.keys(obj || {}).forEach((k) => setPath(bar.data, k, clone(obj[k])))
      if (currentPage() === page) paint(page)
    }
    if (def.lifetimes && def.lifetimes.attached) def.lifetimes.attached.call(bar)
    return bar
  }
  function getApp() { return appInstance }
  function getCurrentPages() { return pageStack.slice() }

  // ---------- WXSS ----------
  const rpx = (css) => css.replace(/(-?\d*\.?\d+)rpx/g, (_, n) => (parseFloat(n) * 0.5) + 'px')
  function convertCss(css, route) {
    const safe = route && isTabRoute(route) && !customTab() ? '0px' : SAFE_BOTTOM + 'px'
    css = rpx(css).replace(/(?:env|constant)\(\s*safe-area-inset-bottom\s*\)/g, safe)
      .replace(/(?:env|constant)\(\s*safe-area-inset-top\s*\)/g, '0px')
    return css.replace(/([^{}]+)\{/g, (m, sel) => {
      if (sel.trim().startsWith('@') || /^\s*(from|to|\d+%)/.test(sel)) return m
      return sel.split(',').map((s) => s
        .replace(/(^|[\s>+~(])page(?=$|[\s.:#[>+~)])/g, '$1body')
        .replace(/(^|[\s>+~(])(view|text|button|scroll-view|picker|image|navigator)(?=$|[\s.:#[>+~)])/g, '$1wx-$2')
      ).join(',') + '{'
    })
  }
  const BASE_CSS = `
    body { margin: 0; font-family: -apple-system, "PingFang SC", "Helvetica Neue", sans-serif; font-size: 16px; line-height: 1.4;
      -webkit-font-smoothing: antialiased; -webkit-tap-highlight-color: transparent; }
    wx-view, wx-scroll-view, wx-picker, wx-navigator { display: block; }
    wx-text { display: inline; white-space: pre-wrap; }
    wx-image { display: inline-block; width: 320px; height: 240px; overflow: hidden; }
    wx-image > img { width: 100%; height: 100%; object-fit: contain; display: block; }
    wx-scroll-view[scroll-y] { overflow-y: auto; } wx-scroll-view[scroll-x] { overflow-x: auto; white-space: nowrap; }
    wx-button { display: block; position: relative; box-sizing: border-box; margin: 0 auto; padding: 12px 24px; width: 184px;
      font-size: 17px; font-weight: 700; text-align: center; line-height: 1.4; border-radius: 8px; background: #f2f2f2; color: #000; cursor: pointer; }
    wx-button[disabled] { opacity: .6; cursor: default; }
    textarea, input { font: inherit; color: inherit; border: 0; outline: 0; background: transparent; resize: none; padding: 0; margin: 0;
      width: 100%; box-sizing: border-box; display: block; overflow: hidden; }
    wx-switch { display: inline-block; width: 52px; height: 32px; border-radius: 16px; background: #e5e5e5; position: relative;
      transition: background .2s; cursor: pointer; vertical-align: middle; }
    wx-switch::after { content: ""; position: absolute; top: 2px; left: 2px; width: 28px; height: 28px; border-radius: 50%;
      background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.2); transition: transform .2s; }
    wx-switch.on { background: var(--switch-on, #1F1C18); } wx-switch.on::after { transform: translateX(20px); }
    ::-webkit-scrollbar { display: none; }
  `

  // ---------- WXML ----------
  function parseWxml(src) {
    src = src.replace(/<!--[\s\S]*?-->/g, '')
      .replace(/<([a-z][a-z-]*)((?:[^<>"']|"[^"]*"|'[^']*')*?)\/>/g, (m, tag, attrs) => `<${tag}${attrs}></${tag}>`)
      .replace(/<(\/?)([a-z][a-z-]*)/g, (m, slash, tag) => `<${slash}wxml-${tag}`)
    const tpl = document.createElement('template')
    tpl.innerHTML = src
    return tpl.content
  }
  const exprCache = {}
  function evalExpr(expr, scope) {
    let fn = exprCache[expr]
    if (!fn) {
      try { fn = exprCache[expr] = new Function('__s', 'with(__s){return (' + expr + ')}') } catch (e) { return undefined }
    }
    const proxy = new Proxy(scope, {
      has: () => true,
      get: (t, k) => (k === Symbol.unscopables ? undefined : (k in t ? t[k] : globalThis[k]))
    })
    try { return fn(proxy) } catch (e) { return undefined }
  }
  function interp(str, scope) {
    if (str == null) return str
    const whole = str.match(/^\s*\{\{((?:(?!\}\})[\s\S])+)\}\}\s*$/)
    if (whole) return evalExpr(whole[1], scope)
    return str.replace(/\{\{([\s\S]+?)\}\}/g, (_, e) => { const v = evalExpr(e, scope); return v == null ? '' : String(v) })
  }
  const truthyAttr = (v) => v === true || v === '' || v === 'true'

  function renderChildren(nodes, scope, parent, ctx) {
    let chain = null // null：不在条件链里；true：链里已有分支命中；false：还没命中
    for (const node of nodes) {
      if (node.nodeType === 3) {
        let t = node.textContent
        if (!t.trim()) continue
        t = t.replace(/^\s*\n\s*/, '').replace(/\s*\n\s*$/, '')
        parent.appendChild(ctx.doc.createTextNode(String(interp(t, scope) ?? '')))
        continue
      }
      if (node.nodeType !== 1) continue
      const a = (n) => node.getAttribute(n)
      // 和微信一样：wx:for 和 wx:if 写在同一个元素上时先循环，wx:if 对每一项单独判断
      if (node.hasAttribute('wx:for') && node.hasAttribute('wx:if')) {
        chain = null
        const list = interp(a('wx:for'), scope) || []
        const item = a('wx:for-item') || 'item'
        const index = a('wx:for-index') || 'index'
        const arr = Array.isArray(list) ? list : typeof list === 'number' ? Array.from({ length: list }, (_, i) => i) : Object.values(list)
        arr.forEach((v, i) => {
          const sc = Object.assign({}, scope, { [item]: v, [index]: i })
          if (interp(a('wx:if'), sc)) renderElement(node, sc, parent, ctx)
        })
        continue
      }
      if (node.hasAttribute('wx:if')) {
        chain = !!interp(a('wx:if'), scope)
        if (!chain) continue
      } else if (node.hasAttribute('wx:elif')) {
        if (chain !== false) continue
        chain = !!interp(a('wx:elif'), scope)
        if (!chain) continue
      } else if (node.hasAttribute('wx:else')) {
        const skip = chain !== false
        chain = null
        if (skip) continue
      } else {
        chain = null
      }
      if (node.hasAttribute('wx:for')) {
        const list = interp(a('wx:for'), scope) || []
        const item = a('wx:for-item') || 'item'
        const index = a('wx:for-index') || 'index'
        const arr = Array.isArray(list) ? list : typeof list === 'number' ? Array.from({ length: list }, (_, i) => i) : Object.values(list)
        arr.forEach((v, i) => renderElement(node, Object.assign({}, scope, { [item]: v, [index]: i }), parent, ctx))
        continue
      }
      renderElement(node, scope, parent, ctx)
    }
  }

  function renderElement(node, scope, parent, ctx) {
    const doc = ctx.doc
    const tag = node.tagName.toLowerCase().replace(/^wxml-/, '')
    if (tag === 'block') { renderChildren(node.childNodes, scope, parent, ctx); return }
    const native = tag === 'textarea' || tag === 'input'
    const el = doc.createElement(native ? tag : 'wx-' + tag)
    const dataset = {}
    const attrs = {}
    const events = []
    for (const attr of Array.from(node.attributes)) {
      const name = attr.name
      if (name.startsWith('wx:')) continue
      const m = name.match(/^(bind|catch):?(.+)$/)
      if (m) { events.push({ type: m[2], handler: attr.value, catch: m[1] === 'catch' }); continue }
      const val = interp(attr.value, scope)
      attrs[name] = val
      if (name.startsWith('data-')) dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = val
      else if (name === 'hidden') { if (truthyAttr(val)) el.style.display = 'none' }
      else if (name === 'style') el.setAttribute('style', rpx(String(val || '')) + (el.style.display === 'none' ? ';display:none' : ''))
      else if (name === 'value' && native) el.value = val == null ? '' : String(val)
      else if (name === 'src' && tag === 'image') { /* 下面处理 */ }
      else if (val === false || val == null) { /* 布尔假值不输出 */ }
      else el.setAttribute(name, val === true ? '' : String(val))
    }
    el.__dataset = dataset
    el.__attrs = attrs
    // 自定义组件 <shiba key size>（记事柴表情）：预览里直接画成一张图，其他自定义组件不支持
    if (tag === 'shiba') {
      const px = { s: 80, m: 120, l: 160 }[attrs.size || 'm'] || 120
      const img = doc.createElement('img')
      img.src = '/static/stickers/' + (attrs.key || 'okay') + '.png'
      img.style.cssText = 'display:block;width:' + px + 'px;height:' + px + 'px;margin:0 auto 8px;border-radius:14px'
      el.appendChild(img)
    }
    if (tag === 'image') {
      const img = doc.createElement('img')
      const src = String(attrs.src || '')
      // 服务端的图（表情包、功能介绍）：去掉域名，从预览服务取
      img.src = /^https?:\/\/[^/]+\/static\//.test(src) ? BASE + src.replace(/^https?:\/\/[^/]+\//, '')
        : (/^(https?:|data:)/.test(src) ? src : MP + resolvePath(ctx.page.route, src))
      if (attrs.mode === 'aspectFill') img.style.objectFit = 'cover'
      if (attrs.mode === 'widthFix') { el.style.height = 'auto'; img.style.height = 'auto' } // 和微信一样：宽度固定，高度按图片比例
      img.alt = attrs['aria-label'] || ''
      el.appendChild(img)
    }
    if (tag === 'textarea') {
      el.rows = 1
      const fit = () => { el.style.height = 'auto'; el.style.height = el.scrollHeight + 'px' }
      el.addEventListener('input', fit)
      ctx.after.push(fit)
    }
    if (attrs['hover-class'] && attrs['hover-class'] !== 'none') {
      const cls = String(attrs['hover-class'])
      el.addEventListener('pointerdown', () => { if (!el.hasAttribute('disabled')) el.classList.add(cls) })
      const off = () => setTimeout(() => el.classList.remove(cls), 70)
      el.addEventListener('pointerup', off); el.addEventListener('pointerleave', off)
    }
    if (tag === 'picker') attachPicker(el, attrs, events, ctx.page)
    if (tag === 'switch') attachSwitch(el, attrs, events, ctx.page)
    if (tag === 'button' && attrs['open-type'] === 'share') {
      el.addEventListener('click', () => {
        const fn = ctx.page.onShareAppMessage
        const res = typeof fn === 'function' ? fn.call(ctx.page, { from: 'button', target: { dataset: el.__dataset } }) : null
        toast('分享：' + ((res && res.title) || '（预览中不发送）'))
      })
    }
    events.forEach((ev) => attachEvent(el, ev, ctx.page))
    if (!native) renderChildren(node.childNodes, scope, el, ctx)
    if (tag === 'scroll-view') ctx.after.push(() => applyScroll(el, attrs, ctx))
    parent.appendChild(el)
  }

  function applyScroll(el, attrs, ctx) {
    const key = ctx.scrollIndex++
    const target = attrs['scroll-into-view'] && ctx.doc.getElementById(attrs['scroll-into-view'])
    if (target) el.scrollTop = target.offsetTop - el.offsetTop - 8
    else if (attrs['scroll-top'] != null && attrs['scroll-top'] !== '') el.scrollTop = Number(attrs['scroll-top']) || 0
    else el.scrollTop = ctx.prevScroll[key] || 0
  }

  function eventObj(el, type, detail) {
    const ds = el.__dataset || {}
    return { type, detail: detail || {}, currentTarget: { id: el.id, dataset: ds }, target: { id: el.id, dataset: ds } }
  }
  function attachEvent(el, ev, page) {
    const fire = (detail, domEvent) => {
      const fn = page[ev.handler]
      if (ev.catch && domEvent) domEvent.stopPropagation()
      if (typeof fn === 'function') fn.call(page, eventObj(el, ev.type, detail))
    }
    if (ev.type === 'tap') el.addEventListener('click', (d) => { if (!el.hasAttribute('disabled')) fire({}, d) })
    else if (ev.type === 'longpress') el.addEventListener('contextmenu', (d) => { d.preventDefault(); fire({}, d) })
    else if (ev.type === 'input') el.addEventListener('input', () => fire({ value: el.value }))
    else if (ev.type === 'confirm') el.addEventListener('keydown', (d) => { if (d.key === 'Enter' && !d.shiftKey) { d.preventDefault(); fire({ value: el.value }) } })
    else if (ev.type === 'focus') el.addEventListener('focus', () => {
      if (suppressFocus) return
      setKeyboard(true, el)
      fire({ value: el.value, height: kbOpen ? KB_HEIGHT : 0 })
    })
    else if (ev.type === 'blur') el.addEventListener('blur', () => {
      if (suppressFocus) return
      fire({ value: el.value })
    })
    else if (ev.type === 'keyboardheightchange') { el.__kbHandler = ev.handler }
    else if (ev.type === 'scrolltoupper') el.addEventListener('scroll', () => { if (el.scrollTop < 40) fire({}) })
    else if (ev.type === 'scroll') el.addEventListener('scroll', () => fire({ scrollTop: el.scrollTop, scrollHeight: el.scrollHeight }))
  }
  function attachSwitch(el, attrs, events, page) {
    const change = events.find((e) => e.type === 'change')
    if (truthyAttr(attrs.checked)) el.classList.add('on')
    if (attrs.color) el.style.setProperty('--switch-on', String(attrs.color))
    el.setAttribute('role', 'switch')
    el.addEventListener('click', () => {
      if (truthyAttr(attrs.disabled)) return
      const on = !el.classList.contains('on')
      el.classList.toggle('on', on)
      if (change && typeof page[change.handler] === 'function') page[change.handler](eventObj(el, 'change', { value: on }))
    })
  }
  function attachPicker(el, attrs, events, page) {
    const change = events.find((e) => e.type === 'change')
    el.addEventListener('click', () => {
      if (truthyAttr(attrs.disabled)) return
      if (attrs.mode === 'time') {
        const times = []
        for (let h = 6; h <= 23; h++) for (const m of ['00', '30']) times.push(String(h).padStart(2, '0') + ':' + m)
        showSheet(times, (i) => {
          if (change && typeof page[change.handler] === 'function') page[change.handler](eventObj(el, 'change', { value: times[i] }))
        })
        return
      }
      const range = attrs.range || []
      const key = attrs['range-key']
      const items = range.map((r) => (key ? r[key] : r))
      showSheet(items.map(String), (i) => {
        if (change && typeof page[change.handler] === 'function') page[change.handler](eventObj(el, 'change', { value: i }))
      })
    })
  }

  // ---------- 页面 ----------
  function setPath(obj, path, value) {
    const keys = []
    path.replace(/\[(\d+)\]|[^.[\]]+/g, (m, idx) => { keys.push(idx !== undefined ? Number(idx) : m) })
    let cur = obj
    for (let i = 0; i < keys.length - 1; i++) {
      if (cur[keys[i]] == null) cur[keys[i]] = typeof keys[i + 1] === 'number' ? [] : {}
      cur = cur[keys[i]]
    }
    cur[keys[keys.length - 1]] = value
  }

  // 只实现 select(...).boundingClientRect(cb).exec()，够量页面上某块的位置和大小
  function selectorQuery() {
    const jobs = []
    const q = {
      in: () => q,
      select: (sel) => ({
        boundingClientRect: (cb) => {
          jobs.push(() => {
            const el = frame.contentDocument && frame.contentDocument.querySelector(sel)
            const r = el ? el.getBoundingClientRect() : null
            const out = r ? { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height } : null
            if (cb) cb(out)
            return out
          })
          return q
        }
      }),
      exec: (cb) => { setTimeout(() => { const res = jobs.map((f) => f()); if (cb) cb(res) }, 0); return q }
    }
    return q
  }

  async function loadPage(route, query) {
    const [wxml, wxss, jsonText] = await Promise.all([fetchText(route + '.wxml'), fetchText(route + '.wxss'), fetchText(route + '.json')])
    pendingPageDef = null
    const path = route + '.js'
    if (sources[path] === undefined) sources[path] = await fetchText(path)
    delete modules[path]
    requireModule(path)
    const def = pendingPageDef || {}
    const page = { route, options: query, __title: null, __scheduled: false, __callbacks: [] }
    Object.keys(def).forEach((k) => {
      if (k === 'data') return
      page[k] = typeof def[k] === 'function' ? def[k].bind(page) : clone(def[k])
    })
    page.data = clone(def.data || {}) || {}
    page.__tpl = parseWxml(wxml)
    page.__css = convertCss(wxss, route)
    page.__json = jsonText ? JSON.parse(jsonText) : {}
    page.createSelectorQuery = () => selectorQuery()
    page.setData = function (obj, cb) {
      Object.keys(obj || {}).forEach((k) => setPath(page.data, k, clone(obj[k])))
      if (cb) page.__callbacks.push(cb)
      if (!page.__scheduled) {
        page.__scheduled = true
        Promise.resolve().then(() => {
          page.__scheduled = false
          if (currentPage() === page) paint(page)
          page.__callbacks.splice(0).forEach((f) => f())
        })
      }
    }
    if (customTab() && isTabRoute(route)) {
      await loadTabBarProto()
      page.__tabBar = makeTabBar(page)
    }
    page.getTabBar = () => page.__tabBar || null
    page.selectComponent = () => null
    return page
  }

  function paint(page) {
    const doc = frame.contentDocument
    if (!doc.__ready) {
      doc.open()
      doc.write('<!doctype html><html><head><meta charset="utf-8"><style id="base"></style><style id="app"></style><style id="page"></style></head><body></body></html>')
      doc.close()
      doc.__ready = true
      // 页面滚到底：调用当前页的 onReachBottom（加载更多）
      let reaching = false
      doc.addEventListener('scroll', () => {
        const el = doc.scrollingElement
        const p = currentPage()
        if (!p || typeof p.onReachBottom !== 'function' || reaching) return
        if (el.scrollTop + el.clientHeight >= el.scrollHeight - 50) {
          reaching = true
          p.onReachBottom()
          setTimeout(() => { reaching = false }, 600)
        }
      })
    }
    doc.getElementById('base').textContent = BASE_CSS
    doc.getElementById('app').textContent = fontCss + convertCss(appCss, page.route)
    doc.getElementById('page').textContent = page.__css
    const prevScroll = Array.from(doc.querySelectorAll('wx-scroll-view')).map((el) => el.scrollTop)
    const focused = doc.activeElement && doc.activeElement.tagName === 'TEXTAREA'
    if (focused) suppressFocus = true
    const ctx = { doc, page, after: [], prevScroll, scrollIndex: 0 }
    const root = doc.createDocumentFragment()
    renderChildren(page.__tpl.childNodes, Object.assign({}, page.data), root, ctx)
    doc.body.replaceChildren(root)
    ctx.after.forEach((f) => f())
    // 自定义 tabBar：画在页面里，浮在内容上（和微信一样）
    let tbCss = doc.getElementById('tbcss')
    if (!tbCss) { tbCss = doc.createElement('style'); tbCss.id = 'tbcss'; doc.head.appendChild(tbCss) }
    tbCss.textContent = page.__tabBar ? page.__tabBar.__css : ''
    if (page.__tabBar) {
      const bctx = { doc, page: page.__tabBar, after: [], prevScroll: [], scrollIndex: 0 }
      const frag = doc.createDocumentFragment()
      renderChildren(page.__tabBar.__tpl.childNodes, Object.assign({}, page.__tabBar.data), frag, bctx)
      doc.body.appendChild(frag)
      bctx.after.forEach((f) => f())
    }
    if (focused) {
      const t = doc.querySelector('textarea')
      if (t) {
        t.focus({ preventScroll: true })
        t.selectionStart = t.selectionEnd = t.value.length
      }
      setTimeout(() => { suppressFocus = false }, 0)
    } else {
      suppressFocus = false
    }
    paintChrome(page)
  }

  function paintChrome(page) {
    const win = Object.assign({}, appJson.window || {}, page.__json || {})
    document.getElementById('phone').classList.toggle('custom-nav', win.navigationStyle === 'custom')
    const bg = page.__navBg || win.navigationBarBackgroundColor || '#ffffff'
    const fg = win.navigationBarTextStyle === 'white' ? '#ffffff' : '#111111'
    for (const id of ['statusbar', 'navbar']) { const n = document.getElementById(id); n.style.background = bg; n.style.color = fg }
    document.getElementById('phone').style.background = win.backgroundColor || bg
    document.getElementById('title').textContent = page.__title != null ? page.__title : (win.navigationBarTitleText || '') // 页面可以把标题设成空
    document.getElementById('back').style.display = pageStack.length > 1 ? 'flex' : 'none'
    renderTabbar(page)
  }

  function renderTabbar(page) {
    const bar = document.getElementById('tabbar')
    const tb = appJson.tabBar || {}
    const list = tb.list || []
    const show = list.some((t) => t.pagePath === page.route) && !customTab()
    bar.style.display = show ? 'flex' : 'none'
    bar.style.background = tb.backgroundColor || '#ffffff'
    bar.style.borderTop = tb.borderStyle === 'white' ? '0.5px solid rgba(0,0,0,.04)' : '0.5px solid rgba(0,0,0,.12)'
    bar.innerHTML = ''
    list.forEach((t, i) => {
      const on = t.pagePath === page.route
      const d = document.createElement('div')
      d.className = 'tab'
      d.style.color = on ? (tb.selectedColor || '#000') : (tb.color || '#888')
      const icon = on ? (t.selectedIconPath || t.iconPath) : t.iconPath
      if (icon) { const img = document.createElement('img'); img.src = MP + icon.replace(/^\//, ''); img.alt = ''; d.appendChild(img) }
      const label = document.createElement('span'); label.textContent = t.text; d.appendChild(label)
      if (badges[i]) { const b = document.createElement('span'); b.className = 'badge'; b.textContent = badges[i]; d.appendChild(b) }
      d.onclick = () => wx.switchTab({ url: '/' + t.pagePath })
      bar.appendChild(d)
    })
  }

  const currentPage = () => pageStack[pageStack.length - 1]
  function parseUrl(url) {
    const [p, q] = url.split('?')
    const query = {}
    ;(q || '').split('&').filter(Boolean).forEach((kv) => {
      const [k, v] = kv.split('=')
      query[decodeURIComponent(k)] = decodeURIComponent(v || '')
    })
    return { route: p.replace(/^\//, ''), query }
  }

  async function openPage(url, mode) {
    const { route, query } = parseUrl(url)
    const prev = currentPage()
    if (prev && prev.onHide && mode !== 'back') prev.onHide()
    if (mode === 'tab' && tabPages[route]) {
      const page = tabPages[route]
      pageStack.length = 0
      pageStack.push(page)
      paint(page)
      if (page.onShow) page.onShow()
      return page
    }
    const page = await loadPage(route, query)
    if (mode === 'tab') { tabPages[route] = page; pageStack.length = 0 }
    if (mode === 'relaunch') pageStack.length = 0
    pageStack.push(page)
    paint(page)
    if (page.onLoad) page.onLoad(query)
    if (page.onShow) page.onShow()
    if (page.onReady) page.onReady()
    return page
  }

  // ---------- 弹层 ----------
  function showSheet(items, onPick, onCancel) {
    const sheet = document.getElementById('sheet')
    const panel = sheet.querySelector('.panel')
    panel.innerHTML = ''
    const close = () => { sheet.style.display = 'none' }
    items.forEach((text, i) => {
      const d = document.createElement('div'); d.className = 'item'; d.textContent = text
      d.onclick = () => { close(); onPick(i) }
      panel.appendChild(d)
    })
    const c = document.createElement('div'); c.className = 'item cancel'; c.textContent = '取消'
    c.onclick = () => { close(); if (onCancel) onCancel() }
    panel.appendChild(c)
    sheet.style.display = 'flex'
  }
  let toastTimer = null
  function toast(title, duration) {
    const t = document.getElementById('toast')
    t.textContent = title || ''
    t.style.display = 'block'
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { t.style.display = 'none' }, duration || 1500)
  }

  // ---------- wx ----------
  const later = (f) => setTimeout(f, 0)
  const wx = {
    canIUse: () => true,
    login: (o) => later(() => o.success && o.success({ code: 'preview' })),
    getStorageSync: (k) => { try { return JSON.parse(localStorage.getItem('wx:' + k)) ?? '' } catch (e) { return '' } },
    setStorageSync: (k, v) => localStorage.setItem('wx:' + k, JSON.stringify(v)),
    removeStorageSync: (k) => localStorage.removeItem('wx:' + k),
    showToast: (o) => toast(o.title, o.duration),
    hideToast: () => { document.getElementById('toast').style.display = 'none' },
    showLoading: (o) => toast((o && o.title) || '加载中', 60000),
    hideLoading: () => { document.getElementById('toast').style.display = 'none' },
    showModal: (o) => {
      if (o.editable) {
        const v = window.prompt(o.title || '', o.content || '')
        later(() => o.success && o.success({ confirm: v !== null, cancel: v === null, content: v || '' }))
        return
      }
      const ok = window.confirm([o.title, o.content].filter(Boolean).join('\n'))
      later(() => o.success && o.success({ confirm: ok, cancel: !ok }))
    },
    showActionSheet: (o) => showSheet(o.itemList || [], (i) => o.success && o.success({ tapIndex: i }),
      () => o.fail && o.fail({ errMsg: 'showActionSheet:fail cancel' })),
    getSetting: (o) => later(() => o.success && o.success({
      authSetting: { 'scope.record': true, 'scope.werun': true },
      subscriptionsSetting: { mainSwitch: true, itemSettings: {} }
    })),
    requestSubscribeMessage: (o) => later(() => {
      const r = {}; (o.tmplIds || []).forEach((id) => { r[id] = 'accept' }); if (o.success) o.success(r)
    }),
    stopPullDownRefresh: () => {},
    startPullDownRefresh: () => {},
    vibrateShort: () => {},
    setClipboardData: (o) => { toast('内容已复制'); if (o.success) later(o.success) },
    setNavigationBarTitle: (o) => { const p = currentPage(); if (p) p.__title = o.title; document.getElementById('title').textContent = o.title },
    setTabBarBadge: (o) => { badges[o.index] = o.text; const p = currentPage(); if (p) renderTabbar(p) },
    removeTabBarBadge: (o) => { delete badges[o.index]; const p = currentPage(); if (p) renderTabbar(p) },
    navigateTo: (o) => openPage(o.url, 'push').then(() => o.success && o.success()),
    redirectTo: (o) => { pageStack.pop(); return openPage(o.url, 'push') },
    switchTab: (o) => openPage(o.url.split('?')[0], 'tab').then(() => o.success && o.success()),
    reLaunch: (o) => openPage(o.url, 'relaunch'),
    navigateBack: () => {
      if (pageStack.length <= 1) return
      const gone = pageStack.pop()
      if (gone.onUnload) gone.onUnload()
      const p = currentPage()
      paint(p)
      if (p.onShow) p.onShow()
    },
    nextTick: (f) => later(f),
    setNavigationBarColor: (o) => {
      const p = currentPage()
      if (p) p.__navBg = o.backgroundColor
      for (const id of ['statusbar', 'navbar']) { const n = document.getElementById(id); if (n) n.style.background = o.backgroundColor }
    },
    setBackgroundColor: () => {},
    createSelectorQuery: () => selectorQuery(),
    hideHomeButton: () => {},
    pageScrollTo: () => {},
    loadFontFace: (o = {}) => {
      fontCss += '@font-face{font-family:"' + o.family + '";src:' + o.source + ';}\n'
      const d = frame.contentDocument
      const el = d && d.getElementById('app')
      if (el) el.textContent = fontCss + el.textContent
      setTimeout(() => o.success && o.success({ status: 'loaded' }), 0)
    },
    authorize: (o) => later(() => o.success && o.success({})),
    // 第十二批：微信运动（假的加密数据，服务端示例接口不解密）
    getWeRunData: (o) => later(() => o.success && o.success({ encryptedData: 'preview-encrypted', iv: 'preview-iv' })),
    openSetting: (o) => later(() => o.success && o.success({ authSetting: { 'scope.record': true } })),
    previewImage: (o) => toast('预览图片（' + ((o.urls || []).length) + ' 张）'),
    chooseMedia: (o) => later(() => o.success && o.success({
      type: 'image',
      tempFiles: [{ tempFilePath: 'preview://通知截图.jpg', size: 182044, fileType: 'image' }]
    })),
    chooseImage: (o) => later(() => o.success && o.success({ tempFilePaths: ['preview://图片.jpg'] })),
    chooseMessageFile: (o) => later(() => o.success && o.success({
      tempFiles: [{ path: 'preview://体检通知.pdf', name: '体检通知.pdf', size: 230412, type: 'file' }]
    })),
    uploadFile: (o) => uploadFile(o),
    env: { USER_DATA_PATH: 'preview://usr' },
    // 下载：真的请求一次拿状态码；预览里没有文件系统，成功时给一个假路径
    downloadFile: (o) => {
      fetch(String(o.url).replace(/^https?:\/\/[^/]+/, ''), { headers: o.header || {} })
        .then((res) => {
          const r = { statusCode: res.status, tempFilePath: 'preview://download' }
          if (o.filePath) r.filePath = o.filePath
          if (o.success) o.success(r)
        })
        .catch((err) => o.fail && o.fail({ errMsg: 'downloadFile:fail ' + err.message }))
      return { abort: () => {}, onProgressUpdate: () => {} }
    },
    // 手机日历、打电话：预览里没有系统能力，提示一下当作成功
    addPhoneCalendar: (o) => { toast('已加到手机日历（预览）：' + (o.title || '')); if (o.success) later(() => o.success({})) },
    addPhoneRepeatCalendar: (o) => {
      toast('已加到手机日历，' + ({ day: '每天', week: '每周', month: '每月', year: '每年' }[o.repeatInterval] || '') + '重复（预览）')
      if (o.success) later(() => o.success({}))
    },
    makePhoneCall: (o) => toast('拨打 ' + (o.phoneNumber || '') + '（预览）'),
    // 第十二批：导航、存通讯录、转发文件、清缓存。预览里只提示一下
    openLocation: (o) => { toast('打开地图导航到 ' + (o.name || o.address || '') + '（预览）'); if (o.success) later(() => o.success({})) },
    addPhoneContact: (o) => { toast('存进通讯录：' + (o.firstName || '') + '（预览）'); if (o.success) later(() => o.success({})) },
    shareFileMessage: (o) => { toast('发到聊天：' + (o.fileName || '') + '（预览）'); if (o.success) later(() => o.success({})) },
    getFileSystemManager: () => ({ getFileInfo: (o) => later(() => o.success && o.success({ size: 2457600 })) }),
    clearStorageSync: () => { Object.keys(localStorage).filter((k) => k.startsWith('wx:')).forEach((k) => localStorage.removeItem(k)) },
    openDocument: (o) => { toast('预览里打不开 Word 文件'); if (o.fail) later(() => o.fail({ errMsg: 'openDocument:fail preview' })) },
    getRecorderManager: () => recorder,
    navigateToMiniProgram: (o) => { toast('打开小程序 ' + (o.appId || '')); if (o.success) later(o.success) },
    openOfficialAccountProfile: (o) => { toast('打开服务号主页：' + (o.username || '')); if (o.success) later(() => o.success({ errMsg: 'openOfficialAccountProfile:ok' })) },
    hideKeyboard: (o) => {
      const doc = frame.contentDocument
      if (doc && doc.activeElement && /TEXTAREA|INPUT/.test(doc.activeElement.tagName)) doc.activeElement.blur()
      setKeyboard(false)
      if (o && o.success) later(() => o.success({ errMsg: 'hideKeyboard:ok' }))
    },
    setKeepScreenOn: (o) => { if (o && o.success) later(o.success) },
    onKeyboardHeightChange: (fn) => { if (typeof fn === 'function' && !kbListeners.includes(fn)) kbListeners.push(fn) },
    offKeyboardHeightChange: (fn) => { const i = kbListeners.indexOf(fn); if (i >= 0) kbListeners.splice(i, 1) },
    getSystemInfoSync: () => ({ windowWidth: 375, windowHeight: frame.clientHeight, screenWidth: 375, screenHeight: 812,
      statusBarHeight: 50, pixelRatio: 3, platform: 'ios', safeArea: { top: 50, bottom: 778, left: 0, right: 375, width: 375, height: 728 } }),
    getWindowInfo: () => wx.getSystemInfoSync(),
    getMenuButtonBoundingClientRect: () => ({ top: 55, bottom: 87, left: 281, right: 368, width: 87, height: 32 }),
    request: (o) => request(o)
  }

  function setKeyboard(on, targetEl) {
    kbOpen = !!on
    const kb = document.getElementById('keyboard-sim')
    const btn = document.getElementById('kb-btn')
    if (kb) kb.classList.toggle('open', kbOpen)
    if (btn) {
      btn.classList.toggle('active', kbOpen)
      btn.textContent = '模拟键盘: ' + (kbOpen ? '开' : '关')
    }
    const doc = frame.contentDocument
    const el = targetEl || (doc && (doc.activeElement && /TEXTAREA|INPUT/.test(doc.activeElement.tagName) ? doc.activeElement : doc.querySelector('textarea, input')))
    const h = kbOpen ? KB_HEIGHT : 0
    const adjustVal = el && el.__attrs ? el.__attrs['adjust-position'] : undefined
    const adjust = adjustVal !== false && adjustVal !== 'false' && adjustVal !== '0'
    if (!kbOpen || !adjust) {
      frame.style.transform = ''
    } else if (el) {
      const r = el.getBoundingClientRect()
      const spacing = Number((el.__attrs && el.__attrs['cursor-spacing']) || 0)
      const kbTop = frame.clientHeight - KB_HEIGHT
      const shift = Math.max(0, Math.round(r.bottom + spacing - kbTop))
      frame.style.transform = shift ? `translateY(-${shift}px)` : ''
    }
    const page = currentPage()
    if (el && el.__kbHandler && page && typeof page[el.__kbHandler] === 'function') {
      page[el.__kbHandler](eventObj(el, 'keyboardheightchange', { height: h }))
    }
    kbListeners.slice().forEach((fn) => fn({ height: h }))
  }

  // 录音：预览里不真录，stop 时给一个假文件
  // 录音：和真机一样每个事件只认最后注册的那个监听；支持暂停、继续，时长扣掉暂停的时间
  const recorder = (() => {
    const cbs = {}
    let startedAt = 0
    let acc = 0
    let paused = false
    const fire = (ev, res) => later(() => { if (cbs[ev]) cbs[ev](res || {}) })
    return {
      start: () => { startedAt = Date.now(); acc = 0; paused = false; fire('start') },
      pause: () => { if (!paused) { acc += Date.now() - startedAt; paused = true; fire('pause') } },
      resume: () => { if (paused) { startedAt = Date.now(); paused = false; fire('resume') } },
      stop: () => {
        const duration = acc + (paused ? 0 : Date.now() - startedAt)
        fire('stop', { tempFilePath: 'preview://voice.mp3', duration, fileSize: 24000 })
      },
      onStart: (f) => { cbs.start = f },
      onStop: (f) => { cbs.stop = f },
      onPause: (f) => { cbs.pause = f },
      onResume: (f) => { cbs.resume = f },
      onError: (f) => { cbs.error = f },
      onFrameRecorded: () => {}, onInterruptionBegin: () => {}, onInterruptionEnd: () => {}
    }
  })()

  // 上传：预览里没有真文件，按文件名做一个小占位文件发给假后端
  function uploadFile(o) {
    const progressCbs = []
    const task = { abort: () => {}, onProgressUpdate: (f) => progressCbs.push(f) }
    const name = String(o.filePath || 'file').replace(/^preview:\/\//, '')
    const form = new FormData()
    form.append(o.name || 'file', new Blob(['preview'], { type: 'application/octet-stream' }), name)
    Object.keys(o.formData || {}).forEach((k) => form.append(k, o.formData[k]))
    let pct = 0
    const timer = setInterval(() => { pct = Math.min(90, pct + 30); progressCbs.forEach((f) => f({ progress: pct })) }, 120)
    fetch(String(o.url).replace(/^https?:\/\/[^/]+/, ''), { method: 'POST', body: form, headers: o.header || {} })
      .then(async (res) => {
        clearInterval(timer)
        progressCbs.forEach((f) => f({ progress: 100 }))
        const data = await res.text()
        if (o.success) o.success({ statusCode: res.status, data })
        if (o.complete) o.complete()
      })
      .catch((err) => { clearInterval(timer); if (o.fail) o.fail({ errMsg: 'uploadFile:fail ' + err.message }); if (o.complete) o.complete() })
    return task
  }

  function request(o) {
    const method = (o.method || 'GET').toUpperCase()
    let url = String(o.url).replace(/^https?:\/\/[^/]+/, '')
    url = BASE + url.replace(/^\//, '')
    if (emptyMessages && url.includes('/api/messages')) url += (url.includes('?') ? '&' : '?') + 'empty=1'
    const init = { method, headers: Object.assign({}, o.header || {}) }
    if (o.data != null) {
      if (method === 'GET') {
        const qs = Object.keys(o.data).filter((k) => o.data[k] != null)
          .map((k) => encodeURIComponent(k) + '=' + encodeURIComponent(o.data[k])).join('&')
        if (qs) url += (url.includes('?') ? '&' : '?') + qs
      } else {
        init.body = typeof o.data === 'string' ? o.data : JSON.stringify(o.data)
      }
    }
    const ctrl = new AbortController()
    init.signal = ctrl.signal
    const chunkCbs = []
    const headerCbs = []
    const task = { abort: () => ctrl.abort(), onChunkReceived: (f) => chunkCbs.push(f), onHeadersReceived: (f) => headerCbs.push(f) }
    fetch(url, init).then(async (res) => {
      const header = {}
      res.headers.forEach((v, k) => { header[k] = v })
      headerCbs.forEach((f) => f({ statusCode: res.status, header }))
      let data
      if (o.enableChunked) {
        const reader = res.body.getReader()
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          const buf = value.buffer.slice(value.byteOffset, value.byteOffset + value.byteLength)
          chunkCbs.forEach((f) => f({ data: buf }))
        }
      } else {
        data = await res.text()
        if (o.responseType !== 'text' && o.responseType !== 'arraybuffer') { try { data = JSON.parse(data) } catch (e) { /* 原文 */ } }
      }
      if (o.success) o.success({ statusCode: res.status, data, header })
      if (o.complete) o.complete()
    }).catch((err) => {
      if (o.fail) o.fail({ errMsg: 'request:fail ' + err.message })
      if (o.complete) o.complete()
    })
    return task
  }

  document.getElementById('back').onclick = () => wx.navigateBack({})

  // ---------- 启动 ----------
  async function boot() {
    appJson = JSON.parse(await fetchText('app.json'))
    const files = await fetch(BASE + '__js').then((r) => r.json())
    await Promise.all(files.map(async (f) => { sources[f] = await fetchText(f) }))
    appCss = await fetchText('app.wxss')
    const params = new URLSearchParams(location.search)
    // 截图用：?storage=键:值 先写进本地存储（可以写多个），比如跳过首次使用的同意页
    params.getAll('storage').forEach((kv) => {
      const i = kv.indexOf(':')
      if (i > 0) localStorage.setItem('wx:' + kv.slice(0, i), JSON.stringify(kv.slice(i + 1)))
    })
    requireModule('app.js')
    if (appInstance.onLaunch) appInstance.onLaunch({})
    const start = params.get('page') || appJson.pages[0]
    const query = []
    const own = ['page', 'send', 'scroll', 'focus', 'storage']
    params.forEach((v, k) => { if (!own.includes(k)) query.push(encodeURIComponent(k) + '=' + encodeURIComponent(v)) })
    const page = await openPage('/' + start + (query.length ? '?' + query.join('&') : ''), isTabRoute(start) ? 'tab' : 'relaunch')
    const send = params.get('send')
    if (send && page.onInput && page.onSend) {
      setTimeout(() => { page.onInput({ detail: { value: send } }); setTimeout(() => page.onSend({}), 200) }, 900)
    }
    // 页面滚动转给 onPageScroll（今天页的顶栏靠它出现）
    frame.contentWindow.addEventListener('scroll', () => {
      const p = currentPage()
      if (p && p.onPageScroll) p.onPageScroll({ scrollTop: frame.contentWindow.scrollY })
    })
    // 截图用：?scroll=600 页面往下滚 600px；?focus=1 模拟输入框获得焦点；?keyboard=1 弹出模拟键盘
    const scroll = Number(params.get('scroll') || 0)
    if (scroll) setTimeout(() => frame.contentWindow.scrollTo(0, scroll), 900)
    if (params.get('focus') && page.onInputFocus) setTimeout(() => page.onInputFocus({ detail: { height: 0 } }), 900)
    if (params.get('keyboard')) setTimeout(() => {
      const doc = frame.contentDocument
      const t = doc && doc.querySelector('textarea, input')
      if (t) t.focus({ preventScroll: true })
      setKeyboard(true, t)
    }, 900)

    // 工具栏跳转与键盘切换
    function openStep(step) {
      emptyMessages = false
      setKeyboard(false)
      openPage('/pages/onboarding/index', 'relaunch').then((p) => {
        if (p && p.goStep) {
          if (step === 4) p.setData({ done: true, savedName: p.data.name || '记事柴' })
          p.goStep(step)
        }
      })
    }
    const navMap = {
      chat: () => { emptyMessages = false; setKeyboard(false); openPage('/pages/chat/index', 'tab') },
      'chat-empty': () => { emptyMessages = true; setKeyboard(false); delete tabPages['pages/chat/index']; openPage('/pages/chat/index', 'tab') },
      ob0: () => openStep(0),
      ob1: () => openStep(1),
      ob2: () => openStep(2),
      ob3: () => openStep(3),
      ob4: () => openStep(4),
      board: () => { setKeyboard(false); openPage('/pages/board/index', 'tab') },
      library: () => { setKeyboard(false); openPage('/pages/library/index', 'tab') },
      me: () => { setKeyboard(false); openPage('/pages/me/index', 'tab') },
      intro: () => { setKeyboard(false); openPage('/pages/intro/index', 'push') },
      records: () => { setKeyboard(false); openPage('/pages/records/index', 'push') },
      money: () => { setKeyboard(false); openPage('/pages/money/index', 'push') }
    }
    document.querySelectorAll('#toolbar [data-nav]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#toolbar [data-nav]').forEach((b) => b.classList.remove('active'))
        btn.classList.add('active')
        const fn = navMap[btn.dataset.nav]
        if (fn) fn()
      })
    })
    const kbBtn = document.getElementById('kb-btn')
    if (kbBtn) kbBtn.addEventListener('click', () => setKeyboard(!kbOpen))
    window.__mp = { open: openPage, current: currentPage, wx, setKeyboard, openStep }
    window.__mpReady = true
  }

  boot().catch((e) => {
    document.body.insertAdjacentHTML('beforeend', '<pre style="color:#b00;white-space:pre-wrap;padding:12px">' + (e.stack || e) + '</pre>')
    console.error(e)
  })
})()
