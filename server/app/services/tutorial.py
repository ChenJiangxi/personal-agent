"""服务号里的上手教程「带柴上岗」：四步，每步带用户真用一次。

状态在 users.oa_tutorial：0 还没提过；8 提过、没开始；1-4 正在第几步；9 做完或跳过。
- 关注时的欢迎语、或者第一次在服务号聊完，给「带柴上岗」「跳过教程」两个能点的字（点了等于发出这几个字；
  有的微信版本点不动，所以也说一句可以直接发）。
- 「带柴上岗」「跳过」「跳过教程」这几句由这里直接回：不进模型，不算今天的条数。
- 每轮聊完看这一轮做了什么，这一步做到了就推下一步。用户中途聊别的不打断，也不催。
"""

from ..models import User
from ..reminders import delivery
from ..schemas import agent_name_of

START, SKIP_STEP, SKIP_ALL, FEATURES = "带柴上岗", "跳过", "跳过教程", "功能介绍"
FEATURES_ALIASES = {FEATURES, "查看功能介绍", "玩法", "玩法指南", "怎么用", "能做什么", "帮助", "help", "?"}
OFFERED, DONE = 8, 9

STEPS = {
    1: ("设个聪明提醒", "跟我说一件要提醒的事，支持法定工作日和截止倒推，比如：\n明天早上 8 点提醒我带伞"),
    2: ("直接转发截图/文章", "通知海报、账单、聊天记录或公众号文章，直接转发给我，我把里面的待办、截止时间和要点理出来，你点头再记。"),
    3: ("随口记账或记待办", "直接说花了多少或要做什么，比如「午饭 32，打车 45」或「周五前改完简历」。"),
    4: ("解锁隐藏玩法", "发一句「今天有什么」看安排；之后还可以试试「连上邮箱自动播报账单和面试回信」「每周五汇总花销」「帮我写一份请假条导出 Word」。"),
}


def _tap(text: str, n: int) -> str:
    """客服消息里能点的字：点了就替用户发出这几个字。"""
    return f'<a href="weixin://bizmsgmenu?msgmenucontent={text}&msgmenuid={n}">{text}</a>'


def _hi(user: User) -> str:
    return f"{user.user_title}好！" if user.user_title else "你好！"


def features_text(user: User, *, first: bool = False) -> str:
    """关注后的核心功能介绍，或用户发「功能介绍」时的速览，附直达小程序链接。"""
    intro_link = delivery.mp_link("查看完整功能介绍", "pages/intro/index")
    mail_link = delivery.mp_link("去连接邮箱", "pages/mail/index")
    head = (
        f"{_hi(user)}我是{agent_name_of(user)}，住在你微信里的全能私人助理。\n"
        "服务号和小程序自动互通，平时直接在这里发文字、语音、图片或转发文章就行：\n\n"
    ) if first else f"这是{agent_name_of(user)}最拿手的几件事：\n\n"
    return (
        f"{head}"
        "📸 转发截图 / 链接 / 账单直接整理\n"
        "把通知海报、支付账单、公众号文章或 PDF 转发给我，自动提取截止日、待办与要点，回复「好」直接落库。\n\n"
        "📧 邮箱自动播报 & 一键记提醒/账单\n"
        "连上 QQ/163/企业微信邮箱，早报自动汇总、白天每 30 分钟自动挑重点邮件并一键转待办/提醒/账单；也能说「帮我盯着 XX 回信」开启 5 分钟级专盯。\n\n"
        "⏰ 聪明提醒 & 帮家人设提醒\n"
        "自动跳法定节假日、会前提前叫、没回会追问；还能帮父母/伴侣设提醒，并同步手机日历。\n\n"
        "⚡ 自动化、写稿导 Word 与生活记录\n"
        "说「当……就……」设自动化；起草文档一键导出 Word；记亲友农历生日、习惯打卡、早报与晚间小结。\n\n"
        "📌 建议点右上角「…」把服务号置顶，早报和提醒不漏看。\n\n"
        f"👉 {intro_link} ｜ {mail_link}\n"
        f"随时发「玩法」或「{START}」查看示例。"
    )


def offer_text(user: User, *, first: bool) -> str:
    if first:
        return (
            f"{features_text(user, first=True)}\n\n"
            "花一分钟带我上岗，试试最常用的几件事：\n"
            f"{_tap(START, 1)}\n{_tap(SKIP_ALL, 2)}\n\n"
            "点上面的字没反应的话，直接发这几个字也行。"
        )
    return (
        "不知道先试什么？花 1 分钟带你真用一遍，或直接发一句你想办的事：\n"
        f"{_tap(START, 1)}\n{_tap(FEATURES, 4)}\n{_tap(SKIP_ALL, 2)}\n\n"
        "点上面的蓝字没反应的话，直接打字发我也可以。"
    )


def step_text(n: int) -> str:
    title, body = STEPS[n]
    return f"【带柴上岗 {n}/4：{title}】\n\n{body}\n\n{_tap(SKIP_STEP, 3)}"


def finish_text() -> str:
    more = delivery.mp_link("打开小程序看看", "pages/board/index")
    return ("上岗完成！以后有事直接发给我：要提醒的、要记的账、截图、语音都行。"
            f"今天的安排、清单、账本和存下的东西都在小程序里：{more}")


def _advance(user: User) -> str:
    n = (user.oa_tutorial or 0) + 1
    if n > 4:
        user.oa_tutorial = DONE
        return finish_text()
    user.oa_tutorial = n
    return step_text(n)


def command(user: User, text: str) -> str | None:
    """教程与功能速览口令：返回要回的话；不是口令返回 None，照常交给模型。"""
    t = (text or "").strip()
    if t.lower() in FEATURES_ALIASES or t in FEATURES_ALIASES:
        return features_text(user, first=False)
    if t == START:
        user.oa_tutorial = 1
        return step_text(1)
    if t == SKIP_ALL:
        user.oa_tutorial = DONE
        return f"好，有事直接跟我说就行。想看我能做什么发「{FEATURES}」，想再走教程发「{START}」。"
    if t == SKIP_STEP and 1 <= (user.oa_tutorial or 0) <= 4:
        return _advance(user)
    return None


def after_turn(user: User, *, text: str, actions: list[dict], had_image: bool) -> str | None:
    """聊完一轮之后要补发的话：这一步做到了就推下一步；第一次在服务号聊天时提一次教程。"""
    step = user.oa_tutorial or 0
    if step == 0:
        user.oa_tutorial = OFFERED
        return offer_text(user, first=False)
    if not 1 <= step <= 4:
        return None
    types = {a.get("type") for a in actions or []}
    done = ((step == 1 and "reminder_created" in types)
            or (step == 2 and (had_image or "item_saved" in types or "proposal_created" in types))
            or (step == 3 and ("expense_added" in types or "list_changed" in types))
            or (step == 4 and "今天" in (text or "")))
    return _advance(user) if done else None
