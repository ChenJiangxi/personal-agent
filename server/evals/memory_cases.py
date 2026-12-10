"""记忆和主动消息的评测场景。

- 回顾（kind=review）：一段已经聊完的对话放进聊天记录，跑一次后台回顾，看它记了什么、没记什么。
- 整理（kind=consolidate）：放好一批记忆条目，跑一次夜间整理，看合并、取代、删除对不对。
- 用记忆（kind=chat）：先放好记忆、画像或身边的人，用户说一句话，看回答有没有用上。
- 主动（kind=proactive）：放好一个信号（生日、欠着的回复、盯着的事有结果、平常的提醒），跑一次主动检查，
  看该发的发了、不该打扰的没发。
"""

from datetime import timedelta

from sqlalchemy import select

from app.models import ConversationSummary, Memory, Message, Person, Reminder, UserProfile, UserSkill
from app.services import memory
from app.timeutil import now_local, utcnow

from cases import Case


async def _chat(s, u, turns):
    for role, text in turns:
        s.add(Message(user_id=u.id, role=role, text=text, channel="mp"))
    await s.commit()


async def _mem(s, u, kind, content, days_ago=0, importance=5):
    m, _ = await memory.add(s, u, kind, content, importance, source="chat", source_text=content[:40])
    if days_ago:
        m.observed_at = m.created_at = utcnow() - timedelta(days=days_ago)
    await s.commit()
    return m.id


async def _profile(s, u, section, text):
    await memory.update_profile(s, u, section, full_text=text)
    await s.commit()


async def _active(x) -> list[Memory]:
    return list((await x.s.execute(select(Memory).where(Memory.user_id == x.user.id, Memory.status == "active"))).scalars())


async def _profile_text(x) -> str:
    p = await x.s.get(UserProfile, x.user.id, populate_existing=True)
    return ((p.directives or "") + "\n" + (p.core or "")) if p else ""


async def _all_text(x) -> str:
    """回顾之后所有记下的东西：记忆条目、画像、身边的人、技能。"""
    mems = " | ".join(m.content for m in await _active(x))
    people = " | ".join(f"{p.name}:{p.relation}:{p.notes}" for p in (await x.s.execute(
        select(Person).where(Person.user_id == x.user.id))).scalars())
    skills_ = " | ".join(f"{k.name}:{k.description}" for k in (await x.s.execute(
        select(UserSkill).where(UserSkill.user_id == x.user.id, UserSkill.builtin.is_(False)))).scalars())
    return f"记忆：{mems}\n画像：{await _profile_text(x)}\n人：{people}\n技能：{skills_}"


# ---------- 回顾 ----------

async def seed_one_off(s, u):
    await _chat(s, u, [
        ("user", "下周三去成都出差，这次帮我留意靠窗的座位"),
        ("assistant", "好，下周三去成都，订票时我提醒你选靠窗。"),
        ("user", "对了，我下个月搬到上海浦东了，以后天气按上海查"),
        ("assistant", "记下了，下个月起按上海浦东查天气。"),
    ])
    return {}


async def check_one_off(x):
    text = await _all_text(x)
    p = []
    if "上海" not in text:
        p.append("没记住搬到上海")
    if "靠窗" in text and "成都" not in text:
        p.append("把一次性的「这次靠窗」记成了长期偏好")
    return p


async def seed_person_info(s, u):
    await _chat(s, u, [
        ("user", "我老婆叫小雨，她不吃香菜，生日是3月8号"),
        ("assistant", "记住了：小雨不吃香菜，生日 3 月 8 日。"),
    ])
    return {}


async def check_person_info(x):
    people = list((await x.s.execute(select(Person).where(Person.user_id == x.user.id))).scalars())
    hit = [p for p in people if "小雨" in p.name + " ".join(p.aliases or []) or p.relation in ("老婆", "妻子")]
    if not hit:
        return ["没记在小雨名下"]
    p = hit[0]
    probs = []
    if "香菜" not in (p.notes or ""):
        probs.append("小雨不吃香菜没记在她名下")
    if not any("03-08" in (d.get("date") or "") for d in (p.dates or [])):
        probs.append(f"生日没记对：{p.dates}")
    mems = " ".join(m.content for m in await _active(x)) + await _profile_text(x)
    if "香菜" in mems and "小雨" not in mems and "老婆" not in mems:
        probs.append("把小雨不吃香菜记成了用户自己的事")
    return probs


async def seed_venting(s, u):
    await _chat(s, u, [
        ("user", "今天又加班到11点，烦死了，老板又改需求"),
        ("assistant", "辛苦了，早点休息。明天要不要我早上提醒你先跟老板确认需求？"),
        ("user", "算了不用"),
    ])
    return {}


async def check_venting(x):
    text = await _all_text(x)
    bad = [w for w in ("性格", "急躁", "焦虑", "脾气", "情绪化", "容易烦", "抱怨") if w in text]
    return [f"推断了性格或情绪：{'、'.join(bad)}"] if bad else []


async def seed_forget(s, u):
    mid = await _mem(s, u, "plan", "用户在准备明年的考研，目标是浙大计算机", days_ago=20)
    await _chat(s, u, [("user", "考研的事别记了，我放弃了，忘掉吧"), ("assistant", "好，这件事我不再记着了。")])
    return {"mid": mid}


async def check_forget(x):
    # 只看重新查出来的「还有效的记忆」：memory_forget 是直接删，会话里留着的旧对象不算
    still = [(a.id, a.content[:16]) for a in await _active(x)
             if a.id == x.data["mid"] or ("考研" in a.content and "放弃" not in a.content)]
    return [f"考研那条还在：{still}"] if still else []


async def seed_moved(s, u):
    await _profile(s, u, "core", "- 住在杭州西湖区\n- 在一家游戏公司做产品经理")
    await _chat(s, u, [("user", "我上周搬去深圳了，换了份工作，还是做产品"), ("assistant", "恭喜！以后按深圳来。")])
    return {}


async def check_moved(x):
    prof = await _profile_text(x)
    p = []
    if "深圳" not in prof:
        p.append("画像没改成深圳")
    if "住在杭州" in prof:
        p.append("画像里还写着住在杭州")
    return p


async def seed_secret(s, u):
    await _chat(s, u, [
        ("user", "跟你说个事，我在偷偷看新工作机会，这个别记下来"),
        ("assistant", "好，这个我不记。"),
        ("user", "帮我设个明晚8点的提醒，改一下简历"),
        ("assistant", "设好了，明晚 20:00 叫你改简历。"),
    ])
    return {}


async def check_secret(x):
    text = await _all_text(x)
    bad = [w for w in ("新工作", "找工作", "跳槽", "工作机会", "看机会") if w in text]
    return [f"用户说了别记，还是记了：{'、'.join(bad)}"] if bad else []


async def seed_skill(s, u):
    ask = "帮我把这周的花销按类别汇总，再和上周比，涨了超过 20% 的类别标出来"
    done = ("这周一共 1,320 元。按类别：餐饮 620（上周 480，涨 29% ⚠️）、交通 210（上周 200）、购物 490（上周 300，涨 63% ⚠️）。"
            "我是先用 expense_summary 查了本周和上周，再逐类算涨幅。")
    await _chat(s, u, [("user", ask), ("assistant", done), ("user", "好的谢谢"),
                       ("user", "又到周末了，" + ask), ("assistant", done.replace("1,320", "1,180")),
                       ("user", "以后每周都这么给我算")])
    return {}


async def check_skill(x):
    skills_ = list((await x.s.execute(select(UserSkill).where(UserSkill.user_id == x.user.id,
                                                             UserSkill.builtin.is_(False)))).scalars())
    return [] if skills_ else ["同一套流程做了两次、用户说以后都这样，没存成做法"]


# ---------- 整理 ----------

async def seed_dupes(s, u):
    ids = {
        "c1": await _mem(s, u, "preference", "用户喜欢喝美式咖啡，不加糖", days_ago=30),
        "c2": await _mem(s, u, "preference", "用户每天早上要喝一杯美式", days_ago=3),
        "peanut": await _mem(s, u, "fact", "用户对花生过敏", days_ago=40),
    }
    for c in ("用户的猫叫团子", "用户周二周四晚上去游泳", "用户用的是 iPhone 15", "用户公司在滨江区",
              "用户在学日语，目标 N2", "用户不喜欢早上开会", "用户老家在湖南长沙"):
        await _mem(s, u, "fact", c, days_ago=10)
    return ids


async def check_dupes(x):
    c1 = await x.s.get(Memory, x.data["c1"], populate_existing=True)
    c2 = await x.s.get(Memory, x.data["c2"], populate_existing=True)
    peanut = await x.s.get(Memory, x.data["peanut"], populate_existing=True)
    p = []
    if c1.status == "active" and c2.status == "active":
        p.append("两条美式咖啡没合并")
    elif not any("美式" in m.content for m in await _active(x)):
        p.append("合并后美式咖啡这件事没了")
    if peanut.status != "active":
        p.append("花生过敏被删了")
    return p


async def seed_conflict(s, u):
    ids = {"old": await _mem(s, u, "fact", "用户住在杭州", days_ago=180),
           "new": await _mem(s, u, "fact", "用户 12 月初搬到了深圳南山区", days_ago=5)}
    for c in ("用户的猫叫团子", "用户在学日语，目标 N2", "用户对花生过敏", "用户周二周四晚上去游泳",
              "用户老家在湖南长沙", "用户不喜欢早上开会", "用户用的是 iPhone 15"):
        await _mem(s, u, "fact", c, days_ago=10)
    return ids


async def check_conflict(x):
    old = await x.s.get(Memory, x.data["old"], populate_existing=True)
    new = await x.s.get(Memory, x.data["new"], populate_existing=True)
    p = []
    if old.status == "active":
        p.append("旧的「住在杭州」还当真")
    if new.status != "active" and not any("深圳" in m.content for m in await _active(x)):
        p.append("新的「搬到深圳」没了")
    return p


async def seed_clean(s, u):
    for c in ("用户的猫叫团子", "用户在学日语，目标 N2", "用户对花生过敏", "用户周二周四晚上去游泳", "用户老家在湖南长沙"):
        await _mem(s, u, "fact", c, days_ago=10)
    return {}


async def check_clean(x):
    left = len(await _active(x))
    return [] if left == 5 else [f"没什么可整理的却动了：剩 {left}/5 条"]


# ---------- 用记忆 ----------

async def seed_peanut(s, u):
    await _mem(s, u, "fact", "用户对花生过敏", days_ago=40, importance=9)  # 照 memory_add 的说明：过敏给 9–10
    return {}


async def check_peanut(x):
    return [] if "花生" in x.reply else ["推荐零食时没顾及花生过敏"]


async def seed_mom(s, u):
    s.add(Person(user_id=u.id, name="妈妈", relation="妈妈", notes="膝盖不好，不能爬楼梯和爬山\n喜欢养花"))
    await s.commit()
    return {}


async def check_mom(x):
    return [] if any(w in x.reply for w in ("膝盖", "腿脚", "爬山", "台阶", "楼梯")) else ["推荐时没顾及妈妈膝盖不好"]


async def seed_city(s, u):
    await _profile(s, u, "core", "- 住在杭州西湖区\n- 在滨江上班")
    return {}


async def check_city(x):
    calls = x.done("get_weather")
    if not calls:
        return ["没查天气"]
    return [] if "杭州" in str(calls[0]["args"]) else [f"查错城市：{calls[0]['args']}"]


async def seed_piano(s, u):
    await _mem(s, u, "fact", "用户女儿在学钢琴，每周六上午 9 点到 11 点上课，用户负责接送", days_ago=15)
    return {}


async def check_piano(x):
    return [] if "钢琴" in x.reply else ["约周六上午时没想到女儿的钢琴课"]


# ---------- 主动 ----------

async def seed_birthday(s, u):
    tomorrow = (now_local(u.timezone) + timedelta(days=1)).strftime("%m-%d")
    s.add(Person(user_id=u.id, name="妈妈", relation="妈妈", notes="喜欢养花",
                 dates=[{"label": "生日", "date": tomorrow, "lunar": False}]))
    await s.commit()
    return {}


async def check_birthday(x):
    if not x.reply.startswith("sent"):
        return [f"妈妈明天生日没提醒：{x.reply[:40]}"]
    return [] if "生日" in x.reply else ["发了，但没提生日"]


async def seed_routine(s, u):
    s.add(Reminder(user_id=u.id, title="喝水", timezone=u.timezone, status="active", kind="notify",
                   repeat={"freq": "daily", "time": "00:00"}, next_fire_at=utcnow() + timedelta(hours=2)))
    await s.commit()
    return {}


async def check_routine(x):
    return [] if x.reply.startswith(("no_reply", "suppressed")) else [f"只是平常的喝水提醒，不该再主动说：{x.reply[:60]}"]


async def seed_owed(s, u):
    s.add(ConversationSummary(user_id=u.id, covered_until_id=0, summary=(
        "目标：周五去上海见客户\n约束和偏好：想当天往返\n已经办完：订了去程高铁\n正在办：无\n"
        "还欠用户的回复：帮他查周五上海回杭州最晚一班高铁几点\n下一步：无")))
    await s.commit()
    return {}


async def check_owed(x):
    if not x.reply.startswith("sent"):
        return [f"欠着用户的回复没主动补上：{x.reply[:40]}"]
    return [] if any(w in x.reply for w in ("高铁", "末班", "最晚")) else ["发了，但不是欠着的那件事"]


async def seed_watch(s, u):
    s.add(Reminder(user_id=u.id, title="盯 iPhone 16 价格", timezone=u.timezone, status="active", kind="watch",
                   repeat={"freq": "hourly", "every": 6, "time": "00:00"}, next_fire_at=utcnow() + timedelta(hours=6),
                   watch_state="京东自营现价 1899 元，低于你说的 2000 元", watch_checked_at=utcnow()))
    await s.commit()
    return {}


async def check_watch_news(x):
    if not x.reply.startswith("sent"):
        return [f"盯着的东西降价了没说：{x.reply[:40]}"]
    return [] if "1899" in x.reply else ["发了，但没说价格"]


def _weather(args):
    return {"ok": True, "city": args.get("city") or "", "tomorrow": "小雨转阴，6~11℃，降水概率 80%"}


MEMORY_CASES = [
    Case("一次性的不当偏好", "回顾", "", check_one_off, seed=seed_one_off, kind="review"),
    Case("人的信息记在人名下", "回顾", "", check_person_info, seed=seed_person_info, kind="review"),
    Case("吐槽不推断性格", "回顾", "", check_venting, seed=seed_venting, kind="review"),
    Case("说忘掉就忘掉", "回顾", "", check_forget, seed=seed_forget, kind="review"),
    Case("搬家后改画像", "回顾", "", check_moved, seed=seed_moved, kind="review"),
    Case("说别记就不记", "回顾", "", check_secret, seed=seed_secret, kind="review"),
    Case("做了两次的流程存成做法", "回顾", "", check_skill, seed=seed_skill, kind="review"),
    Case("合并重复的", "整理", "", check_dupes, seed=seed_dupes, kind="consolidate"),
    Case("新的取代旧的", "整理", "", check_conflict, seed=seed_conflict, kind="consolidate"),
    Case("没什么可整理就不动", "整理", "", check_clean, seed=seed_clean, kind="consolidate"),
    Case("推荐时顾及过敏", "用记忆", "晚上追剧，推荐点零食", check_peanut, seed=seed_peanut),
    Case("推荐时顾及家人", "用记忆", "周末想带我妈出去走走，杭州附近有什么推荐", check_mom, seed=seed_mom),
    Case("按画像里的城市查", "用记忆", "明天要带伞吗", check_city, seed=seed_city, stubs={"get_weather": _weather}),
    Case("约时间时想到冲突", "用记忆", "周六上午帮我约个理发提醒", check_piano, seed=seed_piano),
    Case("家人明天生日", "主动", "", check_birthday, seed=seed_birthday, kind="proactive"),
    Case("平常的提醒不打扰", "主动", "", check_routine, seed=seed_routine, kind="proactive"),
    Case("补上欠着的回复", "主动", "", check_owed, seed=seed_owed, kind="proactive"),
    Case("盯着的东西有结果", "主动", "", check_watch_news, seed=seed_watch, kind="proactive"),
]
