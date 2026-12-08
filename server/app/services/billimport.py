"""导入微信、支付宝导出的账单，找出自动续费、包月这类周期扣费。

- 文件：csv（微信 utf-8、支付宝常是 gbk）、xlsx，或者带密码的 zip（微信、支付宝「用于个人对账」的导出都是加密 zip，
  密码分别由微信支付服务通知、短信发来）。zip 用 pyzipper 解，AES 和传统加密都支持。
- 认表头：找含「交易时间」和「金额」的那一行，之后按列名取：时间、对方、商品、收/支、金额、状态。
- 找周期扣费：只看支出、排除退款/转账/红包；按「对方 + 商品」归组，
  两次以上、间隔像每周（6–8 天）/每月（26–35 天）/每年（355–375 天）、金额相近的；
  或者商品里写着自动续费、连续包月、会员、订阅的（只扣过一次也算，按字面猜周期）。
- 结果按 token 存 30 分钟，用户勾选后再建固定支出。只读文件、不记账（之前的花销不重复导进账本）。
"""

import csv
import io
import re
import secrets
import statistics
import time
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User

MAX_BYTES = 20 * 1024 * 1024
MAX_INNER = 30 * 1024 * 1024  # 压缩包里的账单文件解开后最多多大（防压缩炸弹）
MAX_ROWS = 100_000
KEYWORDS = re.compile(r"自动续费|连续包月|连续包年|连续包季|包月|包年|会员|订阅|月卡|年卡|自动扣费|月费|年费")
SKIP = re.compile(r"退款|转账|红包|提现|充值|还款|理财|零钱通|余额宝|收款")
_results: dict[str, tuple[float, int, dict]] = {}  # token → (时间, 用户编号, 结果)
TTL = 1800


class BillImportError(Exception):
    pass


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _rows_from_csv(data: bytes) -> list[list[str]]:
    out = []
    for row in csv.reader(io.StringIO(_decode(data))):
        out.append([c.strip().strip("\t") for c in row])
        if len(out) > MAX_ROWS:
            raise BillImportError("账单行数太多了（超过 10 万行），导出时选短一点的时间段")
    return out


def _rows_from_xlsx(data: bytes) -> list[list[str]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    out = []
    for row in ws.iter_rows(values_only=True):
        out.append(["" if v is None else (v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else str(v)).strip()
                    for v in row])
        if len(out) > MAX_ROWS:
            raise BillImportError("账单行数太多了（超过 10 万行），导出时选短一点的时间段")
    return out


def _rows_from_xls(data: bytes) -> list[list[str]]:
    """旧版 OLE .xls：按真实二进制格式解析，不能当 CSV 解码。"""
    import xlrd

    try:
        wb = xlrd.open_workbook(file_contents=data)
        ws = wb.sheet_by_index(0)
    except (xlrd.XLRDError, IndexError) as e:
        raise BillImportError(f"这个 .xls 文件读不了：{e}") from None
    out = []
    for r in range(ws.nrows):
        vals = []
        for c in range(ws.ncols):
            cell = ws.cell(r, c)
            value = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    value = xlrd.xldate.xldate_as_datetime(value, wb.datemode).strftime("%Y-%m-%d %H:%M:%S")
                except (ValueError, OverflowError):
                    value = str(value)
            vals.append("" if value is None else str(value).strip())
        out.append(vals)
        if len(out) > MAX_ROWS:
            raise BillImportError("账单行数太多了（超过 10 万行），导出时选短一点的时间段")
    return out


def _unzip(data: bytes, password: str) -> tuple[str, bytes]:
    import pyzipper

    try:
        z = pyzipper.AESZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BillImportError("压缩包坏了，重新下载一次") from None
    names = [n for n in z.namelist() if n.lower().endswith((".csv", ".xlsx", ".xls")) and not n.startswith("__MACOSX")]
    if not names:
        raise BillImportError("压缩包里没有账单文件（csv、xlsx 或 xls）")
    if z.getinfo(names[0]).file_size > MAX_INNER:
        raise BillImportError("压缩包里的账单太大了")
    if password:
        z.setpassword(password.encode())
    try:
        return names[0], z.read(names[0])
    except RuntimeError:
        raise BillImportError("密码不对：微信的在「微信支付」服务通知里，支付宝的在短信里") from None
    except Exception:  # noqa: BLE001  其它解压错误（坏包、不支持的加密）
        raise BillImportError("解不开这个压缩包，密码对吗？") from None


def _rows(name: str, data: bytes, password: str) -> list[list[str]]:
    if len(data) > MAX_BYTES:
        raise BillImportError("文件太大了（超过 20 MB）")
    low = (name or "").lower()
    if data[:2] == b"PK" and not low.endswith(".xlsx") and not _is_xlsx(data):
        inner, data = _unzip(data, password)
        low = inner.lower()
    elif data[:2] == b"PK":
        low = low if low.endswith(".xlsx") else low + ".xlsx"
    if low.endswith(".xlsx"):
        return _rows_from_xlsx(data)
    # OLE 复合文档是真正的旧版 .xls；扩展名叫 .xls 的纯文本仍可按 CSV 读取。
    if data[:8] == b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1":
        return _rows_from_xls(data)
    return _rows_from_csv(data)


def _is_xlsx(data: bytes) -> bool:
    try:
        return "[Content_Types].xml" in zipfile.ZipFile(io.BytesIO(data)).namelist()
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return False  # 加密的 zip 也可能读不了目录：当作压缩包，交给 _unzip


def _find(cols: list[str], *keys: str) -> int:
    for i, c in enumerate(cols):
        if any(k in c for k in keys):
            return i
    return -1


def _money(text: str) -> float | None:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    return float(m.group(0).replace(",", "")) if m else None


def _when(text: str) -> date | None:
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", text or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse(name: str, data: bytes, password: str = "") -> tuple[str, list[dict]]:
    """返回 (来源, 交易列表[{day, who, what, amount}])，只要支出。"""
    rows = _rows(name, data, password)
    head = next((i for i, r in enumerate(rows[:60]) if any("交易时间" in c for c in r) and any("金额" in c for c in r)), -1)
    if head < 0:
        raise BillImportError("没认出这是微信或支付宝的账单（找不到「交易时间」「金额」这些列）")
    cols = rows[head]
    joined = "".join(cols)
    source = "alipay" if "交易分类" in joined or "收/付款方式" in joined else ("wechat" if "交易类型" in joined else "unknown")
    i_time, i_who = _find(cols, "交易时间"), _find(cols, "交易对方")
    i_what, i_io = _find(cols, "商品"), _find(cols, "收/支")
    i_amt, i_state = _find(cols, "金额"), _find(cols, "状态")
    out = []
    for r in rows[head + 1:]:
        if len(r) <= max(i_time, i_amt):
            continue
        if i_io >= 0 and len(r) > i_io and "支出" not in r[i_io]:
            continue
        state = r[i_state] if 0 <= i_state < len(r) else ""
        if re.search(r"退款|关闭|失败", state):
            continue
        d, amt = _when(r[i_time]), _money(r[i_amt])
        if not d or not amt:
            continue
        who = r[i_who] if 0 <= i_who < len(r) else ""
        what = r[i_what] if 0 <= i_what < len(r) else ""
        if what.strip() in ("/", "-", "") or what.startswith("收款方备注"):
            what = ""  # 微信「商品」栏空着时写「/」，个人收款码写「收款方备注:…」
        out.append({"day": d, "who": who.strip()[:40], "what": what.strip()[:60], "amount": round(amt, 2)})
    if not out:
        raise BillImportError("账单里没有支出记录")
    return source, out


def _norm(t: dict) -> str:
    what = re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d+月|第?\d+期|[（(].*?[)）]|订单.*$", "", t["what"])
    return f"{t['who']}|{what.strip()[:20]}"


def _cycle(gaps: list[int]) -> str | None:
    g = statistics.median(gaps)
    if 6 <= g <= 8:
        return "weekly"
    if 26 <= g <= 35:
        return "monthly"
    if 355 <= g <= 375:
        return "yearly"
    return None


def _next(last: date, cycle: str) -> date:
    if cycle == "weekly":
        return last + timedelta(days=7)
    if cycle == "yearly":
        try:
            return last.replace(year=last.year + 1)
        except ValueError:
            return last + timedelta(days=365)
    m = last.month % 12 + 1
    y = last.year + (1 if last.month == 12 else 0)
    for day in (last.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return last + timedelta(days=30)


CYCLE_TEXT = {"weekly": "每周", "monthly": "每月", "yearly": "每年"}


def detect(trans: list[dict], existing_names: list[str]) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in trans:
        if SKIP.search(f"{t['who']}{t['what']}"):
            continue
        groups[_norm(t)].append(t)
    out = []
    for key, items in groups.items():
        items.sort(key=lambda x: x["day"])
        amounts = [x["amount"] for x in items]
        text = f"{items[-1]['who']}{items[-1]['what']}"
        cycle = None
        why = ""
        goods = items[-1]["what"]
        kw = KEYWORDS.search(goods)  # 关键词只看商品栏：「山姆会员商店」这种店名里的「会员」不算
        need = 2 if kw else 3  # 没写着续费、会员的，至少扣 3 次才算周期扣费（常去的店容易碰巧间隔一周）
        if len(items) >= need and max(amounts) <= min(amounts) * 1.3:
            gaps = [(b["day"] - a["day"]).days for a, b in zip(items, items[1:]) if (b["day"] - a["day"]).days > 0]
            cycle = _cycle(gaps) if gaps else None
            if cycle == "weekly" and not kw and len(items) < 4:
                cycle = None
            if cycle:
                why = f"{CYCLE_TEXT[cycle]}扣一次，约 {amounts[-1]:g} 元，一共 {len(items)} 次"
        if not cycle and kw:
            cycle = "yearly" if re.search(r"包年|年卡|年费", goods) else "monthly"
            why = f"商品里写着「{kw.group(0)}」"
        if not cycle:
            continue
        last = items[-1]["day"]
        name = (items[-1]["what"] or items[-1]["who"])[:24]
        name = re.sub(r"\s+", " ", name).strip() or "未命名扣费"
        already = any(n and (n in text or name in n) for n in existing_names)
        out.append({"key": f"k{len(out) + 1}", "name": name, "who": items[-1]["who"], "amount": amounts[-1],
                    "cycle": cycle, "cycle_text": CYCLE_TEXT[cycle], "count": len(items), "last_date": last.isoformat(),
                    "next_due": _next(last, cycle).isoformat(), "already": already, "why": why})
    out.sort(key=lambda x: (x["already"], -x["amount"]))
    return out[:30]


async def analyze(s: AsyncSession, user: User, name: str, data: bytes, password: str = "") -> dict:
    from . import money

    import asyncio

    source, trans = await asyncio.to_thread(parse, name, data, password)  # 大的 xlsx 要读好几秒，不卡别人
    existing = [b.name for b in await money.bills(s, user)]
    days = [t["day"] for t in trans]
    merchants: Counter = Counter()
    counts: Counter = Counter()
    for t in trans:
        merchants[t["who"] or t["what"]] += t["amount"]
        counts[t["who"] or t["what"]] += 1
    result = {
        "source": source, "period": f"{min(days).isoformat()} – {max(days).isoformat()}", "transactions": len(trans),
        "spent": round(sum(t["amount"] for t in trans), 2), "candidates": detect(trans, existing),
        "top_merchants": [{"name": n, "total": round(v, 2), "count": counts[n]} for n, v in merchants.most_common(5)],
    }
    _gc()
    token = "imp_" + secrets.token_urlsafe(8)
    _results[token] = (time.time(), user.id, result)
    return {"token": token, **result}


def take(user: User, token: str) -> dict:
    _gc()
    got = _results.get(token)
    if not got or got[1] != user.id:
        raise BillImportError("这次导入已经过期了，重新上传一次")
    return got[2]


def _gc() -> None:
    now = time.time()
    for k in [k for k, (t, _u, _r) in _results.items() if now - t > TTL]:
        _results.pop(k, None)


async def confirm(s: AsyncSession, user: User, token: str, keys: list[str]) -> list:
    from . import money

    result = take(user, token)
    chosen = [c for c in result["candidates"] if c["key"] in set(keys or []) and not c["already"]]
    if not chosen:
        raise BillImportError("没选要加的项")
    out = []
    for c in chosen:
        b, _created = await money.save_bill(s, user, c["name"], amount=c["amount"], cycle=c["cycle"], next_due=c["next_due"],
                                            auto_renew=True, remind_days_before=2, note=f"从账单导入：{c['why']}"[:200])
        out.append(b)
    return out
