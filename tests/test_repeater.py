import json
from hashlib import sha256
from io import BytesIO

import httpx
import pytest
from nonebot.adapters.onebot.v11 import GroupRecallNoticeEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.message import handle_event
from PIL import Image, ImageDraw, ImageFont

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


def animated_gif():
    output = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(
        output,
        format="GIF",
        save_all=True,
        append_images=[Image.new("RGB", (4, 4), "red")],
    )
    return output.getvalue()


GIF = animated_gif()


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
    assert (await hash_image("https://example.org/image")).digest == sha256(
        GIF
    ).hexdigest()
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


def encode(image, fmt="PNG", **kwargs):
    output = BytesIO()
    image.save(output, format=fmt, **kwargs)
    return output.getvalue()


def sticker():
    image = Image.new("RGB", (486, 486), "#f6f7fa")
    draw = ImageDraw.Draw(image)
    draw.ellipse((35, 18, 445, 420), fill="#ecbf82", outline="black", width=4)
    draw.rectangle((115, 150, 152, 187), fill="black")
    draw.ellipse((315, 120, 385, 215), fill="#353542")
    draw.arc((140, 180, 364, 325), start=0, end=170, fill="#7d3434", width=14)
    draw.text((98, 420), "OK!", fill="black", font=ImageFont.load_default(size=48))
    return image


@pytest.fixture
def media(monkeypatch):
    image = sticker()
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((95, 416, 175, 478), fill="#f6f7fa")

    def animation(color):
        return encode(
            image,
            "GIF",
            save_all=True,
            append_images=[Image.new("RGB", image.size, color)],
        )

    files = {
        "original": encode(image),
        "repacked": encode(image, compress_level=1),
        "jpeg": encode(image, "JPEG", quality=85),
        "small": encode(image.resize((225, 225), Image.Resampling.LANCZOS)),
        "changed": encode(changed),
        "mirror": encode(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)),
        "wide": encode(image.resize((530, 486))),
        "red": animation("red"),
        "green": animation("green"),
        "invalid": b"invalid image",
        "empty": b"",
    }
    client = httpx.AsyncClient
    requests = []

    def respond(request):
        name = request.url.path[1:]
        requests.append(name)
        return (
            httpx.Response(200, content=files[name])
            if name in files
            else httpx.Response(404)
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    return files, requests


def img(name, subtype=0):
    return MessageSegment(
        "image",
        {"file": name, "url": f"https://example.org/{name}", "sub_type": subtype},
    )


@pytest.mark.parametrize("name", ["original", "repacked", "jpeg", "small"])
async def test_image_encodings(media, dispatch, bot, name):
    files, requests = media
    if name != "original":
        assert files["original"] != files[name]
    await dispatch(img("original", 1), user=1, mid=19)
    await dispatch(img(name), user=2, mid=20)
    bot.call_api.assert_awaited_once()
    assert (
        bot.call_api.call_args.kwargs["message"][0].data["file"]
        == f"https://example.org/{name}"
    )
    assert requests == ["original", name]
    bot.call_api.reset_mock()
    await withdraw(bot, mid=19)
    bot.call_api.assert_not_awaited()
    await withdraw(bot)
    bot.call_api.assert_awaited_once_with("delete_msg", message_id=100)


@pytest.mark.parametrize(
    "first,second",
    [
        ("original", "changed"),
        ("original", "mirror"),
        ("original", "wide"),
        ("red", "green"),
        ("red", "original"),
    ],
)
async def test_distinct_images(media, dispatch, bot, first, second):
    await dispatch(img(first))
    await dispatch(img(second))
    bot.call_api.assert_not_awaited()
    await dispatch(img(second))
    bot.call_api.assert_awaited_once()


async def test_multiframe_and_order(media, dispatch, bot):
    await dispatch(img("original") + img("red"))
    await dispatch(img("red") + img("jpeg"))
    bot.call_api.assert_not_awaited()
    await dispatch(img("red") + img("small"))
    bot.call_api.assert_awaited_once()


async def test_image_cooldown(media, dispatch, bot, service):
    for name in ("original", "jpeg", "small", "repacked"):
        await dispatch(img(name))
    bot.call_api.assert_awaited_once()
    group = service.group("999", 10)
    assert len(group.cooldowns) == 1
    group.cooldowns = dict.fromkeys(group.cooldowns, 0)
    await dispatch(img("small"))
    bot.call_api.assert_awaited_once()
    await dispatch(img("jpeg"))
    assert bot.call_api.await_count == 2


@pytest.mark.parametrize("middle", ["invalid", "empty", "missing", "text"])
async def test_interruption(media, dispatch, bot, middle):
    await dispatch(img("original"))
    await dispatch("中断" if middle == "text" else img(middle))
    await dispatch(img("jpeg"))
    bot.call_api.assert_not_awaited()
    await dispatch(img("original"))
    bot.call_api.assert_awaited_once()


async def test_image_limits(media, dispatch, bot, monkeypatch):
    from nonebot_plugin_AutoRepeater import data_source, images

    for module, name in [
        (images, "MAX_PIXELS"),
        (data_source, "MAX_IMAGE_BYTES"),
        (images, "MAX_ANIMATION_PIXELS"),
    ]:
        with monkeypatch.context() as m:
            m.setattr(module, name, 16)
            for _ in range(2):
                await dispatch(
                    img("red" if name == "MAX_ANIMATION_PIXELS" else "original")
                )
            bot.call_api.assert_not_awaited()


async def test_orientation_transparency_and_local_change():
    from nonebot_plugin_AutoRepeater.images import fingerprint, similar

    def key(im, **kwargs):
        return fingerprint(BytesIO(encode(im, **kwargs)))

    original = sticker()
    flipped = original.transpose(Image.Transpose.ROTATE_90)
    orientation = Image.Exif()
    orientation[274] = 6
    assert similar(key(original), key(flipped, exif=orientation))
    transparent = original.convert("RGBA")
    ImageDraw.Draw(transparent).rectangle((0, 0, 180, 120), fill=(0, 0, 0, 0))
    solid = original.copy()
    ImageDraw.Draw(solid).rectangle((0, 0, 180, 120), fill="white")
    assert similar(key(transparent), key(solid))
    # A light caption on a dark background only changes a fraction of the picture.
    dark = Image.new("RGB", (256, 256), "#333333")
    caption = dark.copy()
    ImageDraw.Draw(caption).text(
        (40, 200), "OK", font=ImageFont.load_default(size=24), fill="#dddddd"
    )
    assert not similar(key(dark), key(caption))


async def test_failed_image_send_and_scoping(media, dispatch, bot, service):
    await service.configure(11, "enabled", True)
    await dispatch(img("original"), group=11)
    await dispatch(img("jpeg"))
    bot.call_api.assert_not_awaited()
    bot.call_api.side_effect = ActionFailed(retcode=404)
    await dispatch(img("original"))
    group = service.group("999", 10)
    assert not group.cooldowns and not group.recalls
    bot.call_api.side_effect = None
    await dispatch(img("jpeg"))
    await dispatch(img("original"))
    await dispatch(img("small"), group=11)
    assert bot.call_api.await_count == 3


async def test_image_diagnostics(media, dispatch, bot, service, monkeypatch):
    lines = []
    monkeypatch.setattr(plugin.logger, "info", lines.append)
    await dispatch(img("missing"))
    assert not any("图片复读" in line for line in lines)
    service.diagnostics = True
    await dispatch(MessageSegment("image", {}))
    await dispatch(img("missing"))
    await dispatch(img("invalid"))
    await dispatch(img("original"))
    await dispatch(img("changed"))
    await dispatch(img("original"))
    await dispatch(img("jpeg"))
    await dispatch(img("small"))
    await dispatch(img("jpeg"), group=11)
    for reason in (
        "缺少 URL",
        "图片下载失败",
        "图片解码失败",
        "画面不同",
        "发送成功",
        "命中冷却",
        "本群复读关闭",
    ):
        assert any(reason in line for line in lines)
    assert all("example.org" not in line and "original" not in line for line in lines)
