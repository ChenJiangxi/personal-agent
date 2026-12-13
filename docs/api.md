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
  "credits": 3,                // 还剩几次小程序订阅消息额度
  "city": "上海",               // 查天气用的默认城市，可为空
  "followups": true,           // 是否允许记事柴主动跟进（事后来问结果）
  "weekly_preview": false,     // 每周日晚上发下周预览
  "agent_name": "记事柴",         // 用户给助理起的名字
  "agent_style": "gentle",     // 说话性格：gentle 温柔体贴 | crisp 干脆利落 | witty 有点损
  "user_title": "老大",         // 它怎么称呼用户；空字符串 = 不加称呼
  "avatar": "shiba",           // 头像：只有 shiba（记事柴）一种
  "onboarded": true,           // 是否走完首次设置；false 时小程序先进 pages/onboarding
  "proactive": true,           // 允许它在活跃时段主动找你（主动检查）
  "quiet_start": "23:00",      // 免打扰开始（主动检查、跟进、盯着的通知会避开；你自己设的提醒照常）
  "quiet_end": "08:00"
}

// AppConfig（登录和 /me 都会返回）
{
  "agent_name": "记事柴",
  "oa_name": "某某服务号",
  "reminder_template_id": "xxxx"   // 订阅消息模板，wx.requestSubscribeMessage 用
}

// Reminder：用户设定的提醒规则
{
  "id": 12,
  "title": "上班打卡",
  "note": "",
  "kind": "notify",            // notify 普通提醒；agent 到点由 AI 生成内容（如每日简报）；followup 记事柴到点主动来问；habit 习惯打卡提醒；watch 帮你盯着
  "at": "2026-11-29T08:55:00+08:00",   // 一次性提醒的时间；重复提醒为 null
  "repeat": {                  // 一次性提醒为 null
    "freq": "weekly",          // daily | weekly | monthly | hourly（每 every 小时，从 time 起算）| workdays（中国法定工作日：跳过法定节假日，调休上班的周末照常提醒）
    "time": "08:55",
    "weekdays": [1, 2, 3, 4, 5],   // weekly 时有，1=周一 … 7=周日
    "day": null                // monthly 时有，1-31
  },
  "repeat_text": "工作日 08:55",     // 给人看的描述；freq=workdays 为「工作日 08:55」，weekly 周一到周五为「周一到周五 08:55」
  "next_fire_at": "2026-11-29T08:55:00+08:00",  // 已结束为 null
  "require_confirm": true,
  "status": "active",          // active | finished | cancelled
  "from_label": null,          // 别人帮你设的提醒，写着是谁，如「儿子」；自己设的为 null
  "watch": null                // kind=watch 时：{ "check": "盯什么、什么情况算有变化", "last_status": "上次查到的情况", "checked_at": ISO|null, "stop_after_notify": true, "ends_at": ISO|null }
}

// Proposal：先问再做的确认卡片（从图片文件里识别出的事、替你联系别人的事）
{
  "id": 5,
  "summary": "从家长会通知里找到这些，要我办吗？",
  "items": [{ "index": 0, "label": "设提醒：12月3日 14:00 家长会" }, { "index": 1, "label": "记进待办：带回执单" }],
  "status": "pending",         // pending | approved | rejected | expired
  "results": [],               // 办完后：[{ "index": 0, "ok": true, "label": "已设提醒" }]
  "decided_at": null
}

// Task：后台任务
{ "id": 4, "goal": "整理东京 12 月下旬的天气、穿衣和三天行程", "status": "running", "progress": "查了 3 个网页", "result": "", "created_at": "...", "finished_at": null }
// status: queued | running | done | failed

// StandingIntent：事件约定
{ "id": 2, "triggers": ["王总"], "note": "提到王总时提醒：他喜欢喝茶，别送酒", "fires": 1, "max_fires": 3, "state": "armed", "expires_at": "..." }
// state: armed | done | cancelled | expired

// Skill：技能（内置或从你的习惯里学来的）
{ "name": "出差准备", "description": "出差前一天的清单和提醒", "builtin": true, "use_count": 2, "last_used_at": "..." }

// Activity：记事柴做过的事
{ "id": 31, "kind": "reminder_created", "label": "设了提醒：明天 19:00 给妈妈打电话", "created_at": "...", "undoable": true, "undone": false }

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
  "occurrence": null,          // channel=push 且是提醒时为 Occurrence（当前状态），聊天里显示成提醒卡片
  "attachments": [],           // 这条消息带的图片、文件（Attachment）
  "actions": []                // 这条回复执行过的工具结果，形状同聊天流里的 action 事件（重新加载时还原小条和卡片）
}

// Attachment：用户发来的图片、文件
{
  "id": 7,
  "kind": "image",             // image | file
  "name": "体检通知.jpg",
  "size": 182044,              // 字节
  "url": "https://.../api/files/7?exp=...&sig=..."   // 带签名的临时地址，1 小时有效，可直接给 <image src>
}

// ListItem：清单里的一项（购物、想看、想读、待办……清单名随用户说）
{ "id": 3, "list": "购物", "content": "牛奶", "done": false, "created_at": "...", "done_at": null }

// Expense：一笔账，金额单位元
{ "id": 9, "amount": 32.5, "category": "餐饮", "note": "午饭", "spent_at": "2026-11-28T12:30:00+08:00" }

// Habit：习惯打卡
{
  "id": 2, "name": "跑步", "remind_time": "07:00",   // 没有每日提醒时为 null
  "streak": 5,                 // 连续天数（截至今天或昨天）
  "total": 23,                 // 累计打卡天数
  "done_today": false,
  "last7": [true, true, false, true, true, true, false]   // 最近 7 天，最后一个是今天
}

// Invite：帮家人设的提醒，对方点开分享卡片接受后才生效
{
  "token": "a1b2c3",
  "title": "吃降压药",
  "rule_text": "每天 08:00",   // 或一次性时间的描述
  "note": "",
  "for_label": "妈妈",         // 发起人怎么称呼对方
  "from_label": "儿子",        // 对方看到的「谁帮你设的」
  "status": "pending",         // pending | accepted | expired
  "mine": true,                // 当前用户是不是发起人
  "last_status": null          // 发起人视角：对方最近一次「已确认 08:12」「没确认」，没有则 null
}
```


### 目标、文档（第六批）

```jsonc
// Goal：目标和拆好的步骤
{
  "id": 3,
  "title": "年底前考过 N2",
  "why": "明年想申请东京的工作",       // 可为空字符串
  "target_date": "2026-12-06",        // 用户当地日期，可为 null
  "status": "active",                 // active 进行中 | done 完成了 | dropped 放弃了
  "checkin_days": 7,                  // 这么多天没进展，它会主动来问一次；0 表示不问
  "note": "语法第 3 单元有点吃力",       // 最近一次进展说明，可为空字符串
  "done": 2,
  "total": 6,
  "next_step": GoalStep | null,       // 第一个没完成的步骤
  "steps": [GoalStep],                // 按顺序；看板里的 goals 不带这个字段
  "created_at": ISO, "updated_at": ISO, "finished_at": ISO | null
}

// GoalStep
{
  "id": 11,
  "title": "背完 N2 核心词汇 2000 个",
  "due": "2026-12-01",                // 可为 null
  "due_text": "12月1日（周二）",        // due 为 null 时为空字符串
  "overdue": false,                   // 没完成且已过 due
  "done": false,
  "done_at": ISO | null
}

// Document：它替你写好的东西（请假条、邮件、纪要、行程、调研结果）
{
  "id": 7,
  "title": "请假条（12月3日下午）",
  "kind": "letter",                   // letter 信件邮件 | note 纪要笔记 | plan 计划行程 | report 调研结果 | form 表格 | other
  "kind_text": "信件",
  "preview": "王经理：您好！我因孩子学校召开家长会……",   // 正文前 80 字，去掉了格式符号
  "content": "完整正文",                // 只有 GET /api/docs/{id} 和 PATCH 返回
  "words": 320,                       // 字数
  "source": "chat",                   // chat 聊天里写的 | task 后台任务的结果
  "created_at": ISO, "updated_at": ISO
}
```

`content` 是简单 Markdown，前端只需支持：`# / ## / ###` 标题、`- ` 或 `* ` 列表、`1. ` 编号、`**加粗**`、空行分段、`---` 分隔线。

Task 增加 `doc_id`：后台任务办完后结果会存成一份文档，这里是它的 id；没有为 null。


### 收藏、人、邮箱、图片（第七批）

```jsonc
// SavedItem：用户让它存下的东西（转发的文章、链接、图片、文件、随手记）
{
  "id": 21,
  "kind": "link",                     // link 文章链接 | image 图片 | file 文件 | note 随手记
  "kind_text": "文章",                 // 文章 / 图片 / 文件 / 随手记
  "title": "睡不好的人，先别急着吃褪黑素",
  "url": "https://mp.weixin.qq.com/s/xxx" | null,
  "source": "丁香医生",                 // 公众号名或网站域名，可为空字符串
  "summary": "- 褪黑素只对倒时差有用\n- 先固定起床时间\n- 睡前 1 小时不看手机",   // 2-4 行要点，每行以「- 」开头
  "tags": ["睡眠", "健康"],
  "image_url": "https://.../files/9?..." | null,   // kind=image 时的图片（签名链接，1 小时有效）
  "cover": "https://mmbiz.qpic.cn/..." | null,       // 文章的封面图（第十批起）
  "note": "",                         // 用户自己加的一句话
  "content": "全文……",                 // 只有 GET /api/saved/{id} 返回
  "created_at": ISO
}

// Person：用户身边的人
{
  "id": 5,
  "name": "妈妈",                      // 用户怎么称呼 TA
  "relation": "家人",                  // 家人 / 朋友 / 同事 / 客户 / 其他，可为空字符串
  "aliases": ["老妈"],
  "dates": [                          // 生日、纪念日
    {
      "label": "生日",
      "date": "10-08",                // MM-DD，或知道年份时 YYYY-MM-DD
      "lunar": true,                  // true 表示农历
      "date_text": "农历十月初八",
      "next": "2026-11-27",           // 下一次（公历）
      "next_text": "11月27日（周五）",
      "days_left": 5,
      "age": 60 | null                // 知道出生年份时，下一次是几岁
    }
  ],
  "next_date": Date | null,           // dates 里最近的那个
  "notes": ["喜欢喝普洱", "膝盖不好，不爱爬楼"],   // 一行一条
  "last_contact_at": ISO | null,
  "contact_every_days": 0,            // 多少天没联系就提醒你一次；0 不提醒
  "contact_due": false,               // 已经超过 contact_every_days 没联系
  "created_at": ISO, "updated_at": ISO
}

// MailAccount：连上的邮箱（每人最多一个）
{
  "address": "me@qq.com",
  "provider": "QQ 邮箱",
  "status": "ok",                     // ok 正常 | error 连不上（看 last_error）
  "last_error": "",
  "last_checked_at": ISO | null,
  "digest": true,                     // 每天早上挑出要处理的邮件发给你
  "digest_time": "08:30"
}

// MailSummary：邮件列表里的一封
{ "uid": "1234", "from": "招商银行", "from_addr": "x@cmbchina.com", "subject": "11 月信用卡账单", "date": ISO, "snippet": "本期应还 3,215.40 元，到期还款日 12 月 8 日……", "unread": true }
```


### 专属页面、日历、钱、家庭（第八批，参考 Muse 的 Spaces、日历、预算、家庭日历）

```jsonc
// Space：它按你的话搭的专属页面（搬家看板、孩子上学、装修、旅行、备孕……），数据会跟着更新
{
  "id": 3,
  "title": "搬家",
  "icon": "home",                 // home | travel | school | heart | money | list | star | work | health
  "description": "12 月 20 日搬到浦东",   // 可为空字符串
  "pinned": true,                 // 钉在「资料」页最上面
  "blocks": [Block],              // 列表接口不带，详情带
  "block_count": 7,
  "updated_at": ISO
}

// Block：页面里的一块。type 决定其余字段；带 live 的是从别处实时取的数据
{ "id": "b1", "type": "heading",   "text": "搬家前" }
{ "id": "b2", "type": "text",      "text": "简单 Markdown" }
{ "id": "b3", "type": "countdown", "title": "搬家", "date": "2026-12-20", "date_text": "12月20日（周日）", "days_left": 21 }
{ "id": "b4", "type": "checklist", "title": "要办的事", "items": [ { "id": "i1", "text": "订搬家公司", "done": false } ] }
{ "id": "b5", "type": "table",     "title": "搬家公司对比", "columns": ["公司", "报价", "电话"], "rows": [["蚂蚁", "1800", "400-..."]] }
{ "id": "b6", "type": "contacts",  "title": "联系人", "items": [ { "name": "房东王先生", "phone": "13800000000", "note": "" } ] }
{ "id": "b7", "type": "links",     "title": "链接", "items": [ { "title": "新家小区物业通知", "url": "https://..." } ] }
{ "id": "b8", "type": "notes",     "title": "备注", "text": "用户自己能改的一段文字" }
// 以下是实时数据（live: true），前端只展示，操作走原来的接口
{ "id": "b9",  "type": "list",      "live": true, "title": "搬家要买的", "list": "搬家要买的", "items": [ListItem] }
{ "id": "b10", "type": "reminders", "live": true, "title": "相关提醒", "keyword": "搬家", "items": [Reminder] }
{ "id": "b11", "type": "goal",      "live": true, "goal": Goal | null }
{ "id": "b12", "type": "dates",     "live": true, "title": "快到的日子", "items": [ { "person_id", "name", "label", "next_text", "days_left", "lunar" } ] }
{ "id": "b13", "type": "saved",     "live": true, "title": "装修灵感", "tag": "装修", "items": [SavedItem] }
{ "id": "b14", "type": "docs",      "live": true, "title": "相关文档", "keyword": "搬家", "items": [Document] }
{ "id": "b15", "type": "money",     "live": true, "title": "这个月", "month_total": 6312.5, "budget": 8000 | null, "bills_due": [Bill] }

// Budget：每月预算（category 为「总」表示总预算）
{ "category": "餐饮", "amount": 2000, "spent": 1650.5, "pct": 83, "over": false }

// Bill：固定支出、会员订阅、账单
{
  "id": 4, "name": "房租", "amount": 3200, "category": "住房",
  "cycle": "monthly",             // monthly 每月 | yearly 每年 | weekly 每周
  "cycle_text": "每月 5 号",
  "next_due": "2026-12-05", "next_due_text": "12月5日（周六）", "days_left": 6,
  "auto_renew": false,            // 会员自动续费 / 自动扣款（到期自动顺延并记一笔账）
  "remind_days_before": 1,        // 提前几天提醒；0 当天提醒
  "monthly_equiv": 3200,          // 折算成每月多少（年费 / 12）
  "note": ""
}

// Family：家庭（每人最多一个）
{
  "id": 2, "name": "我们家",
  "members": [ { "user_id": 1, "label": "我", "is_me": true, "role": "owner" }, { "user_id": 9, "label": "老婆", "is_me": false, "role": "member" } ],
  "lists": ["家庭购物", "周末去哪"],     // 共享的清单名
  "invite_token": "ab12…"              // 只有 owner 看得到；分享卡片打开 pages/family/join?token=
}
```

ListItem 增加 `shared: bool`、`by: "老婆" | null`（共享清单里别人加的写是谁加的）。

Reminder 的 repeat 多一种 `{"freq": "yearly", "time": "09:00", "month": 3, "day": 15}`，repeat_text 为「每年 3月15日 09:00」。


### 早报、它想到的、办事过程、回顾（第十批：让人看见它在干活）

```jsonc
// Briefing：每天早上的早报，一页页翻（像手机上的「快拍」）
{
  "day": "2026-11-29",
  "intro": "早，今天有 2 件事要办，妈妈生日还有 5 天，晚上可能下雨。",   // 它写的开场白
  "slides": [Slide],
  "read": false
}
// Slide：type 决定字段，只出现有内容的那几页，cover 一定有、在第一页
{ "type": "cover", "hello": "早上好", "date_text": "11月29日 周日", "weather": Weather | null }
{ "type": "schedule", "title": "今天的安排", "items": [ { "time": "09:30", "title": "交房租", "kind": "notify" } ] }
{ "type": "dates", "title": "快到的日子", "items": [ { "person_id": 5, "name": "妈妈", "label": "生日", "days_left": 5, "next_text": "12月4日（周五）", "lunar": true } ] }
{ "type": "money", "title": "钱", "month_total": 631.3, "budget": 8000 | null, "bills_due": [Bill] }
{ "type": "goals", "title": "今天推进一步", "items": [ { "goal_id": 3, "goal": "12 月考过 N2", "step": "背完核心词汇", "due_text": "已过 1 天", "overdue": true } ] }
{ "type": "ideas", "title": "它想到的", "items": [Idea] }

// Weather（早报和天气卡片共用）
{ "city": "上海", "temp": 14, "text": "多云", "icon": "partly", "high": 16, "low": 9, "rain_chance": 20,
  "days": [ { "date": "2026-11-29", "label": "今天", "text": "多云", "icon": "partly", "high": 16, "low": 9, "rain_chance": 20 } ] }
// icon：sun 晴 | partly 晴转多云 | cloud 阴、多云 | rain 雨 | snow 雪 | storm 雷雨 | fog 雾 | moon 夜里晴；对应 assets/clay/wx-<icon>.png

// Idea：它根据记着的事主动想到、可以替你办的事（参考 Muse 的 Ideas）
{
  "id": 12,
  "title": "帮妈妈挑生日礼物",                  // 20 字以内，动词开头
  "why": "妈妈生日还有 5 天，她膝盖不好、喜欢普洱",  // 它为什么想到这个，引用记着的事
  "feature": "people",                         // 对应功能色：people / goals / money / saved / docs / remind / family / lists / habits / spaces
  "kind": "task",                              // task 放到后台办 | chat 在聊天里接着办
  "created_at": ISO
}

// Task 增加（GET /api/tasks/{id} 返回完整的；列表和看板里 steps 只给最后 3 步）
{
  "steps": [ { "at": ISO, "kind": "search" | "read" | "think" | "write" | "tool", "label": "搜索：东京 12 月 天气", "detail": "" } ],
  "sources": [ { "title": "东京 12 月天气指南", "url": "https://...", "site": "jalan.net" } ],
  "elapsed_text": "2 分 13 秒"
}

// Insights：回顾
{
  "range": "week",                       // week 本周 | month 本月
  "label": "11月23日 – 11月29日",
  "highlight": "这周花了 1,236 元，比上周少 12%；读书连续 12 天。",
  "spending": { "total": 1236.5, "prev_total": 1405.0, "by_day": [ { "day": "2026-11-23", "label": "一", "total": 120.5 } ],
                "by_category": [ { "category": "餐饮", "total": 560.0, "pct": 45 } ] },
  "habits": [ { "id": 1, "name": "跑步", "days": [ { "day": "2026-11-02", "done": true } ], "rate": 71 } ],   // 最近 28 天
  "goals": [ { "id": 3, "title": "12 月考过 N2", "done": 2, "total": 6, "pct": 33, "moved": 1 } ],          // moved：这段时间勾掉几步
  "reminders": { "done": 18, "missed": 2, "on_time_rate": 90 },
  "agent": { "total": 23, "by_kind": [ { "label": "设提醒", "count": 8 } ] },   // 它替你做了多少件事（来自「做过的事」）
  "saved": { "count": 5, "top_tags": ["睡眠", "装修"] },
  "people": { "contacted": 3, "upcoming": 2 }
}
```

### 它会做的事、算一算、看网页、分头查、自动化（第十一批：agent 架构）

```jsonc
// ToolGroup：它会用的工具，按用途分组（「它会做的事」页）
{
  "id": "money", "title": "钱", "desc": "记账、预算、固定支出、月度花销",
  "feature": "money",          // 功能色，同 utils/tones.js；新增 code（算一算）、web（查资料）、auto（自动化）、core（基础）
  "always": false,             // true：每次对话都带着；false：用到时它自己拿出来（说到钱、账单时会自动带上）
  "available": true,           // 服务端没开通时 false
  "note": "",                  // available=false 时的原因，如「服务端没装浏览器」
  "tools": [ { "name": "add_expense", "title": "记一笔", "risk": "write", "used_7d": 6 } ]
}
// risk：read 只看不改 | write 会改你的数据（「做过的事」里能撤销）| confirm 要你点头才办（发邮件、替你联系人、外部服务的改动）
// Capabilities
{
  "groups": [ToolGroup],
  "stats": { "tools": 63, "always": 27, "calls_7d": 38, "ok_rate": 97,
             "top": [ { "name": "web_search", "title": "搜索", "count": 21, "avg_ms": 1800 } ] }
}

// 聊天里新增的 action
// code_ran：它写了段 Python 跑了一下（算数、分析表格、画图）
{ "type": "code_ran", "title": "算房贷月供", "code": "import math\n...", "ok": true, "stdout": "月供 6,882.4 元\n...", "error": "",
  "ms": 840, "images": [Attachment], "files": [Attachment] }   // images：画出的图（kind=image）；files：生成的表格、文档
// browsed：它用浏览器打开了网页（能看需要 JS 才显示的内容、点开、翻页）
{ "type": "browsed", "url": "https://...", "title": "页面标题", "site": "example.com",
  "screenshot": Attachment | null,                 // 最后一屏的截图（手机尺寸，390×844 的两倍图）
  "steps": ["打开 example.com", "点了「价格」", "往下翻了一屏"] }
// automation_created / automation_updated：{ "automation": Automation }
// automation_ran：只出现在推送消息里 { "automation": { "id", "title", "feature" }, "run": AutomationRun }

// Task 增加 plan：后台任务先拆成几条线分头查，再汇总
{
  "plan": { "branches": [ { "id": 1, "title": "东京 12 月天气和穿衣", "status": "queued" | "running" | "done" | "failed",
                            "steps_count": 3, "summary": "白天 8–13°，早晚冷，带羽绒服" } ] } | null,   // 简单任务不拆，为 null
  "steps": [ { "at": ISO, "kind": "plan" | "search" | "read" | "browse" | "code" | "think" | "write" | "tool",
               "label": "…", "detail": "…", "branch": 1 | null } ]     // branch：属于哪条线；null 是总的（拆分、汇总）
}

// Automation：「当……就……」，它在后台自己办
{
  "id": 3,
  "title": "招行账单来了就记下",
  "trigger": { "type": "email", "from": "招商银行", "subject": "账单" },
  // type：email 收到邮件（from?、subject?）| expense 记了一笔（category?、min_amount?）
  //       saved 收藏了东西（tag?、site?）| schedule 定时（repeat，同提醒的 repeat）
  "trigger_text": "收到「招商银行」发来、标题带「账单」的邮件",
  "action": "读出本期应还金额和最后还款日，记成固定支出，还款日前一天提醒我",
  "tools": ["bill_save", "create_reminder"],    // 这条自动化里允许它改数据的工具；其余只能看
  "tools_text": ["记固定支出", "设提醒"],
  "enabled": true,
  "feature": "money",                           // 按动作推出的功能色
  "runs": 4,
  "last_run": { "at_text": "昨天 09:12", "status": "done", "summary": "记下招行信用卡 3,241.5 元，12 月 8 日前还" } | null,
  "next_text": "每周五 17:00",                   // 只有 schedule 有，其余为 ""
  "created_at": ISO
}
// AutomationRun：它每次被触发后办了什么
{ "id": 21, "at": ISO, "at_text": "昨天 09:12", "status": "done" | "failed" | "skipped" | "queued" | "running",
  "trigger_text": "收到邮件：招商银行信用卡 11 月电子账单", "summary": "记下招行信用卡 3,241.5 元，12 月 8 日前还",
  "actions": [Action] }       // 这次替你做的事，格式同聊天里的 action（reminder_created、bill_saved……）
```

### 微信运动、晚间复盘、话题订阅、一键办出去、导出和注销（第十二批）

```jsonc
// User 增加
{ "werun": false,                 // 同步微信运动（用户在小程序里点过授权并打开）
  "step_goal": 8000,              // 每天步数目标，0 表示没设
  "reflection": true,             // 晚间复盘：每晚问一句今天怎么样
  "reflection_time": "21:30" }

// Steps：最近的步数
{ "today": 6423, "goal": 8000, "pct": 80, "synced_at_text": "3 分钟前" | "",
  "days": [ { "day": "2026-11-29", "label": "日", "steps": 6423, "hit": false } ],   // 最近 7 天，从早到晚
  "avg_7d": 7210, "best": { "day": "2026-11-27", "steps": 12034 }, "streak": 3 }        // streak：连续达标天数

// JournalEntry：一天一篇
{ "id": 7, "day": "2026-11-29", "day_text": "11月29日 周日", "mood": 4,   // 1 很差 2 不太好 3 一般 4 不错 5 很好；null 没选
  "text": "……", "highlights": ["和妈妈视频", "跑了 5 公里"],               // 它从对话里挑的要点，最多 5 条
  "source": "chat" | "page",                                                // 在聊天里聊出来的，还是在日记页写的
  "updated_at": ISO }

// Topic：关注的话题，每天早上查一次，结果进早报
{ "id": 2, "title": "AI 圈新闻", "query": "人工智能 大模型 最新进展",
  "enabled": true,
  "latest": { "day_text": "今天 07:20", "items": [ { "title": "……", "summary": "一两句", "url": "https://…", "site": "36kr.com" } ] } | null,
  "created_at": ISO }

// Insights 增加（回顾）
{ "steps": { "avg": 7210, "goal": 8000, "hit_days": 4, "days": [ { "day": "…", "label": "一", "steps": 8123, "hit": true } ] } | null,
  "moods": { "avg": 3.8, "days": [ { "day": "…", "label": "一", "mood": 4 | null } ], "top": ["和妈妈视频"] } | null }

// Briefing 新增一页：{ "type": "topics", "title": "你关注的", "items": [ { "topic": "AI 圈新闻", "title": "…", "summary": "…", "url": "…", "site": "…" } ] }
// 早报封面增加 "steps_yesterday": 9123 | null

// 聊天里新增的 action
// journal_saved：{ "entry": JournalEntry, "created": bool }          → 小条「记进今天的日记 · 心情不错」，点开日记页
// topic_followed / topic_unfollowed：{ "topic": Topic }               → 小条「开始关注：AI 圈新闻，每天早报里给你」
// handoff：交给手机去办的一步
{ "type": "handoff", "kind": "call" | "navigate" | "copy" | "contact",
  "label": "给妈妈打电话",
  "phone": "13800001234",                    // call、contact
  "name": "妈妈",                             // contact、navigate（地点名）
  "address": "上海市徐汇区…",                  // navigate
  "lat": 31.19, "lon": 121.43,               // navigate；没有坐标时为 null，只能复制地址
  "text": "取件码 3-2-1108" }                 // copy
// 卡片：大按钮「拨打 138 0000 1234」→ wx.makePhoneCall；「导航过去」→ wx.openLocation（没坐标就是「复制地址」）；
//       「复制」→ wx.setClipboardData；「存到通讯录」→ wx.addPhoneContact
// 第十四批新增 kind = "mini_program"：跳到别的小程序去办（打车、点外卖、买火车票、交电费……）
{ "type": "handoff", "kind": "mini_program", "label": "打车去虹桥站",
  "app_id": "wx…", "path": "" | "pages/…?…", "name": "滴滴出行",       // name：对方小程序的名字，显示在按钮上
  "text": "虹桥火车站" }                                                // 先复制到剪贴板，跳过去粘贴（对方不一定支持预填）
// 卡片：标题 label；一行小字「会打开「滴滴出行」，目的地已复制，到那边粘贴」；大按钮「打开滴滴出行」
//       → 先 wx.setClipboardData(text)（有 text 时），再 wx.navigateToMiniProgram({ appId, path })；失败 toast「打不开，去微信里搜「滴滴出行」」

// Person 增加 "phone": "13800001234" | "", "address": "…" | ""
```

### 记忆与个性化、健康记录、识图办事、账单导入、有变化才通知、录音纪要（第十四批）

```jsonc
// MemoryItem（「它了解的你」页）：比原来多了来源、范围、用没用过
{ "id": 12, "kind": "preference", "content": "不吃香菜", "importance": 6,
  "source": "chat" | "review" | "page" | "email" | "saved" | "doc" | "journal" | "photo" | "import",
  "source_text": "我不吃香菜啊，上次那家放了好多",      // 记下它时依据的原话（最多 120 字），没有为 ""
  "source_at_text": "11月20日 21:03",
  "scope": { "type": "space" | "goal" | "person", "id": 3, "title": "搬家" } | null,   // 只和某件事/某个人有关的记忆
  "use_count": 5, "last_used_text": "3 天前" | "",        // 回答时用到过几次
  "status": "active" | "archived", "archived_reason": "过期了" | "很久没用到" | "",
  "created_at": ISO, "valid_until": ISO | null }

// GET /api/memories 增加：
{ "groups": [ { "key": "general", "title": "关于你" }, { "key": "space:3", "title": "搬家" }, … ],   // 按范围分组的顺序
  "archived_count": 4 }

// 聊天里每条回答后面多一个 action（存在消息里，翻历史也有）：
{ "type": "memories_used", "items": [ { "id": 12, "content": "不吃香菜" } ] }     // 这次回答参考了哪些关于你的记忆，最多 5 条
// 前端：回答下面一行小字「参考了 2 条关于你的记忆」，点开展开，每条可点进「它了解的你」

// 健康（只做记录和解读，不做诊断；页面底部一行「记录和参考，不能代替医生」）
// HealthMetric
{ "id": 3, "kind": "weight" | "bp" | "glucose" | "heart_rate" | "sleep" | "temperature",
  "value": 62.5, "value2": null,          // bp：value 收缩压、value2 舒张压；sleep：小时
  "unit": "kg", "text": "62.5 kg" | "128/82 mmHg", "measured_at": ISO, "measured_text": "今天 07:30", "note": "" }
// LabReport：体检单、化验单（拍照或 PDF，它抄出指标、标出高低）
{ "id": 5, "title": "2026 年度体检", "date": "2026-11-20", "attachment": Attachment | null,
  "items": [ { "name": "总胆固醇", "value": "5.8", "unit": "mmol/L", "ref": "3.1–5.7", "flag": "high" | "low" | "normal" | "" } ],
  "abnormal_count": 2, "summary": "两项偏高：总胆固醇、甘油三酯……（解读，不是诊断）", "created_at": ISO }
// Meal
{ "id": 9, "meal": "breakfast" | "lunch" | "dinner" | "snack", "items": [ { "name": "牛肉面", "amount": "一碗", "kcal": 550 } ],
  "kcal": 550, "attachment": Attachment | null, "eaten_text": "今天 12:10" }
// Medication
{ "id": 2, "name": "降压药", "dose": "1 片", "times": ["08:00"], "active": true, "reminder_ids": [31] }
// HealthOverview（GET /api/health）
{ "metrics": { "weight": { "latest": HealthMetric | null, "days": [ { "day": "…", "value": 62.4 } ] },   // 最近 30 天
               "bp": { … }, "glucose": { … }, "heart_rate": { … }, "sleep": { … } },
  "steps": Steps | null,
  "reports": [LabReport],          // 最近 5 份，不带 items
  "meals_today": { "kcal": 1320, "items": [Meal] },
  "medications": [Medication] }

// 识图办事：图片附件识别出的「可以办的事」，聊天里它据此出确认卡片（不新增卡片类型）

// 账单导入
// BillImportResult（POST /api/bills/import）
{ "token": "imp_ab12", "source": "wechat" | "alipay" | "card" | "unknown", "period": "2026-08-01 – 2026-10-31",
  "transactions": 312, "spent": 18234.5,
  "candidates": [ { "key": "k1", "name": "腾讯视频 VIP", "amount": 25.0, "cycle": "monthly" | "yearly" | "weekly",
                    "cycle_text": "每月", "count": 3, "last_date": "2026-10-12", "next_due": "2026-11-12",
                    "already": false,            // 已经在固定支出里了
                    "why": "每月 12 号左右扣 25 元，连续 3 个月" } ],
  "top_merchants": [ { "name": "美团", "total": 2310.5, "count": 41 } ] }

// 有变化才通知：自动化新增触发类型
{ "type": "web_change", "url": "https://…", "watch": "这款书架的价格", "condition": "低于 900" | "",
  "every_hours": 6 }
// Automation 增加 "state": { "value": "999 元", "checked_text": "今天 09:00" } | null（只有 web_change 有）
// trigger_text 例：「网页上「这款书架的价格」变了（低于 900 时）」

// Recording：录音纪要
{ "id": 4, "title": "周会", "status": "recording" | "processing" | "done" | "failed",
  "seconds": 1834, "duration_text": "30 分 34 秒", "segments": 4, "created_at": ISO,
  "summary": { "points": ["…"], "decisions": ["…"], "todos": [ { "title": "周五前把报价发给王总", "due": "2026-12-05" | "", "owner": "我" | "" } ] } | null,
  "transcript": "…"（GET 单个时才有）, "doc_id": 120 | null, "error": "" }
```

## 登录与设置

- `POST /api/auth/login` `{ "code": "<wx.login 的 code>" }`
  → `{ "token": "...", "user": User, "config": AppConfig }`
- `GET /api/me` → `{ "user": User, "config": AppConfig }`
- `PATCH /api/me` `{ "timezone"?, "nag_interval_min"?, "nag_max"?, "city"?, "followups"?, "weekly_preview"?, "agent_name"?, "agent_style"?, "user_title"?: "最多 8 字，空字符串为不加称呼", "avatar"?, "onboarded"?, "proactive"?, "quiet_start"?, "quiet_end"?, "briefing"?: bool, "briefing_time"?: "07:30" }` → `{ "user": User, "config": AppConfig }`
- User 增加 `briefing: true`（每天早上做早报）、`briefing_time: "07:30"`

## 聊天

- `GET /api/messages?before_id=<id>&limit=30`
  → `{ "items": [Message], "has_more": true }`，`items` 按 id 升序，是 `before_id` 之前最近的 `limit` 条。不带 `before_id` 取最新一页。
  `actions` 里的 `proposal`、`goal`、`doc`、`item` 会换成当前状态（已删掉的保留当时的样子），`attachment` 的图片链接会换成新签的，重新加载后卡片和实际一致。
- `POST /api/upload` 用 `wx.uploadFile`，文件字段名 `file`，最大 20MB → `{ "attachment": Attachment }`。
  图片和文件先上传，拿到 id 再随消息发出。
- `POST /api/voice` 用 `wx.uploadFile`，字段名 `file`（mp3 / aac / wav，60 秒内）→ `{ "text": "识别出的文字" }`。
  前端按住说话，松手上传，把文字放进输入框或直接发出。
- `POST /api/chat` `{ "text": "...", "attachment_ids"?: [7] }` → `text/event-stream`（有附件时 text 可以为空），事件：

  | event | data | 说明 |
  |---|---|---|
  | `delta` | `{"text": "片段"}` | 回复的增量文字，按顺序拼接 |
  | `action` | `{"type": "...", ...}` | 工具执行结果，见下表 |
  | `blocked` | `{"text": "替换文字"}` | 内容安全检查不通过，前端用这段替换整条回复；后面一定跟着 `done` |
  | `reset` | `{"text": "保留的文字"}` | 它说了「记下了」却没真记、服务端收回重来：前端把已经显示的这条回复换成 `text`（之前几步真正的话，可能为空），后面的 `delta` 接着往上加 |
  | `done` | `{"message_id": 302, "user_message_id": 301, "text": "完整回复"}` | 结束。输入被拦截时两个 id 都是 null |
  | `error` | `{"message": "..."}` | 出错结束 |

  每个事件格式为 `event: <name>\ndata: <json>\n\n`。

  `action` 的 type 和附带字段：

  | type | 字段 | 前端显示 |
  |---|---|---|
  | `reminder_created` / `reminder_updated` / `reminder_cancelled` | `reminder` | 已设、已改、已取消 |
  | `followup_scheduled` | `reminder`（kind=followup） | 「到时我来问你」 |
  | `occurrence_confirmed` / `occurrence_snoozed` | `occurrence` | 已完成、稍后 |
  | `memory_saved` / `memory_forgotten` | `memory: {id, content}` | 记住了、已忘掉 |
  | `list_changed` | `list: "购物"`, `added: ["牛奶"]`, `done: []`, `removed: []` | 清单变动，点开记录页 |
  | `expense_added` | `expense` | 记了一笔 |
  | `habit_created` / `habit_checked` | `habit` | 新习惯、打卡成功 |
  | `invite_created` | `invite` | 带「发给 TA」分享按钮的卡片 |
  | `searched` | `query` | 「查了：xxx」（只做提示） |
  | `proposal_created` | `proposal` | 确认卡片，带「不用 / 好」，可以勾选其中几项 |
  | `proposal_decided` | `proposal` | 确认卡片更新为已办或不用了 |
  | `watch_created` | `reminder`（kind=watch） | 「开始盯着：xxx」 |
  | `task_started` | `task` | 「后台在办：xxx」，点开看板 |
  | `task_done` | `task` | 只出现在推送消息的 actions 里：任务结果卡片（标题 + 结果正文，可展开）；`task.doc_id` 不为空时加「打开文档」 |
  | `intent_created` | `intent` | 「记下约定：提到王总时提醒你……」 |
  | `skill_saved` | `skill` | 「学会了：xxx」 |
  | `profile_updated` | `section`（directives / core） | 「更新了对你的了解」 |
  | `goal_created` | `goal`（带 steps） | 目标卡片：标题、进度、前几步，点开目标页 |
  | `goal_updated` | `goal`（带 steps）、`done: ["步骤标题"]`、`status_changed: bool` | 有 done 时出小条「完成：xxx · 2/6」；目标完成或放弃时出小条；其余只更新已有目标卡片 |
  | `space_created` / `space_updated` | `space`（不带 blocks） | 专属页面卡片：图标、标题、说明、块数，「打开」→ pages/space/index?id= |
  | `budget_set` | `budget`（Budget） | 小条「餐饮预算每月 2000」 |
  | `bill_saved` | `bill`（Bill） | 小条「记下固定支出：房租 每月 5 号 3200」，点开「钱」页 |
  | `list_shared` | `list`、`family` | 小条「「家庭购物」和家人共享了」 |
  | `searched` | `query`、`results: [{ "title", "url", "site" }]`（最多 3 条） | 聊天回答下面的「过程」一行：搜了什么，展开看来源 |
  | `read` | `url`、`title`、`site`、`image`（封面图，可为空） | 链接预览卡片（封面图、标题、站点），点了复制链接 |
  | `weather` | `weather`（Weather，带 days） | 天气卡片：大温度、软陶天气图标、三天预报 |
  | `item_saved` | `item`（SavedItem，不带 content） | 收藏卡片：类型 · 来源、标题、要点（最多 3 行）、标签，点开收藏详情 |
  | `person_saved` | `person`、`created: bool`、`changes: ["记下生日：农历十月初八", "喜欢喝普洱"]` | 小条「记在妈妈名下：喜欢喝普洱」，点开这个人 |
  | `image_created` | `attachment`（Attachment，kind=image）、`prompt` | 图片卡片：大图，点开预览（预览里长按可转发、保存），下面一行小字写 prompt 前 30 字 |
  | `email_found` | `emails: [MailSummary]`、`query` | 邮件列表卡片：最多 5 封（发件人、标题、一行摘要），点一封在聊天里发「看看第 N 封」 |
  | `email_sent` | `to`、`subject` | 小条「邮件已发给 xxx：标题」 |
  | `email_digest` | `emails: [MailSummary + "why": "要在 12 月 8 日前还款"]` | 只出现在推送消息里：「今天邮箱里要看的」卡片，每封一行 + why |
  | `doc_saved` | `doc`（不带 content）、`updated: bool` | 文档卡片：类型、标题、两行预览，「打开」「用 Word 发出去」；updated=true 时标题前写「改好了」 |
  | `code_ran` | 见「第十一批」 | 代码卡片：标题、「Python · 0.8 秒」、可展开的代码、输出（等宽，超 10 行折叠）、画出的图（点开预览）、生成的文件（点开） |
  | `browsed` | `url`、`title`、`site`、`screenshot`、`steps` | 浏览器卡片：顶上一条像浏览器地址栏（站点），截图（裁上半截，点开看全图），标题，走过的几步 |
  | `automation_created` / `automation_updated` | `automation` | 自动化卡片：「当 <trigger_text> → 就 <action>」，开关状态，点开自动化页 |
  | `automation_ran` | `automation`、`run` | 只出现在推送消息里：「自动化「标题」办了」+ summary + 这次做的事（小条），点开自动化页 |
  | `journal_saved` | `entry`、`created` | 小条「记进今天的日记 · 心情不错」，点开 pages/journal/index |
  | `topic_followed` / `topic_unfollowed` | `topic` | 小条「开始关注：xxx，每天早报里给你」/「不再关注：xxx」，点开 pages/topics/index |
  | `handoff` | 见「第十二批」 | 交给手机去办的卡片：拨号、导航、复制、存通讯录 |
  | `memories_used` | `items: [{id, content}]` | 回答下面一行小字「参考了 N 条关于你的记忆」，点开看是哪几条 |
  | `sticker` | `key`、`url`（服务端 `/static/stickers/<key>.png`，360×360） | 记事柴表情包：回复下面一张 240rpx 的小图，不放卡片。服务端按这一轮做了什么挑（设提醒、记账、打卡、早安晚安、谢谢等），3 分钟内最多一张；到点的提醒和第一次追问也会带 |
  | `health_logged` | `metric`（HealthMetric） | 小条「记下血压：128/82 mmHg」，点开健康页 |
  | `meal_logged` | `meal`（Meal） | 小卡片：哪一餐、吃了什么、约多少千卡（参考），点开健康页 |
  | `lab_report_saved` | `report`（LabReport，不带 items） | 卡片：报告标题、日期、「2 项超出参考范围」、解读前两行，「查看」→ pages/health/report?id= |
  | `medication_added` / `medication_stopped` | `medication`（Medication） | 小条「记下在吃的药：降压药，每天 08:00 提醒」/「停了：降压药」 |

  另有 `status` 事件 `{"text": "正在看你发的图…"}`：模型在调用工具或处理附件时发出，前端显示在聊天顶部名字下面；`done` 后恢复常态。

## 看板

- `GET /api/board` → `{ "proposals": [Proposal], "pending": [Occurrence], "tasks": [Task], "watches": [Reminder], "upcoming": [Reminder], "recent": [Occurrence], "goals": [Goal], "todo": [{ "name": "工作", "items": [ListItem] }], "todo_week": [{ "day": "2026-12-10", "count": 3 }], "usage": { "calls": 37, "limit": 400 } }`（todo：清单里排在今天的，加上之前排了日子还没做完的，按用户自己的分组，组按加进来的先后排；今天做完的也在，done=true）
  - `goals`：进行中的目标（不带 steps，带 next_step），下一步有截止日期且最近的排前面，最多 5 个
  - `weather`：`{ "city": "上海", "temp": 14.2, "text": "多云", "icon": "partly", "high": 16, "low": 9, "rain_chance": 20 } | null`（icon 同 Weather）（设了城市才有；第三版视觉放在顶部问候旁边）
  - `proposals`：还在等你点头的确认卡片（status=pending），可在看板上直接「好，办吧 / 不用」
  - `tasks`：排队中、进行中，以及 24 小时内办完或失败的后台任务
  - `usage`：今天已经用了多少次模型调用、每天上限多少（超了会提示明天再来）
  - `watches`：kind=watch 且还在盯的，`upcoming` 里不再包含它们
  - `pending`：已发出等确认的（status=sent），以及稍后再提醒、还没到点的（status=pending）
  - `upcoming`：active 的提醒，按 next_fire_at 升序。每条带 `delivery`：`oa`（到点时服务号窗口还开着）/ `mp`（用订阅消息额度）/ `none`（可能收不到：窗口已关、额度不够），算法见 `services/deliverability.py`
  - `recent`：最近 7 天已确认 / 错过 / 未送达的，按时间倒序，最多 30 条
- `GET /api/occurrences/{id}` → `Occurrence`
- `POST /api/occurrences/{id}/confirm` → `Occurrence`
- `POST /api/occurrences/{id}/snooze` `{ "minutes": 10 }` → `Occurrence`（重新进入 pending，到点再发）
- `PATCH /api/reminders/{id}` `{ "at": "2026-12-12 09:30" }`（一次性的）或 `{ "time": "08:00" }`（重复的，改每次几点）→ `{ "reminder": Reminder, "next": "12月12日（周六）09:30" }`；走 update_reminder，记进「做过的事」
- `DELETE /api/reminders/{id}` → `{ "ok": true }`（状态改为 cancelled）

## 搜索

- `GET /api/search?q=房租` → `{ "query": "房租", "groups": [{ "source": "reminders", "label": "提醒", "items": [{ "title", "snippet", "when", "ref" }] }] }`
  - 组的顺序：reminders、lists、memory、people、saved、docs、journal、files、chat；没结果的组不返回，每组最多 5 条
  - 提醒和清单按字面找；其余用聊天里「回想」那一套（services/recall）；不翻邮件
  - `ref` 按来源：`reminder_id`、`list_name`+`item_id`、`memory_id`、`person_id`、`item_id`（收藏）、`doc_id`、`day`（日记）、`attachment_id`、`message_id`

## 确认卡片

- `POST /api/proposals/{id}/approve` `{ "indexes"?: [0, 1] }`（不传就是全部）→ `{ "proposal": Proposal, "actions": [action 事件] }`
- `POST /api/proposals/{id}/reject` → `{ "proposal": Proposal }`
- 服务号里同样会出确认：回「好」就办，回「不用」就算了。

## 记事柴做过的事

- `GET /api/activities?before_id=&limit=30` → `{ "items": [Activity], "has_more": false }`，新的在前
- `POST /api/activities/{id}/undo` → `{ "activity": Activity }`（取消提醒、删账、删清单项、忘掉记忆、停止盯着、撤回邀请……）
- 聊天里的 action 事件带 `activity_id`（能撤销的才有），聊天小条上的「撤销」直接调上面这个接口；带 `reminder` 的 action 里 reminder 也有 `delivery`

## 记录：清单、账本、习惯

- `GET /api/lists` → `{ "lists": [{ "name": "购物", "items": [ListItem] }] }`，未完成的在前
- `GET /api/lists/day?day=2026-12-11` → `{ "day", "groups": [{ "name": "工作", "items": [ListItem] }] }`：那天要做的，按用户的分组；看今天时带上最近一周没做完的
- `POST /api/focus` `{ "minutes": 5-120, "item_id"?: 12, "title"?: "..." }` → FocusSession `{ id, item_id, title, minutes, status, actual_min, started_at, ends_at, ends_at_ms, now_ms }`（倒计时用 ends_at_ms - now_ms，不受手机时钟影响；服务端同时设一条到点提醒，system_key=focus）
- `GET /api/focus/current` → `{ "session": FocusSession | null }`（进行中的，到点后 30 分钟内还算）
- `POST /api/focus/{id}/finish` `{ "cancelled"?: false, "done_item"?: true }` → `{ "session", "item": ListItem | null }`（提前结束会取消到点提醒；done_item 顺手勾掉那件待办）
- `GET /api/referral` → `{ enabled, code, days, joined, rewarded, earned_days, max_times, can_enter_code }`；`POST /api/referral/code` `{ "code" }` → 同上，或 400 带原因
- `POST /api/auth/login` 可带 `ref`（从分享卡片 `?ref=` 进来时的邀请码），只对新建的账号生效
- `GET /api/insights/heatmap?month=2026-12` → `{ month, label, first_weekday（0=周一）, days: [{day, count, future}], total, max, active_days, prev, next }`：每天做完几件（确认的提醒 + 勾掉的清单项 + 打卡 + 完成的专注）
- `POST /api/lists/items` `{ "list": "购物", "content": "牛奶", "due"?: "2026-12-10" }` → `ListItem`
- `PATCH /api/lists/items/{id}` `{ "done"?: true, "content"?: "...", "due"?: "2026-12-10" 或 "" }` → `ListItem`（due 空字符串 = 不定哪天）
- ListItem 带 `due`（哪天做，用户时区 YYYY-MM-DD，可空）和 `due_text`（今天 / 明天 / 后天 / 已过 2 天 / 12月20日（周六））
- `DELETE /api/lists/items/{id}` → `{ "ok": true }`
- `GET /api/expenses?month=2026-11` → `{ "month": "2026-11", "total": 1234.5, "by_category": [{ "category": "餐饮", "total": 560 }], "items": [Expense] }`
- `POST /api/expenses` `{ "amount": 32.5, "category": "餐饮", "note"?: "", "spent_at"?: ISO }` → `Expense`
- `DELETE /api/expenses/{id}` → `{ "ok": true }`
- `GET /api/habits` → `{ "items": [Habit] }`
- `POST /api/habits` `{ "name": "跑步", "remind_time"?: "07:00" }` → `Habit`
- `POST /api/habits/{id}/checkin` → `Habit`（今天已打过卡则原样返回）
- `DELETE /api/habits/{id}` → `{ "ok": true }`

## 目标

- `GET /api/goals?status=active` → `{ "items": [Goal] }`（status 可为 active / done / dropped / all，默认 active；带 steps）
- `GET /api/goals/{id}` → `Goal`
- `PATCH /api/goals/{id}` `{ "title"?, "why"?, "target_date"?: "2026-12-06" | null, "status"?: "active"|"done"|"dropped", "checkin_days"?: 0-30, "note"? }` → `Goal`
- `DELETE /api/goals/{id}` → `{ "ok": true }`
- `POST /api/goals/{id}/steps` `{ "title": "...", "due"?: "2026-12-01" }` → `Goal`（加在最后）
- `PATCH /api/goals/{id}/steps/{step_id}` `{ "done"?: true, "title"?, "due"?: "..." | null }` → `Goal`
- `DELETE /api/goals/{id}/steps/{step_id}` → `Goal`
- `POST /api/goals/{id}/unstick` → `{ "ok": true }`：卡住了，后台查资料、把下一步拆成小步，结果带确认卡片发到聊天里（服务号窗口有余量也发服务号）。会员功能（不是会员 403），10 分钟内只能要一次（429）。主动检查发现会员的目标卡住时也会自己跑这一步（agent/unstick.py）

## 文档

- `GET /api/docs?q=关键词` → `{ "items": [Document] }`（不带 content，按 updated_at 倒序，最多 100 个；q 可省略）
- `GET /api/docs/{id}` → `Document`（带 content）
- `PATCH /api/docs/{id}` `{ "title"?, "content"? }` → `Document`
- `DELETE /api/docs/{id}` → `{ "ok": true }`
- `GET /api/docs/{id}/file` → Word 文件（.docx）。小程序用 `wx.downloadFile`（header 带同样的 `Authorization: Bearer <token>`）下载后 `wx.openDocument({ fileType: "docx", showMenu: true })`，用户可以从右上角菜单转发给朋友

## 资料（第七批：底栏「资料」）

- `GET /api/library` → 资料页总览：
  ```jsonc
  {
    "counts": { "saved": 12, "docs": 4, "people": 6, "goals": 2, "lists": 9, "habits": 2, "memories": 31,
                "expenses_month": 1234.5 },   // lists 是没完成的清单项数，expenses_month 是本月花了多少
    "upcoming_dates": [ { "person_id": 5, "name": "妈妈", "label": "生日", "next_text": "11月27日（周五）", "days_left": 5, "lunar": true } ],  // 30 天内，最多 3 个
    "recent": [ { "type": "saved" | "doc" | "person", "id": 21, "title": "…", "subtitle": "文章 · 丁香医生", "at": ISO } ],  // 最近 5 条
    "mail": MailAccount | null
  }
  ```

## 收藏

- `GET /api/saved?q=&kind=` → `{ "items": [SavedItem] }`（不带 content，新的在前，最多 100 个；q 搜标题、要点、全文、标签）
- `GET /api/saved/{id}` → `SavedItem`（带 content）
- `PATCH /api/saved/{id}` `{ "title"?, "note"?, "tags"?: [] }` → `SavedItem`
- `DELETE /api/saved/{id}` → `{ "ok": true }`
- 小程序里存东西走聊天：发链接、图片、文件，说「存一下」。服务号里直接转发文章就会存。

## 人

- `GET /api/people` → `{ "items": [Person] }`（最近有日子的在前，其余按更新时间）
- `POST /api/people` `{ "name": "妈妈", "relation"?, "aliases"?, "dates"?: [{label, date, lunar}], "notes"?: [] }` → `Person`
- `GET /api/people/{id}` → `Person`
- `PATCH /api/people/{id}` 同 POST 的字段（给出的字段整体替换），另可传 `"contacted": true`（记一次「今天联系过」）、`"contact_every_days"` → `Person`
- `DELETE /api/people/{id}` → `{ "ok": true }`

## 邮箱

- `GET /api/mail` → `{ "account": MailAccount | null, "providers": [{ "id": "qq", "name": "QQ 邮箱", "domains": ["qq.com", "foxmail.com"], "help": "QQ 邮箱网页版 → 设置 → 账号 → 开启 IMAP/SMTP 服务，生成授权码" }] }`
- `POST /api/mail` `{ "address": "me@qq.com", "secret": "授权码", "imap_host"?, "imap_port"?, "smtp_host"?, "smtp_port"? }` → `{ "account": MailAccount }`。会先试着登录一次，失败返回 400 和原因（如「授权码不对」）。常见邮箱按域名自动填服务器，其它邮箱要填 imap_host / smtp_host
- `PATCH /api/mail` `{ "digest"?: bool, "digest_time"?: "08:30", "can_send"?: bool }` → `{ "account": MailAccount }`
- MailAccount 增加 `can_send: bool`（默认 false：只读，只能找信读信；打开后才能在你点头后替你发信）。`POST /api/mail` 也可以带 `can_send`。
- `DELETE /api/mail` → `{ "ok": true }`（删掉授权码，断开）
- 授权码加密保存，只用来收发这个邮箱；邮件内容只在你问到或每天整理时读取，不保存全文。

## 专属页面

- `GET /api/spaces` → `{ "items": [Space] }`（钉住的在前，再按更新时间）
- `GET /api/spaces/{id}` → `Space`（带 blocks，live 块已经填好实时数据）
- `PATCH /api/spaces/{id}` `{ "title"?, "pinned"?, "icon"?, "description"? }` → `Space`（带 blocks）
- `DELETE /api/spaces/{id}` → `{ "ok": true }`
- `POST /api/spaces/{id}/check` `{ "block_id": "b4", "item_id": "i1", "done": true }` → `Space`（带 blocks）
- `PATCH /api/spaces/{id}/blocks/{block_id}` `{ "text": "..." }`（只用于 notes 块）→ `Space`（带 blocks）
- 新建和大改走聊天：「帮我做个搬家看板」「在搬家页面里加一个搬家公司对比」。

## 日历

- 小程序里任何有时间的东西（提醒、某次到点、人的日子、目标步骤、账单）都可以「加到手机日历」：前端用 `wx.addPhoneCalendar`（一次性）或 `wx.addPhoneRepeatCalendar`（repeat 为 daily/weekly/monthly/yearly 时，repeatInterval 对应 day/week/month/year；workdays 和 hourly 只加下一次）。不需要服务端接口。
- 订阅日历：`GET /api/calendar` → `{ "enabled": true, "url": "https://api.example.com/cal/xxxx.ics", "webcal": "webcal://api.example.com/cal/xxxx.ics" }`（没开时 url 为 null）；`POST /api/calendar` 开启或换新链接（旧链接立即失效）→ 同上；`DELETE /api/calendar` 关闭 → `{ "ok": true }`。日历里有接下来 60 天的提醒、一年内的生日纪念日、目标步骤和账单。

## 钱

- `GET /api/money?month=2026-11` → `{ "month": "2026-11", "total_spent": 6312.5, "budgets": [Budget], "bills": [Bill], "bills_monthly_total": 3456.0, "by_category": [{ "category": "餐饮", "total": 1650.5 }] }`
- `PUT /api/budgets` `{ "category": "餐饮", "amount": 2000 }`（amount 为 0 删除）→ `{ "budgets": [Budget] }`
- `POST /api/bills` `{ "name", "amount", "cycle", "next_due", "category"?, "auto_renew"?, "remind_days_before"?, "note"? }` → `Bill`
- `PATCH /api/bills/{id}`（同上字段）→ `Bill`；`DELETE /api/bills/{id}` → `{ "ok": true }`
- `POST /api/bills/{id}/paid` `{ "record_expense"?: true }` → `Bill`（顺延到下一期，默认同时记一笔账）
- 账单到提醒那天早上 09:00 会推一条消息；自动续费的到期后自动顺延并记账。花到预算的 80% 和 100% 时，主动检查会提一次。

## 家庭

- `GET /api/family` → `{ "family": Family | null }`
- `POST /api/family` `{ "name": "我们家" }` → `{ "family": Family }`（建一个，自己是 owner）
- `POST /api/family/join` `{ "token": "...", "label"?: "老婆" }` → `{ "family": Family }`（label 是其他人怎么称呼你）
- `PATCH /api/family/me` `{ "label": "老婆" }` → `{ "family": Family }`
- `DELETE /api/family/me` → `{ "ok": true }`（退出；owner 退出时家庭解散，共享清单里的东西各自变回自己的）
- `POST /api/family/lists` `{ "name": "家庭购物" }` → `{ "family": Family }`（把这个清单共享给家人，已有的项一起带过去）
- `DELETE /api/family/lists/{name}` → `{ "family": Family }`（取消共享）
- `POST /api/family/invite` → `{ "token": "…", "family": Family }`（owner 换一个新邀请码）
- 共享清单里的项家人都能看、能勾、能删；`GET /api/lists` 会一起返回，`shared: true`。

## 早报

- `GET /api/briefing/today` → `{ "briefing": Briefing | null }`（到了早报时间还没生成就当场生成；没到时间或关掉了为 null）
- `POST /api/briefing/today/read` → `{ "ok": true }`
- 每天 `briefing_time` 后台生成，推一条「今天的早报」，链接到 `pages/briefing/index`

## 它想到的

- `GET /api/ideas` → `{ "items": [Idea] }`（还没处理的，最多 5 个，新的在前）
- `POST /api/ideas/{id}/accept` → kind=task 时 `{ "task": Task }`（已放到后台办）；kind=chat 时 `{ "chat_text": "妈妈生日快到了，按她的喜好帮我挑 3 个礼物" }`（前端填进聊天并发出）
- `POST /api/ideas/{id}/dismiss` → `{ "ok": true }`
- `POST /api/ideas/refresh` → `{ "items": [Idea] }`（重新想一批；6 小时内最多一次，太频繁返回原来的）
- 每天和早报一起生成；3 天没处理的自动过期

## 办事过程

- `GET /api/tasks/{id}` → `Task`（带完整 steps 和 sources；进行中时前端每 3 秒刷新一次）

## 回顾

- `GET /api/insights?range=week|month` → `Insights`

## 帮家人设提醒

- `GET /api/invites` → `{ "items": [Invite] }`（我发起的）
- `GET /api/invites/{token}` → `Invite`
- `POST /api/invites/{token}/accept` → `{ "reminder": Reminder }`
- 分享卡片：页面 `onShareAppMessage` 返回 `{ title: "<from_label>请记事柴提醒你<title>", path: "pages/invite/index?token=<token>" }`。

## 它了解的你（记忆）

- `GET /api/memories?archived=0|1` → `{ "profile": { "directives": "…", "core": "…", "updated_at": ISO }, "items": [MemoryItem], "groups": [...], "archived_count": 4 }`
  - `kind`：fact 事实 / preference 偏好 / event 事件 / plan 计划；默认只返回 active 的，`archived=1` 只返回收起来的；新的在前
  - 收起来的：过期 7 天以上的计划和事件、很久没用到的不重要的事。夜里自动收，不删
- `POST /api/memories/{id}/restore` → `MemoryItem`（放回来）
- `PATCH /api/memories/profile` `{ "directives"?: "…", "core"?: "…" }`（用户直接改画像，超上限返回 400）→ 同 GET 的 profile
- `DELETE /api/memories/{id}` → `{ "ok": true }`

## 后台任务、约定、技能

- `GET /api/tasks` → `{ "items": [Task] }`（最近 20 个，新的在前）
- `DELETE /api/tasks/{id}` → `{ "ok": true }`（取消排队中或进行中的）
- `GET /api/intents` → `{ "items": [StandingIntent] }`；`DELETE /api/intents/{id}` → `{ "ok": true }`
- `GET /api/skills` → `{ "items": [Skill] }`

## 订阅消息额度

用户每次在小程序里点击（发送、确认、设置提醒后的「到点通知我」）时，前端调 `wx.requestSubscribeMessage`，
结果为 `accept` 时上报一次，服务端额度 +1；发订阅消息时 -1。

- `POST /api/subscriptions` `{ "template_id": "...", "accepted": true }` → `{ "credits": 4 }`

## 服务号跳小程序的页面

服务端发出的链接、卡片、订阅消息会打开这些页面，前端必须提供：

- `pages/chat/index`
- `pages/board/index`
- `pages/occurrence/index?id=<occurrence_id>`
- `pages/records/index`（记录页，第七批起不再是 tab 页，从「资料」进入；`?tab=goals|lists|expenses|habits|docs`）
- `pages/goal/index?id=<goal_id>`（目标详情）
- `pages/library/index`（底栏「资料」，tab 页）
- `pages/saved/index`（收藏列表）、`pages/saved/detail?id=<id>`（收藏详情）
- `pages/people/index`（人）、`pages/person/index?id=<id>`（某个人）
- `pages/mail/index`（连接邮箱）
- `pages/space/index?id=<id>`（专属页面）
- `pages/money/index`（钱：预算、固定支出、本月花费）
- `pages/family/index`（家庭）、`pages/family/join?token=<token>`（加入家庭）
- `pages/calendar/index`（订阅日历）
- `pages/briefing/index`（早报，一页页翻）
- `pages/task/index?id=<task_id>`（办事过程）
- `pages/insights/index?range=week|month`（回顾）
- `pages/doc/index?id=<doc_id>`（文档详情）
- `pages/invite/index?token=<token>`
- `pages/onboarding/index`（首次设置；`?edit=1` 从「我的」进来修改）
- `pages/activity/index`（记事柴做过的事）

## 它会做的事

- `GET /api/capabilities` → `Capabilities`

## 自动化

- `GET /api/automations` → `{ "items": [Automation], "examples": [ { "title": "招行账单来了就记下", "trigger_text": "收到招商银行的账单邮件", "action_text": "记成固定支出、到期前一天提醒", "feature": "money", "prompt": "以后收到招商银行的信用卡账单邮件，就帮我记成固定支出，还款日前一天提醒我" } ] }`
  examples 给空状态和列表底部「试试这些」用，点一条 → `app.draftToChat(prompt)`（自动化在聊天里说一句就能建）
- `GET /api/automations/{id}` → `{ "automation": Automation, "runs": [AutomationRun] }`（最近 20 次）
- `PATCH /api/automations/{id}` `{ "enabled"?: bool, "title"?: "..." }` → `Automation`
- `DELETE /api/automations/{id}` → `{ "ok": true }`

## 微信运动

- `POST /api/werun` `{ "code": "wx.login 拿到的 code", "encrypted_data": "…", "iv": "…" }` → `Steps`
  前端顺序：先 `wx.login` 拿 code，再 `wx.getWeRunData` 拿加密数据（顺序反了会用旧的会话密钥加密，解不开）。
  第一次要 `wx.authorize({ scope: 'scope.werun' })`；同步成功后服务端把 `werun` 设为 true。打开「今天」页时如果 `werun` 为 true 且离上次同步超过 30 分钟就同步一次。
- `GET /api/steps` → `Steps`（没同步过时 `today` 为 null）
- `PATCH /api/me` 增加 `werun`（关掉后不再同步，已有数据保留）、`step_goal`（0–50000）

## 日记（晚间复盘）

- `GET /api/journal?before=YYYY-MM-DD&limit=30` → `{ "items": [JournalEntry], "has_more": bool, "today": JournalEntry | null, "today_day": "YYYY-MM-DD" }`（today_day 按账号时区算，日记页以它为「今天」）
- `PUT /api/journal/{day}` `{ "mood"?: 1-5 | null, "text"?: "…" }` → `JournalEntry`（日记页手写；day 只能是今天或过去 7 天）
- `DELETE /api/journal/{day}` → `{ "ok": true }`
- `PATCH /api/me` 增加 `reflection`、`reflection_time`
  到时间（不在免打扰里、服务号窗口开着）推「晚间小结」（services/evening）：今天要做的完成几件、按用户的分组列还剩什么、
  接下来 7 天最近三个提醒、14 天内快到的截止、7 天内身边人的生日纪念日、3 天内要付的固定支出、今天和这个月花了多少；今天剩得多或明天很满时给一句建议，并带一张「挪到哪天」的确认卡片（action
  `proposal_created`，回「好」就办）；最后问一句今天过得怎么样，用户在聊天里回答，它记进当天的日记（已写过日记就不问）。

## 话题订阅

- `GET /api/topics` → `{ "items": [Topic], "examples": [ { "title": "AI 圈新闻", "query": "…" } ] }`（最多 5 个话题）
- `POST /api/topics` `{ "title": "…", "query"?: "…" }` → `Topic`（query 不填就用 title）
- `PATCH /api/topics/{id}` `{ "title"?, "query"?, "enabled"? }` → `Topic`
- `DELETE /api/topics/{id}` → `{ "ok": true }`
- `POST /api/topics/{id}/refresh` → `Topic`（马上查一次；每个话题 1 小时内最多一次）

## 导出和注销

- `GET /api/me/export` → zip 文件（`wx.downloadFile` 带登录头下载，再 `wx.shareFileMessage` 发到「文件传输助手」保存）。
  里面：`README.txt`、`data.json`（资料、记忆、聊天记录、提醒、清单、账、习惯、目标、文档、收藏、人、日记、步数、自动化、话题……）、
  `documents/*.md`、`files/`（还在保留期内的原文件，总共最多 100 MB，超出的只列清单）。10 分钟内最多导出一次。
- `POST /api/me/delete` `{ "confirm": "注销" }` → `{ "ok": true }`。立刻删除这个账号的全部数据和上传的文件，退出家庭（建家庭的人退出时交给最早加入的成员，没人就解散），之后这个微信再进来是新账号。前端删除后清掉本地登录信息、回到首次设置页。

## 健康

- `GET /api/health` → `HealthOverview`
- `POST /api/health/metrics` `{ "kind", "value", "value2"?, "measured_at"?: "YYYY-MM-DD HH:MM", "note"? }` → `HealthMetric`
- `DELETE /api/health/metrics/{id}`、`DELETE /api/health/meals/{id}` → `{ "ok": true }`
- `GET /api/health/metrics?kind=weight&days=90` → `{ "items": [HealthMetric] }`
- `GET /api/health/reports/{id}` → `LabReport`（带 items）；`DELETE /api/health/reports/{id}` → `{ "ok": true }`
- `POST /api/health/reports` `{ "attachment_id": 7, "title"? }` → `LabReport`（拍照或 PDF 上传后调；看图模型抄指标，几十秒）
- `PATCH /api/health/medications/{id}` `{ "active": false }` → `Medication`（停了会取消对应的吃药提醒）
- 其余（记饮食、记用药、记指标）都可以在聊天里说，它用工具记

## 账单导入

- `POST /api/bills/import` 用 `wx.uploadFile`，字段名 `file`（微信或支付宝导出的 csv、xlsx，或带密码的 zip），另带表单字段 `password`（zip 的解压密码，可空）→ `BillImportResult`
  - 怎么拿到账单：微信「我 → 服务 → 钱包 → 账单 → 常见问题 → 下载账单 → 用于个人对账」，发到邮箱后在微信里打开附件转给小程序（`wx.chooseMessageFile`）；支付宝「我的 → 账单 → … → 开具交易流水证明 → 用于个人对账」
  - 解压密码微信是通过「微信支付」服务通知发来的，支付宝是短信；输错返回 400「密码不对」
- `POST /api/bills/import/confirm` `{ "token": "imp_ab12", "keys": ["k1", "k3"] }` → `{ "bills": [Bill] }`（选中的加进固定支出、标自动续费、到期前 2 天提醒；token 30 分钟有效）

## 录音纪要

- `POST /api/recordings` `{ "title"?: "…" }` → `Recording`（status=recording）
- `POST /api/recordings/{id}/segments` 用 `wx.uploadFile`，字段 `file`（mp3，单段最长 10 分钟），表单 `seconds` → `{ "segments": 3, "seconds": 1210 }`
  - 前端用 `RecorderManager`（format mp3、sampleRate 16000、encodeBitRate 48000、duration 600000）；到 10 分钟自动停，上传这一段，马上开始下一段
- `POST /api/recordings/{id}/finish` → `Recording`（status=processing；后台转文字、整理成纪要，几分钟内办完，办完推一条，纪要存成文档，待办出确认卡片）
- `GET /api/recordings` → `{ "items": [Recording] }`；`GET /api/recordings/{id}` → `Recording`（带 transcript）
- `DELETE /api/recordings/{id}` → `{ "ok": true }`（连录音文件一起删）
- `POST /api/recordings/{id}/retry` `{ "accept_partial"?: bool }` → `Recording`（没整理成的再整理一次；没完整提交过的录音 `expected_parts` 为 0，要用户确认后带 `accept_partial: true`，只用已传上来的段，否则 409）

## 给微信 AI（小微）SKILL 调的接口

都要登录（Bearer token），返回里 `text` 是写给用户的话，`page` 是在记事柴里查看的页面。

- `POST /api/skill/reminder` `{ "title", "at"?: "YYYY-MM-DD HH:MM", "repeat"?: Repeat, "note"? }` → `{ "text", "reminder_id", "page" }`
- `GET /api/skill/agenda?days=1` → `{ "text", "items": [{ "title", "when" }], "page" }`
- `POST /api/skill/list` `{ "list"?: "待办", "items": ["…"] }` → `{ "text", "page" }`
- `POST /api/skill/expense` `{ "amount", "category"?, "note"? }` → `{ "text", "page" }`
- `POST /api/skill/ask` `{ "text" }` → `{ "text", "actions": ["reminder_created", …], "page" }`（交给记事柴的 agent，记进聊天记录）

## 会员（小程序虚拟支付）

规则见 [MEMBERSHIP.md](MEMBERSHIP.md)。`MEMBERSHIP_ENABLED=false` 时人人按会员算，`enabled: false`，不显示购买入口。

- `User` 多两个字段：`is_member: bool`、`member_until: ISO | null`；`config.membership: bool`（是否开了会员制）。
- `GET /api/member` → `MemberStatus`：
  ```
  { "enabled": bool, "is_member": bool, "member_until": ISO | null,
    "messages_today": 3, "messages_limit": 5, "messages_left": 2,
    "free_daily_messages": 5, "member_daily_messages": 200,
    "member_features": ["早报", "自动化", …],
    "products": [{ "id": "vip_month", "name": "月卡", "days": 31, "price": 1500 }],   // price 单位分
    "can_buy": bool }   // 虚拟支付配好了才为 true
  ```
- `POST /api/member/orders` `{ "product_id", "code" }` → `{ "out_trade_no", "mode", "sign_data", "pay_sig", "signature" }`
  - `code`：点购买时现调的 `wx.login` 的 code（服务端换 session_key 签名）。
  - 小程序拿到后原样调用：`wx.requestVirtualPayment({ mode, signData: sign_data, paySig: pay_sig, signature })`。`sign_data` 是字符串，**不要再 JSON.stringify 或改动**。
  - 错误码：`-2` 用户取消（不提示），`-1` 支付失败，其他按失败处理。
- `POST /api/member/orders/{out_trade_no}/check` → `MemberStatus` + `"order_status": "created" | "paid" | "refunded" | "closed"`
  - 付款成功回调后调一次；还是 `created` 就隔 2 秒再调，最多再调 5 次。之后后台会继续查，到账以后 `is_member` 变 true。
  - 微信支付失败回调里用 `errCode` 判断，`-2` 是用户取消。
- `GET /api/briefing/today` 免费用户返回 `{ "briefing": null, "member_only": true }`；`POST /api/topics`、`/api/topics/{id}/refresh`、接受「放到后台办」的点子，免费用户 403。
- 聊天里今天的条数用完时，回复带一个动作（流式 `action` 事件，也存在消息的 `actions` 里）：
  `{ "type": "member_limit", …MemberStatus }`（只给免费用户；会员到上限只回一句话）。小程序显示成「开通会员」卡片。
- 工具结果里 `member_only: true` 表示这是会员功能，模型会自己说明。
- `POST /api/recordings` 免费用户返回 403「录音纪要是会员功能」。
