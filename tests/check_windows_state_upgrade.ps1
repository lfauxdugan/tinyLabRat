# Real filesystem upgrade tests, using fictional data only inside the project's ignored tmp directory.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\Migrate-tinyLabRat.ps1')
$testWorkspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\tmp'))
$testRoot = Join-Path $testWorkspace ('state-upgrade-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot -Force | Out-Null

function Assert-Upgrade($Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function New-UpgradeFixture([string]$Case, [string]$Suffix = '') {
    $parent = Join-Path $testRoot $Case
    $old = Join-Path $parent ('SlackAssist' + $Suffix)
    $new = Join-Path $parent ('tinyLabRat' + $Suffix)
    New-Item -ItemType Directory -Path (Join-Path $old 'runtime-a\Scripts') -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $old 'settings.json'), '{"product_name":"SlackAssist","slash_command":"/slackassist","app_token":"xapp-fixture","token_encryption_key":"keep-original-key","extra":"keep-extra-field"}')
    [IO.File]::WriteAllText((Join-Path $old 'tasks.db'), 'fictional task/database bytes')
    [IO.File]::WriteAllText((Join-Path $old 'tasks.db.before-hub-backup'), 'fictional backup bytes')
    [IO.File]::WriteAllText((Join-Path $old 'runtime-a\Scripts\python.exe'), 'fictional runtime; never executed')
    @{python=(Join-Path $old 'runtime-a\Scripts\python.exe')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $old 'runtime.json')
    [IO.File]::WriteAllText((Join-Path $old 'running.lock'), '0')
    return @{Parent=$parent; Old=$old; New=$new}
}

$fixture = New-UpgradeFixture 'normal'
$beforeHash = (Get-FileHash -LiteralPath (Join-Path $fixture.Old 'tasks.db') -Algorithm SHA256).Hash
$result = Upgrade-TinyLabRatState -TargetRoot $fixture.New -DataParent $fixture.Parent
Assert-Upgrade ($result -eq $fixture.New) 'Upgrade did not return the canonical directory.'
Assert-Upgrade (((Get-Item -LiteralPath $fixture.Old).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) 'Legacy path was not replaced by a junction.'
Assert-Upgrade ((Get-FileHash -LiteralPath (Join-Path $fixture.New 'tasks.db') -Algorithm SHA256).Hash -eq $beforeHash) 'Task database bytes changed.'
$settings = Get-Content -LiteralPath (Join-Path $fixture.New 'settings.json') -Raw | ConvertFrom-Json
Assert-Upgrade ($settings.product_name -eq 'tinyLabRat' -and $settings.slash_command -eq '/tinylabrat') 'Saved identity was not upgraded.'
Assert-Upgrade ($settings.app_token -eq 'xapp-fixture' -and $settings.token_encryption_key -eq 'keep-original-key' -and $settings.extra -eq 'keep-extra-field') 'Saved connection fields changed.'
$runtime = Get-Content -LiteralPath (Join-Path $fixture.New 'runtime.json') -Raw | ConvertFrom-Json
Assert-Upgrade ($runtime.python -eq (Join-Path $fixture.New 'runtime-a\Scripts\python.exe')) 'Runtime record was not rebased.'
Assert-Upgrade (Test-Path -LiteralPath (Join-Path $fixture.Old 'runtime-a\Scripts\python.exe')) 'Existing runtime paths stopped resolving.'
Assert-Upgrade (Test-Path -LiteralPath (Join-Path $fixture.New 'tasks.db.before-hub-backup')) 'Database backup was lost.'
$null = Upgrade-TinyLabRatState -TargetRoot $fixture.Old -DataParent $fixture.Parent
$null = Upgrade-TinyLabRatState -TargetRoot $fixture.New -DataParent $fixture.Parent

$busy = New-UpgradeFixture 'busy'
$handle = [IO.File]::Open((Join-Path $busy.Old 'running.lock'), 'Open', 'ReadWrite', 'None')
try {
    try { $null = Upgrade-TinyLabRatState -TargetRoot $busy.New -DataParent $busy.Parent; throw 'Running bot should have blocked migration.' }
    catch { if ($_.Exception.Message -notlike '*Stop the running bot*') { throw } }
    Assert-Upgrade (-not (Test-Path -LiteralPath $busy.New)) 'Busy installation was moved.'
} finally { $handle.Dispose() }

$conflict = New-UpgradeFixture 'conflict'
New-Item -ItemType Directory -Path $conflict.New | Out-Null
[IO.File]::WriteAllText((Join-Path $conflict.New 'tasks.db'), 'different fictional database')
try { $null = Upgrade-TinyLabRatState -TargetRoot $conflict.New -DataParent $conflict.Parent; throw 'Conflicting installations should not merge.' }
catch { if ($_.Exception.Message -notlike '*not merged or overwritten*') { throw } }
Assert-Upgrade ([IO.File]::ReadAllText((Join-Path $conflict.New 'tasks.db')) -eq 'different fictional database') 'Target database was overwritten.'
Assert-Upgrade ([IO.File]::ReadAllText((Join-Path $conflict.Old 'tasks.db')) -eq 'fictional task/database bytes') 'Source database was overwritten.'

$profile = New-UpgradeFixture 'profile' '-Lab'
$null = Upgrade-TinyLabRatState -TargetRoot $profile.New -DataParent $profile.Parent
Assert-Upgrade (Test-Path -LiteralPath (Join-Path $profile.New 'tasks.db')) 'Lab profile was not migrated independently.'
$outside = Join-Path $testRoot 'custom\tinyLabRat'
Assert-Upgrade ((Upgrade-TinyLabRatState -TargetRoot $outside -DataParent $fixture.Parent) -eq $outside) 'Custom paths were unexpectedly moved.'

$rollback = New-UpgradeFixture 'rollback'
function New-Item {
    [CmdletBinding()]
    param([string]$ItemType, [string]$Path, [string]$Target, [switch]$Force)
    if ($ItemType -eq 'Junction') {
        [IO.Directory]::CreateDirectory($Path) | Out-Null
        throw 'Simulated link creation failure after an empty placeholder was created.'
    }
    Microsoft.PowerShell.Management\New-Item @PSBoundParameters
}
try { $null = Upgrade-TinyLabRatState -TargetRoot $rollback.New -DataParent $rollback.Parent; throw 'Link failure should have stopped upgrade.' }
catch { if ($_.Exception.Message -notlike '*existing data was preserved*') { throw } }
Assert-Upgrade (Test-Path -LiteralPath (Join-Path $rollback.Old 'tasks.db')) 'Failed link creation did not restore the legacy folder.'
Assert-Upgrade (-not (Test-Path -LiteralPath $rollback.New)) 'Failed upgrade left a second state folder.'
Assert-Upgrade ((Get-FileHash -LiteralPath (Join-Path $rollback.Old 'tasks.db') -Algorithm SHA256).Hash -eq $beforeHash) 'Rollback changed database bytes.'

# Remove only the two known junction objects, never their targets or any recursive path.
foreach ($link in @($fixture.Old, $profile.Old)) {
    Assert-Upgrade ($link.StartsWith($testRoot + '\', [StringComparison]::OrdinalIgnoreCase)) 'Unexpected test junction path.'
    Assert-Upgrade (((Get-Item -LiteralPath $link).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) 'Expected a test junction.'
    [IO.Directory]::Delete($link)
}
# A failed earlier test run may have left its own fixture redirect. Remove only these exact test links.
foreach ($run in @(Get-ChildItem -LiteralPath $testWorkspace -Directory -Filter 'state-upgrade-*')) {
    if ($run.Name -notmatch '^state-upgrade-[a-f0-9]{32}$') { continue }
    foreach ($case in @(@('normal', ''), @('profile', '-Lab'))) {
        $caseRoot = Join-Path $run.FullName $case[0]
        $link = Join-Path $caseRoot ('SlackAssist' + $case[1])
        $expectedTarget = Join-Path $caseRoot ('tinyLabRat' + $case[1])
        if (-not (Test-Path -LiteralPath $link)) { continue }
        $item = Get-Item -LiteralPath $link -Force
        if ($item.LinkType -notin @('Junction', 'SymbolicLink')) { continue }
        Assert-Upgrade ($link.StartsWith($testWorkspace + '\', [StringComparison]::OrdinalIgnoreCase)) 'Unexpected fixture link path.'
        Assert-Upgrade (([IO.Path]::GetFullPath(@($item.Target)[0])) -eq $expectedTarget) 'Unexpected fixture link target.'
        [IO.Directory]::Delete($link)
    }
}
Write-Host 'State upgrade checks passed: database/key/runtime preservation, atomic settings, legacy redirects, repeat runs, rollback, busy/conflict refusal, and separate Lab profiles.'
