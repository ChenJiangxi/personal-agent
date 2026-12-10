# 开发、微信后台配置与运维说明

## 项目架构

```text
用户 ──服务号消息──► /wechat/oa ──立刻回 success──► 后台：agent ──► 客服消息回复
用户 ──小程序──────► /api/*      （聊天为流式返回）
                         │
                  agent（OpenAI 兼容接口 + 工具集：提醒 / 记忆 / 文档 / 账本 / 邮件 / 后台任务 / MCP）
                         │
               SQLite / PostgreSQL（用户、聊天、记忆、提醒、到点记录、订阅额度、用量）
                         │
              提醒引擎（每 15 秒）──► 服务号客服消息（48 小时窗口内）
                                 └─► 小程序订阅消息（用户攒下的额度）
```

### 目录结构

- `server/`：Python FastAPI 服务端（入口 `app/main.py`）
  - `app/wechat/`：服务号回调、消息加解密、服务号与小程序接口
  - `app/agent/`：人设 `persona.md`、系统提示、工具与执行循环
  - `app/reminders/`：重复规则、发送通道与定时引擎
  - `app/api/`：小程序接口
- `miniprogram/`：原生微信小程序（无需 npm 与构建）
- `server/migrations/`：Alembic 数据库迁移
- `deploy/`：systemd 服务、nginx 样例与每日备份定时器
- `tools/mp-preview/`：浏览器端小程序预览服务器

## 微信主动推送通道策略

| 通道 | 平台限制 | 使用方式 |
| --- | --- | --- |
| 服务号客服消息 | 用户发消息后 48 小时内最多 5 条；菜单/关注/扫码后 1 分钟内 3 条 | 聊天回复；窗口有效时优先推送提醒与追问 |
| 小程序一次性订阅消息 | 用户每同意一次发一条 | 用户在小程序点「发送」「完成」「到点通知我」时顺手申请；勾选「总是保持」后持续攒额 |
| 服务号模板消息 | 不允许用于无触发通知与课程类提醒 | 不使用 |

用户回复「好了」既确认提醒又重新打开 48 小时窗口；超过窗口且无订阅额度时，提醒记为「未送达」并在下次打开「今天」页展示。

## 能力与外部服务配置清单

| 能力 | 使用方式 | 所需配置 |
| --- | --- | --- |
| 聊天、记忆、提醒、追问 | 服务号或小程序直接说 | `LLM_*`（已备案模型） |
| 看图与读文件 | 服务号发图；小程序选图或微信聊天文件（PDF/Word/文本） | `VISION_MODEL` |
| 语音 | 服务号语音 / 小程序按住说话 / 录音纪要 | `ASR_PROVIDER=deepseek`（复用 DeepSeek 密钥）或 `ASR_*` OpenAI 兼容接口 + 服务器安装 `ffmpeg`（转格式、切段） |
| 联网搜索、盯降价、后台调研 | 问新闻、发链接或设定盯价条件 | `SEARCH_PROVIDER` + `SEARCH_API_KEY`（博查 / Tavily / Brave；国内正式上线用博查） |
| 语义检索与夜间记忆整理 | 收藏与分层记忆召回 | 可选 `EMBEDDING_*`、`REVIEW_MODEL` |
| 生成贺卡与海报 | 聊天里直接出图 | `IMAGE_*`（OpenAI 兼容生图接口） |
| 手机日历订阅 | 「我的 → 订阅日历」生成 ICS 链接 | `PUBLIC_BASE_URL` |
| 外部工具扩展（MCP） | 地图、车票、快递等 Streamable HTTP MCP 服务 | `MCP_SERVERS`（非 `read_only` 工具自动走确认卡） |

> 天气（Open-Meteo）、工作日节假日跳休、清单、记账、习惯、联系人、专属看板、早报、邮箱（IMAP/SMTP 授权码）均无需额外付费第三方 API。

## 微信后台部署前配置

完整步骤见 [`docs/DEPLOY.md`](DEPLOY.md)：

1. **微信开放平台**：将服务号与小程序绑定到同一开放平台账号以获取 `UnionID`。
2. **服务号（需企业认证）**：
   - 基本配置填写 `https://你的域名/wechat/oa`，配置 Token、EncodingAESKey（安全模式）与出口 IP 白名单。
   - 关联小程序；服务端启动后执行 `python -m scripts.create_menu` 创建菜单。
3. **小程序**：
   - 服务类目选「深度合成 - AI 问答」，提交算法备案与合作协议。
   - 合法域名同时配置 `request`、`uploadFile`、`downloadFile`（HTTPS 且已完成 ICP 备案）。
   - 消息推送填 `https://你的域名/wechat/mp`（JSON 安全模式）。
   - 最低基础库 `>= 2.20.2`；更新 `miniprogram/config.js`、`miniprogram/skills/config.js` 及 `project.config.json` 中的 `appid`。
   - 体验版验收期设 `MP_STATE=trial`，正式上线改 `formal`。

### 隐私接口声明清单

在小程序「用户隐私保护指引」中逐项声明：

| 接口 | 用途 |
| --- | --- |
| `wx.chooseMedia` | 聊天发图、拍账单、体检单、收藏图片 |
| `wx.chooseMessageFile` | 从聊天记录选择文件与导入账单 |
| `RecorderManager` | 按住说话与录音纪要 |
| `wx.getWeRunData` | 微信运动步数 |
| `wx.setClipboardData` | 复制地址、文字与服务号名称 |
| `wx.addPhoneCalendar` / `wx.addPhoneRepeatCalendar` | 将提醒写入手机日历 |
| `wx.addPhoneContact` | 将联系人存入通讯录 |

未使用定位接口，无需配置 `requiredPrivateInfos`。

## 服务端运行、数据库与运维

```bash
cd server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.lock
pip install -r requirements-sandbox.txt   # 可选：pandas / matplotlib 数据分析与画图
playwright install chromium               # 可选：浏览器读网页
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- **数据库与备份**：默认 SQLite（WAL 模式），正式环境通过 `alembic upgrade head` 迁移；热备须使用 `sqlite3 data/agent.db ".backup '...'"`，不可直接拷贝运行中的 `.db` 文件。高并发可切 `DATABASE_URL=postgresql+asyncpg://...`。
- **正式部署**：参考 `deploy/personal-agent.service`、`deploy/nginx.conf`（`/api/chat` 关闭缓冲、上传上限 25 MB）与 `deploy/backup.sh`。
- **排查与用量**：`python -m scripts.traces` 查看最近 24 小时运行次数、错误与 token 消耗；`USER_DAILY_LLM_CALLS` 控制单用户每日上限（默认 400 次）。

## 测试与场景评测

```bash
# 单元测试（约 3 秒，全本地临时库）
cd server
pip install -r requirements-dev.txt
pytest

# 真实模型 39 场景评测
LLM_BASE_URL=https://api.deepseek.com LLM_API_KEY=... python evals/run.py
LLM_BASE_URL=... LLM_API_KEY=... python evals/run.py 安全
```

## 当前边界与待办

- 尚未在真实微信生产环境完成全量验收（逐项状态见 [`docs/WECHAT_ACCEPTANCE.md`](WECHAT_ACCEPTANCE.md)）。
- 付费会员的「会员订阅消息」需小程序上线满 90 天并开通虚拟支付后接入。
- 多实例部署、管理后台及 PostgreSQL 迁移测试待后续补齐。
