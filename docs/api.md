# 小程序 ↔ 服务端接口

所有接口前缀 `/api`，JSON 请求和响应。除登录外都要带 `Authorization: Bearer <token>`。
时间一律是带时区偏移的 ISO 8601（按用户时区，例如 `2026-11-29T08:55:00+08:00`）。
出错时返回 HTTP 4xx/5xx 和 `{"detail": "说明"}`；401 表示 token 失效，前端重新登录。

## 数据结构

```jsonc
// User
{
  "id": 1,
  "has_oa": true,              // 是否已关注服务号（能在服务号里收消息）
  "timezone": "Asia/Shanghai",
  "nag_interval_min": 10,      // 没确认时隔多久追问
  "nag_max": 2,                // 最多追问几次
  "credits": 3                 // 还剩几次小程序订阅消息额度
}

// AppConfig（登录和 /me 都会返回）
{
  "agent_name": "小盯",
  "oa_name": "某某服务号",
  "reminder_template_id": "xxxx"   // 订阅消息模板，wx.requestSubscribeMessage 用
}

// Reminder：用户设定的提醒规则
{
  "id": 12,
  "title": "上班打卡",
  "note": "",
  "kind": "notify",            // notify 普通提醒；agent 到点由 AI 生成内容（如每日简报）
  "at": "2026-11-29T08:55:00+08:00",   // 一次性提醒的时间；重复提醒为 null
  "repeat": {                  // 一次性提醒为 null
    "freq": "weekly",          // daily | weekly | monthly
    "time": "08:55",
    "weekdays": [1, 2, 3, 4, 5],   // weekly 时有，1=周一 … 7=周日
    "day": null                // monthly 时有，1-31
  },
  "repeat_text": "工作日 08:55",     // 给人看的描述
  "next_fire_at": "2026-11-29T08:55:00+08:00",  // 已结束为 null
  "require_confirm": true,
  "status": "active"           // active | finished | cancelled
}

// Occurrence：某一次到点
{
  "id": 88,
  "reminder_id": 12,
  "title": "上班打卡",
  "note": "",
  "content": "",               // kind=agent 时 AI 生成的正文
  "scheduled_at": "2026-11-29T08:55:00+08:00",
  "status": "sent",            // pending 待发 | sent 已发待确认 | confirmed 已确认 | missed 追问完仍没确认 | undelivered 没有可用通道 | done 无需确认的已发
  "nag_count": 1,
  "confirmed_at": null
}

// Message：聊天记录（小程序和服务号共用一份）
{
  "id": 301,
  "role": "user",              // user | assistant
  "text": "明天八点提醒我开会",
  "channel": "mp",             // mp 小程序 | oa 服务号 | push 主动推送
  "created_at": "2026-11-28T20:01:00+08:00",
  "occurrence": null           // channel=push 且是提醒时为 Occurrence（当前状态），聊天里显示成提醒卡片
}
```

## 登录与设置

- `POST /api/auth/login` `{ "code": "<wx.login 的 code>" }`
  → `{ "token": "...", "user": User, "config": AppConfig }`
- `GET /api/me` → `{ "user": User, "config": AppConfig }`
- `PATCH /api/me` `{ "timezone"?, "nag_interval_min"?, "nag_max"? }` → `{ "user": User, "config": AppConfig }`

## 聊天

- `GET /api/messages?before_id=<id>&limit=30`
  → `{ "items": [Message], "has_more": true }`，`items` 按 id 升序，是 `before_id` 之前最近的 `limit` 条。不带 `before_id` 取最新一页。
- `POST /api/chat` `{ "text": "..." }` → `text/event-stream`，事件：

  | event | data | 说明 |
  |---|---|---|
  | `delta` | `{"text": "片段"}` | 回复的增量文字，按顺序拼接 |
  | `action` | `{"type": "...", "reminder"?: Reminder, "occurrence"?: Occurrence, "memory"?: {id, content}}` | 工具执行结果。type：`reminder_created` `reminder_updated` `reminder_cancelled` `occurrence_confirmed` `occurrence_snoozed` `memory_saved` `memory_forgotten` |
  | `blocked` | `{"text": "替换文字"}` | 内容安全检查不通过，前端用这段替换整条回复；后面一定跟着 `done` |
  | `done` | `{"message_id": 302, "user_message_id": 301, "text": "完整回复"}` | 结束。输入被拦截时两个 id 都是 null |
  | `error` | `{"message": "..."}` | 出错结束 |

  每个事件格式为 `event: <name>\ndata: <json>\n\n`。

## 看板

- `GET /api/board` → `{ "pending": [Occurrence], "upcoming": [Reminder], "recent": [Occurrence] }`
  - `pending`：已发出等确认的（status=sent），以及稍后再提醒、还没到点的（status=pending）
  - `upcoming`：active 的提醒，按 next_fire_at 升序
  - `recent`：最近 7 天已确认 / 错过 / 未送达的，按时间倒序，最多 30 条
- `GET /api/occurrences/{id}` → `Occurrence`
- `POST /api/occurrences/{id}/confirm` → `Occurrence`
- `POST /api/occurrences/{id}/snooze` `{ "minutes": 10 }` → `Occurrence`（重新进入 pending，到点再发）
- `DELETE /api/reminders/{id}` → `{ "ok": true }`（状态改为 cancelled）

## 记忆

- `GET /api/memories` → `{ "items": [{ "id", "content", "created_at" }] }`，新的在前
- `DELETE /api/memories/{id}` → `{ "ok": true }`

## 订阅消息额度

用户每次在小程序里点击（发送、确认、设置提醒后的「到点通知我」）时，前端调 `wx.requestSubscribeMessage`，
结果为 `accept` 时上报一次，服务端额度 +1；发订阅消息时 -1。

- `POST /api/subscriptions` `{ "template_id": "...", "accepted": true }` → `{ "credits": 4 }`

## 服务号跳小程序的页面

服务端发出的链接、卡片、订阅消息会打开这些页面，前端必须提供：

- `pages/chat/index`
- `pages/board/index`
- `pages/occurrence/index?id=<occurrence_id>`
