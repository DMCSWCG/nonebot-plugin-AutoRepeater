<p align="center">
  <a href="https://nonebot.dev/"><img src="https://tva1.sinaimg.cn/large/006APoFYly1fzdi7y0v9wg306o06ot8t.gif" alt="群聊复读机"></a>
</p>

<h1 align="center">AutoRepeater（群聊复读机）</h1>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-orange" alt="license"></a>
  <a href="https://github.com/nonebot/nonebot2"><img src="https://img.shields.io/badge/NoneBot-2.5%20%7C%202.6-red" alt="NoneBot2"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.2.1-blueviolet" alt="version"></a>
</p>

群里连续出现两条匹配的消息时，机器人自动 +1。支持文字、QQ 表情、图片、多图和图文混排。每个群可以单独设置复读、图片复读和跟随撤回，超级用户可以决定是否开放群管理权限。

## 快速使用

新群默认关闭复读。群主、管理员或超级用户在群里发送 `/自动复读 开启` 即可启用。以下示例使用 `/`，请按机器人的 `COMMAND_START` 调整前缀。

| 群内命令 | 默认值 | 效果 |
| --- | --- | --- |
| `/自动复读 开启` | 关闭 | 开启当前群复读，兼容 `/自动+1设置` 和 `/自动复读设置` |
| `/图片复读 关闭` | 开启 | 整条跳过含图片的消息，不下载图片。纯文字和 QQ 表情仍可复读 |
| `/跟随撤回 关闭` | 开启 | 停止跟随撤回，同时清除本群待撤回记录 |
| `/复读管理权限 关闭` | 开启 | 仅超级用户可用。关闭后，只有超级用户能调整本群的复读设置 |

每条命令都接受 `开启` 或 `关闭`。有权限的用户发送 `/自动复读` 可查看当前群全部开关的状态。

### 权限示例

- 只想让超级用户调整本群设置时，由超级用户发送 `/复读管理权限 关闭`。机器人保持当前复读状态。
- 要重新授权，超级用户发送 `/复读管理权限 开启`。群主和管理员就可以设置前三项，但无法自行修改授权。
- 普通群成员不能修改上述设置。超级用户以 NoneBot 的 `SUPERUSERS` 为准。

## 复读规则

- 消息段的种类、数量和顺序必须一致。文字保留原有的相似度判断，阈值为 90%。QQ 表情按表情 ID 比较。
- 图片优先按 **SHA-256** 精确匹配。静态图还会校正方向、将透明区域合成到白底，再比较 64 × 64 缩略图。QQ 换链接、重新压缩、轻微缩放或改变图片子类型后，仍可触发复读。回发使用第二条消息的图片。
- 静态图的宽高比差异须在 2% 内。RGB 全图平均绝对误差上限为 3.5，每个 8 × 8 分块的上限为 21（通道值 0 至 255），减少同底图改字引起的误复读。很小的改动仍可能被忽略，过度缩放也可能漏匹配。多帧动图只按完整文件摘要匹配。
- 每个图片段只下载一次，在工作线程解码。复读状态只在内存保留图片摘要和静态图特征，不保存原图或下载地址。
- 缺少图片 URL 时，插件尝试通过 OneBot 的 `get_image` 获取。图片下载或解码失败、单张超过 20 MiB 或单帧超过 1600 万像素时，跳过整条消息并中断连续性。动图最多 500 帧，累计不超过 1.2 亿像素。
- 同一群的相同或近似消息默认 300 秒内只复读一次。冷却期内文字相似度阈值为 93%，图片沿用上述比较规则，QQ 表情按 ID 匹配。
- 开启跟随撤回后，触发复读的**第二条消息**在机器人复读后 119 秒内被撤回时，机器人尝试撤回自己的对应消息。需要 OneBot 实现支持群撤回通知及 `delete_msg`。重启后撤回记录和冷却记录会清空。

## 配置文件

在机器人项目的 `.env` 中设置默认值。群内命令保存的独立设置优先于对应的默认值。

```dotenv
REPEAT_INTERVAL=300
REPEATER_CONFIG_PATH=./data/repeater_config/
REPEATER_REPEAT_IMAGES=true
REPEATER_FOLLOW_RECALL=true
REPEATER_ALLOW_GROUP_ADMIN=true
REPEATER_IMAGE_DIAGNOSTICS=false
```

开启 `REPEATER_IMAGE_DIAGNOSTICS` 后，INFO 日志会记录图片复读的处理结果，包括开关、下载、解码、匹配、冷却和发送状态。诊断不记录群号、账号、消息内容或图片地址。

`REPEAT_INTERVAL` 单位为秒，设为 `0` 可关闭冷却。要让所有尚未单独授权的群默认只允许超级用户配置，请设置 `REPEATER_ALLOW_GROUP_ADMIN=false` 并重启机器人。

## 兼容版本

| Python | NoneBot2 | OneBot 适配器 | Pydantic | 验证结果 |
| --- | --- | --- | --- | --- |
| 3.10.22 | 2.5.0 | 2.4.6 | 2.14.4 | 通过 |
| 3.12.16 | 2.6.0 | 2.4.6 | 2.14.4 | 通过 |
| 3.14.7 | 2.6.0 | 2.4.6 | 2.14.4 | 通过 |

以上为 Windows 下的插件加载和消息分发测试，使用模拟 OneBot API。仅支持 OneBot V11。

- 插件依赖范围为 Python `>=3.10,<4`、NoneBot2 `>=2.5,<3`、`nonebot-adapter-onebot>=2.4.6,<3`、Pydantic `>=2,<3` 和 Pillow `>=10.1`。
- NoneBot2 2.6.0 要求 Python 3.11 或更高版本。Python 3.10 用户请使用 NoneBot2 2.5.x。
- 配置由 NoneBot 读取，无需额外安装 `pydantic-settings`。

## 安装与升级

在已配置 OneBot V11 的机器人环境中，从仓库安装当前版本。

```bash
python -m pip install -U "git+https://github.com/DMCSWCG/nonebot-plugin-AutoRepeater.git@main"
```

在机器人项目的 `pyproject.toml` 中，将 `nonebot_plugin_AutoRepeater` 加入 `[tool.nonebot]` 下已有的 `plugins` 列表，然后重启机器人。也可以在入口文件中调用 `nonebot.load_plugin("nonebot_plugin_AutoRepeater")`。

### 从 0.1.x 升级

- 保留原来的 `REPEATER_CONFIG_PATH/config.json`，旧版的群号与布尔开关会继续生效。修改某个群的设置时，只更新该群的数据。
- 保留原模块名 `nonebot_plugin_AutoRepeater` 的大小写。[#2](https://github.com/DMCSWCG/nonebot-plugin-AutoRepeater/issues/2) 中的 Pydantic 2 导入问题已修复，升级后无需手改源码。
- 不再依赖 `nonebot_plugin_apscheduler`。如果其它插件仍需使用它，请保留安装。

## 本地测试

在仓库根目录执行以下命令。

```bash
python -m pip install -e . "nonebot2[fastapi]>=2.5,<3" pytest pytest-asyncio
python -m pytest -q
```

## 致谢与许可

参考了 [nonebot-plugin-repeater](https://github.com/ninthseason/nonebot-plugin-repeater)。项目使用 [GPL v3](LICENSE)。
