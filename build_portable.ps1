param(
    [Parameter(Mandatory)]
    [string]$Python,
    [Parameter(Mandatory)]
    [string]$OutputRoot
)

$ErrorActionPreference = 'Stop'
$name = 'IV_Average'
$out = [IO.Path]::GetFullPath($OutputRoot)
$dist = Join-Path $out 'dist'
$bundle = Join-Path $dist $name
$zip = Join-Path $out "$name-Windows-x64.zip"
if ((Test-Path -LiteralPath $bundle) -or (Test-Path -LiteralPath $zip)) {
    throw 'The output already exists. Choose a new output directory.'
}

& $Python -c 'import platform, struct; assert platform.system()=="Windows" and platform.machine()=="AMD64" and struct.calcsize("P")==8, "Build with Windows x64 Python"'
if ($LASTEXITCODE -ne 0) { throw 'Windows x64 Python is required.' }

& $Python -m PyInstaller --onedir --windowed --noupx --name $name `
    --distpath $dist --workpath (Join-Path $out 'build') --specpath $out `
    --add-binary ((Join-Path $PSScriptRoot 'native\average.dll') + ':native') `
    --add-binary ((Join-Path $PSScriptRoot 'native\peaks.dll') + ':native') `
    --hidden-import matplotlib.backends.backend_svg `
    --hidden-import matplotlib.backends.backend_pdf `
    --hidden-import matplotlib.backends.backend_ps `
    --hidden-import matplotlib.backends.backend_pgf `
    --recursive-copy-metadata matplotlib `
    (Join-Path $PSScriptRoot 'app.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

$pythonLicense = & $Python -c 'from pathlib import Path; import sys; print(Path(sys.base_prefix) / "LICENSE.txt")'
if ($LASTEXITCODE -ne 0) { throw 'Could not locate the Python license.' }
Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $bundle 'Python-LICENSE.txt')
$packagerLicense = & $Python -c 'from importlib.metadata import distribution; d=distribution("PyInstaller"); print(d.locate_file(next(f for f in d.files if f.name=="COPYING.txt")))'
if ($LASTEXITCODE -ne 0) { throw 'Could not locate the PyInstaller license.' }
Copy-Item -LiteralPath $packagerLicense -Destination (Join-Path $bundle 'PyInstaller-COPYING.txt')

@'
# IV Average 便携版

1. 将 ZIP 完整解压到可写文件夹。
2. 双击 IV_Average.exe，点击“打开文件夹”，选择包含 TDMS 的数据目录。
3. 点击“寻峰 / 拟合…”调整联合拟合，或点击“导出结果”选择输出位置。

程序已包含运行依赖，可在 Windows x64 离线使用。
移动程序时请将 EXE 和 _internal 文件夹一起移动。
'@ | Set-Content -LiteralPath (Join-Path $bundle 'README.md') -Encoding utf8

Compress-Archive -LiteralPath $bundle -DestinationPath $zip
Get-FileHash -Algorithm SHA256 -LiteralPath $zip
