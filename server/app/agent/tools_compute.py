"""算一算（run_python）和用浏览器看（browse）。两个都只看不改用户的数据，所以后台任务里也能用。"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, User
from ..schemas import attachment_out
from . import browser, sandbox
from .tools import ToolError, _fn

log = logging.getLogger(__name__)

TOOLS = [
    _fn(
        "run_python",
        "写一段 Python 跑一下，拿到准确结果：算数（房贷、利息、汇率换算、日期差）、统计分析用户发来的表格、画图表、"
        "生成表格文件。凡是要精确计算或处理数据的，用它，不要心算。\n"
        "- 用 print 输出结果（中文说明 + 数字），print 的内容会给你看\n"
        "- 用户发来的文件在 in/ 目录（attachment_ids 里给的才会放进去），文件名同原名\n"
        "- 画图用 matplotlib，plt.savefig('out/名字.png')；生成文件写到 out/（csv、xlsx、docx），会发给用户\n"
        "- 不能联网、不能读写别的位置；一次最多跑 30 秒",
        {
            "title": {"type": "string", "description": "这段代码在干什么，12 字以内，如「算房贷月供」"},
            "code": {"type": "string", "description": "完整的 Python 3 代码"},
            "attachment_ids": {"type": "array", "items": {"type": "integer"},
                               "description": "要用到的用户文件（附件编号），放进 in/ 目录"},
        },
        ["title", "code"],
    ),
    _fn(
        "browse",
        "用真浏览器打开公开网页：适合 read_webpage 读不到内容的页面（要 JS 才显示的、要点开或翻页的、要在站内搜索的），"
        "或者用户想看页面长什么样。会截一屏发给用户。不能登录、不填密码、不下单、不提交个人信息。",
        {
            "url": {"type": "string", "description": "http/https 网址"},
            "steps": {
                "type": "array", "maxItems": 6,
                "description": "打开后依次做的事，可空",
                "items": {
                    "type": "object",
                    "properties": {
                        "do": {"type": "string", "enum": ["click", "type", "scroll", "back", "wait"]},
                        "text": {"type": "string", "description": "click：按钮或链接上的字；type：要输入的内容"},
                        "selector": {"type": "string", "description": "可选，CSS 选择器，比 text 更准"},
                        "submit": {"type": "boolean", "description": "type 之后按回车，默认是"},
                        "seconds": {"type": "number", "description": "wait 等几秒，最多 5"},
                    },
                    "required": ["do"],
                },
            },
        },
        ["url"],
    ),
]

READONLY = {"run_python", "browse"}


async def run_python(s: AsyncSession, user: User, args: dict):
    from .. import media

    code = str(args.get("code") or "")
    title = str(args.get("title") or "算一算").strip()[:24]
    if not code.strip():
        raise ToolError("没有代码")
    if len(code) > 20000:
        raise ToolError("代码太长了，拆成几步")
    from .tools import parse_id

    inputs = []
    for i in (args.get("attachment_ids") or [])[:5]:
        pid = parse_id(i, "a")
        att = await s.get(Attachment, pid) if pid is not None else None
        if att is None or att.user_id != user.id:
            raise ToolError(f"找不到附件 {i}")
        data = media.read_bytes(att)
        if data is None:
            raise ToolError(f"附件「{att.name}」的原文件已经过了保留期")
        inputs.append((att.name, data))
    res = await sandbox.run(code, inputs)
    images, files, held = [], [], []
    for name, data, mime in res["outputs"]:
        try:
            att = await media.save(s, user.id, name, data, mime, kind="image" if mime.startswith("image/") else "file")
        except media.MediaSafetyError as e:  # 一张图没过检查，不连累其他输出和运行结果
            held.append(f"{name}：{e}")
            continue
        att.text = f"（代码生成：{title}）"
        (images if att.kind == "image" else files).append(att)
    await s.flush()
    out = {"ok": res["ok"], "stdout": res["stdout"][:4000], "ms": res["ms"]}
    if held:
        out["not_sent"] = held
    if res["error"]:
        out["error"] = res["error"]
    if images or files:
        out["sent_to_user"] = [a.name for a in images + files]
        out["hint"] = "图和文件已经发给用户了，回复里说结论就行"
    if not res["ok"] and not res["timed_out"]:
        out["hint"] = "看报错改一下代码再跑；库没装就换别的写法"
    return out, {
        "type": "code_ran", "title": title, "code": code[:6000], "ok": res["ok"], "stdout": res["stdout"][:3000],
        "error": res["error"][:800], "ms": res["ms"],
        "images": [attachment_out(a) for a in images], "files": [attachment_out(a) for a in files],
    }


async def browse(s: AsyncSession, user: User, args: dict):
    from .. import media

    steps = args.get("steps") or []
    if not isinstance(steps, list):
        steps = []
    try:
        r = await browser.browse(str(args.get("url") or ""), steps, tz=user.timezone)
    except browser.BrowseError as e:
        raise ToolError(str(e)) from None
    shot = None
    if r["screenshot"]:
        try:
            shot = await media.save(s, user.id, f"网页-{r['site'][:40]}.jpg", r["screenshot"], "image/jpeg", kind="image")
        except media.MediaSafetyError as e:  # 截图没过检查只是不发图，网页文字照样用
            log.info("网页截图没发：%s", e)
        if shot is not None:
            shot.text = f"（网页截图）{r['title']} {r['url']}"[:500]
            await s.flush()
    return (
        {"ok": True, "url": r["url"], "title": r["title"], "text": r["text"], "links": r["links"], "steps": r["steps"],
         "hint": "截图已经发给用户了" if shot else ""},
        {"type": "browsed", "url": r["url"], "title": r["title"], "site": r["site"],
         "screenshot": attachment_out(shot) if shot else None, "steps": r["steps"]},
    )


EXECUTORS = {"run_python": run_python, "browse": browse}


async def describe_libs() -> str:
    libs = await sandbox.libraries()
    return "、".join(libs) if libs else "只有标准库"
