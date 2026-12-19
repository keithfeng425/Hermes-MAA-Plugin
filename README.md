# Hermes /maa 远程控制

通过 Hermes 的 QQ Bot 私聊控制 Windows 上的 MAA。你可以批量启动任务、查看进度、请求停止、获取截图并接收回执。MAA 继续使用本机的模拟器和任务设置，主动向桥接服务轮询并回报结果。

这是独立维护的非官方插件。固定的 `/maa` 命令由插件直接处理，无需调用大模型，也不提供任意命令执行接口。

**版本说明**　当前源码在 v0.2.3 基础上增加了批次追踪、停止后心跳确认和超时保护。请配套使用本目录的桥接和插件。历史说明见 [v0.2.1](V0.2.1-README.md)、[v0.2.2](V0.2.2-README.md) 和 [v0.2.3](V0.2.3-README.md)，当前命令行为以本文为准。

```text
QQ 私聊 → Hermes /maa 插件 → 本机控制接口 → SQLite 队列
Windows MAA → getTask（取任务）/ reportStatus（回报）→ 同一桥接服务
```

## 本地测试

在包根目录以 Python 3.10+ 运行：

```sh
python -m unittest discover -s tests -v
```

单元测试仅需 Python 标准库，使用回环 HTTP、临时 SQLite、模拟会话和模拟 MAA。无需 QQ 凭据、模拟器或模型密钥。

以下冒烟测试需要另行准备独立环境，不会随单元测试自动运行。

- `tests/smoke_hermes.py` 使用已安装的 Hermes 检查插件发现与命令分派。
- `tests/smoke_qq_scope.py` 需要 Hermes 的 Gateway 模块，模拟私聊路由和授权变更。
- `tests/smoke_qq_media.py` 需要 Windows、Hermes 和已安装的 QQ Bot 适配器，使用模拟上传与消息接口。
- `tests/smoke_qq_ui.py` 使用相同环境，模拟 QQ 单聊菜单、点击后回传的命令、后台回执与纯文本回退。四个冒烟脚本均使用临时 Hermes 目录并关闭自动安装依赖。

模拟测试不能确认实际 QQ 送达或特定 MAA 版本的执行效果。

## 本地联调步骤

1. 先确认 Hermes Gateway 的 `qqbot` 私聊可用，适配器已启用用户白名单，并且 Hermes 能向命令处理器提供 `source`。通过私聊 `/whoami` 核对平台、用户 ID 和私聊 ID。仅填写已验证的身份，删除示例中的多余条目。只支持 `qqbot` 私聊。配置 `operators` 后以该名单为准，未配置时沿用 `owner`。
2. 生成两份独立令牌（分别运行下面命令一次），只保存到配置文件，不要贴进 QQ 或聊天：
   ```sh
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. 把 `bridge.example.json` 复制为同目录的 `bridge.local.json`，填入 MAA 设置中的**设备标识符**，以及两个令牌。把整个 `maa_remote` 文件夹放到 Hermes **正在运行的 profile** 的 `plugins` 子目录（默认 `~/.hermes/plugins/maa_remote`），将其中的 `settings.example.json` 复制为 `settings.local.json`。填相同的 **control_token**，以及 QQ 私聊身份。**device_token** 只放在桥接配置与 MAA，不需要放到 Hermes 插件配置。限制这些文件的权限：Linux 可用 `chmod 600`，Windows 使用当前服务账号专属的目录权限。
4. 在 **与 Hermes Gateway 共用本机回环网络** 的环境中启动：
   ```sh
   python bridge.py --config bridge.local.json --port 2829
   hermes plugins enable maa_remote
   ```
   两条命令分开运行；第一条持续运行。若用命名 profile，后者用 `hermes -p PROFILE plugins enable maa_remote`，然后重启该 Gateway。Docker 中「同一台物理机」不等于「同一个回环网络」：默认方案要求桥接与 Gateway 共享回环，不能把 `127.0.0.1` 当成另一个容器或 Windows 主机的回环。先在授权 QQ 私聊执行 `/maa status`，预期显示尚未轮询。
5. **记下原 MAA 的两个 URL 和用户标识符，暂不清除原绑定。** 如果 Windows 上的 MAA 能直达同一回环上的桥接服务，将设置改为：
   - 获取任务端点：`http://127.0.0.1:2829/maa/getTask`
   - 汇报状态端点：`http://127.0.0.1:2829/maa/reportStatus`
   - 用户标识符：填新的 **device_token**（不是 QQ 号），设备标识符不改。

   如果 Hermes 与 MAA 不共享回环，使用经批准的内网或 VPN 上的 HTTPS 反向代理，把上面两个 **确切路径**代理到桥接服务。不要代理 `/control/command`，不要向公网开放桥接端口。桥接固定只监听 IPv4 回环；示例的明文 HTTP 只用于同机测试，MAA 可能提示。限流时要允许 MAA 的正常轮询（默认约 1 次/秒）。
6. 先测试 MAA「测试连接」，再在授权 QQ 私聊发送 `/maa status` 和 `/maa heartbeat`。等到能看到轮询和有效心跳，再考虑启动测试。若收到等待提示，可用 `/maa result heartbeat` 复查。联调停止时，在桌面核对 MAA 是否确实空闲。
7. 如需回退，先在 MAA 桌面确认任务已停止，再恢复原来的端点和用户标识符，核对原控制端并停止新桥接。避免两套控制端重复派发同一任务。

## 在 QQ 中使用

### 私聊快捷菜单

发送 `/maa` 打开主菜单，`/maa results` 查看分类查询，`/maa tasks` 选择任务。只有已授权私聊能打开这些菜单。菜单和 `/maa help` 在插件本地生成，桥接离线时也可查看。

| 点击的内容 | 实际行为 |
| --- | --- |
| 状态、最近启动批次、上次心跳、停止确认、最近截图 | 直接发送已有查询命令，不向 MAA 提交新任务 |
| 新心跳、新截图 | 直接请求或复用当前设备的检查任务 |
| 本批详情、刷新本批、单项详情、显示编号 | 将含原任务 UUID 的查询填入输入框，手动发送后查看。旧回执仍查询原任务。编号会随命令发送到私聊 |
| 单项启动、任务组合、一键长草、停止、清理 | 只预填命令，可编辑。发送前核对当前设备，停止也会取消待领取的启动项 |

例如，点击“最近启动批次”查看整批，点击“基建详情”后发送预填命令可查看这一项。只有一项普通任务明确失败且整批没有待处理或未知结果时，才提供该项的重试草稿。发送重试命令会新建任务。

插件使用 [QQ Markdown 文本交互](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/trans/text-chain.html)。菜单中的文字由 QQ 客户端渲染。点击失效或标签显示异常时，可手输 `/maa help` 查阅命令。默认仅在 Hermes 的当前 QQ 适配器确认已开启 Markdown 时附加快捷入口。可在插件 `settings.local.json` 中设置 `"qq_interactions": false` 切回纯文字。此开关不改变原有命令权限、任务执行和原生图片发送。旧版桥接缺少编号字段时不会生成缺乏依据的精确查询入口。

### 文字命令

| 命令 | 用途 |
| --- | --- |
| `/maa status` | 查看当前设备、最近轮询、心跳、停止或启动限制和最近启动批次。查询本身不派发任务 |
| `/maa heartbeat` | 询问 MAA 当前顺序任务，直接返回或稍后在原私聊回复 |
| `/maa start 基建，信用，领取奖励` | 按输入顺序建立批次，支持英文逗号、中文逗号和顿号 |
| `/maa linkstart` 或 `/maa start all` | 使用 MAA 本机设置一键长草 |
| `/maa stop` | 取消尚未提供的启动项，提交停止请求，成功回报后自动发起新心跳 |
| `/maa clear` | 仅取消未提供且未过期的启动项 |
| `/maa ss` | 请求新截图。也可用 `screenshot` 或 `cap` |
| `/maa result start` | 查看最近启动批次的全部任务、成功数及待处理数 |
| `/maa result start --uuid` | 显示每项的 UUID，默认隐藏 |
| `/maa result <UUID>` | 精确查看一项。切换设备后仍按原任务查询 |
| `/maa result batch <UUID>` | 用任一启动项的 UUID 找回该批次，适合后来又启动过其他任务的情况 |
| `/maa result heartbeat`、`/maa result stop`、`/maa result ss` | 分别查看最近的心跳、停止确认、截图。单独发 `/maa result` 会取最新一项，包括自动心跳或截图 |
| `/maa list`、`/maa switch <设备>`、`/maa rename <旧名> <新名>` | 查看、切换、重命名设备。所有授权账号仍共享当前设备、队列和查询视图 |
| `/maa help` | 查看可用任务和命令 |

**多设备注意事项**　其他账号切换设备后，下一条新命令会发往新的当前设备。进行控制操作前核对设备名。已提交命令的后续查询用任务 UUID 定位，停止后的自动心跳由原设备的桥接队列创建。

### 如何看状态

例如收到以下状态时，信用已回报成功，基建仍待回报。

```text
🖥️ MAA 状态 [主设备]
🟢 连接正常 · 1 秒前轮询
💓 正在运行：基建 · 3 秒前心跳
📋 启动批次 · 成功 1/2 · 待处理 1
⏳ 基建 · 已提供，等待回报
✅ 信用 · 已完成
已排队 28 秒 · /maa stop 请求停止
```

- 最近 15 秒内有轮询时显示连接正常。轮询只说明 MAA 在取任务。桥接已将任务放入轮询响应时显示「已提供」，客户端是否执行仍需回报。
- 运行状态采用最近 60 秒内发起的有效心跳。如果轮询中断、心跳过期或有更新的控制动作，状态会提示重新查询。成功心跳中明确的空字符串 `payload` 表示没有顺序任务，UUID 表示运行中的任务。缺失、格式无效或迟到的心跳不能证明空闲。
- 「成功」统计 MAA 的 `SUCCESS` 回报。失败、取消、超时及未收到执行结果的任务单独列出。游戏步骤是否全部成功需结合截图或 MAA 记录判断。

### 超时和停止后的处理

1. 启动任务从入队起有效 15 分钟。若从未提供就过期，先检查轮询，恢复连接后可重新提交。
2. 如果任务已经提供却超时，桥接暂缓同设备的新启动。发送 `/maa heartbeat`。只有超时后发起且在有效期内明确返回空闲的心跳，或原任务补回最终结果，才能解除对应限制。多个未决任务均需满足条件。仍在运行或无法确认时，请检查 MAA 本机，勿连续重发。
3. `/maa stop` 成功回报只说明 MAA 接收了请求。桥接自动在同一设备上排入一次新心跳，确认空闲后才显示停止后已空闲。若仍忙、未收到有效结果或已提供的停止请求超时，用 `/maa result stop` 复查并发送新心跳。确认期间会暂缓新启动。
4. 停止、心跳、截图每项有效 60 秒。停止确认有独立的心跳等待期。确认空闲后，原先已提供但未回报的启动项保留「未收到执行结果」记录，后续迟到回报仍可更新原 UUID。不要根据空闲推断先前任务成功。

### 截图、回执和排障

- 心跳、停止和手动截图先短暂等待，通常最多轮询 6 次，每次间隔 0.55 秒，另计通信时间。超出窗口且支持主动消息时，插件继续跟踪原任务并尝试向原私聊回复。若等待期间 Gateway 重启或 QQ 未送达，请按类别或 UUID 主动查询。
- 同一私聊重复请求正在跟进的同一项任务时，共用一条后台回复。若已有心跳是在任务超时之前发起，超时后的再次查询会发起新心跳，避免用旧结果解除限制。
- 启动后先确认入队，再按原批次合并发一条结果。汇总送达接口返回成功，且至少一项有实际执行结果、没有超时或未知项时，才请求一张新截图。若整批取消、超时或汇总发送不确定，不请求自动截图。
- 图片未送达时，先用 `/maa result ss` 查看最近截图及收到时间，确认是否是目标图片。若已过期或需要实时画面，用 `/maa ss`。桥接按最近 8 张、24 小时限制读取，清理在写入或查询图片时触发。
- 桥接无响应时先核对服务和端口，避免直接重复启动。HTTP 403 请在本机核对两端控制令牌，503 请稍后复查。无法缓存图片时检查 Hermes 图片缓存目录权限和可用空间。不要将凭据发进 QQ。

### 数据兼容性

桥接首次打开原有状态库时，会在事务中添加批次、关联任务、回报与确认时间字段和索引。旧启动记录按同一设备内相同创建时间归为一批，这只能近似还原旧批次。新批次有独立标识。保留原任务 UUID、结果和截图。旧心跳没有可核实的回报时间，请重新发起心跳。

后续升级前应先确认设备空闲，停服后备份配置和完整状态库。主设备使用配置目录下的 `maa-state.sqlite3`，其他设备使用独立数据库。请勿将不同设备的数据库互换。

## 来源与致谢

- 本项目按 [MAA 远程控制协议](https://docs.maa.plus/zh-cn/protocol/remote-control-schema.html) 实现 HTTP 交互，MAA 客户端由 [MaaAssistantArknights](https://github.com/MaaAssistantArknights/MaaAssistantArknights) 提供。
- 命令注册与会话集成参考 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的[插件开发文档](https://hermesagent.com/docs/developer-guide/plugins)。
- 感谢 [astrbot_plugin_maa](https://github.com/Hakuin123/astrbot_plugin_maa) 提供远程控制交互参考。本项目独立实现，运行时不依赖 AstrBot。

本仓库不包含这些上游项目的发行包或 QQ Bot 适配器。上游项目的许可与使用条款请查阅各自仓库。
