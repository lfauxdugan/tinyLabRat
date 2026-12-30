# Dependency-free Windows upgrade. Never merge two databases or move a running installation.
param(
    [string]$TargetRoot = '',
    [string]$DataParent = $env:LOCALAPPDATA
)

function Set-TinyLabRatJson([string]$Path, $Value) {
    $temporary = Join-Path ([IO.Path]::GetDirectoryName($Path)) ('.upgrade-' + [guid]::NewGuid().ToString('N') + '.json')
    [IO.File]::WriteAllText($temporary, ($Value | ConvertTo-Json -Depth 30), [Text.UTF8Encoding]::new($false))
    # Same-directory atomic replacement preserves the existing file ACL; no credential backup is created.
    [IO.File]::Replace($temporary, $Path, [NullString]::Value)
}

function Update-TinyLabRatSettings([string]$Destination, [string]$LegacyRoot) {
    $settings = Join-Path $Destination 'settings.json'
    if (Test-Path -LiteralPath $settings -PathType Leaf) {
        $value = Get-Content -LiteralPath $settings -Raw | ConvertFrom-Json
        $changed = $false
        if ($value.product_name -eq 'SlackAssist') { $value.product_name = 'tinyLabRat'; $changed = $true }
        if ($value.slash_command -eq '/slackassist') { $value.slash_command = '/tinylabrat'; $changed = $true }
        if ($changed) { Set-TinyLabRatJson $settings $value }
    }
    $runtime = Join-Path $Destination 'runtime.json'
    if ($LegacyRoot -and (Test-Path -LiteralPath $runtime -PathType Leaf)) {
        $value = Get-Content -LiteralPath $runtime -Raw | ConvertFrom-Json
        $prefix = $LegacyRoot.TrimEnd('\') + '\'
        if ($value.python -and $value.python.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            $value.python = Join-Path $Destination $value.python.Substring($prefix.Length)
            Set-TinyLabRatJson $runtime $value
        }
    }
}

function Upgrade-TinyLabRatState([string]$TargetRoot, [string]$DataParent = $env:LOCALAPPDATA) {
    $destination = [IO.Path]::GetFullPath($TargetRoot).TrimEnd('\')
    $parent = [IO.Path]::GetFullPath($DataParent).TrimEnd('\')
    $leaf = [IO.Path]::GetFileName($destination)
    # Custom folders remain custom. Only migrate the named app/profile folders under the declared parent.
    if (-not ([IO.Path]::GetDirectoryName($destination).Equals($parent, [StringComparison]::OrdinalIgnoreCase))) { return $destination }
    if ($leaf -cmatch '^SlackAssist(?<suffix>.*)$') { $suffix = $Matches.suffix }
    elseif ($leaf -cmatch '^tinyLabRat(?<suffix>.*)$') { $suffix = $Matches.suffix }
    else { return $destination }
    if ($suffix -and -not $suffix.StartsWith('-')) { return $destination }
    $destination = [IO.Path]::GetFullPath((Join-Path $parent ('tinyLabRat' + $suffix)))
    $legacy = [IO.Path]::GetFullPath((Join-Path $parent ('SlackAssist' + $suffix)))
    # Verify both final absolute move targets stay immediately inside the explicitly named data parent.
    foreach ($target in @($destination, $legacy)) {
        if (-not ([IO.Path]::GetDirectoryName($target).Equals($parent, [StringComparison]::OrdinalIgnoreCase))) {
            throw 'Unexpected data upgrade path. No files were moved.'
        }
    }
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) { return $destination }
    $guardPath = Join-Path $parent ('.' + [IO.Path]::GetFileName($destination) + '-upgrade.lock')
    try { $guard = [IO.File]::Open($guardPath, 'OpenOrCreate', 'ReadWrite', 'None') }
    catch { throw 'Another tinyLabRat upgrade is running. Try again when it finishes.' }
    try {
        if (Test-Path -LiteralPath $destination) {
            $item = Get-Item -LiteralPath $destination -Force
            if ($item.LinkType -in @('Junction', 'SymbolicLink')) { throw 'The new data folder is a link. No data was changed.' }
        }
        if (Test-Path -LiteralPath $legacy) {
            $old = Get-Item -LiteralPath $legacy -Force
            if ($old.LinkType -in @('Junction', 'SymbolicLink')) {
                $linked = @($old.Target)[0]
                if (-not $linked -or -not ([IO.Path]::GetFullPath($linked).Equals($destination, [StringComparison]::OrdinalIgnoreCase))) {
                    throw 'The legacy folder points somewhere unexpected. No data was changed.'
                }
                Update-TinyLabRatSettings $destination $legacy
                return $destination
            }
            if (Test-Path -LiteralPath $destination) {
                throw 'Both SlackAssist and tinyLabRat data folders exist. They were not merged or overwritten. Resolve the separate installations first.'
            }
            $recognized = @('settings.json', 'runtime.json', 'tasks.db', 'python') | Where-Object { Test-Path -LiteralPath (Join-Path $legacy $_) }
            if (-not $recognized) { throw 'The legacy folder is not a recognized installation. No data was moved.' }
            $running = Join-Path $legacy 'running.lock'
            if (Test-Path -LiteralPath $running) {
                try { $probe = [IO.File]::Open($running, 'Open', 'ReadWrite', 'None'); $probe.Dispose() }
                catch { throw 'Stop the running bot with Ctrl+C before upgrading to tinyLabRat. No data was moved.' }
            }
            Write-Host 'Moving the stopped installation to tinyLabRat, including saved tasks, keys and installed runtime...'
            [IO.Directory]::Move($legacy, $destination)
            try {
                # A legacy junction keeps Python registry/venv references valid without reinstalling anything.
                New-Item -ItemType Junction -Path $legacy -Target $destination -ErrorAction Stop | Out-Null
            } catch {
                # Providers may leave an empty/partial link after a failed creation. Remove only that
                # newly-created link object (or an empty placeholder), never recurse into its target.
                if (Test-Path -LiteralPath $legacy) {
                    $failed = Get-Item -LiteralPath $legacy -Force
                    if (($failed.LinkType -in @('Junction', 'SymbolicLink')) -or -not @(Get-ChildItem -LiteralPath $legacy -Force).Count) {
                        [IO.Directory]::Delete($legacy)
                    }
                }
                if (-not (Test-Path -LiteralPath $legacy)) { [IO.Directory]::Move($destination, $legacy) }
                throw 'Could not create the compatibility link. Upgrade stopped; existing data was preserved.'
            }
            Update-TinyLabRatSettings $destination $legacy
            Write-Host 'Saved data is now in tinyLabRat. Existing Python paths remain available through a legacy link.'
        } else {
            Update-TinyLabRatSettings $destination $legacy
        }
        return $destination
    } finally { $guard.Dispose() }
}

if ($MyInvocation.InvocationName -ne '.') {
    $ErrorActionPreference = 'Stop'
    try { Upgrade-TinyLabRatState -TargetRoot $TargetRoot -DataParent $DataParent | Out-Null }
    catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
}
