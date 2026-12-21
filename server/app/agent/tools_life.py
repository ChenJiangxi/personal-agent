"""第四批工具：收藏、身边的人、邮箱、做图。由 tools.py 在末尾导入并注册。

执行函数签名同 tools.py：(s, user, args) -> (给模型的结果, 给前端的 action)。
"""

from datetime import timedelta

from sqlalchemy import select

from ..models import Attachment
from ..schemas import attachment_out
from ..services import images, mail, people, saved
from ..timeutil import utcnow
from .tools import ToolError, _fn

_DATE = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "生日、结婚纪念日、忌日……"},
        "date": {"type": "string", "description": "MM-DD；知道年份写 YYYY-MM-DD（农历也写农历的年月日）"},
        "lunar": {"type": "boolean", "description": "是不是农历。用户说「农历」「阴历」或「十月初八」这类说法时为 true"},
    },
    "required": ["label", "date"],
}

TOOLS = [
    _fn(
        "save_item",
        "存进收藏：用户转发的文章或链接、发来的图片或文件、或者一段想留着的文字。之后能用 search_saved 找回、回答问题。"
        "服务号里用户只转发了一个链接、没说别的，就默认存。",
        {
            "url": {"type": "string", "description": "文章或网页链接"},
            "attachment_id": {"type": "string", "description": "这一轮附件的编号，如 a12；用户说「存一下刚才那张图」不知道编号就省略，会用最近一个附件"},
            "text": {"type": "string", "description": "要存的一段文字（随手记）"},
            "kind": {"type": "string", "enum": ["link", "image", "file", "note"]},
            "title": {"type": "string"},
            "note": {"type": "string", "description": "用户对这条说的话，如「下次装修参考」"},
        },
        [],
    ),
    _fn("search_saved", "在用户的收藏里按意思找（文章、图片、文件、随手记）。用户问「我存过的那篇……」「之前看过的……」时先找。", {
        "query": {"type": "string"},
    }, ["query"]),
    _fn("read_saved", "读一条收藏的全文，回答具体问题前先读。", {"item_id": {"type": "string", "description": "如 v21"}}, ["item_id"]),
    _fn(
        "person_save",
        "记下用户身边某个人的事：生日和纪念日（支持农历）、关系、别名、喜好忌口、近况、联系过。"
        "按称呼或别名找到就更新，找不到就新建。关于某个具体的人的事用它，不要写进记忆条目。",
        {
            "name": {"type": "string", "description": "用户怎么称呼 TA：妈妈、老王、王总"},
            "relation": {"type": "string", "enum": list(people.RELATIONS)},
            "aliases": {"type": "array", "items": {"type": "string"}, "description": "其它叫法，如「老妈」「我妈」"},
            "dates": {"type": "array", "items": _DATE},
            "add_notes": {"type": "array", "items": {"type": "string"},
                          "description": "一条一件事，如「喜欢喝普洱」「对芒果过敏」「11 月刚换了工作」"},
            "remove_notes": {"type": "array", "items": {"type": "string"}, "description": "过时的，写原文里的关键词"},
            "contacted": {"type": "boolean", "description": "用户说今天和 TA 联系过、见过"},
            "contact_every_days": {"type": "integer", "minimum": 0, "maximum": 365,
                                   "description": "多久没联系就提醒用户一次；用户说「提醒我常给爸妈打电话」时设，如 7"},
            "phone": {"type": "string", "description": "电话号码"},
            "address": {"type": "string", "description": "住址、公司地址"},
        },
        ["name"],
    ),
    _fn("person_find", "看用户记下的某个人（或所有人）的生日、喜好、近况。送礼、写祝福、聊到某人之前先看。", {
        "name": {"type": "string", "description": "称呼；不填就列出所有人"},
    }, []),
    _fn(
        "email_search",
        "在用户连上的邮箱里找邮件（按标题、发件人关键词，最近若干天）。问「有没有账单」「王总回我没」「最近有什么要处理的邮件」时用。",
        {
            "query": {"type": "string", "description": "标题或发件人里的词，空格分开；不填就是最近的邮件"},
            "sender": {"type": "string", "description": "发件人名字或地址里的词"},
            "days": {"type": "integer", "minimum": 1, "maximum": 90, "description": "最近几天，默认 14"},
            "unread_only": {"type": "boolean"},
        },
        [],
    ),
    _fn("email_read", "读一封邮件的正文（uid 来自 email_search 的结果）。", {"uid": {"type": "string"}}, ["uid"]),
    _fn(
        "email_send",
        "用用户的邮箱发邮件或回复邮件。一定要先放进 propose_actions 的确认卡片，用户点头才发；"
        "卡片那一行写清收件人和标题，正文先用 save_document 存成文档给用户看过更好。",
        {
            "to": {"type": "array", "items": {"type": "string"}, "description": "收件人邮箱地址"},
            "subject": {"type": "string"},
            "body": {"type": "string", "description": "纯文本正文，落款用用户的名字"},
            "reply_to_uid": {"type": "string", "description": "回复某封邮件时填它的 uid"},
        },
        ["to", "subject", "body"],
    ),
    _fn(
        "create_image",
        "做一张图：生日贺卡、节日海报、头像、壁纸、配图。prompt 用中文写清画面：主体、风格、颜色、构图、要出现的文字（文字尽量少而短）。",
        {
            "prompt": {"type": "string"},
            "shape": {"type": "string", "enum": ["square", "portrait", "landscape"], "description": "方图、竖图（手机壁纸、海报）、横图"},
        },
        ["prompt"],
    ),
]

TOOLS.append(_fn(
    "email_attachment",
    "把一封邮件的某个附件存下来（变成附件编号），之后就能读它、用 bill_import 分析账单、用 lab_report_import 抄体检单。"
    "index 是 email_read 列出的附件顺序，从 0 开始。",
    {"uid": {"type": "string"}, "index": {"type": "integer", "minimum": 0}},
    ["uid", "index"],
))

# email_attachment 会存文件，不算只读：自动化和后台任务里不能用
READONLY = {"search_saved", "read_saved", "person_find", "email_search", "email_read"}
FREE_EXTRA = {"email_attachment"}
# 存收藏只是把用户自己发来的东西留下，带附件的这一轮也不用先问
FREE = {"save_item"}
# 一定要先出确认卡片
GATED = {"email_send"}


async def save_item(s, user, args):
    url, text = (args.get("url") or "").strip(), (args.get("text") or "").strip()
    note, title = args.get("note") or "", args.get("title") or ""
    try:
        if url:
            it, created = await saved.save_link(s, user, url, note)
        elif args.get("attachment_id") is not None and str(args.get("attachment_id")).strip():
            from .tools import parse_id

            aid = parse_id(args.get("attachment_id"), "a")
            att = await s.get(Attachment, aid) if aid is not None else None
            if att is None or att.user_id != user.id:
                raise ValueError("找不到这个附件")
            it, created = await saved.save_attachment(s, user, att, note or text, title), True
        elif text and args.get("kind") in (None, "", "note"):
            it, created = await saved.save_note(s, user, text, title), True
        else:
            att = (
                await s.execute(
                    select(Attachment).where(Attachment.user_id == user.id,
                                             Attachment.created_at >= utcnow() - timedelta(hours=24))
                    .order_by(Attachment.id.desc()).limit(1)
                )
            ).scalar_one_or_none()
            if att is None:
                raise ValueError("没找到要存的东西：给链接、文字，或者先发图片和文件")
            it, created = await saved.save_attachment(s, user, att, note, title), True
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = (await saved.out_many(s, user, [it]))[0]
    if not created:
        # 存过的链接不再出卡片、不记「做过的事」，否则撤销会把原来那条删掉
        return {"ok": True, "item": out, "hint": "这个链接之前存过了，告诉用户一声"}, None
    return {"ok": True, "item": out, "hint": "存好了。回复里用两三句说要点，不要整段复述"}, {
        "type": "item_saved", "item": out}


async def search_saved(s, user, args):
    hits = await saved.search(s, user, args.get("query") or "", k=6)
    items = await saved.out_many(s, user, [it for it, _ in hits])
    return {"ok": True, "items": [{**o, "ref": f"v{o['id']}"} for o in items],
            "hint": "" if items else "收藏里没找到，直说"}, None


async def read_saved(s, user, args):
    try:
        it = await saved.get_own(s, user, args.get("item_id"))
    except LookupError as e:
        raise ToolError(str(e)) from None
    out = (await saved.out_many(s, user, [it], with_content=True))[0]
    if len(out["content"]) > 8000:
        out["content"] = out["content"][:8000] + "…（后面省略）"
    return {"ok": True, "item": out}, None


async def person_save(s, user, args):
    try:
        p, created, changes = await people.upsert(
            s, user, args.get("name") or "", relation=args.get("relation"), aliases=args.get("aliases"),
            dates=args.get("dates"), add_notes=args.get("add_notes"), remove_notes=args.get("remove_notes"),
            contacted=bool(args.get("contacted")), contact_every_days=args.get("contact_every_days"),
            phone=args.get("phone"), address=args.get("address"),
        )
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = people.person_out(p, user.timezone)
    action = {"type": "person_saved", "person": out, "created": created, "changes": changes} if (created or changes) else None
    return {"ok": True, "person": out}, action


async def person_find(s, user, args):
    name = (args.get("name") or "").strip()
    if name:
        p = await people.find_by_name(s, user, name)
        if p is None:
            hits = await people.mentioned(s, user, name, limit=3)
            if not hits:
                return {"ok": True, "people": [], "hint": f"还没记过{name}"}, None
            return {"ok": True, "people": [people.person_out(x, user.timezone) for x in hits]}, None
        return {"ok": True, "people": [people.person_out(p, user.timezone)]}, None
    rows = await people.all_people(s, user)
    return {"ok": True, "people": [people.person_out(p, user.timezone) for p in rows[:50]]}, None


async def email_search(s, user, args):
    try:
        found = await mail.search(s, user, args.get("query") or "", args.get("sender") or "", args.get("days") or 14,
                                  bool(args.get("unread_only")))
    except mail.MailError as e:
        raise ToolError(str(e)) from None
    if not found:
        return {"ok": True, "emails": [], "hint": "没找到符合的邮件"}, None
    return {"ok": True, "emails": [{**m, "n": i + 1} for i, m in enumerate(found)]}, {
        "type": "email_found", "emails": found[:5], "query": args.get("query") or args.get("sender") or ""}


async def email_read(s, user, args):
    try:
        m = await mail.read(s, user, args.get("uid") or "")
    except mail.MailError as e:
        raise ToolError(str(e)) from None
    m.pop("message_id", None), m.pop("references", None)
    return {"ok": True, "email": m}, None


async def email_send(s, user, args):
    to = args.get("to") or []
    to = [to] if isinstance(to, str) else to
    try:
        await mail.send(s, user, to, args.get("subject") or "", args.get("body") or "", args.get("reply_to_uid") or "")
    except mail.MailError as e:
        raise ToolError(str(e)) from None
    return {"ok": True}, {"type": "email_sent", "to": ", ".join(to), "subject": args.get("subject") or ""}


async def create_image(s, user, args):
    try:
        att = await images.create(s, user, args.get("prompt") or "", args.get("shape") or "square")
    except images.ImageError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "hint": "图已经发给用户了，回复一句话就行，不要描述图片细节"}, {
        "type": "image_created", "attachment": attachment_out(att), "prompt": (args.get("prompt") or "")[:200]}


async def email_attachment(s, user, args):
    from .. import media

    try:
        name, data, mime = await mail.attachment(s, user, str(args.get("uid") or ""), int(args.get("index") or 0))
    except mail.MailError as e:
        raise ToolError(str(e)) from None
    except LookupError as e:
        raise ToolError(str(e)) from None
    try:
        att = await media.save(s, user.id, name, data, mime)
    except media.MediaSafetyError as e:
        raise ToolError(str(e)) from None
    att.text = await media.extract(att) if att.kind == "image" or name.lower().endswith((".pdf", ".docx", ".txt", ".csv")) else ""
    await s.flush()
    return {"ok": True, "attachment_id": att.id, "name": name, "size": len(data), "text": (att.text or "")[:3000]}, None


EXECUTORS = {
    "email_attachment": email_attachment,
    "save_item": save_item,
    "search_saved": search_saved,
    "read_saved": read_saved,
    "person_save": person_save,
    "person_find": person_find,
    "email_search": email_search,
    "email_read": email_read,
    "email_send": email_send,
    "create_image": create_image,
}
