// 全局只有一个 RecorderManager（wx.getRecorderManager 每次拿到的是同一个），它的 onStop 这类监听也只认一个。
// 聊天页的「按住说话」和录音纪要页都要录音：谁要开始录，先 use(自己的处理函数) 把事件接过来，
// 免得录音纪要的分段被聊天页当成语音消息，或者反过来聊天页的监听被覆盖掉。
const EVENTS = ['Start', 'Stop', 'Pause', 'Resume', 'Error', 'InterruptionBegin', 'InterruptionEnd']
let rm = null
let owner = null

function manager() {
  if (rm) return rm
  rm = wx.getRecorderManager()
  EVENTS.forEach((ev) => {
    const on = rm['on' + ev]
    if (typeof on !== 'function') return
    on.call(rm, (res) => {
      const handler = owner && owner['on' + ev]
      if (handler) handler(res)
    })
  })
  return rm
}

// handlers：{ onStart, onStop, onPause, onResume, onError, onInterruptionBegin, onInterruptionEnd }，都可选
function use(handlers) {
  owner = handlers || null
  return manager()
}

module.exports = { use }
