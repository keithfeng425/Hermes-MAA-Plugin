# Hermes /maa 远程控制 v0.3.0

通过 Hermes 的 QQ Bot 私聊控制 Windows 上的 MAA。你可以批量启动任务、查看进度、请求停止、获取截图并接收回执。MAA 继续使用本机的模拟器和任务设置，主动向桥接服务轮询并回报结果。

这是独立维护的非官方插件。固定的 `/maa` 命令由插件直接处理，无需调用大模型，也不提供任意命令执行接口。

**[下载安装包](https://github.com/keithfeng425/Hermes-MAA-Plugin/releases/download/v0.3.0/Hermes-MAA-Plugin-v0.3.0.zip)** · [SHA256SUMS.txt](https://github.com/keithfeng425/Hermes-MAA-Plugin/releases/download/v0.3.0/SHA256SUMS.txt) · [更新说明](V0.3.0-README.md) · [在 QQ 中使用](#在-qq-中使用)

v0.3.0 支持 QQ 私聊快捷菜单、命令预填和按编号查询单项或整批结果。启动响应丢失时会按原编号复查，停止后会自动复查心跳。请配套使用同一版本的桥接和插件。已有用户请先看[升级与回退](#升级与回退)。

```text
QQ 私聊 → Hermes /maa 插件 → 本机控制接口 → SQLite 队列
Windows MAA → getTask（取任务）/ reportStatus（回报）→ 同一桥接服务
```

## 首次安装（Windows 同机，单人私聊）

下面假设 Hermes Gateway、桥接和 Windows 版 MAA 都能访问同一个 `127.0.0.1`。**需要安装两部分**，Hermes 插件负责接收 QQ 命令，常驻的 `bridge.py` 负责与 MAA 通信。只复制插件可以看到菜单，但无法查询设备状态。

### 下载安装包并校验

从 [v0.3.0 发布页](https://github.com/keithfeng425/Hermes-MAA-Plugin/releases/tag/v0.3.0) 的 Assets 下载 `Hermes-MAA-Plugin-v0.3.0.zip` 和 `SHA256SUMS.txt`，放在同一目录。校验文件只对应这个安装包。GitHub 自动生成的 Source code 压缩包有不同的哈希。

在下载目录打开 PowerShell，执行下面的命令。校验不通过时请停止安装。解压后，先阅读步骤 1，再在解压出的文件夹内继续。

```powershell
$Zip = 'Hermes-MAA-Plugin-v0.3.0.zip'
$Hash = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256 -ErrorAction Stop).Hash
$Expected = (Get-Content -LiteralPath .\SHA256SUMS.txt -Raw -ErrorAction Stop).Trim()
if ($Expected -ne "$Hash  $Zip") { throw '安装包校验失败，请重新下载同一版本的两个文件' }
Expand-Archive -LiteralPath $Zip -DestinationPath . -ErrorAction Stop
Set-Location -LiteralPath .\Hermes-MAA-Plugin-v0.3.0
```

### 1. 准备自己的机器人和设备

1. 先按 [Hermes 官方 QQ Bot 说明](https://hermesagent.com/docs/zh-Hans/user-guide/messaging/qqbot) 配好自己的机器人、私聊授权和 Gateway。确认自己的 QQ 已获准使用该机器人的命令。插件还会单独检查操作员名单。
2. 在**该机器人的私聊**发送 `/whoami`，核对平台为 `qqbot`、会话为私聊，记下用户 ID。已验证的 Hermes 1.0.0 与 QQ Bot 适配器 2.0.0 在单聊中用同一 OpenID 作为 `user_id` 和 `chat_id`，因此下面只需输入一次。不要填 QQ 号、群号或机器人的 AppID。若你的适配器分别提供不同的 ID，请在启用插件前将配置中的 `chat_id` 改为实际私聊 ID。
3. 在 MAA 的远程控制设置里记下**设备标识符**，备份原有两个端点和用户标识符。先不更改绑定。
4. 确认 PowerShell 当前目录中有 `bridge.py`、`bridge.example.json` 和 `maa_remote`，并且 `python --version` 和 `hermes --version` 可用。桥接只用 Python 标准库，建议用 Python 3.12–3.14，无需为桥接安装额外的 pip 包。

### 2. 找到正在接收 QQ 消息的 Hermes 配置目录

用运行 Gateway 的同一系统账号执行。以下几段命令在**同一个 PowerShell 窗口**依次运行。若使用命名 Profile，例如 `game`，把第一行改成 `$ProfileArgs = @('-p', 'game')`。

```powershell
$ProfileArgs = @()
$ConfigFile = hermes @ProfileArgs config path
if ($LASTEXITCODE -ne 0 -or @($ConfigFile).Count -ne 1 -or
    !(Test-Path -LiteralPath $ConfigFile -PathType Leaf)) { throw '请先确认 Hermes 配置文件路径' }
$HermesDir = Split-Path -LiteralPath $ConfigFile
$PluginDir = Join-Path $HermesDir 'plugins\maa_remote'
$DataDir = Join-Path $HermesDir 'maa-remote-data'
$ConfigFile
$PluginDir
$DataDir
```

核对第一行路径是目标 Gateway 的 `config.yaml`。后两行分别是插件和桥接的安装位置。若路径不对，请先选对 Profile。**已有安装请跳到[升级与回退](#升级与回退)**，不要重新生成令牌。

### 3. 复制文件并生成本机配置

以下命令只适合首次安装。它读取仓库里的两个 JSON 示例，保留一名操作员，自动生成两个不同的随机令牌，并将配置写到上一步的目录。请确保这些目录只有运行服务的账号可以访问。遇到错误先停止，检查提示和已有文件，避免覆盖旧数据。

```powershell
& {
    $ErrorActionPreference = 'Stop'
    if ((Test-Path -LiteralPath $PluginDir) -or (Test-Path -LiteralPath $DataDir)) {
        throw '插件或数据目录已存在，请检查已有安装'
    }
    $Bridge = Get-Content -Raw -Encoding UTF8 .\bridge.example.json | ConvertFrom-Json
    $Settings = Get-Content -Raw -Encoding UTF8 .\maa_remote\settings.example.json | ConvertFrom-Json
    $Device = (Read-Host 'MAA 设备标识符').Trim()
    $OpenId = (Read-Host '同一机器人私聊 /whoami 的用户 ID').Trim()
    if (!$Device -or $Device.Length -gt 200 -or !$OpenId) { throw '请核对设备标识符和用户 ID' }

    $Keys = @(python -c "import secrets; print(secrets.token_urlsafe(32)); print(secrets.token_urlsafe(32))")
    if ($LASTEXITCODE -ne 0 -or $Keys.Count -ne 2 -or $Keys[0] -eq $Keys[1]) {
        throw '令牌生成失败'
    }
    $Bridge.device = $Device
    $Bridge.device_token = $Keys[0]
    $Bridge.control_token = $Keys[1]
    $Settings.control_token = $Bridge.control_token
    $Settings.operators = @(@{platform='qqbot'; user_id=$OpenId; chat_id=$OpenId})

    New-Item -ItemType Directory -Path $PluginDir, $DataDir | Out-Null
    Copy-Item -LiteralPath .\maa_remote\__init__.py, .\maa_remote\qq_ui.py, .\maa_remote\plugin.yaml -Destination $PluginDir
    Copy-Item -LiteralPath .\bridge.py -Destination $DataDir
    $Bridge | ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $DataDir 'bridge.local.json')
    $Settings | ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $PluginDir 'settings.local.json')
}
```

| 文件 | 需要知道的字段 |
| --- | --- |
| [桥接配置示例](bridge.example.json) → `$DataDir\bridge.local.json` | `device` 与 MAA 设备标识符一致。稍后把 `device_token` 填到 MAA 的用户标识符。SQLite 数据库会在此目录生成 |
| [插件配置示例](maa_remote/settings.example.json) → `$PluginDir\settings.local.json` | `control_token` 只在插件和桥接间共享。`operators` 必须保留为数组。默认 `bridge_url` 是 `http://127.0.0.1:2829` |

不要把令牌发到 QQ、上传配置或共享含令牌的截图。如果手工配置，两个令牌各用 32–128 个英文字母、数字、下划线或短横线，使用独立的随机值。可配置 1–8 名操作员，用户和私聊 ID 各自不能重复。设置了 `operators` 后仅名单生效，未设置时兼容旧版 `owner`。

### 4. 启用插件，启动桥接

```powershell
hermes @ProfileArgs plugins enable maa_remote
if ($LASTEXITCODE -ne 0) { throw '请检查 Profile 和插件目录' }
hermes @ProfileArgs plugins list
```

首次启用时，Hermes 可能会准备独立的运行环境。等命令执行完，确认列表里 `maa_remote` 显示 `enabled` 和版本 `0.3.0`。如果命令报错或仍显示 `not enabled`，先按终端提示排查环境问题，不要重新生成配置或改动 MAA 的绑定。

等 Gateway 没有进行中的会话或待投递工作，再按原来的启动方式重启**同一个** Gateway。不要额外启动第二个实例。私聊发送 `/maa help`，应收到「MAA 命令帮助」。

用本机文本编辑器打开上一步的 `bridge.local.json`，找到 `device_token` 备用。运行下列命令后保留该窗口，看到 `MAA bridge: http://127.0.0.1:2829` 表示桥接已开始监听。

```powershell
python (Join-Path $DataDir 'bridge.py') --config (Join-Path $DataDir 'bridge.local.json') --port 2829
```

此时私聊发送 `/maa status`。首次安装且还没配置 MAA 时，预期显示「尚未收到 MAA 轮询」。以后重启电脑也要启动桥接，可直接在上述数据目录运行 `python .\bridge.py --config .\bridge.local.json --port 2829`。启用插件不会自动启动桥接。

### 5. 连接 MAA 并验证

确认 MAA 空闲、旧控制端没有待执行任务，再填写 MAA 的远程控制设置。

| MAA 设置项 | 填写内容 |
| --- | --- |
| 获取任务端点 | `http://127.0.0.1:2829/maa/getTask` |
| 汇报状态端点 | `http://127.0.0.1:2829/maa/reportStatus` |
| 用户标识符 | `bridge.local.json` 中的 `device_token` 值，不含引号 |
| 设备标识符 | 保留原值，与 `device` 完全一致 |

启用远程控制，使用 MAA 的「测试连接」，等待几秒后在授权私聊依次验证。

| 发送 | 预期结果 |
| --- | --- |
| `/maa status` | 显示「连接正常」及最近轮询时间。尚无有效心跳时，运行状态可能未确认 |
| `/maa list` | 显示「主设备」和当前标记 |
| `/maa results` | 显示结果查询菜单或文字命令。新安装没有历史记录是正常的 |

以上查询不会下发游戏任务。若还需验证回报链路，发送 `/maa heartbeat` 会提交一次**新的心跳检查**，稍后可用 `/maa result heartbeat` 查询。确认设备和运行状态后，再按[文字命令](#文字命令)选择是否实际启动游戏任务。

### 首次安装排障

| 现象 | 优先检查 |
| --- | --- |
| `/whoami` 没有回复 | 先检查 Hermes 的 QQ Bot 连接、配对和白名单 |
| `/whoami` 正常，`/maa help` 未识别 | 检查命令权限、Profile 和启用状态。`plugin.yaml` 应直接位于 `plugins\maa_remote`，避免多套一层目录 |
| 显示「访问受限」 | 用同一机器人私聊重新确认 OpenID，核对 `operators` 中的三个字段 |
| 菜单正常但桥接未响应 | 菜单由插件生成。检查桥接窗口、端口和 `bridge_url`。若修改端口，插件、桥接和 MAA 两个端点须同步 |
| HTTP 403 或一直没有轮询 | 插件报 403 时核对两份 `control_token`。MAA 连接失败时核对设备标识符、`device_token` 和两个端点 |
| 只有普通文字 | 检查 QQ 适配器的 Markdown 支持和插件的 `qq_interactions`。仍可手动输入命令。[设备名兼容补丁](compat/README.md)仅针对特定版本的纯文本格式问题，首次安装通常无需应用 |

**跨机器、WSL 或 Docker**　插件与桥接必须共享回环网络。桥接只监听 IPv4 回环。若 MAA 无法访问该回环，可在受信任的内网或 VPN 使用 HTTPS 反向代理，仅转发上表的两个 MAA 路径，允许正常轮询（默认约每秒一次）。不要转发 `/control/command` 或向公网开放桥接端口。明文 HTTP 示例仅适用于同机回环。

### 升级与回退

- **升级前**确认 MAA 空闲且没有未决任务，停止相关服务后备份插件、桥接、两份本地配置及完整数据库目录。配套更新插件的三个程序文件和 `bridge.py`，保留本地 JSON、设备标识和数据库。重新启动后用 `/maa status` 验证。
- **撤销首次安装时**，先在 MAA 桌面核对空闲，恢复原端点、用户标识符及原开关状态。如果原来有控制端，确认它正常后再关闭新桥接。在桥接窗口按 Ctrl+C 退出。用同一 Profile 执行 `hermes plugins disable maa_remote`（命名 Profile 示例为 `hermes -p game plugins disable maa_remote`），重启对应 Gateway。保留本地数据以便恢复。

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

### QQ 私聊的标题和正文

在支持 Markdown 的私聊中，回复沿用 `/maa results` 的二级标题写法（行首 `## `）。每条文字消息只标记一个主标题。消息带有内嵌批次或多项任务时，说明、统计、UUID 和操作入口都留在正文中。

| 消息 | 标题与正文 |
| --- | --- |
| 主菜单、任务选择、结果查询、完整帮助、参数用法 | 首行作标题。分组标签、命令和可点击文字沿用原格式 |
| 状态、批次、单项结果 | 独立批次把成功数和待处理数放在第二行。状态里的批次保持正文。单项编号保留可复制的代码块 |
| 入队、等待、启动复查、停止、清理 | 首行说明请求类型或进度，核对提示和复查命令放在正文 |
| 即时结果、延迟结果、后台汇总 | 成功、失败、取消、超时、停止交叠和混合结果均保留各项详情和原查询入口 |
| 截图 | 截图结果、过期、保存失败、读取失败和送达未确认各有标题。原生图片仍单独发送 |
| 设备管理、未找到结果、权限、配置和通信错误 | 短标题下面保留原提示。未授权回复不提供操作入口 |

关闭交互或无法确认 Markdown 能力时，回复保留纯文字。接近长度上限时，优先保留原文和完整操作标签。离线测试可验证发送内容，具体字号、换行和代码块复制按钮取决于 QQ 客户端。

桥接正文先统一换行并清理多余空行。空状态会提示无法确认，其他无效回复按异常处理。原文超过插件的 3900 个 UTF-16 单元预算时，只保留放得下的完整行并明确提示省略。此预算用于消息正文，不含本地图片路径标记。

**纯文本设备名兼容性**。部分 Hermes QQ 适配器在关闭 Markdown 时会将 `_备用_`、`__二号__` 等合法设备名当作强调标记清理。仅关闭 MAA 快捷交互与关闭适配器 Markdown 是两个不同的条件。可选的 [适配器兼容补丁](compat/qqbot-plain-devices.patch) 仅用于外部 `qqbot/adapter.py`，安装 MAA 插件不会自动应用。补丁按当前设备字段模板匹配，升级适配器或变更模板时需要复测。

见[纯文本设备名补丁的验证、安装和恢复步骤](compat/README.md)。安装 MAA 插件不会更新正在运行的 QQ 适配器。

在已有启动记录的测试账号中，可依次查看 `/maa results`、`/maa result start --uuid` 和 `/maa status`。对照三条消息的首行，并检查批次统计、UUID 和状态中的内嵌批次是否仍用普通字号。上述查询不会提交新任务。

### 文字命令

| 命令 | 用途 |
| --- | --- |
| `/maa status` | 查看当前设备、最近轮询、心跳、停止或启动限制和最近启动批次。查询本身不派发任务 |
| `/maa heartbeat` | 询问 MAA 当前顺序任务，直接返回或稍后在原私聊回复 |
| `/maa start 基建，信用，领取奖励` | 按输入顺序建立批次，支持英文逗号、中文逗号和顿号 |
| `/maa linkstart` 或 `/maa start all` | 使用 MAA 本机设置一键长草 |
| `/maa stop` | 取消尚未提供的启动项，提交停止请求，成功回报后自动发起新心跳，首次仍忙时再查一次 |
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
- 「成功」统计没有停止竞态的 `SUCCESS` 回报。失败、取消、超时、未收到执行结果及完成情况未确认的任务分别列出。游戏步骤是否全部成功需结合截图或 MAA 记录判断。

### 停止恰逢任务结束

桥接按每个任务的下发与回报顺序判断。短任务可能刚好自然结束，启动任务的 `SUCCESS` 和停止后的空闲心跳都不足以证明停止造成了中断。

| 桥接观察到的顺序 | 单项、批次、状态与回执的处理 |
| --- | --- |
| 启动项先回报成功，停止请求随后才下发 | 保留正常完成。仅提交停止请求不改变已回报项 |
| 停止请求下发时启动项已提供且未回报，随后才收到启动项的 `SUCCESS` | 显示「可能自然完成或提前停止」。保留 `reported_state=SUCCESS`，展示状态为 `STOP_OVERLAP`，不计入成功，不自动截图 |
| 停止请求从未下发或明确失败 | 该请求不影响启动结果。另有交叠的停止请求时分别判断 |
| 启动项明确失败或尚未下发即被取消 | 分别保留失败、取消。已下发但一直无结果的任务在确认空闲后显示结果未知 |

例如一批两项，第一项先成功，第二项在停止下发后才回报成功，整批会显示「成功 1/2 · 待处理 0」。可用 `/maa result batch <任一项UUID>` 查详情，查看 MAA 本机记录或用 `/maa ss` 核对画面。迟到回报会更新查询结果，已发送的回执不会自动重发。

### 超时和停止后的处理

- **启动响应丢失**　插件为每次启动预先生成首项 UUID，兼作批次编号。连接中断或读取响应超时时，只按该编号查询原批次，最多两次。找回后按原顺序继续跟踪回执。未找到时会提示勿直接重发，并给出含预分配 UUID 的精确复查命令，即使未指定 `--uuid` 也会显示此编号。编号本身不能证明入队成功。未确认入队时不会自动补发启动命令，也不会跟踪其他批次。
- **交互复查**　开启 QQ 交互后，启动结果未确认时点「复查原批次」并发送预填的查询命令。它只查原编号。若结果显示「可能自然完成或提前停止」，请核对本机记录，回执不会提供重试入口或自动截图。
- **手动重发**　同一编号和相同任务顺序可找回原批次，另发一条 QQ 命令会生成新的编号。请先核对原批次和当前设备。桥接启动命令单次等待数据库锁的上限为 2 秒，插件 HTTP 超时为 5 秒。收到 HTTP 503 时请稍后复查状态和最近批次。

1. 启动任务从入队起有效 15 分钟。若从未提供就过期，先检查轮询，恢复连接后可重新提交。
2. 如果任务已经提供却超时，桥接暂缓同设备的新启动。发送 `/maa heartbeat`。只有超时后发起且在有效期内明确返回空闲的心跳，或原任务补回最终结果，才能解除对应限制。多个未决任务均需满足条件。仍在运行或无法确认时，请检查 MAA 本机，勿连续重发。
3. `/maa stop` 成功回报只说明 MAA 接收了请求。桥接在原设备排入新心跳。首次有效心跳仍忙时，从回报起等待 3 秒，在满 15 秒前的下一次设备轮询中再查一次。期间主动发送的 `/maa heartbeat` 可接替复查，重复 `/maa stop` 会复用等待中的确认。查询状态和结果不会触发派发。复查仍忙、心跳无效、错过窗口或超时时，按提示用 `/maa result stop` 和 `/maa heartbeat` 复查，必要时检查 MAA 本机。
4. 同设备每个未确认的停止请求分别限制新启动。后一次停止失败或未被领取就过期，早先的限制仍然生效。成功接收停止后需要新心跳明确空闲，已下发但未回报的停止请求需要在其超时后再发起心跳确认空闲。一次符合条件的新心跳可以解除多项限制。
5. 停止、心跳、截图每项有效 60 秒。停止确认有独立的心跳等待期。确认空闲后，原先已提供但未回报的启动项保留「未收到执行结果」记录，后续迟到回报仍可更新原 UUID。不要根据空闲推断先前任务成功。

### 截图、回执和排障

- 心跳、停止和手动截图先短暂等待，通常最多轮询 6 次，每次间隔 0.55 秒，另计通信时间。超出窗口且支持主动消息时，插件继续跟踪原任务并尝试向原私聊回复。若等待期间 Gateway 重启或 QQ 未送达，请按类别或 UUID 主动查询。
- 同一私聊重复请求正在跟进的同一项任务时，共用一条后台回复。若已有心跳是在任务超时之前发起，超时后的再次查询会发起新心跳，避免用旧结果解除限制。
- 启动后先确认入队，再按原批次合并发一条结果。汇总送达接口返回成功，且至少一项有实际执行结果、没有超时、未知或停止竞态项时，才请求一张新截图。若整批取消、超时或汇总发送不确定，不请求自动截图。
- 图片未送达时，先用 `/maa result ss` 查看最近截图及收到时间，确认是否是目标图片。若已过期或需要实时画面，用 `/maa ss`。桥接按最近 8 张、24 小时限制读取，清理在写入或查询图片时触发。
- 桥接无响应时先核对服务和端口，避免直接重复启动。HTTP 403 请在本机核对两端控制令牌，503 请稍后复查。无法缓存图片时检查 Hermes 图片缓存目录权限和可用空间。不要将凭据发进 QQ。

### 数据兼容性

桥接首次打开原有状态库时，会在事务中添加批次、关联任务、回报与确认时间字段和索引，并建立停止请求与启动项的关联表 `stop_overlaps`。仅对下发和回报时间能确定先后的历史记录补建关联，旧记录时间相同或缺失时无法可靠还原先后。原始回报不改写。旧启动记录按同一设备内相同创建时间归为一批，这只能近似还原旧批次。新批次有独立标识。保留原任务 UUID、结果和截图。旧心跳没有可核实的回报时间，请重新发起心跳。

后续升级前应先确认设备空闲，停服后备份配置和完整状态库。主设备使用配置目录下的 `maa-state.sqlite3`，其他设备使用独立数据库。请勿将不同设备的数据库互换。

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
- `tests/smoke_qq_devices.py` 另行检查 QQ 适配器实际构造的纯文本和 Markdown 消息体，模拟网络接口。可用临时目录中的适配器副本对照复测，见[兼容补丁说明](compat/README.md)。

单独复测关键流程可运行 `python -B -m unittest discover -s tests -p test_workflows.py -v`。其中包含停止时序、重复停止、跨重启复查、旧库迁移、SQLite 写锁和入队响应丢失测试。模拟测试不能确认实际 QQ 送达或特定 MAA 版本的执行效果。

历史版本说明见 [v0.2.1](V0.2.1-README.md)、[v0.2.2](V0.2.2-README.md)、[v0.2.3](V0.2.3-README.md) 和 [v0.3.0](V0.3.0-README.md)。

## 来源与致谢

- 本项目按 [MAA 远程控制协议](https://docs.maa.plus/zh-cn/protocol/remote-control-schema.html) 实现 HTTP 交互，MAA 客户端由 [MaaAssistantArknights](https://github.com/MaaAssistantArknights/MaaAssistantArknights) 提供。
- 命令注册与会话集成参考 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的[插件开发文档](https://hermesagent.com/docs/developer-guide/plugins)。
- 感谢 [astrbot_plugin_maa](https://github.com/Hakuin123/astrbot_plugin_maa) 提供远程控制交互参考。本项目独立实现，运行时不依赖 AstrBot。

本仓库不包含这些上游项目的发行包或 QQ Bot 适配器。上游项目的许可与使用条款请查阅各自仓库。
