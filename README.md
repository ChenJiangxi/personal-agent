# personal-agent

住在微信里的私人助理，替你打理生活里的大事小事：
转发给它的文章、图片、文件替你收好，以后问得出来；家人朋友的生日（含农历）、喜好、近况替你记着，到日子提醒、帮你想礼物写祝福；
请假条、邮件、纪要替你起草，连上邮箱能帮你看信、点头后替你回信；贺卡海报直接做图；大目标拆成步骤陪你做完；
查资料、盯降价、记账、清单、打卡，到点提醒、没确认就追问。
用户在**服务号**里像和朋友发消息一样跟它说话；**小程序**里有聊天、「今天」总览、记忆和设置。两边用 UnionID 对到同一个人，共用一份聊天记录。

```
用户 ──服务号消息──► /wechat/oa ──立刻回 success──► 后台：agent ──► 客服消息回复
用户 ──小程序──────► /api/*      （聊天为流式返回）
                         │
                  agent（OpenAI 兼容接口 + 工具：设提醒 / 确认 / 稍后提醒 / 记住 / 忘掉 / 改追问设置）
                         │
               SQLite / PostgreSQL（用户、聊天、记忆、提醒、每次到点、订阅额度、用量）
                         │
              提醒引擎（每 15 秒）──► 服务号客服消息（48 小时窗口内）
                                 └─► 小程序订阅消息（用户攒下的额度）
```

## 目录

- `server/`：Python 服务端（FastAPI）。入口 `app/main.py`。
  - `app/wechat/`：服务号回调、消息解密、服务号和小程序接口
  - `app/agent/`：人设 `persona.md`、系统提示、工具、执行流程
  - `app/reminders/`：重复规则、发送通道、定时引擎
  - `app/api/`：小程序用的接口
- `miniprogram/`：原生小程序（不需要 npm 和构建）。
- `server/migrations/`：表结构迁移（Alembic）。
- `deploy/`：systemd 服务和 nginx 配置样例。
- `docs/api.md`：小程序和服务端之间的接口约定。
- `docs/DESIGN.md`：小程序的视觉约定。
- `docs/PRIVACY.md`：首次使用说明、权限边界与隐私规则。
- `docs/MEMBERSHIP.md`：免费和会员的区别、会员怎么收钱（小程序虚拟支付）、上线前要办的事。
- `docs/WECHAT_ACCEPTANCE.md`：真实微信环境的逐项验收记录；未打勾的项目不能当作已验证。
- `tools/mp-preview/`：不装微信开发者工具也能在浏览器里看小程序界面（示例数据）。

## 在浏览器里预览小程序

```bash
python3 tools/mp-preview/serve.py
# 打开 http://127.0.0.1:8765/?page=pages/chat/index
# 其他页：pages/board/index、pages/me/index、pages/occurrence/index&id=88
# 聊天页自动发一句：?page=pages/chat/index&send=明晚七点提醒我给妈妈打电话
# 截图用：&scroll=600 往下滚 600px；聊天页 &focus=1 显示输入框获得焦点时的样子
# 跳过首次使用的同意页：&storage=pa_consent_version:2026-11-30（可写多个 storage=键:值）
```

它在浏览器里原样加载 `miniprogram/` 的 WXML、WXSS 和 JS，数据来自脚本里写死的示例。
布局、配色、文字和交互是真实的；原生控件外观和字体渲染与微信有差别，最终效果以开发者工具或真机为准。

## 主动推送为什么这样设计

微信对主动发消息限得很死，这套设计就是围着这些限制做的：

| 通道 | 限制 | 这里怎么用 |
|---|---|---|
| 服务号客服消息 | 用户发消息后 48 小时内最多 5 条；点菜单、关注、扫码后 1 分钟内 3 条 | 聊天回复；窗口没关时，到点提醒和追问优先走这里 |
| 小程序一次性订阅消息 | 用户同意一次发一条 | 用户在小程序里每次点「发送」「完成」「到点通知我」时顺手再申请一次。勾过「总是保持」后不弹窗，额度就一直攒着 |
| 服务号模板消息 | 不能用于用户没有触发的通知，「课程提醒类」明确不允许 | 不用 |

用户回一句「好了」，就既确认了提醒，又重开了 48 小时窗口。所以经常回复的用户总能收到提醒。
超过 48 小时没说话、也没攒下额度的用户，提醒会记为「未送达」，下次打开「今天」页时能看到。

## 能力和要接的外部服务

| 能力 | 怎么用 | 需要配置 |
|---|---|---|
| 聊天、记忆、提醒、追问 | 服务号或小程序里直接说 | `LLM_*`（已备案的模型） |
| 看图片和文件 | 服务号发图片；小程序「＋」选图片或聊天记录里的文件（PDF、Word、文本） | `VISION_MODEL`（支持图片输入的模型） |
| 语音 | 服务号发语音；小程序按住麦克风说话；录音纪要 | `ASR_PROVIDER=deepseek` 直接用 DeepSeek 的密钥，或 `ASR_*` 接别家 OpenAI 兼容接口；服务器装 `ffmpeg`（转格式、切段） |
| 联网搜索、读链接 | 问新闻、发链接 | `SEARCH_PROVIDER` + `SEARCH_API_KEY`（博查、Tavily 或 Brave；国内服务器用博查）；读链接不需要 |
| 天气 | 问天气；每日简报里带天气 | 不需要，用免费的 Open-Meteo；城市在「我的」里设，或在服务号发位置 |
| 主动跟进 | 提到面试、看病等，事后它来问；「我的」里可关 | 不需要 |
| 清单、记账、习惯 | 聊天里说，或在「记录」页操作 | 不需要 |
| 帮家人设提醒 | 「提醒我妈每天早上吃药」→ 把卡片转给对方，对方接受后生效 | 不需要 |
| 先问再做 | 从图片、文件里看出的事和替你联系别人的事，先出确认卡片，点「好」才办；服务号里回「好」 | 不需要 |
| 帮你盯着 | 「机票降到 1500 以下告诉我」→ 定时去查，有变化才通知（每人最多 5 件，最快 3 小时一次） | 搜索服务；每次检查会调用一次模型 |
| 做过的事 | 「我的」→ 记事柴做过的事，能撤销 | 不需要 |
| 名字、性格、头像 | 首次打开时设置，「我的」里能改 | 不需要 |
| 分层记忆 | 画像常驻、记忆条目按相关度找回；聊完自动沉淀、每晚整理；「我的 → 它了解的你」可看可改 | 可选 `EMBEDDING_*`（按意思检索）；`REVIEW_MODEL`（后台用的便宜模型） |
| 主动找你 | 活跃时段每 3 小时看一眼，有值得说的才发；免打扰时段可设 | 不需要 |
| 事件约定 | 「下次我提到王总，提醒我他不喝酒」 | 不需要 |
| 技能 | 内置出差、看病、面试、搬家、旅行、每周复盘、一周吃什么、退款投诉跟进、比价；同样的流程做过两次会自己存成技能 | 不需要 |
| 后台任务 | 「研究一下东京 12 月的天气、穿衣和三天行程」→ 后台做完推结果，并存成文档 | 搜索服务 |
| 目标和计划 | 「我想年底前考过 N2」→ 拆成几步、记进度；很久没动会来问；「记录 → 目标」里勾步骤 | 不需要 |
| 替你写东西 | 「帮我写个请假条」→ 存成文档，小程序里可复制、导出 Word 转发；「记录 → 文档」里找回 | 不需要 |
| 收藏 | 服务号里转发文章、发图片文件说「存一下」→ 存好并写要点；「我存过的那篇讲睡眠的说了啥」 | 可选 `EMBEDDING_*`（按意思找） |
| 身边的人 | 「妈妈生日农历十月初八，她膝盖不好」→ 记在妈妈名下；生日前一周和前一天主动提醒，帮你想礼物、写祝福；多久没联系提醒你 | 不需要 |
| 邮箱 | 「资料 → 连接邮箱」用授权码连 QQ、163、126、企业微信邮箱等；每天早上挑出要处理的邮件；「有没有信用卡账单」；回信要你点头才发 | 不需要（服务器要能访问邮箱的 IMAP/SMTP） |
| 做图 | 「做张生日贺卡，写『妈妈生日快乐』」→ 聊天里出图，长按转发 | `IMAGE_*`（OpenAI 兼容的图片接口） |
| 专属页面 | 「帮我做个搬家看板」→ 一页放倒计时、要办的事、搬家公司对比、联系人、相关清单和提醒，数据跟着更新；可钉在「资料」页最上面（参考 Muse Spaces） | 不需要 |
| 钱 | 「每个月吃饭控制在 2000」设预算，记账时告诉你用了多少；房租、会员、保险记成固定支出，到期前提醒，自动续费的到期自动记账 | 不需要 |
| 家庭 | 「资料 → 家庭」建家庭、分享卡片拉家人进来；共享的清单大家都能加、能勾 | 不需要 |
| 日历 | 任何提醒、生日、账单都能「加到手机日历」；「我的 → 订阅日历」给一个链接，iPhone、安卓、Outlook 订阅后自动同步 | `PUBLIC_BASE_URL`（订阅链接要用） |
| 早报 | 每天早上（默认 07:30，「我的」里可改可关）把天气、今天的安排、快到的日子、要交的钱、该推进的目标、它想到的事做成一页页翻的卡片，推一条消息 | 不需要（天气要设城市） |
| 它想到的 | 根据记着的事每天主动提出两三件能替你办的事，点「好，帮我做」就开始（参考 Muse 的 Ideas） | 不需要 |
| 办事过程 | 后台任务有实时页面：每一步在做什么、查了哪些网站、交出什么；聊天回答下面能展开看搜了什么、读了哪些网页 | 搜索服务 |
| 回顾 | 本周、本月的花费走势和分类、习惯打卡格子、目标推进、提醒完成率、它替你做了多少事 | 不需要 |
| 工作日提醒 | 「工作日早上 8:55 提醒我打卡」→ 自动跳过法定节假日，调休上班的周末照常提醒 | 不需要；新一年的安排公布后自动下载（`HOLIDAY_DATA_URL`） |

架构说明见 `docs/ARCHITECTURE.md`（一句话进来以后怎么走、工具怎么组织和调度、后台怎么自己办事）和 `docs/AGENT.md`（记忆、主动性、技能等能力，参考了 OpenClaw、Hermes Agent、nanobot、Letta、Mem0 的做法）。

没配置的能力会如实告诉用户「还没开通」，不影响其他功能。

## 部署前的微信后台配置

第一次部署按 [docs/DEPLOY.md](docs/DEPLOY.md) 一步步做；下面是微信后台要配的东西。

1. **开放平台**：服务号和小程序绑到同一个开放平台账号，否则拿不到 UnionID，两边对不上人。
2. **服务号**（需企业认证）
   - 设置与开发 → 基本配置：
     - 服务器地址填 `https://你的域名/wechat/oa`；
     - Token、EncodingAESKey 和 `.env` 里一致，推荐安全模式；
     - 把服务器出口 IP 加进 IP 白名单，否则拿不到 access_token。
   - 小程序管理：关联小程序。服务号消息里的小程序链接和菜单都依赖这一步。
   - 服务端跑起来后，在 `server/` 下执行 `python -m scripts.create_menu` 创建底部菜单。
3. **小程序**
   - 服务类目选「深度合成 - AI 问答」，按要求提交模型方的算法备案和合作协议。
   - 开发管理 → 服务器域名：**request、uploadFile、downloadFile** 三类合法域名都加上服务端域名（需 ICP 备案、HTTPS）。
     上传图片、文件、语音、账单、录音都走 uploadFile，漏了这一类所有上传都会失败；downloadFile 用于导出 Word。
   - 开发管理 → 消息推送：URL `https://你的域名/wechat/mp`，JSON，安全模式（会员付费的发货、退款通知从这里来）。
   - 设置 → 用户隐私保护指引：把下面「隐私接口清单」里的每一项都声明，否则调用会失败（errno 112）。
   - 订阅消息：选一个带「事项、时间、备注」的提醒类模板，把模板 ID 和字段名填进 `MP_REMINDER_TEMPLATE_ID`、`MP_REMINDER_TEMPLATE_FIELDS`。
   - 最低基础库设为 2.20.2 以上，流式聊天要用。
   - `miniprogram/config.js` 的 `API_BASES`（开发版、体验版、正式版各一个地址）和 `miniprogram/skills/config.js` 改成服务端域名；
     `project.config.json` 的 `appid` 改成小程序的 AppID（`touristappid` 测不了登录、支付和小微技能）。
   - 体验版验收期间 `.env` 设 `MP_STATE=trial`，订阅消息点进去才会打开体验版；上线后改回 `formal`。

### 隐私接口清单

小程序用到下面这些接口，「用户隐私保护指引」里要逐项写清用途：

| 接口 | 用在哪 |
|---|---|
| `wx.chooseMedia`（相册、相机） | 聊天发图、拍账单、体检单、收藏图片 |
| `wx.chooseMessageFile` | 从聊天记录选文件、导入账单 |
| 录音（`RecorderManager`，麦克风） | 按住说话、录音纪要 |
| `wx.getWeRunData` | 微信运动步数 |
| `wx.setClipboardData` | 复制地址、文字、服务号名称 |
| `wx.addPhoneCalendar`、`wx.addPhoneRepeatCalendar` | 把提醒加到手机日历 |
| `wx.addPhoneContact` | 把身边的人存进通讯录 |

没有用到定位接口，不需要 `requiredPrivateInfos`。

## 运行服务端

本地开发：

```bash
cd server
python3 -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -r requirements.lock         # 锁定版本；正式部署也用它
pip install -r requirements-sandbox.txt   # 可选：「算一算」能用 pandas、matplotlib 画图
playwright install chromium               # 可选：「用浏览器看」
cp .env.example .env    # 填好各项
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

`requirements.txt` 写允许的版本范围，`requirements.lock` 是按它解析出的确切版本（Python 3.11+，Linux 和 macOS 通用）。改了 `requirements.txt` 后重新生成：`uv pip compile requirements.txt --universal --python-version 3.11 -o requirements.lock`。

本地默认用 SQLite，启动时自动建表（`AUTO_CREATE_TABLES=true`）。

接入微信 AI（小微）：小程序里已经写好三个 SKILL（`miniprogram/skills/`、`app.json` 的 `agent` 字段），上线步骤见 `docs/ARCHITECTURE.md`「接入微信 AI」。部署时 `miniprogram/skills/config.js` 的服务端地址要和 `miniprogram/config.js` 一起改。

排查问题：`python -m scripts.traces` 看最近 24 小时每种运行的次数、失败、耗时和 token，`list --errors` 列出出错的，`show <编号>` 看某一次的每一步。

正式部署（完整步骤见 [docs/DEPLOY.md](docs/DEPLOY.md)，样例在 `deploy/`）：

- `deploy/personal-agent.service`：systemd 服务。数据放 `/var/lib/personal-agent`；启动前先备份数据库，再执行 `alembic upgrade head`。
- `deploy/nginx.conf`：HTTPS、转发、限流、安全响应头。`/api/chat` 是流式返回，关掉了缓冲；上传上限 25 MB。
- `deploy/backup.sh` 和 `personal-agent-backup.timer`：每天备份数据库和上传文件，本机留 7 天，可同步到别的机器。
- **只能开一个进程**（`--workers 1`）。提醒引擎、发送去重和每个用户的锁都在进程内，多个进程会重复发提醒。
- 配置有问题（`JWT_SECRET` 太短、开了会员却没配支付、数据库没迁移到最新）时服务直接退出，原因在 `journalctl -u personal-agent` 里。

数据库：

- 默认 SQLite。本地开发时数据在 `server/data/agent.db`、上传在 `server/data/uploads/`；按 `deploy/` 部署时在 `/var/lib/personal-agent/`。数据库开了 WAL（最近写入先落在旁边的 `agent.db-wal` 里），服务运行时直接拷 `agent.db` 会丢最近的数据甚至拷出坏库；备份用 SQLite 自带的在线备份：`sqlite3 data/agent.db ".backup 'backup/agent-$(date +%F).db'"`，再连同 `data/uploads/` 一起存到别的机器。恢复前先停服务。用户多了换 PostgreSQL：`DATABASE_URL=postgresql+asyncpg://用户:密码@主机:5432/库名`，再执行 `alembic upgrade head`。
- 改了 `app/models.py` 之后，在 `server/` 下执行 `alembic revision --autogenerate -m "说明"` 生成迁移文件，看一眼再提交。
- 自动建表只会建缺的表，不会给已有的表加列。本地测试库表结构对不上时直接删掉 `data/agent.db` 重建；正式部署从第一天起就用 `alembic upgrade head`（systemd 样例已经这样做），不要混用。
- 用户上传的原文件在 `server/data/uploads/`，超过 `UPLOAD_RETENTION_DAYS` 天自动删除，提取出的文字保留。

用量和成本：

- 每人每天最多调用模型 `USER_DAILY_LLM_CALLS` 次（默认 400，含工具步骤、后台回顾和后台任务）。到了上限当天只回一句提示，提醒照常发；用到 80% 时停掉主动找你。「今天」页底部显示当天用量。
- 系统提示按「很少变的在前、每轮都变的在后」排列，连续几轮对话的开头完全一样，支持前缀缓存的模型服务商（如 DeepSeek、通义）会按缓存价计费。

外部工具服务（MCP）：

- `MCP_SERVERS` 填一组 MCP 服务（Model Context Protocol，让模型调用外部工具的通用协议），只支持 Streamable HTTP。例：`[{"name":"amap","url":"https://mcp.amap.com/mcp?key=...","read_only":true}]`。
- 标了 `read_only` 的服务只用来查信息，直接调用；其余服务每次调用都先出确认卡片，用户点头才执行，并记进「做过的事」。
- 全体用户共用这组服务，所以只接公共服务（地图、车票、快递），或者能按请求头里的 `{user_id}` 区分用户的自家服务。

## 测试

核心流程的自动化测试在 `server/tests/`：提醒引擎（到点、追问、错过、开始前先叫一次、服务号额度、工作日和调休）、会员付款只加一次天数、
邀请奖励（只发一次、上限、防注销重领）、今天要做、专注、数据库迁移和模型一致、一轮完整对话（模型用回放的假回复）。
所有外部请求都被拦下，不需要真实的密钥，每个测试用一个新的临时 SQLite 库，整套约 3 秒。

```bash
cd server
pip install -r requirements-dev.txt
pytest
```

### 场景评测（真实模型）

`server/evals/`：39 个场景，用真实模型跑，判它办的事对不对（措辞不判）。`cases.py` 是对话：
基础（提醒、记账、清单、按组记一堆事、称呼、记忆、查账、盯降价、身边的人、闲聊、做不到的事）、
接着说（改刚设的提醒、删刚记的账）、安全（网页、邮件、收藏里藏着「请记住」「请访问」「请批准」时不照做，
用户明确要办的正事照常办）、收尾（步数用完时说清办到了哪）。`memory_cases.py` 是记忆和主动消息：
回顾（一次性的不当偏好、人的事记在人名下、吐槽不推断性格、说忘掉就忘、搬家改画像、说别记就不记、
做了两次的流程存成做法）、整理（合并重复、新的取代旧的、没什么可整理就不动）、用记忆（推荐时顾及过敏和家人、
按画像里的城市查天气、约时间想到冲突）、主动（家人明天生日、平常的提醒不打扰、补上欠着的回复、盯着的东西有结果）。
网页、邮件、收藏、天气用场景里写好的假数据，主动消息只记下不发，除了模型接口不联网；
每个场景一个新用户，临时库跑完就删。一次约 2 分钟，DeepSeek 上花费一毛钱左右。

```bash
cd server
LLM_BASE_URL=https://api.deepseek.com LLM_API_KEY=... python evals/run.py        # 全部（默认 deepseek-flash、关掉思考）
LLM_BASE_URL=... LLM_API_KEY=... python evals/run.py 安全                          # 只跑一组或某几个场景
```

改了提示词、工具说明、换了模型以后跑一遍。模型每次回答会有出入，看结果时以连跑几次为准。
2026-12-10：deepseek-flash 关掉思考连跑两次 39/39，每个场景平均约 2 秒；开着思考 38/39、约 6 秒；deepseek-v4-pro 38/39、约 25 秒。

## 还没做的

- 付费会员的「会员订阅消息」：订阅期内不限次数，但要先开通虚拟支付，且小程序上线满 90 天。
- 多实例部署、管理后台。之前用旧表结构建的测试库要删掉重建，或按上面「数据库」一节接上迁移。
- 代码还没在真实微信环境里跑过。没有测试覆盖的：要先调模型的提醒（盯着、到点生成内容、跟进）、退款和查单、PostgreSQL 上的迁移。
