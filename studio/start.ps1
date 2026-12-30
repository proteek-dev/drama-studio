# Starts Drama Studio on Windows. The first time, it asks before fetching the app's own small copy of Python.
# Keep this file to plain ASCII letters: Windows PowerShell reads it that way.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # drawing the progress bar makes Windows PowerShell download many times slower
Set-Location (Split-Path $PSScriptRoot -Parent)

$url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
$sha = '8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932'
$py = 'runtime\python\python.exe'

function Say($text) {
  Write-Host $text
  if (-not $env:STUDIO_ALLOW) {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($text, 'Drama Studio')
  }
  exit 1
}

function Ask($text) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  [System.Windows.Forms.Application]::EnableVisualStyles()
  $f = New-Object System.Windows.Forms.Form -Property @{ Text = 'Drama Studio'; ClientSize = '460,190'; StartPosition = 'CenterScreen'; FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false; TopMost = $true; Font = New-Object System.Drawing.Font('Segoe UI', 10) }
  $f.Controls.Add((New-Object System.Windows.Forms.Label -Property @{ Text = $text; Location = '20,18'; Size = '420,112' }))
  $yes = New-Object System.Windows.Forms.Button -Property @{ Text = 'Allow'; DialogResult = 'OK'; Location = '340,140'; Size = '100,34' }
  $no = New-Object System.Windows.Forms.Button -Property @{ Text = 'Not now'; DialogResult = 'Cancel'; Location = '230,140'; Size = '100,34' }
  $f.Controls.AddRange(@($yes, $no)); $f.AcceptButton = $yes; $f.CancelButton = $no
  return $f.ShowDialog() -eq 'OK'
}

if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
  Say 'Drama Studio needs 64-bit Windows on an Intel or AMD processor, and an NVIDIA graphics card.'
}

$works = $false
if ((Test-Path "runtime\python\.version") -and (Get-Content "runtime\python\.version" -Raw).Trim() -eq $sha) {
  try { & $py -c 'pass'; $works = $LASTEXITCODE -eq 0 } catch { $works = $false }
}

if (-not $works) {
  if (-not $env:STUDIO_ALLOW) {
    if (-not (Ask "To show its setup screen, Drama Studio first needs its own small copy of Python (22 MB, from github.com). It stays inside the Drama Studio folder and changes nothing else on this PC.`n`nYou choose everything else on the next screen.")) { exit 0 }
  }
  Write-Host 'Fetching Python for Drama Studio...'
  try { New-Item -ItemType Directory -Force 'runtime\downloads', 'runtime\new' | Out-Null }
  catch { Say "Drama Studio can't write to its own folder. Move the folder to a place of yours, such as Documents, and try again." }
  $file = 'runtime\downloads\python.tar.gz'
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $good = $false
  foreach ($try in 1..3) {
    try {
      Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file
      if ((Get-FileHash $file -Algorithm SHA256).Hash -eq $sha) { $good = $true; break }
    } catch { Write-Host $_.Exception.Message; Start-Sleep -Seconds 2 }
  }
  if (-not $good) { Say "Python couldn't be fetched. Check the internet connection and start Drama Studio again." }
  & "$env:SystemRoot\System32\tar.exe" -xzf $file -C 'runtime\new'
  if ($LASTEXITCODE -ne 0) { Say "Python couldn't be unpacked. Check that the disk isn't full." }
  if (Test-Path 'runtime\python') { Remove-Item -Recurse -Force 'runtime\python' }
  Move-Item 'runtime\new\python' 'runtime\python'
  Set-Content 'runtime\python\.version' $sha
  Remove-Item $file, 'runtime\new'
}

$env:PYTHONUTF8 = '1'; $env:PYTHONDONTWRITEBYTECODE = '1'
Remove-Item Env:PYTHONPATH, Env:PYTHONHOME -ErrorAction SilentlyContinue
& $py 'studio\launch.py'
exit $LASTEXITCODE
