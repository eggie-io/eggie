<#
.SYNOPSIS
  Installs the Eggie desktop app on Windows without a browser download.
  Served as https://eggie.io/install.ps1 and written to be run by a coding
  agent for its user (see agent-ready.md):

    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://eggie.io/install.ps1 | iex"

  It downloads the newest released installer from GitHub, checks it against
  the release's SHA256SUMS, installs it for the current user with no wizard
  and no admin prompt, and leaves the Eggie window open. Everything after
  that (sign-in, the VM, a restart if Windows needs one) is the app's job.
#>
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # the progress bar makes Windows PowerShell downloads crawl
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$repo = if ($env:EGGIE_REPO) { $env:EGGIE_REPO } else { 'eggie-io/eggie' }
$headers = @{ 'User-Agent' = 'eggie-install'; 'Accept' = 'application/vnd.github+json' }

function Fail($message) {
    Write-Output "EGGIE_INSTALL_FAILED: $message"
    exit 1
}

if (-not [Environment]::Is64BitOperatingSystem) { Fail 'Eggie needs 64-bit Windows 10 or 11.' }

# Runtime releases (runtime-v*) share the repository, so "latest" is not enough.
try {
    $releases = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases?per_page=100" -Headers $headers
} catch {
    Fail "Could not reach GitHub to find the newest Eggie release: $($_.Exception.Message)"
}
$release = $releases |
    Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^app-v\d+\.\d+\.\d+$' } |
    Sort-Object { [version]($_.tag_name -replace '^app-v', '') } -Descending |
    Select-Object -First 1
if (-not $release) { Fail 'No Eggie release was found on GitHub.' }

$version = $release.tag_name -replace '^app-v', ''
$name = "EggieSetup-$version.exe"
$installer = $release.assets | Where-Object { $_.name -eq $name } | Select-Object -First 1
$sums = $release.assets | Where-Object { $_.name -eq 'SHA256SUMS' } | Select-Object -First 1
if (-not $installer -or -not $sums) { Fail "Release $($release.tag_name) has no $name with SHA256SUMS." }

$folder = Join-Path ([IO.Path]::GetTempPath()) "eggie-install-$version"
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$exe = Join-Path $folder $name
$sumsFile = Join-Path $folder 'SHA256SUMS'

Write-Output "Downloading Eggie $version..."
try {
    Invoke-WebRequest -Uri $installer.browser_download_url -OutFile $exe -Headers $headers -UseBasicParsing
    Invoke-WebRequest -Uri $sums.browser_download_url -OutFile $sumsFile -Headers $headers -UseBasicParsing
} catch {
    Fail "The download did not finish: $($_.Exception.Message)"
}

# Never run a file the release does not vouch for.
$expected = Get-Content $sumsFile |
    ForEach-Object { $parts = $_ -split '\s+', 2; if ($parts.Count -eq 2 -and $parts[1].TrimStart('*') -eq $name) { $parts[0] } } |
    Select-Object -First 1
$actual = (Get-FileHash -Algorithm SHA256 -Path $exe).Hash
if (-not $expected -or $expected -ine $actual) {
    Remove-Item -Force $exe
    Fail 'The downloaded installer does not match its published checksum. Nothing was installed.'
}

Write-Output 'Installing...'
# Per-user install: no admin prompt. A silent run reopens the app when done.
$run = Start-Process -FilePath $exe -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
if ($run.ExitCode -ne 0) { Fail "The installer exited with code $($run.ExitCode)." }

$app = Join-Path $env:LOCALAPPDATA 'Programs\Eggie'
$cli = Join-Path $app 'eggie.exe'
if (-not (Test-Path $cli)) { Fail "The installer finished but $cli is missing." }
Remove-Item -Recurse -Force $folder -ErrorAction SilentlyContinue

# The installer added the folder to the user's PATH, which only new shells
# see. An agent's next command may reuse this one, so say the full path.
Write-Output "EGGIE_INSTALLED: $version"
Write-Output "EGGIE_CLI: $cli"
Write-Output 'The Eggie window is open. Next: the person signs in there and Eggie sets itself up.'
