import asyncio
import json
from pathlib import Path

from pydantic import BaseModel, Field


class Config(BaseModel):
    repeater_config_path: Path = Path("data/repeater_config")
    repeat_interval: int = Field(default=300, ge=0)
    repeater_allow_group_admin: bool = True
    repeater_repeat_images: bool = True
    repeater_follow_recall: bool = True
    repeater_image_diagnostics: bool = False


class GroupSettings(BaseModel):
    enabled: bool = False
    images: bool = True
    recall: bool = True
    allow_admin: bool = True


class SettingsStore:
    def __init__(self, config: Config) -> None:
        self.path = config.repeater_config_path / "config.json"
        self.defaults = GroupSettings(
            images=config.repeater_repeat_images,
            recall=config.repeater_follow_recall,
            allow_admin=config.repeater_allow_group_admin,
        )
        self.lock = asyncio.Lock()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            self.data = {}
        if not isinstance(self.data, dict):
            raise TypeError("复读配置文件应为群号到配置的映射")

    def get(self, group_id: int) -> GroupSettings:
        item = self.data.get(str(group_id), {})
        if isinstance(item, bool):  # 兼容 0.1.x 的 {"群号": true}
            item = {"enabled": item}
        return GroupSettings.model_validate({**self.defaults.model_dump(), **item})

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    async def set(self, group_id: int, option: str, enabled: bool) -> None:
        async with self.lock:
            key = str(group_id)
            current = self.data.get(key, {})
            if isinstance(current, bool):
                current = {"enabled": current}
            updated = {**self.data, key: {**current, option: enabled}}
            await asyncio.to_thread(self._write, updated)
            self.data = updated
