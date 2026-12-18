#Requires -Version 5.1
<#
SimplySign Desktop session for the Windows release job (Release app workflow).

  simplysign.ps1 connect      install SimplySign Desktop, sign in, wait for the certificate
  simplysign.ps1 disconnect   end the session (run it with if: always())

The code-signing key is Certum's cloud certificate; it never leaves Certum.
While SimplySign Desktop is signed in, the certificate sits in CurrentUser\My
and signtool can use it by thumbprint. connect reads:

  CERTUM_EMAIL             SimplySign account e-mail
  CERTUM_OTPAUTH           the otpauth://totp/... line of the SimplySign QR code
  WINDOWS_CERT_THUMBPRINT  optional: the certificate's SHA-1 thumbprint. Empty
                           means the only Certum code-signing certificate there is.

and appends EGGIE_SIGN_THUMBPRINT to $GITHUB_ENV, which build.ps1 takes as
"sign this build". The e-mail and the otpauth line together can sign anything
in the certificate holder's name: they live only in the release environment's secrets.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('connect', 'disconnect')][string]$Action
)

$ErrorActionPreference = 'Stop'
# Windows PowerShell's Invoke-WebRequest redraws its progress bar per chunk,
# which can make a large download many times slower. The first signing run
# spent almost 5 minutes before SimplySign Desktop was installed; the timings
# logged below show which part it was.
$ProgressPreference = 'SilentlyContinue'
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path

# Pinned: a new SimplySign Desktop changes the login it is driven through.
# To move, update both lines; the hash of a download from Certum is checked
# before it runs, and so is its Authenticode signer.
$ssdVersion = '9.4.3.90'
$ssdSha256  = 'CE2B38EF0124A574BC08E5558726099CAAC79A7C58B8D3D712F629371FE1BCB7'
$ssdUrl     = "https://files.certum.eu/software/SimplySignDesktop/Windows/$ssdVersion/SimplySignDesktop-$ssdVersion-64-bit-en.msi"
$ssdExe     = Join-Path $env:ProgramFiles 'Certum\SimplySign Desktop\SimplySignDesktop.exe'

$venvPython = Join-Path $repo '.venv\Scripts\python.exe'
$totpScript = Join-Path $PSScriptRoot 'totp.py'
$codeSigningOid = '1.3.6.1.5.5.7.3.3'

function Install-SimplySign {
    if (Test-Path -LiteralPath $ssdExe) {
        # Not ours to replace: an install already there must be the pinned one.
        $vi = (Get-Item -LiteralPath $ssdExe).VersionInfo
        $installed = '{0}.{1}.{2}.{3}' -f $vi.FileMajorPart, $vi.FileMinorPart, $vi.FileBuildPart, $vi.FilePrivatePart
        if ($installed -ne $ssdVersion) {
            throw "SimplySign Desktop $installed is installed, not the pinned $ssdVersion. Uninstall it or move the pin."
        }
        return
    }
    $msi = Join-Path $env:RUNNER_TEMP "SimplySignDesktop-$ssdVersion.msi"
    if (-not $env:RUNNER_TEMP) { $msi = Join-Path ([IO.Path]::GetTempPath()) "SimplySignDesktop-$ssdVersion.msi" }
    for ($i = 1; ; $i++) {
        try {
            $t = [Diagnostics.Stopwatch]::StartNew()
            Invoke-WebRequest -Uri $ssdUrl -OutFile $msi -UseBasicParsing -TimeoutSec 180
            Write-Host ("Downloaded SimplySign Desktop in {0:n0} s." -f $t.Elapsed.TotalSeconds)
            break
        }
        catch {
            if ($i -ge 3) { throw }
            Write-Host "Download attempt $i failed: $($_.Exception.Message)"
            Start-Sleep -Seconds (5 * $i)
        }
    }
    $hash = (Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash
    if ($hash -ne $ssdSha256) {
        throw "SimplySign Desktop $ssdVersion from Certum has SHA-256 $hash, not the pinned $ssdSha256."
    }
    $sig = Get-AuthenticodeSignature -LiteralPath $msi
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Asseco|Certum') {
        throw "The SimplySign Desktop installer is not validly signed by Asseco/Certum ($($sig.Status))."
    }
    $t = [Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList @(
        '/i', "`"$msi`"", '/quiet', '/norestart', 'ALLUSERS=1', 'REBOOT=ReallySuppress')
    if ($p.ExitCode -notin 0, 3010) { throw "SimplySign Desktop did not install (msiexec exit $($p.ExitCode))." }
    if (-not (Test-Path -LiteralPath $ssdExe)) { throw "SimplySign Desktop is not at $ssdExe after installing." }
    Write-Host ("SimplySign Desktop $ssdVersion installed in {0:n0} s." -f $t.Elapsed.TotalSeconds)
}

function Set-UnattendedSettings {
    # Unattended: no login window when signtool reaches for the key (a dropped
    # session fails the job instead of hanging it), and the certificate leaves
    # CurrentUser\My when the session ends.
    $key = 'HKCU:\Software\Certum\SimplySign'
    New-Item -Path $key -Force | Out-Null
    $settings = [ordered]@{
        ShowLoginDialogOnStart = 0; ShowLoginDialogOnAppRequest = 0; Autostart = 0
        RememberLastUserName = 0; UnregisterCertificatesOnDisconnect = 1
    }
    foreach ($name in $settings.Keys) {
        New-ItemProperty -Path $key -Name $name -Value $settings[$name] -PropertyType DWord -Force | Out-Null
    }
}

function Stop-SimplySign {
    $running = @(Get-Process SimplySignDesktop -ErrorAction SilentlyContinue)
    if ($running) {
        $running | Stop-Process -Force -ErrorAction SilentlyContinue
        $running | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
    }
}

function Find-Certificate([string]$Thumbprint) {
    $now = Get-Date
    $found = @(Get-ChildItem Cert:\CurrentUser\My -ErrorAction SilentlyContinue | Where-Object {
        $_.HasPrivateKey -and $_.NotBefore -le $now -and $_.NotAfter -gt $now -and
        ($_.EnhancedKeyUsageList | Where-Object { $_.ObjectId -eq $codeSigningOid })
    })
    if ($Thumbprint) { return $found | Where-Object { $_.Thumbprint -eq $Thumbprint } | Select-Object -First 1 }
    $certum = @($found | Where-Object { $_.Issuer -match 'Certum' })
    if ($certum.Count -gt 1) {
        throw "Several Certum code-signing certificates are available; set WINDOWS_CERT_THUMBPRINT to one of: $($certum.Thumbprint -join ', ')"
    }
    $certum | Select-Object -First 1
}

function Connect-SimplySign {
    $email = "$env:CERTUM_EMAIL".Trim()
    if (-not $email -or -not "$env:CERTUM_OTPAUTH".Trim()) {
        # A release must never ship unsigned: no secrets is a failure, not a skip.
        throw 'CERTUM_EMAIL or CERTUM_OTPAUTH is empty. Set both in the release environment (docs/releasing.md).'
    }
    $thumbprint = ("$env:WINDOWS_CERT_THUMBPRINT" -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
    if ($thumbprint -and $thumbprint.Length -ne 40) { throw 'WINDOWS_CERT_THUMBPRINT must be 40 hex characters (SHA-1).' }
    if (-not (Test-Path -LiteralPath $venvPython)) { throw "No build venv at $venvPython." }

    Install-SimplySign
    Set-UnattendedSettings

    $cert = $null
    $last = -1
    for ($attempt = 1; $attempt -le 3 -and -not $cert; $attempt++) {
        # A fresh window each try: SimplySign refuses a second code from a
        # window whose code it already rejected.
        $out = & $venvPython $totpScript --after $last
        if ($LASTEXITCODE -ne 0) { throw 'Could not make a one-time code from CERTUM_OTPAUTH.' }
        $period, $code = "$out".Trim() -split ' ', 2
        Write-Host "::add-mask::$code"
        $last = [long]$period

        Write-Host "Signing in to SimplySign, attempt $attempt..."
        # A running instance would swallow the new /autologin and its code.
        Stop-SimplySign
        Start-Process -FilePath $ssdExe -ArgumentList @('/autologin', $email, $code) | Out-Null
        $deadline = (Get-Date).AddSeconds(45)
        do {
            Start-Sleep -Seconds 2
            $cert = Find-Certificate $thumbprint
        } while (-not $cert -and (Get-Date) -lt $deadline)
    }
    if (-not $cert) {
        throw 'SimplySign sign-in failed: no matching code-signing certificate appeared in CurrentUser\My. Check CERTUM_EMAIL, CERTUM_OTPAUTH and that the certificate is active.'
    }

    # The subject is the holder's name; the run log of a public repo is public,
    # and the thumbprint is all anyone needs to check the result.
    Write-Host "Signed in. Certificate $($cert.Thumbprint), valid to $($cert.NotAfter.ToString('yyyy-MM-dd'))."
    if ($cert.NotAfter -lt (Get-Date).AddDays(30)) {
        Write-Host "::warning::The code-signing certificate expires on $($cert.NotAfter.ToString('yyyy-MM-dd')). Renew it at Certum."
    }
    if (-not $thumbprint) {
        Write-Host "::notice::Pin the certificate: set WINDOWS_CERT_THUMBPRINT=$($cert.Thumbprint) in the release environment."
    }
    if ($env:GITHUB_ENV) {
        "EGGIE_SIGN_THUMBPRINT=$($cert.Thumbprint)" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
    }
}

function Disconnect-SimplySign {
    if (-not (Test-Path -LiteralPath $ssdExe)) { Write-Host 'SimplySign Desktop is not installed.'; return }
    $p = Start-Process -FilePath $ssdExe -ArgumentList '/close' -PassThru -ErrorAction SilentlyContinue
    if ($p) { [void]$p.WaitForExit(15000) }
    Start-Sleep -Seconds 3
    Stop-SimplySign
    Write-Host 'SimplySign session closed.'
}

switch ($Action) {
    'connect'    { Connect-SimplySign }
    'disconnect' { Disconnect-SimplySign }
}
