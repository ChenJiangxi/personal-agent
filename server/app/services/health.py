"""健康记录：体重、血压、血糖、心率、睡眠、体温；体检单和化验单；吃了什么；在吃的药。

定位是「记录和解读」，不是诊断：解读只说哪些指标超出了单子上的参考范围、一般意味着什么、建议问医生什么，
不下结论、不建议用药。页面底部写「记录和参考，不能代替医生」。
体检单：拍照走看图模型、PDF 先抽文字再交给文字模型，都要求输出 JSON（名称、数值、单位、参考范围）；
高低以单子上的参考范围为准，模型没标的由代码按数值和范围算。
饮食：照片或一句话，模型估每样东西的量和热量（粗估，参考用）。
用药：每个服用时间建一条每日提醒；停药就把这些提醒取消。
"""

import json
import logging
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, HealthMetric, LabReport, Meal, Medication, Reminder, User
from ..timeutil import human_time, iso_local, local_to_utc, now_local, parse_local, to_local, utcnow

log = logging.getLogger(__name__)

KINDS = {
    "weight": ("体重", "kg", 20, 300), "bp": ("血压", "mmHg", 40, 260), "glucose": ("血糖", "mmol/L", 1, 35),
    "heart_rate": ("心率", "次/分", 25, 220), "sleep": ("睡眠", "小时", 0, 24), "temperature": ("体温", "℃", 34, 43),
}
MEALS = {"breakfast": "早饭", "lunch": "午饭", "dinner": "晚饭", "snack": "加餐"}
DISCLAIMER = "记录和参考，不能代替医生"

REPORT_PROMPT = """这是一份体检单或化验单。把里面的检查指标逐项抄出来，只输出 JSON（不要别的字）：
{"title": "体检/化验名称，如「2026 年度体检」「血常规」", "date": "YYYY-MM-DD，单子上没写就空",
 "items": [{"name": "指标名", "value": "数值（原样）", "unit": "单位", "ref": "参考范围（原样，如 3.1-5.7、<5.2）", "flag": "high|low|normal|"}]}
flag 按单子上的箭头或 H/L 标记填；单子上没标就空着。不要编造单子上没有的指标。"""

SUMMARY_PROMPT = """下面是用户一份{title}里超出参考范围的指标。用白话写一段解读（150 字以内）：
每项一般意味着什么、平时可以注意什么、建议复查或问医生什么。不要下诊断，不要建议具体用药，语气平和不吓人。
最后一句固定写「这只是参考，具体请问医生。」

{lines}"""

MEAL_PROMPT = """估算这一餐吃了什么、各多少、大约多少千卡（按常见份量粗估）。只输出 JSON：
{"meal": "breakfast|lunch|dinner|snack（看不出来就空）", "items": [{"name": "牛肉面", "amount": "一大碗", "kcal": 550}]}
{extra}"""


class HealthError(Exception):
    pass


def _fmt(v: float) -> str:
    return f"{v:g}"


def metric_out(m: HealthMetric, tz: str) -> dict:
    name, unit, _lo, _hi = KINDS.get(m.kind, (m.kind, "", 0, 0))
    text = f"{_fmt(m.value)}/{_fmt(m.value2)} {unit}" if m.kind == "bp" and m.value2 is not None else f"{_fmt(m.value)} {unit}"
    return {"id": m.id, "kind": m.kind, "name": name, "value": m.value, "value2": m.value2, "unit": unit, "text": text,
            "measured_at": iso_local(m.measured_at, tz), "measured_text": human_time(m.measured_at, tz), "note": m.note or ""}


def report_out(r: LabReport, tz: str, att: Attachment | None = None, *, with_items: bool = True) -> dict:
    from ..schemas import attachment_out

    items = list(r.items or [])
    abnormal_count = sum(1 for x in items if x.get("flag") in ("high", "low"))
    unknown_count = sum(1 for x in items if x.get("flag") not in ("high", "low", "normal"))
    summary = r.summary or ""
    if unknown_count:
        note = f"另有 {unknown_count} 项缺少参考范围或无法判断，不能据此保证正常。"
        if abnormal_count == 0 and (not summary or "都在参考范围内" in summary):
            summary = f"未识别出明确异常，但有 {unknown_count} 项无法判断，不能说都在参考范围内。这只是参考，具体请问医生。"
        elif "无法判断" not in summary and "未能判断" not in summary:
            summary = (summary + " " + note).strip()
    out = {"id": r.id, "title": r.title or "检查报告", "date": r.date, "attachment": attachment_out(att) if att else None,
           "abnormal_count": abnormal_count, "unknown_count": unknown_count, "summary": summary,
           "created_at": iso_local(r.created_at, tz)}
    if with_items:
        # 异常的排前面
        out["items"] = sorted(items, key=lambda x: 0 if x.get("flag") in ("high", "low") else 1)
    return out


def meal_out(m: Meal, tz: str, att: Attachment | None = None) -> dict:
    from ..schemas import attachment_out

    return {"id": m.id, "meal": m.meal, "meal_text": MEALS.get(m.meal, "加餐"), "items": m.items or [], "kcal": m.kcal,
            "attachment": attachment_out(att) if att else None, "eaten_text": human_time(m.eaten_at, tz)}


def medication_out(m: Medication) -> dict:
    return {"id": m.id, "name": m.name, "dose": m.dose, "times": m.times or [], "active": m.active,
            "reminder_ids": m.reminder_ids or [], "note": m.note or ""}


# ---------- 指标 ----------


def _when(text: str | None, tz: str):
    if not text:
        return utcnow()
    try:
        return local_to_utc(parse_local(text), tz)
    except ValueError:
        raise HealthError("时间格式是 YYYY-MM-DD HH:MM") from None


async def add_metric(s: AsyncSession, user: User, kind: str, value, value2=None, at: str | None = None,
                     note: str = "") -> HealthMetric:
    if kind not in KINDS:
        raise HealthError("只能记：体重、血压、血糖、心率、睡眠、体温")
    name, _unit, lo, hi = KINDS[kind]
    try:
        v = float(value)
        v2 = float(value2) if value2 not in (None, "") else None
    except (TypeError, ValueError):
        raise HealthError("数值要是数字") from None
    if not lo <= v <= hi or (v2 is not None and not lo <= v2 <= hi):
        raise HealthError(f"{name}的数值看着不对，再确认一下")
    if kind == "bp" and v2 is None:
        raise HealthError("血压要两个数：高压和低压，如 128/82")
    m = HealthMetric(user_id=user.id, kind=kind, value=v, value2=v2, measured_at=_when(at, user.timezone),
                     note=(note or "").strip()[:200])
    s.add(m)
    await s.flush()
    return m


async def metrics(s: AsyncSession, user: User, kind: str, days: int = 30) -> list[HealthMetric]:
    return list((await s.execute(select(HealthMetric).where(
        HealthMetric.user_id == user.id, HealthMetric.kind == kind,
        HealthMetric.measured_at >= utcnow() - timedelta(days=days)).order_by(HealthMetric.measured_at))).scalars().all())


# ---------- 体检单 ----------


def _num(text) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(text or ""))
    return float(m.group(0)) if m else None


_UP = ("high", "h", "↑", "偏高", "高")
_DOWN = ("low", "l", "↓", "偏低", "低")


def _flag(item: dict) -> str:
    """单子上标了的（high/low、H/L、↑/↓）照单子；没标的按数值和参考范围算。"""
    f = str(item.get("flag") or "").strip().lower()
    if f in ("normal", "正常"):
        return "normal"
    if f in _UP:
        return "high"
    if f in _DOWN:
        return "low"
    v = _num(item.get("value"))
    ref = str(item.get("ref") or "").replace("，", ",").strip()
    if v is None or not ref:
        return ""
    rng = re.search(r"(\d+(?:\.\d+)?)\s*[-~～—–至到]+\s*(\d+(?:\.\d+)?)", ref)
    if rng:
        lo, hi = float(rng.group(1)), float(rng.group(2))
        return "high" if v > hi else ("low" if v < lo else "normal")
    one = re.search(r"(\d+(?:\.\d+)?)", ref)
    if one and ref.startswith(("<", "＜", "≤", "<=")):
        return "high" if v > float(one.group(1)) else "normal"
    if one and ref.startswith((">", "＞", "≥", ">=")):
        return "low" if v < float(one.group(1)) else "normal"
    return ""


def _json(raw: str):
    text = raw or ""
    i = min([x for x in (text.find("{"), text.find("[")) if x >= 0], default=-1)
    if i < 0:
        return None
    try:
        val, _ = json.JSONDecoder().raw_decode(text[i:])
        return val
    except ValueError:
        return None


async def import_report(s: AsyncSession, user: User, att: Attachment, title: str = "") -> LabReport:
    import httpx
    from .. import media
    from ..agent import llm, vision
    from . import usage

    data = media.read_bytes(att)
    if data is None:
        raise HealthError("原文件已经过了保留期，重新发一次")
    if att.kind == "image":
        if not vision.available():
            raise HealthError("还没配置看图模型，读不了图片里的体检单")
        try:
            raw = await vision.ask(data, att.mime or "image/jpeg", REPORT_PROMPT, timeout=120)
        except (RuntimeError, httpx.HTTPError, llm.LLMError) as e:
            log.warning("体检单识图失败：%s", e.__class__.__name__)
            raise HealthError("图片识别暂时失败，请稍后再试") from None
    else:
        text = att.text or ""
        if not text and (att.name or "").lower().endswith(".pdf"):
            text = media._pdf_text(data)
        if len(text.strip()) < 20:
            raise HealthError("这个文件里没读出文字（扫描件请拍照发图）")
        try:
            raw = await llm.complete([{"role": "user", "content": REPORT_PROMPT + "\n\n单子的文字：\n" + text[:12000]}])
        except (RuntimeError, httpx.HTTPError, llm.LLMError) as e:
            log.warning("体检单文本解析失败：%s", e.__class__.__name__)
            raise HealthError("报告解析暂时失败，请稍后再试") from None
    await usage.add(s, user, 1)
    got = _json(raw)
    if not isinstance(got, dict) or not isinstance(got.get("items"), list) or not got["items"]:
        raise HealthError("没从这份单子里认出指标，换一张清楚点的照片试试")
    items = []
    for it in got["items"][:120]:
        if not isinstance(it, dict) or not str(it.get("name") or "").strip():
            continue
        item = {"name": str(it["name"]).strip()[:40], "value": str(it.get("value") or "").strip()[:20],
                "unit": str(it.get("unit") or "").strip()[:20], "ref": str(it.get("ref") or "").strip()[:40]}
        item["flag"] = _flag({**item, "flag": it.get("flag")})
        items.append(item)
    date_ = str(got.get("date") or "")[:10]
    r = LabReport(user_id=user.id, title=(title or str(got.get("title") or "") or "检查报告").strip()[:60],
                  date=date_ if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_) else "", attachment_id=att.id, items=items)
    abnormal = [x for x in items if x["flag"] in ("high", "low")]
    unknown = [x for x in items if x["flag"] not in ("high", "low", "normal")]
    if abnormal:
        lines = "\n".join(f"- {x['name']} {x['value']} {x['unit']}（参考 {x['ref']}，{'偏高' if x['flag'] == 'high' else '偏低'}）"
                          for x in abnormal[:20])
        try:
            r.summary = (await llm.complete([{"role": "user", "content": SUMMARY_PROMPT.format(title=r.title, lines=lines)}],
                                            model=llm.cheap_model()) or "").strip()[:1200]
            await usage.add(s, user, 1)
        except Exception as e:  # noqa: BLE001  解读没写成不影响指标入库
            log.warning("体检解读没写成：%s", e.__class__.__name__)
        if unknown:
            r.summary = ((r.summary or "") + f" 另有 {len(unknown)} 项无法判断，不能据此保证正常。").strip()
    elif unknown:
        r.summary = f"未识别出明确异常，但有 {len(unknown)} 项无法判断，不能说都在参考范围内。这只是参考，具体请问医生。"
    else:
        r.summary = "单子上的指标都在参考范围内。这只是参考，具体请问医生。"
    s.add(r)
    await s.flush()
    return r


# ---------- 饮食 ----------


async def log_meal(s: AsyncSession, user: User, *, text: str = "", att: Attachment | None = None, meal: str = "",
                   at: str | None = None) -> Meal:
    import httpx
    from .. import media
    from ..agent import llm, vision
    from . import usage

    extra = f"用户说：{text}" if text else ""
    if att is not None and att.kind == "image" and vision.available():
        data = media.read_bytes(att)
        if data is None:
            raise HealthError("照片已经过了保留期")
        try:
            raw = await vision.ask(data, att.mime or "image/jpeg", MEAL_PROMPT.replace("{extra}", extra), timeout=90)
        except (RuntimeError, httpx.HTTPError, llm.LLMError) as e:
            log.warning("饮食照片识别失败：%s", e.__class__.__name__)
            raise HealthError("图片识别暂时失败，请稍后再试") from None
    elif text:
        try:
            raw = await llm.complete([{"role": "user", "content": MEAL_PROMPT.replace("{extra}", extra)}], model=llm.cheap_model())
        except (RuntimeError, httpx.HTTPError, llm.LLMError) as e:
            log.warning("饮食文字估算失败：%s", e.__class__.__name__)
            raise HealthError("饮食识别暂时失败，请稍后再试") from None
    else:
        raise HealthError("说说吃了什么，或者拍张照")
    await usage.add(s, user, 1)
    got = _json(raw)
    items = []
    for it in (got.get("items") if isinstance(got, dict) else []) or []:
        if isinstance(it, dict) and str(it.get("name") or "").strip():
            try:
                kcal = max(0, min(5000, int(float(it.get("kcal") or 0))))
            except (TypeError, ValueError):
                kcal = 0
            items.append({"name": str(it["name"]).strip()[:30], "amount": str(it.get("amount") or "").strip()[:20], "kcal": kcal})
    if not items:
        raise HealthError("没认出吃了什么")
    when = _when(at, user.timezone)
    guess = meal or (got.get("meal") if isinstance(got, dict) else "") or ""
    if guess not in MEALS:
        h = to_local(when, user.timezone).hour
        guess = "breakfast" if h < 10 else ("lunch" if h < 15 else ("dinner" if 17 <= h < 22 else "snack"))
    m = Meal(user_id=user.id, meal=guess, items=items[:12], kcal=sum(x["kcal"] for x in items[:12]),
             attachment_id=att.id if att else None, eaten_at=when)
    s.add(m)
    await s.flush()
    return m


async def meals_today(s: AsyncSession, user: User) -> list[Meal]:
    start = now_local(user.timezone).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    a = local_to_utc(start, user.timezone)
    return list((await s.execute(select(Meal).where(Meal.user_id == user.id, Meal.eaten_at >= a)
                                 .order_by(Meal.eaten_at))).scalars().all())


# ---------- 用药 ----------


async def add_medication(s: AsyncSession, user: User, name: str, dose: str, times: list[str], note: str = "") -> Medication:
    from ..reminders.schedule import next_fire

    name = (name or "").strip()[:40]
    if not name:
        raise HealthError("药名呢？")
    clean = []
    for t in times or []:
        t = str(t).strip()
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) and t not in clean:
            clean.append(t)
    if not clean:
        raise HealthError("每天几点吃？如 08:00")
    ids = []
    for t in clean[:6]:
        rep = {"freq": "daily", "time": t}
        r = Reminder(user_id=user.id, title=f"吃{name}" + (f" {dose}" if dose else ""), note=note[:200], kind="notify",
                     timezone=user.timezone, require_confirm=True, repeat=rep,
                     next_fire_at=next_fire(rep, user.timezone, utcnow()), status="active")
        s.add(r)
        await s.flush()
        ids.append(r.id)
    m = Medication(user_id=user.id, name=name, dose=(dose or "").strip()[:40], times=clean[:6], reminder_ids=ids,
                   note=(note or "").strip()[:200])
    s.add(m)
    await s.flush()
    return m


async def stop_medication(s: AsyncSession, user: User, m: Medication) -> None:
    for rid in m.reminder_ids or []:
        r = await s.get(Reminder, rid)
        if r is not None and r.user_id == user.id and r.status == "active":
            r.status, r.next_fire_at = "cancelled", None
    m.active = False
    await s.flush()


# ---------- 总览 ----------


async def overview(s: AsyncSession, user: User) -> dict:
    from . import werun

    tz = user.timezone
    out_metrics = {}
    for kind in ("weight", "bp", "glucose", "heart_rate", "sleep"):
        rows = await metrics(s, user, kind, 30)
        latest = rows[-1] if rows else (await s.execute(select(HealthMetric).where(
            HealthMetric.user_id == user.id, HealthMetric.kind == kind).order_by(HealthMetric.measured_at.desc()).limit(1))).scalar()
        days: dict[str, float] = {}
        for m in rows:
            days[to_local(m.measured_at, tz).strftime("%Y-%m-%d")] = m.value  # 同一天取最后一次
        out_metrics[kind] = {"latest": metric_out(latest, tz) if latest else None,
                             "days": [{"day": d, "value": v} for d, v in sorted(days.items())]}
    reports = (await s.execute(select(LabReport).where(LabReport.user_id == user.id)
                               .order_by(LabReport.id.desc()).limit(5))).scalars().all()
    meals = await meals_today(s, user)
    meds = (await s.execute(select(Medication).where(Medication.user_id == user.id)
                            .order_by(Medication.active.desc(), Medication.id.desc()))).scalars().all()
    return {
        "metrics": out_metrics,
        "steps": await werun.steps_out(s, user) if user.werun else None,
        "reports": [report_out(r, tz, with_items=False) for r in reports],
        "meals_today": {"kcal": sum(m.kcal for m in meals), "items": [meal_out(m, tz) for m in meals]},
        "medications": [medication_out(m) for m in meds],
        "disclaimer": DISCLAIMER,
    }
