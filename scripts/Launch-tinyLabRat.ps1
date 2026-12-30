param(
    [ValidateSet('setup', 'run', 'check', 'secure')][string]$Mode = 'setup',
    [string]$StateRoot = (Join-Path $env:LOCALAPPDATA 'tinyLabRat'),
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'Migrate-tinyLabRat.ps1')

function Test-Python([string]$Executable) {
    if (-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) { return $false }
    try {
        & $Executable -c 'import sys, tkinter, venv, ensurepip; assert (3,11) <= sys.version_info[:2] < (3,15)' 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Test-PrivateRuntime([string]$Executable) {
    if (-not (Test-Python $Executable)) { return $false }
    # A release must not silently import packages from another installation.
    & $Executable -c 'import sys, pathlib; cfg = pathlib.Path(sys.prefix, "pyvenv.cfg").read_text(encoding="utf-8"); assert sys.prefix != sys.base_prefix and any(line.strip().lower().replace(" ", "") == "include-system-site-packages=false" for line in cfg.splitlines())' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Find-Python {
    # Never try a shared/synced project .venv. It may reference Python on a different computer.
    $candidates = [System.Collections.Generic.List[string]]::new()
    $savedRuntime = Join-Path $StateRoot 'runtime.json'
    if (Test-Path -LiteralPath $savedRuntime) {
        try { $candidates.Add((Get-Content -LiteralPath $savedRuntime -Raw | ConvertFrom-Json).python) } catch {}
    }
    $candidates.Add((Join-Path $StateRoot 'python\python.exe'))
    foreach ($name in @('python.exe', 'python3.exe')) {
        foreach ($found in @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            # Exclude Store aliases, which can open a store window instead of executing Python.
            if ($found.Source -notlike '*\Microsoft\WindowsApps\*') { $candidates.Add($found.Source) }
        }
    }
    foreach ($registryRoot in @('HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore',
                                'HKLM:\Software\WOW6432Node\Python\PythonCore')) {
        foreach ($versionKey in @(Get-ChildItem -LiteralPath $registryRoot -ErrorAction SilentlyContinue)) {
            $install = Get-Item -LiteralPath (Join-Path $versionKey.PSPath 'InstallPath') -ErrorAction SilentlyContinue
            if ($install) {
                $exe = $install.GetValue('ExecutablePath')
                if ($exe) { $candidates.Add($exe) }
                $folder = $install.GetValue('')
                if ($folder) { $candidates.Add((Join-Path $folder 'python.exe')) }
            }
        }
    }
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @('-3.14', '-3.13', '-3.12', '-3.11')) {
            try {
                $path = & $launcher.Source $version -c 'import sys; print(sys.executable)' 2>$null
                if ($LASTEXITCODE -eq 0 -and $path) { $candidates.Add([string]$path) }
            } catch {}
        }
    }
    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if ($candidate -like "$projectRoot\.venv\*") { continue }
        if (Test-Python $candidate) { return $candidate }
    }
    return $null
}

function Install-UserPython {
    # Fixed release + verified hashes from python.org's release page. No admin install or PATH changes.
    $release = '3.14.11'
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64' -or $env:PROCESSOR_ARCHITEW6432 -eq 'ARM64') {
        $suffix = '-arm64'; $expected = '8cdefcf24ce2315a4c36d39a635fa89662d361abcf8a4f9409b45643d5e2742e'
    } elseif ([Environment]::Is64BitOperatingSystem) {
        $suffix = '-amd64'; $expected = '6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae'
    } else {
        $suffix = ''; $expected = 'b25337568e107d111c8129b66fb1fb2f264e45149dc4979da00c3212eb670577'
    }
    $installerDirectory = Join-Path $StateRoot 'installers'
    New-Item -ItemType Directory -Path $installerDirectory -Force | Out-Null
    $installer = Join-Path $installerDirectory "python-$release$suffix.exe"
    $cached = (Test-Path -LiteralPath $installer) -and ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -eq $expected)
    if (-not $cached) {
        Write-Host 'Compatible Python with its setup-window support was not found.'
        Write-Host "Downloading Python $release from python.org for your Windows account only..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "https://www.python.org/ftp/python/$release/python-$release$suffix.exe" -OutFile $installer
    } else { Write-Host 'Using the previously downloaded, verified Python installer.' }
    if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ne $expected) {
        throw 'Python download verification failed. The installer was not run. Try setup again.'
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike '*Python Software Foundation*') {
        throw 'Python publisher verification failed. The installer was not run.'
    }
    $target = Join-Path $StateRoot 'python'
    Write-Host 'Installing Python locally. Existing Python installations and system PATH will not be changed.'
    $installerProcess = Start-Process -FilePath $installer -ArgumentList @('/quiet', 'InstallAllUsers=0',
        "TargetDir=`"$target`"", 'Include_pip=1', 'Include_tcltk=1', 'Include_test=0',
        'Include_launcher=0', 'PrependPath=0', 'Shortcuts=0') -WindowStyle Hidden -Wait -PassThru
    if ($installerProcess.ExitCode -notin @(0, 3010)) { throw "Python installation failed with code $($installerProcess.ExitCode)." }
    $python = Join-Path $target 'python.exe'
    if (-not (Test-Python $python)) { throw 'Python installation did not complete. Windows policy may require IT assistance.' }
    return $python
}

function Invoke-Launcher {
    Write-Host 'Checking this computer for Python and tinyLabRat dependencies...'
    if (-not $CheckOnly) { $StateRoot = Upgrade-TinyLabRatState -TargetRoot $StateRoot }
    $python = Find-Python
    if ($CheckOnly) {
        if ($python) { Write-Host "Compatible Python found: $python" }
        else { Write-Host 'No compatible Python found. Setup would download the verified per-user Python installer.' }
        return
    }
    if (-not $python) { $python = Install-UserPython }
    Write-Host "Using compatible Python: $python"
    New-Item -ItemType Directory -Path $StateRoot -Force | Out-Null
    $runtimeRecord = Join-Path $StateRoot 'runtime.json'
    $runtimePython = $null
    if (Test-Path -LiteralPath $runtimeRecord) {
        try { $runtimePython = (Get-Content -LiteralPath $runtimeRecord -Raw | ConvertFrom-Json).python } catch {}
    }
    if (-not (Test-PrivateRuntime $runtimePython)) {
        $runtimeDirectory = Join-Path $StateRoot ('runtime-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        Write-Host 'Creating a private per-user environment; existing profile data is not overwritten.'
        & $python -m venv $runtimeDirectory
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment.' }
        $runtimePython = Join-Path $runtimeDirectory 'Scripts\python.exe'
        @{ python = $runtimePython } | ConvertTo-Json | Set-Content -LiteralPath $runtimeRecord -Encoding UTF8
    }
    Push-Location -LiteralPath $projectRoot
    try {
        $dependencyCheck = Join-Path $PSScriptRoot 'dependency_setup.py'
        & $runtimePython $dependencyCheck
        if ($LASTEXITCODE -ne 0) {
            & $runtimePython $dependencyCheck --install
            if ($LASTEXITCODE -ne 0) { throw 'A required package could not be installed. Check internet access and the error above, then rerun setup.' }
            & $runtimePython $dependencyCheck
            if ($LASTEXITCODE -ne 0) { throw 'Package verification did not pass. The bot was not started.' }
        }
        # Check imports before opening the setup window or connecting to Slack.
        & $runtimePython -c 'import tkinter, tinylabrat.setup_wizard, tinylabrat.local'
        if ($LASTEXITCODE -ne 0) { throw 'The local runtime could not load. See the error above.' }
        if ($Mode -eq 'check') { Write-Host 'Runtime is ready. No Slack connection was opened.'; return }
        if ($Mode -eq 'secure') {
            & $runtimePython -m tinylabrat.local secure --data-dir $StateRoot
            if ($LASTEXITCODE -ne 0) { throw 'Storage encryption did not complete. The bot was not started.' }
            Write-Host 'Storage upgrade completed. No Slack connection was opened.'
            return
        }
        $hasConnection = $false
        $settingsPath = Join-Path $StateRoot 'settings.json'
        if (Test-Path -LiteralPath $settingsPath) {
            try {
                $savedConnection = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
                $hasConnection = (($savedConnection.format -eq 'tinylabrat-protected-v1' -and $savedConnection.configured -eq $true) -or $savedConnection.app_token -like 'xapp-*') -and (Test-Path -LiteralPath (Join-Path $StateRoot 'tasks.db'))
            } catch { }
        }
        if ($Mode -eq 'setup' -or -not $hasConnection) {
            & $runtimePython -m tinylabrat.setup_wizard --data-dir $StateRoot
        }
        else { & $runtimePython -m tinylabrat.local run --data-dir $StateRoot }
        if ($LASTEXITCODE -ne 0) { throw 'tinyLabRat stopped with an error. See the message above.' }
    } finally { Pop-Location }
}

if ($MyInvocation.InvocationName -ne '.') {
    try { Invoke-Launcher }
    catch { Write-Host "`ntinyLabRat setup could not finish: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }
}
