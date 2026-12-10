<div align="center">

<img src="docs/media/hero.jpg" alt="记事柴小程序三屏界面预览：今日总览、对话自动记账设提醒、人设与追问设置" width="100%">

# 记事柴 · Personal Agent

**住在微信里的私人助理，替你打理生活里的大事小事。**<br>
在服务号里像给朋友发消息一样随口托付，在小程序里看「今天」总览、早报、记忆和进度；两边以 UnionID 互通，共用一份对话与记忆。

[浏览器预览小程序](#在浏览器里预览小程序) &nbsp;·&nbsp; [核心能力](#核心能力) &nbsp;·&nbsp; [架构与评测](#架构与场景评测) &nbsp;·&nbsp; [开发与微信部署文档](docs/DEVELOPMENT.md)

<sub>A personal AI assistant living inside WeChat (Official Account + native Mini Program): reminders with follow-ups, layered memory, email/bill automation, morning briefings, and goal breakdown.</sub>

</div>

---

## 核心能力

| 场景 | 你随口说一句 | 记事柴替你办 |
| --- | --- | --- |
| **提醒与追问** | 「工作日早上 8:55 提醒我打卡」「下周三下午 3 点开会」 | 自动跳过法定节假日与调休、会前提前叫你准备；需确认事项没回就按节奏追问 |
| **帮家人设提醒** | 「提醒我妈每天早上吃药」 | 生成转发卡片发给家人，对方点接受即生效 |
| **身边的人** | 「妈妈生日农历十月初八，她膝盖不好」 | 记在对应联系人名下；农历生日前一周与前一天提醒，帮想礼物、写祝福 |
| **账单与邮箱** | 连上 QQ / 163 / 企业微信邮箱，收到招行账单自动提醒 | 每日挑出待处理邮件、自动记固定支出并设还款提醒；代写回信需你点头才发出 |
| **收藏与文档** | 服务号转发文章、图片、PDF / Word 说「存一下」 | 提取要点存入收藏，随时按语义问得出来；起草请假条、纪要可一键导出 Word |
| **盯降价与后台调研** | 「机票降到 1500 以下告诉我」「帮我研究东京 12 月三天行程」 | 定时巡检有变化才通知；调研任务在后台跑完推送结构化文档，过程可展开回看 |
| **早报、目标与专属看板** | 「年底前考过 N2」「帮我做个搬家看板」 | 每天早报汇总天气、日程、账单与推进项；大目标拆步跟进，复杂事项可钉专属看板 |
| **安全边界（先问再做）** | 从外部网页、图片、文件、邮件提取到动作或对外联系 | 自动拦截静默修改，弹出确认卡片，由你点「好」后执行；全部操作可追溯、可撤销 |

## 双端协同设计

- **服务号**（`POST /wechat/oa`）：像聊微信一样直接发文字、语音、图片、文章链接；48 小时客服消息窗口内优先实时推送提醒与追问。
- **原生小程序**（`miniprogram/`，零构建依赖）：提供流式聊天、「今天」早报与确认卡、分层长期记忆编辑、回顾热力图与订阅消息攒额。
- **分层记忆 + 前缀缓存**：稳定画像与检索记忆分层组织，系统提示按「静态在前、动态在后」排布以利用模型前缀缓存；外部工具支持 Streamable HTTP MCP 扩展。

## 在浏览器里预览小程序

无需安装微信开发者工具，直接运行内置预览服务即可在浏览器中查看真实的 `miniprogram/` WXML / WXSS 页面：

```bash
python3 tools/mp-preview/serve.py
# 访问 http://127.0.0.1:8765/?page=pages/chat/index
# 其他页面：pages/board/index · pages/me/index · pages/occurrence/index&id=88
# 跳过首次同意页：&storage=pa_consent_version:2026-11-30
```

> 注：内置浏览器预览仅用于查看页面结构与样式；涉及微信登录、订阅消息、语音与真实交互时，需通过微信开发者工具在**手机真机**上预览与验收（清单见 [`docs/WECHAT_ACCEPTANCE.md`](docs/WECHAT_ACCEPTANCE.md)）。

## 本地运行服务端

```bash
cd server
python3 -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -r requirements.lock
cp .env.example .env                                 # 填入 LLM 与可选视觉/语音/搜索配置
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

> 进程内维护提醒引擎与单用户锁，服务端须保持 `--workers 1`。未配置的外部能力会自动友好降级，不影响核心聊天、提醒与记忆。

## 架构与场景评测

- **单元测试**：`cd server && pytest`（覆盖提醒引擎、工作日调休、会员/邀请幂等、迁移一致性与对话回放，无外部依赖，约 3 秒完成）。
- **真实模型场景评测**（`server/evals/`，60 个端到端场景，另有 `evals/multiturn.py` 起真服务端连着聊两天）：覆盖提醒、记账、连续追改、记忆沉淀/遗忘/整理、主动消息、防提示词注入安全边界，以及精细记忆（新旧说法、问「以前」、相对日期写成具体日期、没记过不编、追问里的指代、换了说法也找得到），以及相对日期、记忆不把建议当事实、隔天接着聊、危机回应。2026-12-11 在 `deepseek-flash`（非思考）下通过 **59/60**：没过的「从公司名想到公司」在改动前后的代码上都是约一半通过，靠写入时配的检索词里有没有「公司」，待改。
- **深入文档**：
  - 完整开发配置、微信开放平台/服务号/小程序后台清单、隐私接口声明、WAL 备份与部署：[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md)
  - Agent 执行链路、安全边界与记忆机制：[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/AGENT.md`](docs/AGENT.md)
  - 视觉规范、隐私规则与真机验收清单：[`docs/DESIGN.md`](docs/DESIGN.md) · [`docs/PRIVACY.md`](docs/PRIVACY.md) · [`docs/WECHAT_ACCEPTANCE.md`](docs/WECHAT_ACCEPTANCE.md)
