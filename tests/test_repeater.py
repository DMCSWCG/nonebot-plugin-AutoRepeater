import json
from hashlib import sha256

import httpx
import pytest
from nonebot.adapters.onebot.v11 import GroupRecallNoticeEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.message import handle_event

import nonebot_plugin_AutoRepeater as plugin
from nonebot_plugin_AutoRepeater.data_source import Repeater, hash_image

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def service(tmp_path, monkeypatch):
    config = plugin.Config(repeater_config_path=tmp_path)
    (tmp_path / "config.json").write_text('{"10": true, "11": false}')
    repeater = Repeater(config)
    monkeypatch.setattr(plugin, "repeater", repeater)
    return repeater


GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"


def picture(file="cached.gif", url="https://example.org/image"):
    return MessageSegment("image", {"file": file, "url": url})


@pytest.fixture
def downloads(monkeypatch):
    requests = []
    client = httpx.AsyncClient

    def respond(request):
        requests.append(request)
        if request.url.path == "/bad":
            return httpx.Response(404)
        return httpx.Response(
            200, content=GIF + b"extra" if request.url.path == "/different" else GIF
        )

    def factory(**kwargs):
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return requests


async def withdraw(bot, group=10, mid=20):
    await handle_event(
        bot,
        GroupRecallNoticeEvent(
            time=1,
            self_id=int(bot.self_id),
            post_type="notice",
            notice_type="group_recall",
            user_id=1,
            group_id=group,
            operator_id=1,
            message_id=mid,
        ),
    )


async def test_legacy_and_cooldown(dispatch, bot, service):
    await dispatch("你好", group=11)
    await dispatch("你好", group=11)
    await dispatch("你好")
    bot.call_api.assert_not_awaited()
    await dispatch("你好")
    await dispatch("你好")
    await dispatch("你好")
    bot.call_api.assert_awaited_once()
    assert str(bot.call_api.call_args.kwargs["message"]) == "你好"
    service.group("999", 10).cooldowns[(("text", "你好"),)] = 0
    await dispatch("你好")
    await dispatch("你好")
    assert bot.call_api.await_count == 2


@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_superuser_delegation(service, bot, dispatch, role, tmp_path):
    await dispatch("/自动复读 关闭", role=role)
    assert not service.settings.get(10).enabled
    await dispatch("/复读管理权限 关闭", user=42)
    assert not service.settings.get(10).allow_admin
    for cmd in (
        "复读管理权限 开启",
        "自动+1设置 开启",
        "图片复读 关闭",
        "跟随撤回 关闭",
    ):
        await dispatch("/" + cmd, role=role)
        assert "仅超级用户" in str(bot.call_api.call_args.kwargs["message"])
    assert not service.settings.get(10).enabled
    await dispatch("/自动+1设置 开启", user=42)
    assert service.settings.get(10).enabled
    assert json.loads((tmp_path / "config.json").read_text())["11"] is False
    reloaded = Repeater(plugin.Config(repeater_config_path=tmp_path))
    assert not reloaded.settings.get(10).allow_admin
    assert reloaded.settings.get(11).allow_admin
    await dispatch("/复读管理权限 开启", user=42)
    await dispatch("/自动复读设置 关闭", role=role)
    assert not service.settings.get(10).enabled


async def test_member_cannot_change_config(service, dispatch):
    for cmd in ("自动复读", "复读管理权限", "图片复读", "跟随撤回"):
        await dispatch("/" + cmd + " 关闭")
    assert all(service.settings.get(10).model_dump().values())


async def test_disabled_by_default(tmp_path, monkeypatch, dispatch, bot):
    config = plugin.Config(
        repeater_config_path=tmp_path / "new", repeater_allow_group_admin=False
    )
    instance = Repeater(config)
    monkeypatch.setattr(plugin, "repeater", instance)
    await dispatch("测试")
    await dispatch("测试")
    bot.call_api.assert_not_awaited()
    await dispatch("/自动复读 开启", role="owner")
    assert not instance.settings.get(10).enabled
    await dispatch("/自动复读 开启", user=42)
    assert instance.settings.get(10).enabled


async def test_recall_scoped_and_once(bot, dispatch):
    await dispatch("复读", mid=19)
    await dispatch("复读")
    bot.call_api.reset_mock()
    await withdraw(bot, group=11)
    await withdraw(bot, mid=19)
    bot.call_api.assert_not_awaited()
    await withdraw(bot)
    await withdraw(bot)
    bot.call_api.assert_awaited_once_with("delete_msg", message_id=100)


async def test_recall_disabled_and_expired(service, bot, dispatch):
    await dispatch("过期")
    await dispatch("过期")
    service.group("999", 10).recalls[20] = (100, 0)
    bot.call_api.reset_mock()
    await withdraw(bot)
    bot.call_api.assert_not_awaited()
    await dispatch("/跟随撤回 关闭", role="admin")
    assert not service.settings.get(10).recall
    await dispatch("测试")
    await dispatch("测试")
    bot.call_api.reset_mock()
    await withdraw(bot)
    bot.call_api.assert_not_awaited()


async def test_sha256_and_mixed_images(bot, dispatch, downloads):
    assert await hash_image("https://example.org/image") == sha256(GIF).hexdigest()
    prefix = Message("ok") + MessageSegment.face(5)
    await dispatch(prefix + picture(file="a"))
    await dispatch(prefix + picture(file="b", url="https://example.org/new"))
    bot.call_api.assert_awaited_once()
    reply = bot.call_api.call_args.kwargs["message"]
    assert [seg.type for seg in reply] == ["text", "face", "image"]
    assert reply[-1].data["file"] == "https://example.org/new"


async def test_different_bytes_same_filename_and_download_failure(
    bot, dispatch, downloads
):
    await dispatch(picture())
    await dispatch(picture(url="https://example.org/different"))
    await dispatch(picture(url="https://example.org/bad"))
    await dispatch(picture(url="https://example.org/different"))
    bot.call_api.assert_not_awaited()
    assert len(downloads) == 4


async def test_images_disabled_skips_whole_message(bot, dispatch, downloads, service):
    await dispatch("/图片复读 关闭", role="owner")
    assert not service.settings.get(10).images
    bot.call_api.reset_mock()
    await dispatch("文本")
    await dispatch(Message("文本") + picture())
    await dispatch(Message("文本") + picture())
    await dispatch("文本")
    assert not downloads
    bot.call_api.assert_not_awaited()
    await dispatch("文本")
    bot.call_api.assert_awaited_once()


async def test_send_failure_no_recall_or_cooldown(service, bot, dispatch):
    bot.call_api.side_effect = ActionFailed(retcode=404)
    await dispatch("重试")
    await dispatch("重试")
    group = service.group("999", 10)
    assert not group.cooldowns
    assert not group.recalls
    bot.call_api.side_effect = None
    await dispatch("重试")
    await dispatch("重试")
    assert bot.call_api.await_count == 2


async def test_text_similarity_and_exact_face(bot, dispatch):
    await dispatch("我们今天一起去公园散步")
    await dispatch("我们今天一起去公园散步！")
    bot.call_api.assert_awaited_once()
    bot.call_api.reset_mock()
    await dispatch(Message("测试") + MessageSegment.face(1))
    await dispatch(Message("测试") + MessageSegment.face(2))
    bot.call_api.assert_not_awaited()


async def test_missing_image_url_and_disabled_recall(bot, dispatch, downloads):
    bot.call_api.return_value = {"url": "https://example.org/image"}
    await dispatch(MessageSegment("image", {"file": "a"}))
    bot.call_api.assert_awaited_once_with("get_image", file="a")
    assert len(downloads) == 1
    bot.call_api.return_value = {"message_id": 200}
    await dispatch(picture())
    assert bot.call_api.call_args.args == ("send_msg",)
    await dispatch("/跟随撤回 关闭", user=42)
    await dispatch("/跟随撤回 开启", user=42)
    bot.call_api.reset_mock()
    await withdraw(bot)
    bot.call_api.assert_not_awaited()


async def test_multiple_images_in_order(bot, dispatch, downloads):
    a = picture()
    b = picture(url="https://example.org/different")
    await dispatch(a + b)
    await dispatch(b + a)
    bot.call_api.assert_not_awaited()
    await dispatch(b + a)
    bot.call_api.assert_awaited_once()
    assert len(downloads) == 6
