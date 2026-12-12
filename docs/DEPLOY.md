# 第一次部署

按顺序做。约定：代码在 `/srv/personal-agent`（归 root，服务只读），数据在 `/var/lib/personal-agent`（归 `agent`），
服务跑在本机 8000 端口，nginx 在前面做 HTTPS。微信后台要配的东西见 README「部署前的微信后台配置」。

## 1. 主机

- Linux（以 Ubuntu 24.04 / Debian 12 为例），2 核 4 GB 起；「用浏览器看」和 docker 沙箱各要 1 GB 左右内存。
- 小程序要求合法域名已 ICP 备案，所以服务器和域名要在大陆备案；服务号要把服务器出口 IP 加进 IP 白名单。
- 只能跑**一个进程**：提醒引擎、发送去重、每个用户的锁都在进程内。不要开多个 worker，也不要部署两台。

## 2. 系统依赖

```bash
sudo apt update
sudo apt install -y python3 python3-venv sqlite3 ffmpeg nginx git fonts-noto-cjk rsync
# 「算一算」二选一：docker（推荐）或 bubblewrap（CODE_SANDBOX=local）
sudo apt install -y docker.io        # 或：sudo apt install -y bubblewrap
```

- Python 要 3.11 以上（代码用了 `asyncio.timeout`）：Ubuntu 24.04 自带 3.12、Debian 12 自带 3.11 都行；Ubuntu 22.04 自带 3.10，要另装。
- 国内网络：PyPI 用镜像（`pip install -i https://pypi.tuna.tsinghua.edu.cn/simple …`）；docker 配 registry 镜像；
  Playwright 下载浏览器时设 `PLAYWRIGHT_DOWNLOAD_HOST` 为可访问的镜像；节假日数据 `HOLIDAY_DATA_URL` 访问不了时，
  代码里自带的 2026–2027 年数据照常可用，换成能访问的地址即可。

## 3. 用户、代码、虚拟环境

```bash
sudo useradd --system --home /var/lib/personal-agent --shell /usr/sbin/nologin agent
sudo git clone https://github.com/<你的账号>/personal-agent.git /srv/personal-agent
cd /srv/personal-agent && sudo git checkout <要上线的标签或提交>
cd server
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.lock     # 锁定版本
```

可选能力：

```bash
# 用浏览器看：浏览器装到服务能读到的位置（服务文件里设了同一个 PLAYWRIGHT_BROWSERS_PATH）
sudo PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright .venv/bin/playwright install --with-deps chromium
# 算一算（docker 方式）：构建镜像，并让 agent 能用 docker。注意：docker 组等同 root 权限
sudo docker build -t personal-agent-sandbox:latest sandbox
sudo usermod -aG docker agent
```

## 4. 配置

```bash
sudo cp .env.example .env
sudo chown root:agent .env && sudo chmod 0640 .env
sudo editor .env
```

必须填：`JWT_SECRET`（至少 32 个字符，`python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`）、
`MP_APPID`、`MP_SECRET`、`OA_APPID`、`OA_SECRET`、`OA_TOKEN`、`OA_AES_KEY`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、
`PUBLIC_BASE_URL`（如 `https://api.example.com`）。建议同时设 `DATA_KEY`（邮箱授权码加密用），
`CODE_SANDBOX` 设成 `docker`（镜像准备好之前用 `off`）。

`JWT_SECRET` 和 `DATA_KEY` 另外加密保存一份：丢了 `DATA_KEY`，所有已连的邮箱都要重新连；换了 `JWT_SECRET`，所有人要重新登录。
已经有线上数据、又没单独设过 `DATA_KEY` 时，邮箱授权码是用旧的 `JWT_SECRET` 派生的密钥加密的：要换 `JWT_SECRET`，先把旧值原样填进 `DATA_KEY`，再换。

配置有问题时服务不会启动，原因写在 `journalctl -u personal-agent` 里。

## 5. 服务、nginx、备份

```bash
sudo cp /srv/personal-agent/deploy/personal-agent.service /etc/systemd/system/
sudo cp /srv/personal-agent/deploy/personal-agent-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now personal-agent personal-agent-backup.timer

sudo cp /srv/personal-agent/deploy/nginx.conf /etc/nginx/conf.d/personal-agent.conf
sudo editor /etc/nginx/conf.d/personal-agent.conf     # 换域名和证书路径
sudo nginx -t && sudo systemctl reload nginx
```

- 证书：用 certbot 或云厂商的证书，记得配自动续期。
- 服务启动前会先备份数据库（第一次没有库时跳过），再执行 `alembic upgrade head`。
- 用 PostgreSQL：建 `/etc/personal-agent/db.env`，写一行 `DATABASE_URL=postgresql+asyncpg://…`，`chown root:agent`、`chmod 0640`。
  主服务和备份服务都会读它（会覆盖服务文件里的 SQLite 地址）；另装 `postgresql-client`（备份用 `pg_dump`）。
- 服务启动前只在表结构真要升级时才备份；配置错了连续启动失败 5 次就停下，不会无限重启。
- 备份：每天 04:30，本机留 7 天（`/var/lib/personal-agent/backups`）。要同步到别的机器，在
  `personal-agent-backup.service` 里设 `BACKUP_REMOTE`，并给 agent 用户配好到那台机器的 SSH 密钥。
- 日志：journald 设个上限，免得占满磁盘：`/etc/systemd/journald.conf` 里 `SystemMaxUse=1G`，然后 `systemctl restart systemd-journald`。

## 6. 微信后台和菜单

上线前先办这几件（2026-12 的规则）：

- **小程序类目**选「深度合成 - AI 问答」，资质是所用模型的算法备案（DeepSeek 的生成合成类备案）加双方的合作协议。这个类目个人主体选不了。
- **登记**：调用别家已备案的模型，自己不用备案，但要到所在地网信办办「登记」。拿到编号后，把「模型名 + 备案号 / 上线编号」填进 `.env` 的 `AI_MODEL_NOTICE`，会显示在「我的 → 关于」。
- **最低基础库**在小程序后台「设置 → 基本设置」设成 3.7.4 以上：这一版修了 iOS 上流式回复 `onChunkReceived` 丢回调，低于它聊天可能缺字。3.7.12 以上的用户已经占九成八以上。
- **虚拟支付**：iOS 也能买了（走苹果支付），要微信 8.0.68 以上、iOS 15 以上、中国大陆 App Store 账户，单笔至少 1 元，还要先配好小程序简称；不支持沙箱，要用真实小额订单测。小程序里购买前已经检查了微信版本。
- **模型**：`LLM_MODEL=deepseek-flash`、`LLM_EXTRA_BODY={"thinking":{"type":"disabled"}}`（DeepSeek 的旧名 deepseek-chat 已停用；新模型默认开「思考」，要关掉）。换模型后跑一遍 `server/evals`。

按 README 配好服务号服务器地址、小程序三类合法域名、消息推送、隐私保护指引和订阅消息模板，然后创建服务号菜单：

```bash
cd /srv/personal-agent/server && sudo -u agent .venv/bin/python -m scripts.create_menu
# 菜单改过（scripts/create_menu.py）就再跑一次；现在是「查一查」（今天的安排、今天要做、早报、这个月的钱、上手教程）+ 资料 + 聊天
```

## 7. 上线后核对

```bash
curl -fsS https://api.example.com/livez                 # {"ok": true}
curl -fsS http://127.0.0.1:8000/healthz                # 数据库能写、提醒引擎在转
journalctl -u personal-agent -n 100 --no-pager         # 没有「配置提醒」以外的告警
sudo systemctl start personal-agent-backup && ls /var/lib/personal-agent/backups
```

再按 [WECHAT_ACCEPTANCE.md](WECHAT_ACCEPTANCE.md) 在体验版里逐项走一遍（验收期间 `.env` 设 `MP_STATE=trial`）。

## 8. 监控

- 外部每分钟探测 `https://域名/livez`，连续失败告警。
- 本机每分钟 `curl -f http://127.0.0.1:8000/healthz`：数据库只读、磁盘满、提醒引擎停转都会返回 503。
- 磁盘：`/var/lib/personal-agent` 用到 80% 告警（上传文件、备份、数据库都在这里）。
- 日志里的 `access_token` 获取失败、`ERROR` 突然变多，说明微信配置或模型服务出了问题。
- 排查某一轮对话或后台作业：`cd /srv/personal-agent/server && sudo -u agent .venv/bin/python -m scripts.traces list --errors`。

### 产品体验的五个数

```bash
cd server && .venv/bin/python -m app.stats            # 最近 30 天；--days 7 看最近一周
```

只读数据库，打印：提醒送达（送出比例、2 分钟内送出比例、没送达次数）；说办好其实没办（自查触发、补办成、仍没调工具）；
新用户第一周记下 3 件以上的比例；第 7、30 天以后还在用的比例；新记的记忆和用户删掉、让它忘掉的条数。
「说办好」和「删记忆」来自 `product_events`（只记谁、哪类、什么时候，不存内容，400 天后删，注销时一起删）。

## 9. 发版和回滚

```bash
cd /srv/personal-agent
sudo git fetch && sudo git checkout <新标签>
sudo server/.venv/bin/pip install -r server/requirements.lock
sudo systemctl restart personal-agent      # 启动前自动备份数据库、升级表结构
```

- 每次上线打一个标签，方便回滚。
- 回滚：`git checkout <上一个标签>`，重装依赖，重启。新版本如果改了表结构（`server/migrations/versions` 有新文件），
  先停服务，用这次启动前的备份恢复数据库：
  ```bash
  sudo systemctl stop personal-agent
  cd /var/lib/personal-agent && sudo -u agent sh -c 'gunzip -c backups/agent-<时间>-pre-migrate.db.gz > agent.db'
  sudo rm -f agent.db-wal agent.db-shm && sudo systemctl start personal-agent
  ```
- 数据库删了很多数据后文件不会变小，可以在低峰期停服务跑一次 `sqlite3 agent.db 'VACUUM'`。

## 已知限制

- 单进程。用户多到一台机器扛不住时，要先把提醒引擎和后台作业拆成单独的进程，并把进程内的锁换成数据库锁。
- 小程序主包约 1.3 MB（上限 2 MB）。再加页面或图片前，先把不常用的页面挪到分包。
