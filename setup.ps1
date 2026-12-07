# LPC 用セットアップ: 仮想環境 → ライブラリ → 自動起動登録 → 起動
$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
Set-Location $dir

$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) { $py = "py"; $pyArgs = @("-3") }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $py = "python"; $pyArgs = @() }
if (-not $py) {
    Write-Host "Python が見つかりません。次を実行してから、もう一度 setup.bat を開いてください:" -ForegroundColor Yellow
    Write-Host "  winget install Python.Python.3.12"
    exit 1
}

Write-Host "1/4 仮想環境を作成..."
& $py @pyArgs -m venv .venv
Write-Host "2/4 ライブラリをインストール..."
& "$dir\.venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt

Write-Host "3/4 自動起動を登録..."
$startup = [Environment]::GetFolderPath('Startup')
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$startup\splatoon-presence.lnk")
$lnk.TargetPath = "$dir\.venv\Scripts\pythonw.exe"
$lnk.Arguments = "`"$dir\lpc_main.py`""
$lnk.WorkingDirectory = $dir
$lnk.Save()

Write-Host "4/4 起動..."
Start-Process "$startup\splatoon-presence.lnk"
Start-Sleep 6
Write-Host ""
Write-Host "Windows のファイアウォール確認が出たら「プライベート ネットワーク」で許可してください。" -ForegroundColor Yellow
if (Test-Path "$dir\url.txt") {
    Write-Host "スマホで開く URL (家の Wi-Fi につないだ状態で):" -ForegroundColor Green
    Get-Content "$dir\url.txt"
} else {
    Write-Host "起動に失敗したかもしれません。presence.log を確認してください。" -ForegroundColor Red
}
