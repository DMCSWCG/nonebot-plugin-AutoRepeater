import asyncio
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from hashlib import sha256
from time import monotonic

import httpx
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment

from .config import Config, SettingsStore

MAX_IMAGE_BYTES = 20 * 1024 * 1024
RECALL_WINDOW = 119
Signature = tuple[tuple[str, str], ...]


def matches(
    first: Signature | None, second: Signature, threshold: float = 0.90
) -> bool:
    """保留文字相似度判断，图片与 QQ 表情必须逐段相同。"""
    if first is None or len(first) != len(second):
        return False
    for (kind, left), (other, right) in zip(first, second):
        if kind != other:
            return False
        if left != right and (
            kind != "text"
            or SequenceMatcher(None, left, right).quick_ratio() < threshold
        ):
            return False
    return True


async def hash_image(url: str) -> str:
    digest = sha256()
    size = 0
    async with (
        httpx.AsyncClient(timeout=10, follow_redirects=True) as client,
        client.stream("GET", url) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-type", "").startswith(
            ("text/", "application/json")
        ):
            raise ValueError("图片链接返回了非图片内容")
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_IMAGE_BYTES:
                raise ValueError("单张图片超过 20 MiB")
            digest.update(chunk)
    if not size:
        raise ValueError("图片为空")
    return digest.hexdigest()


async def signature(
    bot: Bot, message: Message, images: bool
) -> tuple[Signature, Message] | None:
    if not message or any(
        seg.type not in {"text", "face", "image"}
        or (seg.type == "image" and not images)
        for seg in message
    ):
        return None

    parts = []
    reply = Message()
    for seg in message:
        if seg.type == "image":
            url = seg.data.get("url")
            if not url and (file := seg.data.get("file")):
                info = await bot.get_image(file=file)
                url = info.get("url") if info else None
            if not url:
                return None
            parts.append(("image", await hash_image(url)))
            reply.append(MessageSegment.image(url))
        elif seg.type == "face":
            parts.append(("face", str(seg.data["id"])))
            reply.append(MessageSegment.face(int(seg.data["id"])))
        else:
            text = seg.data["text"]
            parts.append(("text", text))
            reply.append(MessageSegment.text(text))
    return tuple(parts), reply


@dataclass
class GroupState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    previous: Signature | None = None
    cooldowns: dict[Signature, float] = field(default_factory=dict)
    recalls: dict[int, tuple[int, float]] = field(default_factory=dict)

    def expire(self) -> None:
        now = monotonic()
        self.cooldowns = {key: end for key, end in self.cooldowns.items() if end > now}
        self.recalls = {
            key: item for key, item in self.recalls.items() if item[1] > now
        }


class Repeater:
    def __init__(self, config: Config):
        self.settings = SettingsStore(config)
        self.interval = config.repeat_interval
        self.groups: dict[tuple[str, int], GroupState] = {}

    def group(self, bot_id: str, group_id: int) -> GroupState:
        key = (bot_id, group_id)
        if key not in self.groups:
            self.groups[key] = GroupState()
        return self.groups[key]

    async def configure(self, group_id: int, option: str, enabled: bool):
        await self.settings.set(group_id, option, enabled)
        for (_, gid), group in self.groups.items():
            if gid == group_id:
                group.previous = None
                if option == "enabled":
                    group.cooldowns.clear()
                if option == "recall" and not enabled:
                    group.recalls.clear()
