"""删除服务号底部自定义菜单（恢复打开服务号时默认展示聊天输入框）。
在 server/ 目录下运行：python -m scripts.delete_menu
如需恢复自定义菜单，运行：python -m scripts.create_menu
"""

import asyncio

from app.wechat import client, oa


async def main() -> None:
    try:
        result = await oa.delete_menu()
        print("删除成功", result)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
