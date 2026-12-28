import asyncio
from time import monotonic
from typing import Annotated

import httpx
from nonebot import get_plugin_config, logger, on_command, on_message, on_notice
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    GroupRecallNoticeEvent,
    Message,
)
from nonebot.exception import AdapterException
from nonebot.params import Command, CommandArg
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata

from .config import Config
from .data_source import RECALL_WINDOW, Repeater, matches, signature

__plugin_meta__ = PluginMetadata(
    name="AutoRepeater（群聊复读机）",
    description="连续收到两条匹配的群消息时自动复读，支持图片和跟随撤回。",
    usage="自动复读 开启/关闭，图片复读 开启/关闭，跟随撤回 开启/关闭，复读管理权限 开启/关闭",
    type="application",
    homepage="https://github.com/DMCSWCG/nonebot-plugin-AutoRepeater",
    config=Config,
    supported_adapters={"~onebot.v11"},
)

repeater = Repeater(get_plugin_config(Config))
options = {
    "自动复读": "enabled",
    "自动复读设置": "enabled",
    "自动+1设置": "enabled",
    "图片复读": "images",
    "跟随撤回": "recall",
    "复读管理权限": "allow_admin",
}
configure = on_command(
    "自动复读", aliases=set(options) - {"自动复读"}, priority=10, block=True
)
repeat = on_message(priority=99, block=False)
recall = on_notice(priority=10, block=False)
config_lock = asyncio.Lock()


def label(value: bool) -> str:
    return "开启" if value else "关闭"


@configure.handle()
async def configure_group(
    bot: Bot,
    event: GroupMessageEvent,
    command: Annotated[tuple[str, ...], Command()],
    args: Annotated[Message, CommandArg()],
):
    group_id = event.group_id
    title = command[0]
    option = options[title]
    value = args.extract_plain_text().strip()
    superuser = await SUPERUSER(bot, event)
    async with config_lock:
        settings = repeater.settings.get(group_id)
        if not superuser:
            if event.sender.role not in ("owner", "admin"):
                await configure.finish("仅超级用户、群主和管理员可以配置复读。")
            if option == "allow_admin" or not settings.allow_admin:
                await configure.finish("此项仅超级用户可配置。")
        if value not in ("开启", "关闭"):
            await configure.finish(
                f"自动复读：{label(settings.enabled)}\n图片复读：{label(settings.images)}\n"
                f"跟随撤回：{label(settings.recall)}\n群主和管理员配置权限：{label(settings.allow_admin)}\n"
                f"用法：{title} 开启/关闭"
            )
        try:
            await repeater.configure(group_id, option, value == "开启")
        except OSError as exc:
            logger.warning(f"复读配置保存失败（群 {group_id}）：{exc}")
            await configure.finish("设置失败，请检查配置文件目录。")
    await configure.finish(f"设置成功！{title}已{value}。")


@repeat.handle()
async def repeat_message(bot: Bot, event: GroupMessageEvent):
    group_id = event.group_id
    if event.user_id == event.self_id or not repeater.settings.get(group_id).enabled:
        return

    # 同一群按接收顺序处理，避免图片下载耗时不同打乱连续消息。
    group = repeater.group(bot.self_id, group_id)
    async with group.lock:
        settings = repeater.settings.get(group_id)
        if not settings.enabled:
            return
        group.expire()
        previous, group.previous = group.previous, None
        try:
            result = await signature(bot, event.get_message(), settings.images)
        except (AdapterException, httpx.HTTPError, ValueError) as exc:
            logger.warning(
                f"跳过无法读取的复读图片（群 {group_id}）：{type(exc).__name__}"
            )
            return
        if result is None or settings != repeater.settings.get(group_id):
            return
        key, reply = result
        if key in group.cooldowns or any(
            matches(old, key, 0.93) for old in group.cooldowns
        ):
            return
        if not matches(previous, key):
            group.previous = key
            return
        try:
            sent = await repeat.send(reply)
        except AdapterException as exc:
            logger.warning(f"复读失败（群 {group_id}）：{type(exc).__name__}")
            return
        now = monotonic()
        if repeater.interval:
            group.cooldowns[key] = now + repeater.interval
        if settings.recall and sent and "message_id" in sent:
            group.recalls[event.message_id] = (sent["message_id"], now + RECALL_WINDOW)


@recall.handle()
async def follow_recall(bot: Bot, event: GroupRecallNoticeEvent):
    group = repeater.groups.get((bot.self_id, event.group_id))
    if group is None:
        return
    async with group.lock:
        group.expire()
        item = group.recalls.pop(event.message_id, None)
        if item and repeater.settings.get(event.group_id).recall:
            try:
                await bot.delete_msg(message_id=item[0])
            except AdapterException as exc:
                logger.warning(
                    f"复读跟随撤回失败（群 {event.group_id}）：{type(exc).__name__}"
                )
