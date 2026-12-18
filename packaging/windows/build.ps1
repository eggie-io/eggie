#Requires -Version 5.1
[CmdletBinding()]
param([string]$InnoSetup)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path

# PowerShell's call operator rejects bare relative paths: `& .venv\...` is
# parsed as a module name, not a program. Every invocation below is absolute.
$venvPython = Join-Path $repo '.venv\Scripts\python.exe'
$cliExe     = Join-Path $repo 'dist\Eggie\eggie.exe'
$appExe     = Join-Path $repo 'dist\Eggie\eggie-app.exe'
$specFile   = Join-Path $repo 'packaging\windows\eggie.spec'
$issFile    = Join-Path $repo 'packaging\windows\installer.iss'
$webview2   = Join-Path $repo 'packaging\windows\MicrosoftEdgeWebView2Setup.exe'
$webview2Url = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703'

# Signing is opt-in per build, as on macOS. EGGIE_SIGN_THUMBPRINT names a
# code-signing certificate in CurrentUser\My: in the release job,
# simplysign.ps1 connect signs in to Certum's cloud and sets it. Unset, the
# build is unsigned, which is fine for a local build and refused by the
# release job's verify step.
$signThumbprint = "$env:EGGIE_SIGN_THUMBPRINT".Trim()
$timestampUrl   = 'http://time.certum.pl'

function Resolve-Iscc {
    # Inno's install location moves between versions and install modes: 6.3+
    # ships a 64-bit build under Program Files, and winget may install per-user.
    # The registry key it writes is the only stable answer; paths are fallbacks.
    foreach ($hive in 'HKLM:', 'HKCU:') {
        foreach ($view in 'SOFTWARE', 'SOFTWARE\WOW6432Node') {
            $key = "$hive\$view\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
            $loc = (Get-ItemProperty -Path $key -Name InstallLocation -ErrorAction SilentlyContinue).InstallLocation
            if ($loc) {
                $candidate = Join-Path $loc 'ISCC.exe'
                if (Test-Path $candidate) { return $candidate }
            }
        }
    }
    $paths = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    )
    foreach ($p in $paths) { if ($p -and (Test-Path $p)) { return $p } }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Resolve-SignTool {
    # The Windows SDK ships one signtool per SDK version; any recent one will do.
    $found = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\signtool.exe" -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw 'signtool.exe not found. Install the Windows SDK (Signing Tools for Desktop Apps).'
}

function Invoke-Sign([string]$SignTool, [string[]]$Files) {
    foreach ($f in $Files) {
        # The timestamp server is the flaky part; a timestamp keeps the
        # signature valid after the certificate expires, so never skip it.
        for ($i = 1; ; $i++) {
            & $SignTool sign /sha1 $signThumbprint /fd sha256 /tr $timestampUrl /td sha256 /d Eggie $f
            if ($LASTEXITCODE -eq 0) { break }
            if ($i -ge 3) { throw "signtool could not sign $f." }
            Start-Sleep -Seconds (10 * $i)
        }
        & $SignTool verify /pa $f
        if ($LASTEXITCODE -ne 0) { throw "The signature on $f does not verify." }
    }
}

Push-Location $repo
try {
    if (-not (Test-Path $venvPython)) {
        throw "No virtualenv at $venvPython. Run: py -3.12 -m venv .venv"
    }
    # Under 'Stop', PowerShell 5.1 would throw on the ImportError traceback before the hint below.
    & { $ErrorActionPreference = 'Continue'; & $venvPython -c "import PyInstaller" 2>$null }
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller missing. Run: .\.venv\Scripts\python.exe -m pip install -e `".[dev]`""
    }

    # eggie.spec names this as a hidden import by string. If the name is
    # wrong, PyInstaller silently omits it -- the build still succeeds, and
    # the only symptom is a user's double-click reporting "install the Edge
    # WebView2 runtime", which is the wrong diagnosis for a packaging bug.
    # Failing here, on the machine that actually has pywebview installed,
    # turns that into a build-time error instead.
    & $venvPython -c "import webview.platforms.edgechromium"
    if ($LASTEXITCODE -ne 0) {
        throw "pywebview's EdgeChromium backend did not import; the hidden import in eggie.spec is wrong."
    }

    $version = (Select-String -Path (Join-Path $repo 'pyproject.toml') `
        -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
    Write-Host "==> Building Eggie $version"
    # eggie.spec stamps it into both executables' version resource.
    $env:EGGIE_VERSION = $version

    & $venvPython -m PyInstaller --noconfirm --clean $specFile
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

    # Only eggie.exe is smoke-tested: eggie-app.exe is the same code frozen for
    # the GUI subsystem, which PowerShell neither waits on nor reads output from.
    if (-not (Test-Path $appExe)) { throw "eggie-app.exe was not built." }

    & $cliExe version
    if ($LASTEXITCODE -ne 0) { throw "Smoke test failed: eggie.exe version." }
    # version never touches disk, so it can pass on a bundle that's missing a
    # datas entry or a hiddenimport; selfcheck resolves each bundled asset the
    # way the real code does, and also imports the four desktop modules the
    # spec's hiddenimports name, and catches either class of failure before
    # it reaches a user.
    & $cliExe selfcheck
    if ($LASTEXITCODE -ne 0) { throw "Smoke test failed: eggie.exe selfcheck reported a missing bundled asset or desktop-window module." }

    # The two executables are what the user runs and what the Start menu,
    # eggie:// and the terminal launch; the installer and uninstaller are
    # signed by ISCC below. Python's own DLLs come signed already.
    $signTool = $null
    if ($signThumbprint) {
        $signTool = Resolve-SignTool
        Write-Host "==> Signing with certificate $signThumbprint ($signTool)"
        Invoke-Sign $signTool @($cliExe, $appExe)
    } else {
        Write-Host "==> EGGIE_SIGN_THUMBPRINT is not set: building unsigned"
    }

    # Evergreen bootstrapper (~1.5MB), not the runtime itself: it detects
    # what's already on the machine and fetches only what's missing when the
    # installer runs it. Downloaded fresh each build rather than vendored so
    # the installer always ships Microsoft's current bootstrapper.
    Write-Host "==> Downloading Microsoft Edge WebView2 bootstrapper"
    Invoke-WebRequest -Uri $webview2Url -OutFile $webview2
    if (-not (Test-Path $webview2)) { throw "WebView2 bootstrapper download failed." }

    if (-not $InnoSetup) { $InnoSetup = Resolve-Iscc }
    if (-not $InnoSetup -or -not (Test-Path $InnoSetup)) {
        throw ("ISCC.exe not found. Install Inno Setup 6 " +
               "(winget install -e --id JRSoftware.InnoSetup), or pass its path " +
               "with -InnoSetup. Searched the Inno Setup 6_is1 registry key under " +
               "HKLM and HKCU, Program Files, Program Files (x86), " +
               "%LOCALAPPDATA%\Programs, and PATH.")
    }
    Write-Host "==> ISCC: $InnoSetup"
    $isccArgs = @()
    if ($signTool) {
        # installer.iss's SignTool=eggie: ISCC signs the setup and the
        # uninstaller it embeds. $q is a quote and $f the file, in ISCC's
        # syntax; the backticks keep PowerShell from expanding them.
        $isccArgs += '/DSIGN'
        $isccArgs += "/Seggie=`$q$signTool`$q sign /sha1 $signThumbprint /fd sha256 /tr $timestampUrl /td sha256 /d Eggie `$f"
    }
    & $InnoSetup @isccArgs $issFile
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }

    $setupExe = Join-Path $repo "dist\EggieSetup-$version.exe"
    if ($signTool) {
        & $signTool verify /pa $setupExe
        if ($LASTEXITCODE -ne 0) { throw "The installer's signature does not verify." }
    }

    Write-Host "==> dist\EggieSetup-$version.exe" -ForegroundColor Green
} finally { Pop-Location }
