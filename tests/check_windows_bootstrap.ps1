# Mock external operations: checks the conditional download/install behavior without network or installation.
$ErrorActionPreference = 'Stop'
Import-Module Microsoft.PowerShell.Utility, Microsoft.PowerShell.Management, Microsoft.PowerShell.Security
. (Join-Path $PSScriptRoot '..\scripts\Launch-tinyLabRat.ps1')

$script:downloads = 0
$script:installs = 0
$script:cacheValid = $false
$script:hashVerified = $true
$script:pythonAvailable = $true
$script:checks = 0
$expectedHash = '6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae'

function New-Item { param($ItemType, $Path, [switch]$Force) }
function Test-Path { param($LiteralPath, $PathType) return $script:cacheValid }
function Get-FileHash {
    param($LiteralPath, $Algorithm)
    return [pscustomobject]@{ Hash = $(if ($script:hashVerified) { $expectedHash } else { 'bad-hash' }) }
}
function Invoke-WebRequest { param([switch]$UseBasicParsing, $Uri, $OutFile); $script:downloads++ }
function Get-AuthenticodeSignature {
    param($LiteralPath)
    return [pscustomobject]@{ Status = 'Valid'; SignerCertificate = [pscustomobject]@{ Subject = 'CN=Python Software Foundation' } }
}
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$Wait, [switch]$PassThru)
    if ('InstallAllUsers=0' -notin $ArgumentList -or 'PrependPath=0' -notin $ArgumentList) { throw 'Installer scope was too broad.' }
    $script:installs++
    return [pscustomobject]@{ ExitCode = 0 }
}
function Test-Python { param($Executable); return $script:pythonAvailable }

# Fixed architecture in this isolated test process only, never changes system settings.
$env:PROCESSOR_ARCHITECTURE = 'AMD64'
$env:PROCESSOR_ARCHITEW6432 = ''
if (-not [Environment]::Is64BitOperatingSystem) { throw 'This verification expects 64-bit Windows.' }

$null = Install-UserPython
if ($script:downloads -ne 1 -or $script:installs -ne 1) { throw 'Missing installer was not downloaded and installed exactly once.' }
$script:cacheValid = $true
$null = Install-UserPython
if ($script:downloads -ne 1 -or $script:installs -ne 2) { throw 'A valid cached installer was downloaded again.' }

$script:hashVerified = $false
try { $null = Install-UserPython; throw 'Invalid installer should have been rejected.' }
catch { if ($_.Exception.Message -notlike '*verification failed*') { throw } }
if ($script:installs -ne 2) { throw 'An unverified installer ran.' }

Write-Host 'Bootstrap checks passed: missing-only download, cache reuse, per-user install, and bad-hash rejection.'
