[CmdletBinding()]
param([Parameter(Mandatory)][string]$Output)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$out=[IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $out) { throw 'Use a new explicit compiler output directory.' }
$vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs=@(& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
if ($LASTEXITCODE -ne 0 -or $vs.Count -ne 1) { throw 'Need a single installed MSVC x64 toolchain.' }
Import-Module (Join-Path $vs[0] 'Common7\Tools\Microsoft.VisualStudio.DevShell.dll')
Enter-VsDevShell -VsInstallPath $vs[0] -SkipAutomaticLocation -DevCmdArguments '-arch=x64 -host_arch=x64' | Out-Null
$compiler=(Get-Command cl.exe -CommandType Application).Source
$source=Join-Path $PSScriptRoot 'HeatDriveECC_CaloricKernel.cpp'
$flags=@('/nologo','/O2','/W4','/WX','/fp:precise','/std:c++17','/LD','/MT','/Fe:caloric_kernel.dll')
New-Item -ItemType Directory -Path $out | Out-Null
Push-Location -LiteralPath $out
try {
    & $compiler @flags $source
    if ($LASTEXITCODE -ne 0) { throw 'Caloric evaluator compilation failed.' }
    $dll=Get-Item -LiteralPath 'caloric_kernel.dll'
    $result=[ordered]@{schema='heatdrive_ecc_caloric_msvc_build_v1';compiler=$compiler;
        compiler_version=(Get-Item -LiteralPath $compiler).VersionInfo.FileVersion;flags=$flags;
        source=$source;source_sha256=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash;
        dll=$dll.FullName;dll_sha256=(Get-FileHash -LiteralPath $dll.FullName -Algorithm SHA256).Hash;
        dll_bytes=$dll.Length;host_arch='x64'}
    $json=$result | ConvertTo-Json -Depth 5
    $json | Set-Content -LiteralPath (Join-Path $out 'build.json') -Encoding utf8
    $json
} finally { Pop-Location }
