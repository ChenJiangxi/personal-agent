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

START, SKIP_STEP, SKIP_ALL = "带柴上岗", "跳过", "跳过教程"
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


def offer_text(user: User, *, first: bool) -> str:
    head = (f"{_hi(user)}我是{agent_name_of(user)}，住在你微信里的私人助理。\n\n"
            "怕忘的事、要按时做的事、想记的账和想法，都可以交给我。\n\n") if first else ""
    return (f"{head}花一分钟带我上岗，试试最常用的几件事：\n"
            f"{_tap(START, 1)}\n{_tap(SKIP_ALL, 2)}\n\n"
            "点上面的字没反应的话，直接发这几个字也行。")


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
    """教程口令：返回要回的话；不是口令返回 None，照常交给模型。"""
    t = (text or "").strip()
    if t == START:
        user.oa_tutorial = 1
        return step_text(1)
    if t == SKIP_ALL:
        user.oa_tutorial = DONE
        return f"好，有事直接跟我说就行。想再走一遍教程，发「{START}」。"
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
