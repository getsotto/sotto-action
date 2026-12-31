# Runs the real Windows installer offline and checks where it stops. Downloads and cosign are
# stubbed, so this covers how the installer reacts to a failed check. It says nothing about cosign's
# cryptography, which the live installation jobs exercise.
param([string] $Installer = (Join-Path (Split-Path -Parent $PSScriptRoot) "install.ps1"))

$ErrorActionPreference = "Stop"

$Root = Join-Path ([System.IO.Path]::GetTempPath()) "sotto-installer-$([guid]::NewGuid())"
$Release = Join-Path $Root "release"
$FakeBin = Join-Path $Root "bin"
$Stage = "sotto-v1.2.3-x86_64-pc-windows-msvc"
$Asset = "$Stage.zip"
$OriginalPath = $env:PATH
New-Item -ItemType Directory -Path $FakeBin, (Join-Path $Release $Stage) | Out-Null

# Log the name of the file being verified, which cosign receives as its last argument. Batch labels
# need CRLF line endings, whichever way this file was checked out.
$CosignStub = @'
@echo off
setlocal
:next
set "file=%~nx1"
shift
if not "%~1"=="" goto next
>>"%COSIGN_LOG%" echo %file%
if "%file%"=="%REJECTED_FILE%" exit /b 1
exit /b 0
'@ -replace "`r?`n", "`r`n"
Set-Content -Path (Join-Path $FakeBin "cosign.cmd") -Value $CosignStub -Encoding ascii

# PowerShell 7 cannot compile a console executable, so use the Windows PowerShell on every runner.
$env:STUB_SOURCE = @'
using System;
using System.IO;
public static class Sotto {
    public static void Main(string[] args) {
        File.AppendAllText(Environment.GetEnvironmentVariable("EXECUTION_LOG"), string.Join(" ", args) + "\n");
        Console.WriteLine("sotto " + Environment.GetEnvironmentVariable("REPORTED_VERSION"));
    }
}
'@
$env:STUB_BINARY = Join-Path $Release "$Stage\sotto.exe"
& powershell.exe -NoProfile -Command 'Add-Type -TypeDefinition $env:STUB_SOURCE -OutputAssembly $env:STUB_BINARY -OutputType ConsoleApplication'
if (-not (Test-Path -LiteralPath $env:STUB_BINARY)) {
    throw "could not compile the stub binary"
}

Compress-Archive -Path (Join-Path $Release $Stage) -DestinationPath (Join-Path $Release $Asset)
Set-Content -Path (Join-Path $Release "$Asset.sigstore.json"), (Join-Path $Release "SHA256SUMS.sigstore.json") -Value ""
$Digest = (Get-FileHash -Algorithm SHA256 -Path (Join-Path $Release $Asset)).Hash.ToLowerInvariant()

# The installer resolves these functions ahead of the cmdlets they replace.
function Invoke-WebRequest {
    param([string] $Uri, [string] $OutFile, [switch] $UseBasicParsing)
    Add-Content -Path $env:DOWNLOAD_LOG -Value (Split-Path -Parent $OutFile)
    Copy-Item -LiteralPath (Join-Path $Release ($Uri -split "/")[-1]) -Destination $OutFile
}

function Expand-Archive {
    param([string] $Path, [string] $DestinationPath, [switch] $Force)
    Add-Content -Path $env:EXTRACTION_LOG -Value "extracted"
    Microsoft.PowerShell.Archive\Expand-Archive @PSBoundParameters
}

function Assert-Equal([string] $What, [string] $Actual, [string] $Expected) {
    if ($Actual -cne $Expected) {
        throw "$($Case.Name): $What was '$Actual', expected '$Expected'"
    }
}

function Assert-Absent([string] $What, [string] $Path) {
    if (Test-Path -LiteralPath $Path) {
        throw "$($Case.Name): $What"
    }
}

# Join lines so a one-line log and a longer one compare the same way.
function Read-Lines([string] $Path) {
    if (Test-Path -LiteralPath $Path) { @(Get-Content -LiteralPath $Path) -join "|" } else { "" }
}

function Invoke-Case(
    [string] $Name, [string] $RejectedFile, [string] $ManifestDigest, [string] $ReportedVersion,
    [switch] $Standalone
) {
    $Directory = Join-Path $Root $Name
    New-Item -ItemType Directory -Path $Directory | Out-Null
    $env:PATH = $FakeBin + [System.IO.Path]::PathSeparator + $OriginalPath
    $env:REJECTED_FILE = $RejectedFile
    $env:REPORTED_VERSION = $ReportedVersion
    $env:DOWNLOAD_LOG = Join-Path $Directory "downloads"
    $env:COSIGN_LOG = Join-Path $Directory "cosign"
    $env:EXTRACTION_LOG = Join-Path $Directory "extractions"
    $env:EXECUTION_LOG = Join-Path $Directory "executions"
    $env:SOTTO_VERSION = "v1.2.3"
    $env:SOTTO_INSTALL_DIR = Join-Path $Directory "sotto bin"
    $env:GITHUB_PATH = Join-Path $Directory "path"
    $env:GITHUB_OUTPUT = Join-Path $Directory "output"
    Set-Content -Path $env:GITHUB_PATH -Value "path-sentinel"
    Set-Content -Path $env:GITHUB_OUTPUT -Value "output-sentinel"
    if ($Standalone) {
        $env:GITHUB_PATH = $null
        $env:GITHUB_OUTPUT = $null
    }
    Set-Content -Path (Join-Path $Release "SHA256SUMS") -Value "$ManifestDigest  $Asset"

    $Failure = ""
    $Messages = @()
    try {
        $Messages = @(& $Installer 6>&1)
    } catch {
        $Failure = $_.Exception.Message
    }
    $script:Case = @{ Name = $Name; Failure = $Failure; Messages = $Messages }

    # An empty record would let the clean-up assertion pass without checking anything.
    $DownloadDirectory = @(Get-Content -LiteralPath $env:DOWNLOAD_LOG | Sort-Object -Unique)
    Assert-Equal "download directory count" $DownloadDirectory.Count 1
    Assert-Absent "the temporary download directory was left behind" $DownloadDirectory[0]
}

function Assert-Rejected([string] $Expected) {
    Assert-Equal "diagnostic" $Case.Failure $Expected
    Assert-Equal "GITHUB_PATH" (Read-Lines $env:GITHUB_PATH) "path-sentinel"
    Assert-Equal "GITHUB_OUTPUT" (Read-Lines $env:GITHUB_OUTPUT) "output-sentinel"
}

function Assert-NothingUnpacked {
    Assert-Absent "the archive was extracted" $env:EXTRACTION_LOG
    Assert-Absent "the downloaded binary was executed" $env:EXECUTION_LOG
    Assert-Absent "the install directory was created" $env:SOTTO_INSTALL_DIR
}

try {
    Invoke-Case "manifest-signature" "SHA256SUMS" $Digest "1.2.3"
    Assert-Rejected "error: Sigstore verification failed for SHA256SUMS"
    Assert-Equal "cosign calls" (Read-Lines $env:COSIGN_LOG) "SHA256SUMS"
    Assert-NothingUnpacked

    Invoke-Case "archive-signature" $Asset $Digest "1.2.3"
    Assert-Rejected "error: Sigstore verification failed for $Asset"
    Assert-Equal "cosign calls" (Read-Lines $env:COSIGN_LOG) "SHA256SUMS|$Asset"
    Assert-NothingUnpacked

    Invoke-Case "checksum" "none" ("0" * 64) "1.2.3"
    Assert-Rejected "error: checksum verification failed for $Asset"
    Assert-Equal "cosign calls" (Read-Lines $env:COSIGN_LOG) "SHA256SUMS|$Asset"
    Assert-NothingUnpacked

    # The binary is copied before it is asked for its version, so a mismatch leaves it in place.
    # What matters to later steps is that neither PATH nor the outputs point at it.
    Invoke-Case "reported-version" "none" $Digest "9.9.9"
    Assert-Rejected "error: installed binary reported 'sotto 9.9.9', expected 'sotto 1.2.3'"
    Assert-Equal "executions" (Read-Lines $env:EXECUTION_LOG) "--version"
    $Binary = Join-Path $env:SOTTO_INSTALL_DIR "sotto.exe"
    Assert-Equal "mismatched binary copied" (Test-Path -LiteralPath $Binary) $true

    # Without a passing control, a broken fixture could satisfy every case above.
    Invoke-Case "matching-release" "none" $Digest "1.2.3"
    Assert-Equal "failure" $Case.Failure ""
    Assert-Equal "extractions" (Read-Lines $env:EXTRACTION_LOG) "extracted"
    $Binary = Join-Path $env:SOTTO_INSTALL_DIR "sotto.exe"
    Assert-Equal "GITHUB_PATH" (Read-Lines $env:GITHUB_PATH) "path-sentinel|$env:SOTTO_INSTALL_DIR"
    Assert-Equal "GITHUB_OUTPUT" (Read-Lines $env:GITHUB_OUTPUT) (
        "output-sentinel|version=v1.2.3|target=x86_64-pc-windows-msvc|binary-path=$Binary")
    Assert-Equal "version through binary-path" (& $Binary --version) "sotto 1.2.3"
    $env:PATH = (Get-Content -LiteralPath $env:GITHUB_PATH)[-1] + [System.IO.Path]::PathSeparator + $env:PATH
    Assert-Equal "version through PATH" (& sotto.exe --version) "sotto 1.2.3"

    Invoke-Case "no-runner" "none" $Digest "1.2.3" -Standalone
    Assert-Equal "failure" $Case.Failure ""
    $Binary = Join-Path $env:SOTTO_INSTALL_DIR "sotto.exe"
    Assert-Equal "installed path" $Case.Messages[-1] "installed $Binary"
    Assert-Equal "standalone version" (& $Binary --version) "sotto 1.2.3"

    Write-Host "6 installer cases passed"
} finally {
    $env:PATH = $OriginalPath
    Remove-Item -Recurse -Force $Root -ErrorAction SilentlyContinue
}
