# personal-agent

住在微信里的私人助理：记住你说过的事，帮你设提醒，到点叫你，没确认就追问。
用户在**服务号**里像和朋友发消息一样跟它说话；**小程序**里有聊天、提醒看板、记忆和设置。两边用 UnionID 对到同一个人，共用一份聊天记录。

```
用户 ──服务号消息──► /wechat/oa ──立刻回 success──► 后台：agent ──► 客服消息回复
用户 ──小程序──────► /api/*      （聊天为流式返回）
                         │
                  agent（OpenAI 兼容接口 + 工具：设提醒 / 确认 / 稍后提醒 / 记住 / 忘掉 / 改追问设置）
                         │
                    SQLite（用户、聊天、记忆、提醒、每次到点、订阅额度）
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
- `docs/api.md`：小程序和服务端之间的接口约定。
- `docs/DESIGN.md`：小程序的视觉约定。
- `tools/mp-preview/`：不装微信开发者工具也能在浏览器里看小程序界面（示例数据）。

## 在浏览器里预览小程序

```bash
python3 tools/mp-preview/serve.py
# 打开 http://127.0.0.1:8765/?page=pages/chat/index
# 其他页：pages/board/index、pages/me/index、pages/occurrence/index&id=88
# 聊天页自动发一句：?page=pages/chat/index&send=明晚七点提醒我给妈妈打电话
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
超过 48 小时没说话、也没攒下额度的用户，提醒会记为「未送达」，下次打开看板时能看到。

## 部署前的微信后台配置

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
   - 开发管理 → 服务器域名：request 合法域名加上服务端域名（需 ICP 备案、HTTPS）。
   - 订阅消息：选一个带「事项、时间、备注」的提醒类模板，把模板 ID 和字段名填进 `MP_REMINDER_TEMPLATE_ID`、`MP_REMINDER_TEMPLATE_FIELDS`。
   - 最低基础库设为 2.20.2 以上，流式聊天要用。
   - `miniprogram/config.js` 里的 `API_BASE` 改成服务端域名，`project.config.json` 的 `appid` 改成小程序的 AppID。

## 运行服务端

```bash
cd server
python3 -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -r requirements.txt
cp .env.example .env    # 填好各项
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- **只能开一个进程**（`--workers 1`）。提醒引擎、去重和每个用户的锁都在进程内，多个进程会重复发提醒。
- 前面用 nginx 做 HTTPS。`/api/chat` 是流式返回，要关掉缓冲：

```nginx
location /api/chat {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_buffering off;
    proxy_read_timeout 300s;
}
```

- 数据在 `server/data/agent.db`（SQLite），备份就是拷这个文件。
- 表结构由启动时自动创建；以后改表要加迁移工具（Alembic），现在还没有。

## 还没做的

- 语音：服务号已不再推送语音识别结果，要自己接语音转文字。现在收到语音会请用户打字。
- 付费会员的「会员订阅消息」：订阅期内不限次数，但要先开通虚拟支付，且小程序上线满 90 天。
- 法定节假日和调休：「工作日」现在就是周一到周五。
- 多实例部署、数据库迁移、管理后台。
- 代码还没在真实微信环境里跑过，测试也还没写。
