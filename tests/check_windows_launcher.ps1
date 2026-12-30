# Exercise first-run setup and separate-profile routing without launching Python or Slack.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\Launch-tinyLabRat.ps1')
$script:invocations = [System.Collections.Generic.List[object]]::new()
$script:configured = $false
$script:incomplete = $false
$script:protected = $false
$StateRoot = Join-Path (Split-Path -Parent $PSScriptRoot) 'tmp\Lab Profile'
$Mode = 'run'

function Find-Python { return 'fake-python' }
function Test-Python { param($Executable); return $true }
function New-Item { param($ItemType, $Path, [switch]$Force) }
function Test-Path {
    param($LiteralPath, $PathType)
    if ($LiteralPath.EndsWith('settings.json')) { return $script:configured }
    return $true
}
function Get-Content {
    param($LiteralPath, [switch]$Raw)
    if ($LiteralPath.EndsWith('settings.json')) {
        if ($script:incomplete) { return '{"app_token":""}' }
        if ($script:protected) { return '{"format":"tinylabrat-protected-v1","configured":true}' }
        return '{"app_token":"xapp-test"}'
    }
    return '{"python":"fake-python"}'
}
function fake-python {
    $script:invocations.Add(@($args))
    $global:LASTEXITCODE = 0
}

Invoke-Launcher
$invocation = $script:invocations[-1]
if ($invocation.Count -ne 4 -or $invocation[1] -ne 'tinylabrat.setup_wizard' -or $invocation[2] -ne '--data-dir' -or $invocation[3] -ne $StateRoot) {
    throw 'First use did not open setup with the selected local profile.'
}
$script:configured = $true
Invoke-Launcher
$invocation = $script:invocations[-1]
if ($invocation.Count -ne 5 -or $invocation[1] -ne 'tinylabrat.local' -or $invocation[2] -ne 'run' -or $invocation[4] -ne $StateRoot) {
    throw 'Existing connection did not start with the selected local profile.'
}
$script:protected = $true
Invoke-Launcher
if ($script:invocations[-1][1] -ne 'tinylabrat.local' -or $script:invocations[-1][2] -ne 'run') {
    throw 'Protected profile was not recognized by the launcher.'
}
$Mode = 'secure'
Invoke-Launcher
if ($script:invocations[-1][1] -ne 'tinylabrat.local' -or $script:invocations[-1][2] -ne 'secure') {
    throw 'Encrypted storage upgrade was not routed to the offline action.'
}
$script:protected = $false
$Mode = 'setup'
Invoke-Launcher
if ($script:invocations[-1][1] -ne 'tinylabrat.setup_wizard') { throw 'Explicit setup was skipped.' }
$Mode = 'run'
$script:incomplete = $true
Invoke-Launcher
if ($script:invocations[-1][1] -ne 'tinylabrat.setup_wizard') { throw 'Interrupted setup was treated as a saved connection.' }
foreach ($invocation in $script:invocations) {
    if ('--install' -in $invocation) { throw 'Already-satisfied packages triggered installation.' }
}
Write-Host 'Launcher checks passed: first-use setup, saved connection, isolated profile arguments, and no package reinstall.'
