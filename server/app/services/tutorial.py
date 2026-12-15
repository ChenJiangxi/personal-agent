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
OFFERED, DONE = 8, 9

STEPS = {
    1: ("设个提醒", "跟我说一件要提醒的事，比如：\n明天早上 8 点提醒我带伞"),
    2: ("发张截图", "课表、取件码、聊天记录里的约定……截图发给我，我把里面的事理出来，你点头我再记。"),
    3: ("记一笔账", "直接说花了多少，比如「午饭 32，打车 45」，一句话里好几笔也行。"),
    4: ("看看今天", "发一句「今天有什么」，我把今天的安排列给你。"),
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
        "📧 邮箱与账单自动管\n"
        "连上 QQ/163/企业微信邮箱，每天自动挑重点邮件、识别账单设还款提醒，代写回信等你点头再发。\n\n"
        "⏰ 聪明提醒 & 帮家人设提醒\n"
        "自动跳法定节假日、会前提前叫、没回会追问；还能生成卡片帮父母/伴侣设提醒，并同步手机日历。\n\n"
        "⚡ 自动化规则 & 后台调研\n"
        "设「当……就……」定时或来信自动跑，支持联网查资料整理成带来源的文档，一键导出 Word。\n\n"
        "🗂 转发收藏、记账、早报与身边的人\n"
        "转发文章/截图/PDF 说「存一下」自动提要点；随口记账、记家人农历生日、每天收早报。\n\n"
        f"👉 {intro_link} ｜ {mail_link}"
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
    if t in (FEATURES, "查看功能介绍"):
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
            or (step == 2 and had_image)
            or (step == 3 and "expense_added" in types)
            or (step == 4 and "今天" in (text or "")))
    return _advance(user) if done else None
