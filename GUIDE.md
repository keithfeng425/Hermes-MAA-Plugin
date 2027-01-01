# Hermes MAA 技术指南

[首次安装](README.md) · [升级已有安装](#升级与回退) · [配置选关](#选关) · [查命令](#命令速查) · [排查故障](#常见问题)

## 升级与回退

**从 v0.3.0 升级时，先丢弃 QQ 里未发送的旧草稿。** v0.4.0 起，单独发送 `/maa start` 会立即按 MAA 当前勾选执行一键长草。

### 保留原有配置升级

1. 发送 `/maa status`，在 MAA 本机确认空闲。等所有待领取任务、回执和截图处理完。如果上次换关未确认，先用 `/maa level` 核对。
2. 停止对应的 Gateway 和桥接。备份插件、桥接、两份本地 JSON 和完整数据库目录（含 SQLite 附属文件）。
3. 解压新版 ZIP，按下表替换程序文件。保留原有令牌、设备标识、配置和数据。**不要运行首次安装脚本**。
4. 要启用 [QQ 选关](#选关)，在原 `settings.local.json` 增加 `level_devices`。留空即可继续使用原有功能。
5. 按原方式启动桥接和同一个 Gateway。先发 `/maa help`、`/maa status`，确认菜单有「选关」、设备正确且连接正常。

| 从新版 ZIP 复制 | 放到原安装位置 |
| --- | --- |
| 根目录的 `bridge.py` | 原桥接程序所在目录，保留启动参数中的 `--config` 路径 |
| `maa_remote` 下的 `plugin.yaml`、`__init__.py`、`qq_ui.py` | Hermes 配置目录下的 `plugins\maa_remote` |
| 同一目录下的 `level.py`、`level_windows.py`、`maa_level.ps1` | 同一个 `plugins\maa_remote`，三个文件都要复制 |

**需要回退时**，先在 MAA 核对实际关卡和队列，确认没有未决操作。停服并备份最新记录，成套恢复原插件、桥接和配置。旧版无法识别未确认换关的启动限制，切勿用旧数据库覆盖新任务记录。

**撤销首次安装时**，在 MAA 空闲时恢复原远控端点、用户标识符和开关。确认原控制端工作正常后停掉新桥接。执行 `hermes plugins disable maa_remote` 并重启对应的 Gateway。可保留本地数据以便以后恢复。

## 本机配置

用运行 Gateway 的账号执行 `hermes config path`。返回的 `config.yaml` 所在目录就是下文的 Hermes 配置目录。安装脚本只用这个路径定位文件，不修改 `config.yaml`，也不会启动 Gateway、MAA 或桥接。

**命名 Profile** 需要让安装、启用和重启指向同一个 Profile。例如首次安装到 `game` 时，用下面的命令替换 [README 第 2 步](README.md)。首次启用可能需要准备运行环境，等上一步成功再继续。

```powershell
$Config = hermes -p game config path
python .\install.py $Config
hermes -p game plugins enable maa_remote
hermes -p game plugins list
```

确认列表中 `maa_remote` 已启用、版本为 `0.4.1`。等 Gateway 空闲后重启原实例，同一机器人只保留一条连接。

### 配置文件放在哪里

| 相对 Hermes 配置目录 | 内容 |
| --- | --- |
| `plugins\maa_remote\settings.local.json` | [插件示例](maa_remote/settings.example.json)。设置操作员、桥接地址、快捷菜单和本机选关 |
| `maa-remote-data\bridge.local.json` | [桥接示例](bridge.example.json)。设置主设备、令牌及可选的其他设备 |
| `maa-remote-data\*.sqlite3` | 设备路由、任务历史和截图。由桥接在配置文件所在目录创建 |

手动安装时，按[升级文件表](#升级与回退)复制程序文件，把两个示例另存为对应的本地文件并替换占位符。建议使用 UTF-8 保存 JSON。仅允许运行服务的账号访问本地配置，勿把令牌发到 QQ。

- **`control_token`** 在两份 JSON 中必须相同，只供插件调用桥接。
- **`device_token`** 填进 MAA 的「用户标识符」。`device` 填 MAA 原有的「设备标识符」。
- **独立令牌** 由安装脚本自动生成。手工配置时，每个令牌用一个新的随机值，长度 32–128，字符限英文字母、数字、下划线和短横线。可分别运行 `python -c "import secrets; print(secrets.token_urlsafe(32))"`。

### 授权私聊

在目标机器人私聊发 `/whoami`，核对平台为 `qqbot`。安装脚本按单人私聊把用户 ID 同时填入 `user_id` 和 `chat_id`。若适配器提供不同的会话 ID，请按实际值修改 `chat_id`。不要填 QQ 号、群号或机器人 AppID。

`operators` 是包含 1–8 名操作员的数组。各人的用户 ID 和会话 ID 分别不能重复。配置了 `operators` 只采用该名单，未配置时兼容旧版 `owner`。Hermes 的 QQ 授权仍须有效。

### 启动桥接

在 `maa-remote-data` 目录打开 PowerShell，运行下面的命令。看到 `MAA bridge: http://127.0.0.1:2829` 后保留该窗口。桥接只需要 Python 标准库。

```powershell
python .\bridge.py --config .\bridge.local.json --port 2829
```

插件接收 QQ 私聊，桥接维护队列。MAA 主动调用 `/maa/getTask` 领取任务，调用 `/maa/reportStatus` 汇报结果。仅启用插件也能打开菜单，但设备状态和执行任务需要桥接在线。

**更换端口** 时，同步修改启动参数、插件的 `bridge_url` 和 [MAA 两个端点](README.md)。桥接只监听 `127.0.0.1`，插件与桥接必须共享回环网络。在 WSL、容器或跨机器部署时，先确认网络边界。若经内网或 VPN 的 HTTPS 反向代理访问，只转发两个 MAA 路径，不要暴露 `/control/command` 或整个桥接端口。远程选关仍要求 Gateway 与 MAA 在同一 Windows 登录会话。

### 多台设备

在 `bridge.local.json` 中保留主设备的字段，按需添加 `devices`。每台设备的 `device`、`device_token` 都要唯一。下例是需要合入的字段，使用前请替换占位符。

```json
{
  "devices": {
    "备用": {
      "device": "SECOND_MAA_DEVICE_ID",
      "device_token": "REPLACE_WITH_A_NEW_RANDOM_DEVICE_TOKEN"
    }
  }
}
```

最多 8 台设备（含主设备）。别名限 1–24 个字母、汉字、数字、下划线或短横线。重启桥接后发 `/maa list` 查看当前设备。

**所有操作员共享当前设备。** 别人执行 `/maa switch 备用` 后，你的下一条新任务也会发给备用设备。旧批次可按 UUID 找回，停止后的自动心跳仍由原设备执行。

## 选关

**先发 `/maa level`。** 如果菜单已经显示当前关卡、选项和今日提示，直接[按名称换关](#按名称换关)。提示未配置时，按下面的步骤绑定本机 MAA。

### 绑定官方 MAA

1. 打开 `plugins\maa_remote\settings.local.json`，保留其他字段。将下面的 `level_devices` 合入现有 JSON，替换已有空对象。
2. 把 `YOUR_MAA_DEVICE_ID` 换成桥接配置的 `device` 值，把 `exe` 换成该设备实际运行的 `MAA.exe` 完整路径。设备别名不能代替标识符。
3. 在官方中文版 MAA 的「一键长草」页保留唯一一条名为「理智作战」的作战任务。关闭手动输入、多关卡和每周计划。
4. 让 MAA 空闲，在 QQ 重新发送 `/maa level`。看到与下拉框一致的选项即绑定成功。

```json
{
  "level_devices": {
    "YOUR_MAA_DEVICE_ID": {
      "exe": "D:\\Apps\\MAA\\MAA.exe",
      "navigate": true
    }
  }
}
```

每台设备需使用独立的程序路径，每个路径只能有一个运行实例。`"level_devices": {}` 关闭本机选关。首次安装时填写可执行文件路径会为该设备启用 `navigate`。多关卡和每周计划仅供查看，手动输入模式没有可读的下拉列表。

### 锁屏与面板切换

- **系统要求**　Gateway 和 MAA 必须在同一个已登录的 Windows 桌面会话。Gateway 使用的 Python 需能导入 `psutil`，系统 Windows PowerShell 5.1 需允许执行 `maa_level.ps1`。桥接可独立在服务会话运行。
- **自动切换面板**　`navigate: true` 允许插件从其他任务面板切到「理智作战 → 常规设置」。省略或设为 `false` 时，请先手动打开该面板。即使只查询，最小化或托盘中的 MAA 窗口也可能被恢复并保持显示。
- **锁屏验证范围**　官方中文界面 v6.24.0 在已登录会话按 Win + L 锁屏后，实测可通过 QQ 私聊查询、换关、刷新并切回原关。测试使用隔离副本。注销、睡眠、休眠和远程桌面断开未验证。

插件用 Windows UI Automation 核对进程、窗口、任务行和控件。切面板时先检查焦点，再定向给目标窗口发送一对空格键消息。操作期间请勿同时操作 MAA。插件不替换官方程序，不直接改写 MAA 配置文件。

### 按名称换关

1. 发送 `/maa level` 或点击主菜单的「选关」。菜单加粗显示当前关卡和选中项，长列表会分页。
2. 点击关卡名，核对输入框中的命令，例如 `/maa level 先/辅芯片组 @K7P2TX`。保留预填的六位菜单代码，手动发送。
3. 核对「已切换关卡」中的当前关卡及「💡 今日关卡小提示」。回执会重新读取提示和库存。
4. 需要开打时，确认本机已勾选「理智作战」，再单独发送 `/maa start`。换关不会修改任务勾选。

手输可直接发 `/maa level 先/辅芯片组`、`/maa level 1-7` 或 `/maa level 12-17-HARD`。保留完整名称、大小写、斜杠、短横线和中间空格。列表序号只供浏览，`/maa level 3` 只会查找名为「3」的选项。

| 收到的回复 | 下一步 |
| --- | --- |
| 建议最接近的一项 | 核对建议，确认后再发送完整命令。未精确匹配时不换关，同名选项也不会自动选择 |
| 红票（今日不可选） | MAA 仍保存昨天的关卡，但今天已将它隐藏。直接从今日列表中点选其他关卡，核对后发送。查询不会自动换关 |
| 菜单失效或列表变化 | 从新菜单重新点选。跨天后可选关卡变化、旧草稿、其他私聊的代码、设备或进程变更都可能使旧菜单失效。库存数字变化不影响选择 |
| 设备忙或停止待确认 | 查看 `/maa status`，等待任务结束。必要时发 `/maa heartbeat` 确认空闲 |
| 换关结果未确认 | 先发 `/maa level` 复查。若仍未确认，到本机检查单关卡设置，暂勿发送启动命令 |
| 分页未收全或名称过长 | 重新查询获取完整菜单。超出预填长度的名称可以按菜单中的完整命令手输 |

**换关期间的保护**　桥接会核对当前设备、近期轮询和待处理任务，在操作中阻止并发启动和切换设备。写入前记录未确认状态，选中后重新读取界面并两次核对本地存档。结果不确定时不会自动重试。重启后若仍有未确认记录，先在单关卡模式下完成一次核对。

## 命令速查

### 查询与选关

| 命令 | 用途 |
| --- | --- |
| `/maa`、`/maa help` | 打开主菜单或完整帮助 |
| `/maa tasks`、`/maa results` | 选择任务或打开结果分类 |
| `/maa status` | 查看当前设备、轮询、心跳、启动限制和最近启动批次 |
| `/maa level` | 列出当前关卡、可选关卡和今日提示 |
| `/maa level R8-11` | 按完整名称换关，保留原任务勾选 |

### 启动与停止

| 命令 | 用途 |
| --- | --- |
| `/maa start`、`/maa linkstart`、`/maa start all` | 按本机勾选执行一键长草，三者等效 |
| `/maa start 基建，信用，领取奖励` | 按给定顺序启动指定任务 |
| `/maa stop` | 请求停止，同时取消待领取的启动项。收到成功回报后自动查心跳 |
| `/maa clear` | 只取消尚未提供且未过期的启动项 |

可选任务包括开始唤醒、基建、公招、信用、领取奖励、刷理智、肉鸽、生息演算。最多选 8 项，支持英文逗号、中文逗号和顿号。不重复选择，同一批次不能混入一键长草。

### 检查设备

| 命令 | 用途 |
| --- | --- |
| `/maa heartbeat` | 发起或复用心跳，检查 MAA 当前顺序任务 |
| `/maa ss` | 请求新截图，也可用 `/maa screenshot` 或 `/maa cap` |
| `/maa list` | 查看设备和当前标记 |
| `/maa switch 备用` | 切换共享的当前设备 |
| `/maa rename 备用 二号` | 修改设备别名 |

### 查找历史结果

| 命令 | 用途 |
| --- | --- |
| `/maa result start` | 最近启动批次的全部任务。加 `--uuid` 可显示任务编号 |
| `/maa result <UUID>` | 用任务编号查询单项 |
| `/maa result batch <UUID>` | 用批次内任一启动项的编号找回整批 |
| `/maa result heartbeat`、`/maa result stop`、`/maa result ss` | 分别查询上次心跳、停止确认、最近截图 |
| `/maa result` | 最新一项，可能是自动心跳或截图 |

## 截图与任务回执

**想看刚才那次启动，点原回执里的「刷新本批」。** 它会预填带编号的查询，即使后来又启动了别的任务，也能找到原批次。

| 回执或菜单入口 | 点击效果 |
| --- | --- |
| 最新进度、重新截图 | 分行预填 `/maa result start`、`/maa ss`，手动发送后查最近批次或重新截图 |
| 刷新本批、单项详情、显示编号 | 预填原任务或批次的精确查询。手动发送时编号也会发到私聊 |
| 状态、最近截图、上次心跳、停止确认 | 直接查询已有记录 |
| 新截图、新心跳、选关 | 直接发起相应请求。选关读取本机界面，可能切换面板 |
| 关卡名、启动、停止、清理 | 预填可编辑的命令，手动发送才执行 |

### 没收到结果或图片

1. 先查 `/maa result start`。启动时回复「已添加」表示任务进入队列。后续汇总会合并同一批次的结果。
2. 查 `/maa result ss`，核对图片时间。汇总发送成功、至少有一项实际执行结果且没有超时、未知或停止交叠时，才请求自动截图。
3. 需要当前画面时发 `/maa ss`。桥接保留最近 8 张、最长 24 小时，写入或查询时清理旧图。

心跳、停止和手动截图会先等待结果，通常最多轮询 6 次，间隔 0.55 秒，另计通信时间。支持主动消息时，插件随后继续跟踪并向原私聊发回执。同一私聊对同一任务只保留一条后台跟踪。若 Gateway 重启或消息未送达，请按类别或编号主动查询。

### 读懂设备状态

| 状态 | 含义及处理 |
| --- | --- |
| 连接正常 | 最近 15 秒内有轮询。要判断空闲，请看心跳或核对 MAA 窗口 |
| 已提供，等待回报 | 桥接已把任务放入轮询响应，等待 MAA 回报。避免重复提交 |
| 运行状态未确认 | 发 `/maa heartbeat`。只采信最近 60 秒内发起的有效心跳。控制动作、轮询中断或过期会使旧心跳失效 |
| 已完成 | MAA 返回 `SUCCESS` 且未与停止交叠。游戏内结果可用截图或 MAA 记录核实 |
| 可能自然完成或提前停止 | 查 `/maa result stop` 和本机记录。该项不计入成功，不自动截图或提供重试入口 |

有效心跳的 `payload` 为空字符串时表示没有顺序任务，为 UUID 时表示正在运行的任务。缺失、格式错误或迟到的心跳无法证明空闲。

### 超时或停止后无法启动

**先核实原任务。** 每条新的 QQ 启动消息都会生成新编号。重复发送会创建另一批任务。

| 情况 | 处理 |
| --- | --- |
| 启动响应丢失 | 插件按预分配的首项 UUID 复查原批次，最多两次。查不到时点「复查原批次」或发送回复里的查询命令。不会自动重发启动 |
| 任务未领取就过期 | 启动项有效 15 分钟，心跳、停止和截图各 60 秒。先恢复轮询，再判断是否需要重新提交 |
| 任务已提供但超时 | 等待原回报，或在超时后发 `/maa heartbeat`。只有新的有效空闲心跳才能替代迟到结果解除对应限制。多项未决时需逐项满足条件 |
| 停止成功但仍忙 | 先查 `/maa result stop`。桥接在原设备自动查一次心跳。首次仍忙时，从回报起等 3 秒，在 15 秒内下一次轮询时复查一次。主动心跳可接替复查 |
| 停止已提供但没有回报 | 等该请求超时后再发 `/maa heartbeat` 确认空闲。后续停止失败不会解除早先的限制。必要时到本机检查 |

**停止与结束重叠时**，先回报成功、后下发停止的任务保留成功。已提供的任务若在停止下发之后才回报成功，且停止未明确失败，保留原始 `reported_state=SUCCESS`，展示为 `STOP_OVERLAP`。明确失败和未领取即取消的任务保留原结果。确认空闲后仍无执行结果的任务标为未知，迟到回报可以更新原 UUID。

## 常见问题

### QQ 没有回复或没有链接

| 现象 | 先检查 |
| --- | --- |
| `/whoami` 没有回复 | Hermes 的 QQ Bot 连接、私聊授权和白名单 |
| `/maa help` 未识别 | 检查 Profile、命令权限、`hermes plugins list` 及是否重启了对应 Gateway。`plugin.yaml` 应直接位于 `plugins\maa_remote` |
| 显示「访问受限」 | 核对同一机器人的 `/whoami` 与 `operators` 中的平台、用户和会话 ID |
| 只有文字或链接点不动 | 检查 QQ 适配器的 Markdown 支持和插件 `qq_interactions`。可先手输命令。设为 `false` 可主动关闭插件交互 |
| 纯文字设备名丢失下划线 | 仅特定 QQ 适配器版本需要[兼容补丁](compat/README.md)。安装本插件不会替换 QQ 适配器 |

菜单使用 [QQ Markdown 文本交互](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/trans/text-chain.html)。每条消息用一个主标题，统计、编号和操作留在正文。长消息会优先保留完整内容和标签，选关分段发送。具体换行、粗体和复制按钮取决于 QQ 客户端。

### 菜单正常但控制失败

| 现象 | 先检查 |
| --- | --- |
| 桥接未响应 | [启动桥接](#启动桥接)，确认控制台地址与 `bridge_url` 一致 |
| 尚未收到轮询 | 核对 MAA 的开关、设备标识符、两个端点和 `device_token`。首次连接可在 MAA 点击「测试连接」 |
| HTTP 403 / 503 | 403 请比对两份 `control_token`。503 请稍后复查原批次，避免重复启动。桥接启动请求等待数据库锁最多 2 秒，插件 HTTP 超时为 5 秒 |
| 无法找到 MAA 或打开面板 | 核对 [程序路径、会话与面板设置](#锁屏与面板切换)，关闭阻塞弹窗。若系统阻止脚本，请先审阅来源，按本机策略处理单个脚本，不要全局放宽策略 |
| 能查关卡但不能切换 | 确认处于单关卡模式，检查设备轮询、待处理任务、停止确认和当前心跳。升级时确保桥接与插件版本一致 |

## 实现与测试

### 数据存放

`bridge.py` 只在本机回环地址提供 HTTP 接口。插件通过 `/control/command` 提交或查询任务。选关由同机 Gateway 访问 MAA 界面，桥接负责协调目标设备和并发操作。固定的 `/maa` 命令由插件处理，无需调用大模型。

主设备使用 `maa-state.sqlite3`，其他设备使用按设备标识分开的数据库。`maa-routing.sqlite3` 保存当前设备和别名。不同设备的数据库不能互换。

首次打开旧库时，桥接在事务中补齐批次、关联任务、回报和确认时间、索引及 `stop_overlaps` 表。旧记录按同设备相同创建时间近似还原批次，仅对能确定先后的历史回报补建停止关联。保留原 UUID、执行结果和截图。升级后请重新查询心跳。

### 本地验证

在安装包根目录运行 `python -m unittest discover -s tests -v`。单元测试使用临时目录、回环 HTTP、SQLite 和模拟会话，无需 QQ 凭据或游戏账号。

| 单独运行的脚本 | 验证内容 |
| --- | --- |
| `tests/smoke_hermes.py`、`tests/smoke_qq_scope.py` | 在 Hermes Python 环境中检查插件发现、命令分派、私聊权限和授权变更 |
| `tests/smoke_qq_ui.py`、`tests/smoke_qq_level.py` | 在 Windows 的 Hermes 和 QQ 适配器环境中模拟菜单、全名预填、特殊字符、建议与分页 |
| `tests/smoke_qq_media.py` | 模拟上传与图片回复 |
| `tests/smoke_qq_devices.py`、`tests/smoke_qq_compat.py` | 按[适配器兼容说明](compat/README.md)分别测试设备名和可选补丁 |

离线测试只能验证消息内容和程序行为。真实 QQ 送达、客户端排版与特定版本的 MAA 界面需分别实测。

### 相关项目

本项目独立维护。HTTP 交互依据 [MAA 远程控制协议](https://docs.maa.plus/zh-cn/protocol/remote-control-schema.html)，命令注册参考 [Hermes 插件开发文档](https://hermesagent.com/docs/developer-guide/plugins)。感谢 [astrbot_plugin_maa](https://github.com/Hakuin123/astrbot_plugin_maa) 提供交互参考。安装包不含 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[Hermes Agent](https://github.com/NousResearch/hermes-agent) 或 QQ 适配器。

[返回快速安装](README.md) · [查看历史版本](https://github.com/keithfeng425/Hermes-MAA-Plugin/releases)
