# Compatibility entry point: preserve old shortcuts and local data paths.
param(
    [ValidateSet('setup', 'run', 'check')][string]$Mode = 'setup',
    [string]$StateRoot = (Join-Path $env:LOCALAPPDATA 'tinyLabRat'),
    [switch]$CheckOnly
)

if ($MyInvocation.InvocationName -eq '.') {
    . (Join-Path $PSScriptRoot '..\scripts\Launch-tinyLabRat.ps1') @PSBoundParameters
} else {
    & (Join-Path $PSScriptRoot '..\scripts\Launch-tinyLabRat.ps1') @PSBoundParameters
    exit $LASTEXITCODE
}
