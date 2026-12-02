param([string]$Rustc)
$ErrorActionPreference = 'Stop'
if (-not $Rustc) {
    $command = Get-Command rustc -ErrorAction SilentlyContinue
    if ($command) {
        $Rustc = $command.Source
    } else {
        $localTools = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'IV_Sweep_Viewer\tools'
        $Rustc = Join-Path $localTools 'rustup\toolchains\stable-x86_64-pc-windows-gnu\bin\rustc.exe'
    }
}
if (-not (Test-Path -LiteralPath $Rustc)) { throw 'Provide -Rustc with the path to Windows x64 GNU rustc.exe.' }
$sysroot = & $rustc --print sysroot
if ($LASTEXITCODE -ne 0) { throw 'Could not locate the Rust sysroot.' }
$linker = Join-Path $sysroot 'lib\rustlib\x86_64-pc-windows-gnu\bin\rust-lld.exe'
$flags = @('--edition=2021','-C','opt-level=3','-C',"linker=$linker",'-C','linker-flavor=ld.lld','-C','link-self-contained=yes')
$flags += @('-C','strip=symbols','--remap-path-prefix',"$PSScriptRoot=native")
& $rustc @flags --crate-type cdylib (Join-Path $PSScriptRoot 'average.rs') -o (Join-Path $PSScriptRoot 'average.dll')
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
& $rustc @flags --test (Join-Path $PSScriptRoot 'average.rs') -o (Join-Path $PSScriptRoot 'rust_tests.exe')
if ($LASTEXITCODE -ne 0) { throw 'Test build failed' }
& (Join-Path $PSScriptRoot 'rust_tests.exe')
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
& $rustc @flags --crate-type cdylib (Join-Path $PSScriptRoot 'peaks.rs') -o (Join-Path $PSScriptRoot 'peaks.dll')
if ($LASTEXITCODE -ne 0) { throw 'Peak DLL build failed' }
& $rustc @flags --test (Join-Path $PSScriptRoot 'peaks.rs') -o (Join-Path $PSScriptRoot 'peak_tests.exe')
if ($LASTEXITCODE -ne 0) { throw 'Peak test build failed' }
& (Join-Path $PSScriptRoot 'peak_tests.exe')
if ($LASTEXITCODE -ne 0) { throw 'Peak tests failed' }
