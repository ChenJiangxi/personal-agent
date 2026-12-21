// POST /api/chat 的流式读取。事件格式见 docs/api.md：event: <name>\ndata: <json>\n\n
// 分块读取（enableChunked）要基础库 2.20.2 以上；更老的基础库退回到整段读完再解析。
const config = require('../config')
const { createDecoder } = require('./utf8')

const CAN_CHUNK = wx.canIUse('request.object.enableChunked')

function parseBlock(block) {
  let name = 'message'
  const dataLines = []
  block.split('\n').forEach((raw) => {
    const line = raw.charAt(raw.length - 1) === '\r' ? raw.slice(0, -1) : raw
    if (!line || line.charAt(0) === ':') return
    const colon = line.indexOf(':')
    const field = colon < 0 ? line : line.slice(0, colon)
    let value = colon < 0 ? '' : line.slice(colon + 1)
    if (value.charAt(0) === ' ') value = value.slice(1)
    if (field === 'event') name = value
    else if (field === 'data') dataLines.push(value)
  })
  if (!dataLines.length) return null
  const text = dataLines.join('\n')
  let data = text
  try { data = JSON.parse(text) } catch (e) { /* 保留原文 */ }
  return { name, data }
}

function errorFromBody(statusCode, bodyText) {
  let detail = ''
  try {
    const parsed = JSON.parse(bodyText)
    if (parsed && typeof parsed.detail === 'string') detail = parsed.detail
  } catch (e) { /* 不是 JSON */ }
  if (detail) return detail
  if (statusCode >= 500) return '服务暂时不可用，请稍后再试'
  return '请求没成功，请稍后再试'
}

function toArrayBuffer(data) {
  if (data instanceof ArrayBuffer) return data
  if (data && data.buffer instanceof ArrayBuffer) return data.buffer
  return null
}

/**
 * handlers: { delta, action, status, reset, blocked, done, error }，done / error 只会调用其中一个、只调一次。
 * reset：{ text } 收回已经流式显示的文字，换成这一段（它说办好了却没真办、重来时）。
 * status：{ text } 模型在查天气、看图时发来的进度，显示在聊天顶部名字下面。
 * 返回 { abort() }，abort 后不再回调。
 */
function streamChat(text, handlers, attachmentIds, clientRequestId) {
  const body = { text: text || '', client_request_id: clientRequestId }
  if (attachmentIds && attachmentIds.length) body.attachment_ids = attachmentIds
  const app = getApp()
  let task = null
  let aborted = false
  let finished = false

  function call(name, payload) {
    if (aborted || finished) return
    if (name === 'done' || name === 'error') finished = true
    const fn = handlers[name]
    if (fn) fn(payload)
  }

  function start(token, retried) {
    if (aborted || finished) return
    const decoder = createDecoder()
    let buffer = ''
    let statusCode = 0
    let errorBody = ''
    let dispatched = false
    let gotChunk = false

    function feed(chunkText) {
      buffer += chunkText
      buffer = buffer.replace(/\r\n/g, '\n')
      let idx = buffer.indexOf('\n\n')
      while (idx >= 0) {
        const block = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        const evt = parseBlock(block)
        if (evt) {
          dispatched = true
          if (evt.name === 'error' || evt.name === 'pending') {
            call('error', {
              message: (evt.data && evt.data.message) || (evt.name === 'pending' ? '原请求还在处理' : '回复出错了'),
              pending: evt.name === 'pending',
              final: !!(evt.data && evt.data.final)
            })
          } else {
            call(evt.name, evt.data)
          }
        }
        idx = buffer.indexOf('\n\n')
      }
    }

    function complete(res) {
      if (aborted || finished) return
      const code = (res && res.statusCode) || statusCode
      if (code === 401 && !retried && !dispatched) {
        app.relogin().then((g) => start(g.token, true)).catch((err) => {
          call('error', { message: err.message })
        })
        return
      }
      if (code && code !== 200) {
        // 没拿到响应头状态码时，错误正文会被当成流写进 buffer，这里一并取回
        let body = errorBody + buffer + decoder.flush()
        if (!body && res && typeof res.data === 'string') body = res.data
        call('error', { message: errorFromBody(code, body) })
        return
      }
      if (!CAN_CHUNK) {
        if (res && typeof res.data === 'string') feed(res.data)
        finalize()
        return
      }
      // success 回调可能比最后一个分块先到，稍等一下再收尾
      setTimeout(() => {
        if (aborted || finished) return
        if (!gotChunk && res) {
          // 个别环境不触发 onChunkReceived，整段放在 res.data 里
          const whole = toArrayBuffer(res.data)
          if (whole) feed(decoder.decode(whole))
          else if (typeof res.data === 'string') feed(res.data)
        }
        finalize()
      }, 300)
    }

    function finalize() {
      if (aborted || finished) return
      const tail = decoder.flush()
      if (tail) feed(tail)
      if (buffer.trim()) feed('\n\n')
      if (!finished) call('error', { message: '回复中断了，请重试', lost: true })
    }

    const options = {
      url: config.API_BASE + '/api/chat',
      method: 'POST',
      data: body,
      header: {
        'content-type': 'application/json',
        Accept: 'text/event-stream',
        Authorization: 'Bearer ' + token
      },
      timeout: 300000, // 一轮最多 6 步模型调用加工具，和 nginx 的 300 秒对齐；服务端每 15 秒发一行心跳
      success: complete,
      fail: (err) => {
        if (aborted || finished) return
        const timedOut = !!(err && err.errMsg && err.errMsg.indexOf('timeout') >= 0)
        // 超时或断网不代表服务端没办完：聊天页收到 lost 会去拉一次最新消息
        call('error', { message: timedOut ? '等太久了，回复可能稍后出现' : '网络不太好，请稍后再试', lost: true })
      }
    }
    if (CAN_CHUNK) {
      options.enableChunked = true
      options.responseType = 'arraybuffer'
    } else {
      options.responseType = 'text'
    }

    task = wx.request(options)

    if (CAN_CHUNK && task) {
      if (task.onHeadersReceived) {
        task.onHeadersReceived((res) => {
          if (res && res.statusCode) statusCode = res.statusCode
        })
      }
      task.onChunkReceived((res) => {
        if (aborted || finished) return
        const buf = toArrayBuffer(res && res.data)
        if (!buf) return
        gotChunk = true
        const chunkText = decoder.decode(buf)
        if (statusCode && statusCode !== 200) {
          errorBody += chunkText
          return
        }
        feed(chunkText)
      })
    }
  }

  app.ensureLogin().then((g) => start(g.token, false)).catch((err) => {
    call('error', { message: err.message || '登录失败，请稍后重试' })
  })

  return {
    abort() {
      aborted = true
      if (task) task.abort()
    }
  }
}

module.exports = { streamChat }
