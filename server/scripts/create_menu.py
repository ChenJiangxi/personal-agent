"""创建服务号底部菜单。在 server/ 目录下运行：python -m scripts.create_menu

菜单：看板（打开小程序）、今天（服务号里直接回今天的提醒）、聊天（打开小程序聊天页）。
小程序必须先在服务号后台「小程序管理」里关联好。
"""

import asyncio
import json

from app.config import get_settings
from app.wechat import client, oa


def build_menu() -> dict:
    st = get_settings()

    def mini(name: str, page: str) -> dict:
        return {"type": "miniprogram", "name": name, "url": st.fallback_url, "appid": st.mp_appid, "pagepath": page}

    return {
        "button": [
            {"type": "click", "name": "今天", "key": "TODAY"},
            mini("资料", "pages/library/index"),
            mini("聊天", "pages/chat/index"),
        ]
    }


async def main() -> None:
    menu = build_menu()
    print(json.dumps(menu, ensure_ascii=False, indent=2))
    try:
        result = await oa.create_menu(menu)
        print("创建成功", result)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
