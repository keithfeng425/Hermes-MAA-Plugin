# Hermes MAA 远程控制

**[下载 Windows 安装包 v0.4.0](https://github.com/keithfeng425/Hermes-MAA-Plugin/releases/download/v0.4.0/Hermes-MAA-Plugin-v0.4.0.zip)**　·　[从旧版升级](GUIDE.md#升级与回退)　·　[技术文档与排障](GUIDE.md)

在 QQ 私聊里用 `/maa` 选关、启动任务、查进度和收截图。插件通过 Hermes 连接官方 Windows 版 MAA，无需修改 MAA。

## 1. 下载并解压

以下步骤适用于同一台 Windows 电脑上的首次安装，约需 5 分钟。请先装好 Python 3.12–3.14、MAA 和 [Hermes QQ Bot](https://hermesagent.com/docs/zh-Hans/user-guide/messaging/qqbot)。

1. 在机器人私聊发送 `/whoami`，记下返回的**用户 ID**。
2. 在 MAA 的「设置 → 远程控制」记下**设备标识符**。
3. 解压安装包，在包含 `install.py` 的文件夹打开 PowerShell。

## 2. 安装插件

在同一个 PowerShell 窗口执行以下命令。已安装过的用户请按[升级指南](GUIDE.md#升级与回退)操作。

```powershell
$Config = hermes config path
python .\install.py $Config
```

按提示输入设备标识符、用户 ID。要在 QQ 选关，就填入本机 `MAA.exe` 完整路径，允许插件自动打开「理智作战」面板。直接回车可跳过选关。

看到「已安装插件」后，执行 `hermes plugins enable maa_remote`，再重启原来的 Hermes Gateway。私聊发送 `/maa`，应能看到菜单。

## 3. 连接 MAA

在刚才的 PowerShell 窗口运行以下命令，保留窗口。以后重启电脑也要[启动桥接](GUIDE.md#启动桥接)。

```powershell
Set-Location -LiteralPath (Join-Path (Split-Path -LiteralPath $Config) 'maa-remote-data')
python .\bridge.py --config .\bridge.local.json
```

看到 `MAA bridge: http://127.0.0.1:2829` 后，等 MAA 空闲，填写「远程控制」并启用。

| MAA 设置项 | 填写内容 |
| --- | --- |
| 获取任务端点 | `http://127.0.0.1:2829/maa/getTask` |
| 汇报状态端点 | `http://127.0.0.1:2829/maa/reportStatus` |
| 用户标识符 | 安装时打印的 `bridge.local.json` 文件中的 `device_token`，不含引号，请勿发到 QQ |
| 设备标识符 | 保持原值 |

私聊发送 **`/maa status`**。看到「连接正常」就可以使用了。[连接失败时排查](GUIDE.md#常见问题)

## 4. 在 QQ 使用

| 发给机器人 | 会发生什么 |
| --- | --- |
| `/maa` | 打开主菜单，也可以从这里选择任务 |
| `/maa level` | 查看当前关卡、全部选项和今日提示。点关卡名预填，手动发送后切换 |
| `/maa start` 或 `/maa linkstart` | 立即按 MAA 当前勾选启动一键长草 |
| `/maa result start` | 查看最近一次启动的进度和结果 |
| `/maa stop` | 请求停止，并取消待领取的启动任务 |

**换关不会自动启动。** 要刷指定关卡，请先在 MAA 勾选「理智作战」并使用单关卡模式。确认回执中的关卡名后，再发送 `/maa start`。

[选关设置与锁屏使用](GUIDE.md#选关)　·　[全部命令](GUIDE.md#命令速查)　·　[截图与任务回执](GUIDE.md#截图与任务回执)
