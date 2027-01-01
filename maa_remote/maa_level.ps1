# Windows PowerShell 5.1. One JSON request on stdin, one UTF-8 JSON response.
# The caller supplies a pinned local process, never a command line from QQ.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$script:uncertain = $false
$script:failure = '无法读取 MAA 窗口，请检查程序版本、登录会话和权限。'

function Stop-Level([string]$Message) {
    $script:failure = $Message
    throw 'MAA level request stopped'
}

function Assert-Instance {
    $matchesAtPath = @(Get-Process -Name MAA -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe })
    if ($matchesAtPath.Count -ne 1 -or $matchesAtPath[0].Id -ne $ownerId -or
        $matchesAtPath[0].SessionId -ne $session -or
        [string]$matchesAtPath[0].StartTime.ToFileTimeUtc() -cne $request.started -or
        $window.Current.ProcessId -ne $ownerId -or $window.Current.NativeWindowHandle -ne $handle -or
        !$window.Current.IsEnabled -or $window.Current.IsOffscreen) {
        Stop-Level 'MAA 窗口、进程或登录会话已变化，或窗口不可操作。请重新查询。'
    }
}

function Read-TaskConfig {
    Assert-Instance
    $cfg = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $profile = $cfg.Configurations.PSObject.Properties[$cfg.Current].Value
    $queue = $profile.TaskQueue
    $ids = @(for ($i = 0; $i -lt $queue.Count; $i++) {
        if ($queue[$i].Name -ceq '理智作战') { $i }
    })
    if (!$cfg.Current -or $ids.Count -ne 1 -or $queue[$ids[0]].TaskType -cne 'Fight' -or
        $queue[$ids[0]].'$type' -cne 'FightTask') {
        Stop-Level '当前配置中需要有且只有一条名为「理智作战」的作战任务。'
    }
    $fight = $queue[$ids[0]]
    if ($fight.IsStageManually -isnot [bool] -or $fight.UseOptionalStage -isnot [bool] -or
        $fight.UseWeeklySchedule -isnot [bool] -or $fight.StagePlan -isnot [array] -or
        !$fight.StagePlan.Count -or @($fight.StagePlan | Where-Object { $_ -isnot [string] }).Count) {
        Stop-Level '无法确认理智作战的设置模式，请检查 MAA 配置。'
    }
    if ($fight.IsStageManually) { Stop-Level '当前为手动输入关卡模式，无法读取下拉列表。请先在 MAA 中关闭手动输入。' }
    $mode = 'single'
    $reason = ''
    if ($fight.UseOptionalStage -or $fight.StagePlan.Count -ne 1) {
        $mode = 'multi'
        $reason = '多关卡计划仅供查看，请在 MAA 中切换到单关卡模式后再换关。'
    } elseif ($fight.UseWeeklySchedule) {
        $mode = 'weekly'
        $reason = '当前启用了每周计划，仅供查看。'
    }
    # Changes to the underlying annihilation target may leave the display label unchanged.
    $selector = ConvertTo-Json -Compress -InputObject @(
        $fight.UseCustomAnnihilation, $fight.AnnihilationStage, $fight.HideUnavailableStage
    )
    $tasks = @($queue | Select-Object Name, TaskType, IsEnable, StagePlan)
    $signature = ConvertTo-Json -Compress -Depth 6 -InputObject @($cfg.Current, $ids[0], $mode, $selector, $tasks)
    if ($initialSignature -and $initialSignature -cne $signature) {
        Stop-Level '操作期间 MAA 配置、关卡或任务勾选状态已变化，请重新查询。'
    }
    return @{
        name=$cfg.Current; task=$ids[0]; active=$profile.TaskSelectedIndex; queue=$queue
        plan=$fight.StagePlan; mode=$mode; readonly=$reason; signature=$signature; selector=$selector
    }
}

function Read-TaskPanel {
    $state = Read-TaskConfig
    $nodes = $window.FindAll($desc, $all)
    $gears = @($nodes | Where-Object { $_.Current.AutomationId -eq 'TaskSettingRadioButton' })
    $link = @($nodes | Where-Object { $_.Current.ClassName -eq 'Button' -and $_.Current.Name -eq 'Link Start!' })
    if ($link.Count -ne 1 -or !$link[0].Current.IsEnabled) {
        Stop-Level '无法确认 MAA 空闲，请等任务结束并打开「一键长草」页面。'
    }
    if ($gears.Count -ne $state.queue.Count) { Stop-Level '无法完整识别一键长草任务列表，请检查当前页面。' }
    $raw = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $active = @()
    for ($i=0; $i -lt $gears.Count; $i++) {
        $gear = $gears[$i]
        $line = $raw.GetParent($raw.GetParent($gear))
        $boxes = @($line.FindAll($desc, $all) | Where-Object { $_.Current.ClassName -eq 'CheckBox' })
        $task = $state.queue[$i]
        # MAA 6.24 stores an empty Name for the built-in data update row.
        $displayName = $task.Name
        if ($task.TaskType -ceq 'UserDataUpdate' -and $displayName -is [string] -and $displayName -ceq '') {
            $displayName = '更新数据'
        }
        $toggle = if ($null -eq $task.IsEnable) { 'Indeterminate' } elseif ($task.IsEnable) { 'On' } else { 'Off' }
        if ($gear.Current.ProcessId -ne $ownerId -or $line.Current.ClassName -ne 'ListBoxItem' -or
            $boxes.Count -ne 1 -or $boxes[0].Current.Name -cne $displayName -or
            $boxes[0].GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState -ne $toggle) {
            Stop-Level 'MAA 任务行或勾选状态与当前配置不一致，请稍后重新查询。'
        }
        if ($gear.Current.Name -match 'IsChecked:True$') { $active += $i }
        elseif ($gear.Current.Name -notmatch 'IsChecked:False$') { Stop-Level '无法识别 MAA 设置齿轮。' }
    }
    if ($active.Count -ne 1 -or $state.active -ne $active[0]) {
        Stop-Level '当前设置面板与配置不一致，请重新查询。'
    }
    return @{ gear=$gears[$state.task]; idle=$link[0]; nodes=$nodes; state=$state }
}

function Invoke-SettingsRadio($Control, $IdleButton) {
    if ($request.navigate -isnot [bool] -or !$request.navigate) {
        Stop-Level '请先在 MAA 打开「理智作战 → 常规设置」，或在本机启用自动切换面板。'
    }
    if (!('MaaLevelRadio' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class MaaLevelRadio {
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint timeout, out IntPtr result);
    public static void Select(IntPtr h, uint pid) {
        uint found; IntPtr result;
        if (h == IntPtr.Zero || GetWindowThreadProcessId(h, out found)==0 || found!=pid)
            throw new InvalidOperationException();
        // Synchronous WM_KEYDOWN/UP VK_SPACE to this HWND. Never broadcast or retry.
        var down = SendMessageTimeout(h,0x100,(IntPtr)32,(IntPtr)0x00390001,0x23,1600,out result);
        if (GetWindowThreadProcessId(h,out found)==0 || found!=pid)
            throw new InvalidOperationException();
        var up = SendMessageTimeout(h,0x101,(IntPtr)32,(IntPtr)unchecked((int)0xc0390001),0x23,1600,out result);
        if (down==IntPtr.Zero || up==IntPtr.Zero) throw new InvalidOperationException();
    }
}
"@
    }
    $s = $Control.Current
    if ($s.ClassName -ne 'ItemsControlItem' -or !$s.IsKeyboardFocusable -or
        ($s.AutomationId -ne 'TaskSettingRadioButton' -and $s.Name -cne '常规设置')) {
        Stop-Level '无法确认理智作战设置控件。'
    }
    $condition = [System.Windows.Automation.PropertyCondition]::new($au::HasKeyboardFocusProperty,$true)
    for ($attempt=1; $attempt -le 3; $attempt++) {
        $null = Read-TaskConfig
        if (!$IdleButton.Current.IsEnabled -or !$Control.Current.IsEnabled -or
            $Control.Current.ProcessId -ne $ownerId -or $Control.Current.Name -cne $s.Name) {
            Stop-Level 'MAA 窗口状态已改变，请重新查询。'
        }
        $Control.SetFocus()
        Start-Sleep -Milliseconds (150 * $attempt)
        $focused = $window.FindFirst($desc,$condition)
        if ($focused -and $Control.Equals($focused) -and $Control.Current.HasKeyboardFocus) {
            [MaaLevelRadio]::Select([IntPtr]$handle,$ownerId)
            Start-Sleep -Milliseconds 700
            return
        }
    }
    Stop-Level '无法确认目标设置控件已获得焦点，已停止操作。'
}

function Get-StageCombos($Nodes) {
    foreach ($node in $Nodes) {
        if ($node.Current.ClassName -ne 'ComboBox') { continue }
        $pat = $null
        if (!$node.TryGetCurrentPattern([System.Windows.Automation.SelectionPattern]::Pattern,[ref]$pat)) { continue }
        $selection = $pat.Current.GetSelection()
        if ($selection.Count -eq 1 -and $selection[0].Current.Name -like '*FightTaskUserControlModel+StageSourceItem') {
            $node
        }
    }
}

function Test-SameChoices($A, $B) {
    if ($A.Count -ne $B.Count) { return $false }
    for ($i=0; $i -lt $A.Count; $i++) {
        if (![string]::Equals($A[$i], $B[$i], [StringComparison]::Ordinal)) { return $false }
    }
    return $true
}

function Test-HiddenStageSelection($Combo) {
    # WPF can omit a collapsed selection from FindAll entirely. Require
    # independent selection evidence; a missing or scrolled row isn't enough.
    $selection = $Combo.GetCurrentPattern([System.Windows.Automation.SelectionPattern]::Pattern).Current.GetSelection()
    if ($selection.Count -ne 1) { return $false }
    $item = $selection[0]
    $info = $item.Current
    return ($info.ProcessId -eq $ownerId -and $info.ClassName -eq 'ListBoxItem' -and
        $info.Name -like '*FightTaskUserControlModel+StageSourceItem' -and
        $info.IsOffscreen -and ($info.BoundingRectangle.IsEmpty -or $info.BoundingRectangle.Height -le 0) -and
        $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected)
}

function Read-StageCombo($Combo, $Panel, $Tips, $Slot) {
    if (!$Combo.Current.IsEnabled -or $Combo.Current.ProcessId -ne $ownerId) { Stop-Level '关卡下拉框不可用。' }
    $expand = $Combo.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $wasClosed = $expand.Current.ExpandCollapseState -eq 'Collapsed'
    try {
        for ($attempt=1; $attempt -le 3; $attempt++) {
            if ($expand.Current.ExpandCollapseState -eq 'Collapsed') { $expand.Expand() }
            Start-Sleep -Milliseconds (240 * $attempt)
            $rows = @($Combo.FindAll($desc,$all) | Where-Object { $_.Current.ClassName -eq 'ListBoxItem' })
            if ($rows.Count) { break }
            if ($Panel.gear.Current.Name -notmatch 'IsChecked:True$') { Stop-Level '当前面板已变化。' }
        }
        $labels = @()
        $items = @()
        $current = @()
        $selected = ''
        foreach ($row in $rows) {
            if ($row.Current.Name -notlike '*FightTaskUserControlModel+StageSourceItem' -or
                $row.Current.ProcessId -ne $ownerId) { Stop-Level '关卡列表包含无法识别的控件。' }
            $chosen = $row.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected
            # WPF uses Visibility.Collapsed for hidden entries. Off-screen scroll rows
            # still have a layout rectangle and must remain in the menu.
            $rect = $row.Current.BoundingRectangle
            $hidden = $row.Current.IsOffscreen -and ($rect.IsEmpty -or $rect.Height -le 0)
            if ($hidden) {
                if ($chosen) { $current += 0 }
                continue
            }
            $label = $row.FindFirst($desc,$all).Current.Name
            if ([string]::IsNullOrWhiteSpace($label) -or !$row.Current.IsEnabled) { Stop-Level '无法完整读取关卡名称。' }
            $labels += $label
            $items += $row
            if ($chosen) {
                $current += $labels.Count
                $selected = $label
            }
        }
        if ($current.Count -gt 1 -or !$labels.Count) { Stop-Level '关卡列表或当前选项读取不完整，请重新查询。' }
        $state = Read-TaskConfig
        if ($state.active -ne $state.task -or !$Panel.idle.Current.IsEnabled -or
            $Panel.gear.Current.Name -notmatch 'IsChecked:True$') {
            Stop-Level '理智作战设置面板或运行状态发生变化。'
        }
        $stage = $state.plan[$Slot]
        $unavailable = !$current.Count -or $current[0] -eq 0
        if ($unavailable) {
            if ([string]::IsNullOrWhiteSpace($stage) -or !(Test-HiddenStageSelection $Combo)) {
                Stop-Level '关卡列表或当前选项读取不完整，请重新查询。'
            }
            # A collapsed row has no text child. Its saved code is display-only.
            $current = @(0)
            $selected = $stage
        }
        $result = [ordered]@{
            profile=$state.name; task=$state.task; mode=$state.mode; selector=$state.selector
            choices=$labels; index=$current[0]; selected=$selected; tips=$Tips
            stage=$stage; unavailable=$unavailable; readonly=$state.readonly; status='read'
        }
        if ($number -eq 0) { return $result }
        $old = $request.expected
        if ($result.readonly -or !$old -or $old.readonly -or $old.profile -cne $result.profile -or
            $old.task -ne $result.task -or $old.mode -cne $result.mode -or
            [bool]$old.unavailable -ne $unavailable -or ($unavailable -and $old.stage -cne $stage) -or
            ($null -ne $old.selector -and $old.selector -cne $result.selector) -or
            !(Test-SameChoices $old.choices $labels) -or $number -gt $items.Count) {
            $result.status = 'changed'
            return $result
        }
        if ($number -eq $result.index) {
            $result.status = 'unchanged'
            return $result
        }
        $target = $items[$number-1]
        $pattern = $target.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
        if ($target.FindFirst($desc,$all).Current.Name -cne $labels[$number-1] -or
            !$Panel.idle.Current.IsEnabled -or $Panel.gear.Current.Name -notmatch 'IsChecked:True$') {
            Stop-Level '写入前关卡或面板发生变化，请重新查询。'
        }
        $script:uncertain = $true
        $pattern.Select()
        $result.status = 'selected'
        return $result
    } finally {
        if ($wasClosed -and $expand.Current.ExpandCollapseState -eq 'Expanded') { $expand.Collapse() }
    }
}

function Invoke-Level {
    $initialSignature = (Read-TaskConfig).signature
    $panel = Read-TaskPanel
    if ($panel.state.active -ne $panel.state.task) {
        Invoke-SettingsRadio $panel.gear $panel.idle
        $panel = Read-TaskPanel
    }
    if ($panel.state.active -ne $panel.state.task) { Stop-Level '未能打开理智作战设置。' }
    $combos = @(Get-StageCombos $panel.nodes)
    if (!$combos.Count) {
        $tabs = @($panel.nodes | Where-Object { $_.Current.ClassName -eq 'ItemsControlItem' -and $_.Current.Name -ceq '常规设置' })
        if ($tabs.Count -ne 1) { Stop-Level '未找到理智作战常规设置。' }
        Invoke-SettingsRadio $tabs[0] $panel.idle
        $panel = Read-TaskPanel
        $combos = @(Get-StageCombos $panel.nodes)
    }
    $tips = @($panel.nodes | Where-Object { $_.Current.AutomationId -eq 'TipTextBlock' })
    if ($panel.state.active -ne $panel.state.task -or $combos.Count -ne $panel.state.plan.Count -or
        $tips.Count -ne 1 -or [string]::IsNullOrWhiteSpace($tips[0].Current.Name)) {
        Stop-Level '关卡下拉框或今日关卡小提示读取不完整，请检查理智作战常规设置。'
    }
    $result = $null
    $plan = @()
    foreach ($combo in $combos) {
        $part = Read-StageCombo $combo $panel $tips[0].Current.Name $plan.Count
        if ($null -eq $result) { $result = $part }
        elseif (!(Test-SameChoices $result.choices $part.choices)) { Stop-Level '多个关卡的选项不一致，请重新查询。' }
        $plan += $(if ($part.unavailable) { $part.selected + '（不可选）' } else { $part.selected })
    }
    if ($result.mode -eq 'multi') {
        $result.index = 0
        $result.unavailable = $false
        $result.selected = $plan -join ' → '
    }
    return $result
}

try {
    $request = [Console]::ReadLine() | ConvertFrom-Json
    $ownerId = [int]$request.pid
    $handle = [long]$request.hwnd
    $number = [int]$request.number
    $exe = [IO.Path]::GetFullPath($request.exe)
    if ($ownerId -le 0 -or $handle -le 0 -or $number -lt 0 -or
        $exe -ne $request.exe -or [IO.Path]::GetFileName($exe) -ne 'MAA.exe') {
        Stop-Level '本机 MAA 目标参数无效。'
    }
    $settingsPath = Join-Path ([IO.Path]::GetDirectoryName($exe)) 'config\gui.new.json'
    $session = (Get-Process -Id $PID).SessionId
    if ($session -eq 0) { Stop-Level '请在 MAA 所在 Windows 用户会话中运行 Hermes。' }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $au = [System.Windows.Automation.AutomationElement]
    $desc = [System.Windows.Automation.TreeScope]::Descendants
    $all = [System.Windows.Automation.Condition]::TrueCondition
    $window = $au::FromHandle([IntPtr]$handle)
    $response = Invoke-Level
    [Console]::WriteLine((ConvertTo-Json -InputObject $response -Depth 6 -Compress))
} catch {
    [Console]::WriteLine((ConvertTo-Json -InputObject @{ error=$script:failure; uncertain=$script:uncertain } -Compress))
}
