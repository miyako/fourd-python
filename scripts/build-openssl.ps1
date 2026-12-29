# Builds static OpenSSL libraries for Windows x64.
#   scripts\build-openssl.ps1 PREFIX
param([Parameter(Mandatory)][string]$Prefix)
$ErrorActionPreference = 'Stop'
$version = '3.5.10'
$sha256 = '809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03'
if (Test-Path "$Prefix\lib\libssl.lib") { exit 0 }

$work = New-Item -ItemType Directory (Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName()))
Set-Location $work
Invoke-WebRequest "https://github.com/openssl/openssl/releases/download/openssl-$version/openssl-$version.tar.gz" -OutFile openssl.tar.gz
if ((Get-FileHash openssl.tar.gz -Algorithm SHA256).Hash -ne $sha256) { throw 'openssl.tar.gz is not what was expected' }
& "$env:SystemRoot\System32\tar.exe" xzf openssl.tar.gz
if ($LASTEXITCODE) { throw 'tar failed' }
Set-Location "openssl-$version"

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
# no-asm needs no NASM. /MD is the C runtime that Python and its extensions use.
@"
call "$vs\VC\Auxiliary\Build\vcvars64.bat" || exit /b 1
perl Configure VC-WIN64A no-shared no-asm no-tests no-apps no-docs no-module no-legacy no-makedepend --prefix="$Prefix" --openssldir="C:\Program Files\Common Files\SSL" /MD || exit /b 1
set CL=/MP4
nmake /nologo /s || exit /b 1
nmake /nologo /s install_dev || exit /b 1
"@ | Set-Content build.cmd -Encoding ascii
& cmd /c build.cmd
if ($LASTEXITCODE) { throw 'OpenSSL was not built' }
Get-ChildItem "$Prefix\lib"
