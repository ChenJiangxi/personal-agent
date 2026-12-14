"""启动前的配置检查：配错了就带着明确的原因退出，而不是跑起来以后才在某个请求里出错。"""

import logging
from pathlib import Path

from sqlalchemy import text

from . import db
from .config import Settings

log = logging.getLogger(__name__)
SERVER_DIR = Path(__file__).resolve().parents[1]


class ConfigError(RuntimeError):
    pass


def check_settings(st: Settings) -> tuple[list[str], list[str]]:
    """返回 (必须改的, 建议改的)。"""
    errors, warnings = [], []
    if len(st.jwt_secret or "") < 32:
        errors.append("JWT_SECRET 至少 32 个字符（登录凭证、文件链接签名、邮箱授权码加密都从它派生）。"
                      "可以用 `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` 生成")
    has_mp = bool(st.mp_appid and st.mp_secret)
    has_oa = bool(st.oa_appid and st.oa_secret and st.oa_token)
    if not has_mp:
        if has_oa:
            warnings.append("MP_APPID 或 MP_SECRET 没填：小程序登录暂不可用，当前仅服务号通道运行")
        else:
            errors.append("MP_APPID/MP_SECRET 与服务号 OA_APPID/OA_SECRET/OA_TOKEN 均未配置完整")
    if not st.llm_base_url or not st.llm_model:
        errors.append("LLM_BASE_URL、LLM_MODEL 没填：对话用不了")
    if st.membership_enabled:
        from .services import membership

        missing = [name for name, val in (
            ("MEMBER_PRODUCTS", membership.products()), ("XPAY_OFFER_ID", st.xpay_offer_id),
            ("XPAY_APP_KEY" if st.xpay_env == 0 else "XPAY_SANDBOX_APP_KEY",
             st.xpay_app_key if st.xpay_env == 0 else st.xpay_sandbox_app_key),
            ("MP_PUSH_TOKEN", st.mp_push_token), ("MP_PUSH_AES_KEY", st.mp_push_aes_key),
        ) if not val]
        if missing:
            errors.append(f"开了 MEMBERSHIP_ENABLED，但 {', '.join(missing)} 没配：免费额度用完的人没法买会员。"
                          "虚拟支付没开通前请保持 MEMBERSHIP_ENABLED=false")
    if not st.public_base_url or "example.com" in st.public_base_url:
        warnings.append("PUBLIC_BASE_URL 没填或还是 example.com：图片和文件链接会打不开")
    if st.oa_appid and not st.oa_token:
        warnings.append("OA_TOKEN 没填：服务号回调会全部拒收")
    if st.auto_create_tables and st.database_url.startswith("postgresql"):
        warnings.append("PostgreSQL 上不要用 AUTO_CREATE_TABLES=true，用 alembic upgrade head 管表结构")
    if st.code_sandbox == "local":
        warnings.append("CODE_SANDBOX=local：对外服务建议用 docker，没准备好就设 off")
    return errors, warnings


async def check_schema(st: Settings) -> None:
    """不自动建表时，数据库必须已经迁移到最新版本，否则查询到新列时才报错。"""
    if st.auto_create_tables:
        return
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    try:
        async with db.session() as s:
            current = (await s.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
    except Exception:  # noqa: BLE001
        current = None
    if current != head:
        raise ConfigError(f"数据库表结构是 {current or '（还没迁移）'}，代码要的是 {head}。"
                          "先在 server/ 下运行 `alembic upgrade head`")


def run_checks(st: Settings) -> None:
    errors, warnings = check_settings(st)
    for w in warnings:
        log.warning("配置提醒：%s", w)
    if errors:
        raise ConfigError("配置有问题，服务没启动：\n- " + "\n- ".join(errors))
