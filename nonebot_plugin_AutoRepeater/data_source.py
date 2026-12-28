import asyncio
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum
from io import BytesIO
from time import monotonic

import httpx
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment

from .config import Config, SettingsStore
from .images import ImageKey, InvalidImage, fingerprint, similar

MAX_IMAGE_BYTES = 20 * 1024 * 1024
RECALL_WINDOW = 119
Signature = tuple[tuple[str, str | ImageKey], ...]


class Decision(Enum):
    WAIT = "等待下一条"
    SEGMENTS = "消息段不匹配"
    IMAGE = "画面不同"
    CONTENT = "文字或表情不同"
    COOLDOWN = "命中冷却"
    REPEAT = "匹配"


def compare(
    first: Signature | None, second: Signature, threshold: float = 0.90
) -> Decision:
    if first is None:
        return Decision.WAIT
    if len(first) != len(second):
        return Decision.SEGMENTS
    for (kind, left), (other, right) in zip(first, second):
        if kind != other:
            return Decision.SEGMENTS
        if left == right:
            continue
        if isinstance(left, ImageKey) and isinstance(right, ImageKey):
            if not similar(left, right):
                return Decision.IMAGE
        elif (
            kind != "text"
            or SequenceMatcher(None, left, right).quick_ratio() < threshold
        ):
            return Decision.CONTENT
    return Decision.REPEAT


def matches(
    first: Signature | None, second: Signature, threshold: float = 0.90
) -> bool:
    return compare(first, second, threshold) is Decision.REPEAT


def classify(
    previous: Signature | None, key: Signature, cooldowns: tuple[Signature, ...]
) -> Decision:
    if key in cooldowns or any(matches(old, key, 0.93) for old in cooldowns):
        return Decision.COOLDOWN
    return compare(previous, key)


async def hash_image(url: str) -> ImageKey:
    data = BytesIO()
    async with (
        httpx.AsyncClient(timeout=10, follow_redirects=True) as client,
        client.stream("GET", url) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-type", "").startswith(
            ("text/", "application/json")
        ):
            raise InvalidImage("图片链接返回了非图片内容")
        async for chunk in response.aiter_bytes():
            if data.tell() + len(chunk) > MAX_IMAGE_BYTES:
                raise InvalidImage("图片大小超限")
            data.write(chunk)
    if not data.tell():
        raise InvalidImage("图片为空")
    return await asyncio.to_thread(fingerprint, data)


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
                raise InvalidImage("图片缺少 URL")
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

    generation: int = 0

    def interrupt(self) -> None:
        self.generation += 1
        self.previous = None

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
        self.diagnostics = config.repeater_image_diagnostics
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
                group.interrupt()
                if option == "enabled":
                    group.cooldowns.clear()
                if option == "recall" and not enabled:
                    group.recalls.clear()
