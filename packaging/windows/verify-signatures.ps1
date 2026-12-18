#Requires -Version 5.1
<#
Fails unless every file is validly signed with the certificate
EGGIE_SIGN_THUMBPRINT names and carries a timestamp, so its signature still
verifies after the certificate expires. Used by the release and the signing
test workflows after build.ps1.

  verify-signatures.ps1 dist\EggieSetup-X.Y.Z.exe dist\Eggie\eggie.exe ...
#>
param([Parameter(Mandatory, ValueFromRemainingArguments)][string[]]$Files)

$thumbprint = "$env:EGGIE_SIGN_THUMBPRINT".Trim()
if (-not $thumbprint) { Write-Host '::error::EGGIE_SIGN_THUMBPRINT is not set: nothing was signed.'; exit 1 }

$ok = $true
foreach ($f in $Files) {
    if (-not (Test-Path -LiteralPath $f)) { Write-Host "::error::$f was not built."; $ok = $false; continue }
    $s = Get-AuthenticodeSignature -LiteralPath $f
    if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Thumbprint -ne $thumbprint) {
        Write-Host "::error::$f is not signed with $thumbprint ($($s.Status))."; $ok = $false
    } elseif (-not $s.TimeStamperCertificate) {
        Write-Host "::error::$f has no timestamp; it would stop verifying when the certificate expires."; $ok = $false
    } else {
        Write-Host "$f signed and timestamped."
    }
}
if (-not $ok) { exit 1 }
