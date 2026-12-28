from unittest.mock import AsyncMock

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter, Bot, GroupMessageEvent, Message
from nonebot.message import handle_event

nonebot.init(superusers={"42"}, command_start={"/"}, log_level="ERROR")
nonebot.get_driver().register_adapter(Adapter)
assert nonebot.load_plugin("nonebot_plugin_AutoRepeater") is not None


@pytest.fixture
def bot():
    bot = Bot(nonebot.get_adapter(Adapter), "999")
    bot.call_api = AsyncMock(return_value={"message_id": 100})
    return bot


@pytest.fixture
def dispatch(bot):
    async def send(msg, user=1, group=10, mid=20, role="member"):
        message = Message(msg)
        event = GroupMessageEvent(
            time=1,
            self_id=int(bot.self_id),
            post_type="message",
            sub_type="normal",
            user_id=user,
            message_type="group",
            message_id=mid,
            message=message,
            original_message=message.copy(),
            raw_message=str(message),
            font=0,
            sender={"user_id": user, "role": role},
            group_id=group,
        )
        await handle_event(bot, event)

    return send
