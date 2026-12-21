from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./data/agent.db"  # PostgreSQL：postgresql+asyncpg://user:pass@host/db
    # 数据库连接池：后台作业的并发加上同时在聊的人数要小于 pool_size + max_overflow
    db_pool_size: int = 10
    db_max_overflow: int = 20
    auto_create_tables: bool = True  # 本地开发启动时直接建表；正式部署用 alembic upgrade head，设为 false
    jwt_secret: str
    jwt_days: int = 30
    default_timezone: str = "Asia/Shanghai"
    agent_name: str = "记事柴"

    # 服务号
    oa_appid: str = ""
    oa_secret: str = ""
    oa_token: str = ""
    oa_aes_key: str = ""
    oa_name: str = ""
    oa_username: str = ""  # 原始 ID（gh_xxxxxxxxxxxx），小程序 wx.openOfficialAccountProfile 直达服务号主页用

    # 小程序
    mp_appid: str = ""
    mp_secret: str = ""
    mp_reminder_template_id: str = ""
    mp_reminder_template_fields: dict[str, str] = {"title": "thing1", "time": "time2", "note": "thing3"}
    mp_state: str = "formal"
    mp_sec_check: bool = True
    mp_sec_block_review: bool = True  # 微信返回 review（疑似违规）时一并拦截
    mp_sec_fail_open: bool = False  # 文本内容安全检查不可用时默认失败关闭；仅本地排障可放行
    mp_img_sec_check: bool = True
    mp_media_check_async: bool = True  # 图片落库后同时触发微信 v2 异步媒审 /wxa/media_check_async
    mp_img_sec_fail_open: bool = False  # 对外服务默认失败关闭；仅本地排障可显式放行

    # 大模型（OpenAI 兼容接口）
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float = 0.5
    llm_timeout: float = 60.0  # 多久没收到任何数据算超时
    llm_first_token_timeout: int = 30  # 多少秒没出第一个字（文字、思考或工具调用）就算这次失败，有备用就换备用
    llm_total_timeout: float = 180.0  # 一次模型调用最长多久（服务商排队时会一直发保活行）
    turn_timeout: float = 280.0  # 一轮对话（最多 6 步模型加工具）最长多久；小程序端等 300 秒
    # 备用模型服务（OpenAI 兼容）：主用出错时自动换过去；三项都填才生效
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = ""
    llm_fallback_cheap_model: str = ""  # 后台回顾等便宜活在备用服务上用哪个模型；不填用 llm_fallback_model
    # 原样并进每次请求的 JSON（服务商自己的开关）。DeepSeek V4 默认开思考，聊天要关掉：{"thinking":{"type":"disabled"}}
    llm_extra_body: str = ""
    llm_fallback_extra_body: str = ""
    # 公示所用模型和备案（登记）编号，显示在「我的 → 关于」，如「DeepSeek-V4.1-Flash（深度求索），备案号：……」
    ai_model_notice: str = ""

    # 看图（OpenAI 兼容、支持 image_url 的模型）；base/key 留空时沿用 llm_*
    vision_model: str = ""
    vision_base_url: str = ""
    vision_api_key: str = ""

    # 语音转文字：空 = OpenAI 兼容 /audio/transcriptions；deepseek = /v1/tools/asr；volcengine = 火山豆包极速版
    asr_provider: str = ""
    asr_base_url: str = ""
    asr_api_key: str = ""
    asr_model: str = ""
    ffmpeg_path: str = "ffmpeg"

    # 联网搜索：deepseek（复用 LLM_API_KEY）、bocha（博查）或 tavily；留空则不提供搜索
    search_provider: str = ""
    search_api_key: str = ""

    # 上传的图片和文件
    public_base_url: str = ""  # 服务端对外地址，如 https://api.example.com，用来拼图片链接
    upload_dir: str = "./data/uploads"
    upload_max_mb: int = 20
    upload_daily_mb: int = 300  # 每人每天最多上传多少 MB
    upload_retention_days: int = 30  # 原文件保留天数；提取出的文字一直保留

    followup_daily_max: int = 2  # 每人每天最多主动跟进几次

    # 向量检索：OpenAI 兼容 /embeddings；不填就只用关键词检索
    embedding_model: str = ""
    embedding_dimensions: int = 0  # 支持自选维度的模型（百炼 text-embedding-v4 等）填 1024；0 = 用模型默认
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    # 后台回顾、夜间整理、主动检查用的便宜模型；不填用 llm_model
    review_model: str = ""

    review_every_msgs: int = 10  # 累计几条用户消息做一次后台回顾
    user_daily_llm_calls: int = 400  # 每人每天最多调用模型几次（含工具步骤和后台任务），超了当天只回一句提示
    llm_stream_usage: bool = True  # 流式请求带 stream_options.include_usage，拿 token 数；服务商不支持时关掉
    # 外部工具服务（MCP，Streamable HTTP），JSON 数组：[{"name","url","headers"?,"read_only"?}]
    mcp_servers: str = ""
    # 中国法定节假日数据，{year} 换成年份；格式同 holiday-cn。留空就只用仓库自带的年份
    holiday_data_url: str = "https://cdn.jsdelivr.net/gh/NateScarlet/holiday-cn@master/{year}.json"
    # 加密授权码等敏感数据用的 Fernet 密钥（python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"）
    # 不填就从 JWT_SECRET 派生；换 JWT_SECRET 会让已连的邮箱要重新连
    data_key: str = ""
    # 做图：OpenAI 兼容的 /images/generations 接口（如豆包 Seedream、智谱 CogView），不填就不能做图
    image_base_url: str = ""
    image_api_key: str = ""
    image_model: str = ""
    image_size: str = "1024x1024"
    image_size_portrait: str = "768x1344"
    image_size_landscape: str = "1344x768"
    image_daily_max: int = 10
    proactive_every_hours: int = 8
    mail_digest_every_hours: int = 3
    mail_digest_every_min: int = 30  # 白天查新邮件间隔（分钟）；无新邮件或仅验证码时 0 模型调用
    task_concurrency: int = 2

    # 算一算（模型写 Python 跑）：docker 一次性容器（正式部署用这个）| local 本机子进程，尽力隔离 | off 不提供
    code_sandbox: str = "local"
    code_docker_image: str = "personal-agent-sandbox:latest"  # 见 server/sandbox/Dockerfile
    code_docker_bin: str = "docker"
    code_python: str = ""  # local 方式用哪个 Python（装了 pandas、matplotlib 的那个）；不填用服务本身的
    code_timeout: int = 30
    code_memory_mb: int = 768
    # 用浏览器看（Playwright 无头 Chromium）：装了 playwright 才生效
    browser_enabled: bool = True
    # 腾讯位置服务 WebService key：把人的地址换成坐标，聊天里的「导航过去」才能直接打开地图；不填只能复制地址
    map_key: str = ""
    # 能跳过去的小程序（补充或覆盖内置的），JSON 数组：[{"key": "didi", "name": "滴滴出行", "app_id": "wx…", "path": "", "aliases": ["打车"]}]
    mini_programs: str = ""
    trace_retention_days: int = 14  # 全链路记录保留几天

    # 会员（小程序虚拟支付，见 docs/MEMBERSHIP.md）。MEMBERSHIP_ENABLED=false 时人人按会员算，不限条数、不收费
    membership_enabled: bool = False
    free_daily_messages: int = 5  # 免费用户每天能发几条消息（按用户发的消息算，不按模型调用算）
    member_daily_messages: int = 200
    # 邀请：新朋友填了邀请码并完成首次设置，双方各加几天会员；0 = 不开邀请
    # 上线前先对照小程序运营规范里「诱导分享」的条款，界面上不要写「分享得奖励」
    referral_days: int = 7
    referral_max_per_user: int = 20  # 一个人最多因为邀请拿几次奖励
    # 卖的会员卡，JSON 数组：[{"id": "vip_month", "name": "月卡", "days": 31, "price": 1500}]
    # id 是虚拟支付后台「道具管理」里的道具 ID；price 单位分，必须和后台道具价格一致
    member_products: str = ""
    xpay_offer_id: str = ""  # 虚拟支付后台的 OfferID
    xpay_app_key: str = ""  # 现网 AppKey
    xpay_sandbox_app_key: str = ""  # 沙箱 AppKey
    xpay_env: int = 0  # 0 现网，1 沙箱（苹果支付没有沙箱）
    # 小程序「消息推送」（发货、退款通知从这里来）：后台选 JSON + 安全模式，填同样的 Token 和 EncodingAESKey
    mp_push_token: str = ""
    mp_push_aes_key: str = ""

    history_limit: int = 20
    worker_interval_sec: int = 15
    fallback_url: str = "https://mp.weixin.qq.com"


_runtime_oa_username: str = ""


def remember_oa_username(username: str) -> None:
    """从服务号回调 XML 的 ToUserName 自动记住原始 ID（gh_...），未显式配 OA_USERNAME 时作为兜底。"""
    global _runtime_oa_username
    u = (username or "").strip()
    if u.startswith("gh_") and len(u) >= 8:
        _runtime_oa_username = u


def effective_oa_username() -> str:
    return (get_settings().oa_username or "").strip() or _runtime_oa_username


@lru_cache
def get_settings() -> Settings:
    return Settings()
