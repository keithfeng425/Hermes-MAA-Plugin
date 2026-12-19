# 在隔离目录验证 QQ 纯文本设备名补丁

适用于 Windows 上已经安装的 **Hermes QQ Bot 适配器 2.0.0**，已验证 Hermes 1.0.0 的指定源码。版本号相同也可能有不同构建。工具会检查原始插件清单、适配器和补丁，拒绝未知源码、混合换行、重复应用。只使用可信的本机安装。未验证其他版本或其他平台。升级后需重新核对。

| 文件 | SHA-256（按 LF 计算） |
|---|---|
| 原版 adapter.py | `95f2d46b37dd3b7e8f94edd10e1b132dbc5ed5882175d17179dec80c72774f1f` |
| 补丁版 adapter.py | `b2156605b9703d90d0165cb3b4e943e383fb72cbab3afab719b1543a4cc39554` |
| qqbot-plain-devices.patch | `36f66b764a409c1bf2600b8f03f5e2cd296a1225d214a095fc2c3b26c84f584b` |

从项目根目录运行，需要已安装的 Git 和能导入 `gateway`、`hermes_cli` 的 Hermes Python。请将下例中的 `python` 指向该解释器。默认路径仅为 Windows 示例，其他 profile 请改用实际网关加载的 qqbot 目录。保留项目中的 `compat` 和 `tests` 目录。

```powershell
$source = Join-Path $env:LOCALAPPDATA 'hermes\plugins\qqbot'
python -B -X utf8 tests/smoke_qq_compat.py $source
if ($LASTEXITCODE -ne 0) { throw '补丁复现检查未通过' }
$candidate = python -B -X utf8 compat/prepare_qqbot.py $source --smoke
if ($LASTEXITCODE -ne 0) { throw '生成或冒烟失败，请勿安装' }
Get-FileHash -LiteralPath (Join-Path $candidate 'adapter.py')
$restored = python -B -X utf8 compat/prepare_qqbot.py $candidate --reverse
if ($LASTEXITCODE -ne 0) { throw '反向应用失败，请勿安装' }
$originalHash = (Get-FileHash -LiteralPath (Join-Path $source 'adapter.py')).Hash
if ((Get-FileHash -LiteralPath (Join-Path $restored 'adapter.py')).Hash -ne $originalHash) {
    throw '未能逐字节还原，请勿安装'
}
```

[准备工具](prepare_qqbot.py)只在系统临时目录创建新副本。它仅复制列明的 Python 模块及 plugin.yaml，不复制设置、凭据、缓存或数据。Git 在副本上先检查再应用，单次禁用自动换行转换，最终恢复输入的 LF 或 CRLF。输出的原始文件哈希会随换行格式不同。路径输出到标准输出，哈希和测试进度输出到标准错误。冒烟通过时应看到纯文本和 Markdown 各 25 个 PASS，测试使用模拟网络接口且核对实际导入路径。仅生成时可省略 `--smoke`，但不能据此判定可部署。反向应用只生成新副本供比对，不能代替备份。

**安装与恢复**　在已有授权的维护窗口，先确认 MAA 空闲、没有待投递工作，核实网关重启通知的接收范围。备份在用的 adapter.py 并核验其哈希和权限，若同步升级 MAA 则一并备份插件的 `__init__.py` 和 `qq_ui.py`。停止对应网关后重新核对源文件仍是备份版本，只将候选目录内的 adapter.py 替换到原位置，保留原权限、配置和其他模块。不要整目录覆盖。独立启动该网关，核对加载、QQ 连接、轮询及只读查询。常规重启可能发送通知，单独重载 MAA 插件无法确认适配器换版。失败时停止继续验收，优雅停下候选网关，用已校验备份恢复本次替换的全部文件，检查权限和哈希后启动原版。不要恢复旧数据库或改动 MAA 任务。
