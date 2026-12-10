# 一键重启 ok-kibo（管理员）：关掉正在运行的 main_debug.py，松开可能卡住的按键，再重新打开。
$root = Split-Path -Parent $PSScriptRoot
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}

# 只关本项目 .venv 的 python 跑的 main_debug.py / main.py，不碰其他项目。
$all = Get-CimInstance Win32_Process -Filter "Name like 'python%'"
$launchers = $all | Where-Object {
    $_.CommandLine -match 'main(_debug)?\.py' -and
    (($_.ExecutablePath -like "$root\*") -or ($_.CommandLine -like "*$root*"))
}
$ids = @($launchers.ProcessId)
# venv 的 python.exe 只是启动器，真正的进程是它的子进程。
$procs = @($launchers) + @($all | Where-Object { $ids -contains $_.ParentProcessId -and $_.CommandLine -match 'main(_debug)?\.py' })
foreach ($p in $procs) {
    Write-Host "关闭 ok-kibo 进程 $($p.ProcessId)"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 500

# 强制结束时跑图可能正按着键：补发松开（W/A/S/D/空格/Shift/Ctrl）。
Add-Type -Namespace KiboRestart -Name Keys -MemberDefinition '[DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, System.UIntPtr extra);'
foreach ($vk in 0x57, 0x41, 0x53, 0x44, 0x20, 0x10, 0x11) {
    [KiboRestart.Keys]::keybd_event([byte]$vk, 0, 2, [System.UIntPtr]::Zero)
}

# 一次性切换环境：有 .venv312（官网版 Python 重建的）就换上，旧的商店版环境改名 .venv_store 备份。
if (Test-Path "$root\.venv312\Scripts\python.exe") {
    # 旧环境里还在跑的程序（如 ok 带的 adb）会锁住文件，先关掉
    Get-Process | Where-Object { $_.Path -like "$root\.venv\*" } | ForEach-Object {
        Write-Host "关闭占用旧环境的进程 $($_.Id) $($_.Name)"
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
    if (Test-Path "$root\.venv_store") {
        Write-Host "已存在 .venv_store，取消切换" -ForegroundColor Yellow
    } else {
        try {
            Rename-Item "$root\.venv" ".venv_store" -ErrorAction Stop
            Rename-Item "$root\.venv312" ".venv" -ErrorAction Stop
            Write-Host "已切换到官网版 Python 3.12 环境（旧环境备份在 .venv_store）" -ForegroundColor Green
        } catch {
            Write-Host "切换失败：$($_.Exception.Message)" -ForegroundColor Red
            if (-not (Test-Path "$root\.venv") -and (Test-Path "$root\.venv_store")) { Rename-Item "$root\.venv_store" ".venv" }
            Read-Host "按回车继续用旧环境启动"
        }
    }
}

Write-Host "启动 ok-kibo…"
Start-Process -FilePath "$root\.venv\Scripts\python.exe" -ArgumentList "main_debug.py" -WorkingDirectory $root
