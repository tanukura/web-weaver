<#
.SYNOPSIS
    Install savage-web locally and store any missing credentials in Windows Credential Manager.

.DESCRIPTION
    1. Installs savage-web in editable mode (optionally inside a local .venv).
    2. Initializes savage-web local state and audits tools/credentials.
    3. Checks registered required keys via `savage-web keys check --json`.
    4. Securely prompts (masked input) for any missing key and stores it via
       `savage-web keys set <KEY> --stdin` (never writing plaintext secrets to disk).
    5. Verifies Cloudflare token connectivity if CF_API_TOKEN is present.

.EXAMPLE
    .\scripts\setup.ps1
.EXAMPLE
    .\scripts\setup.ps1 -UseVenv
.EXAMPLE
    .\scripts\setup.ps1 -DryRun
#>

[CmdletBinding()]
param(
    [switch]$UseVenv,
    [switch]$SkipInstall,
    [switch]$SkipVerify,
    [switch]$NoPrompt,
    [switch]$RotateKeys,
    [string[]]$Keys,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = "python"

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$Exe,
        [string[]]$CmdArgs = @(),
        [switch]$AllowFailure
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @CmdArgs 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) {
                Write-Host $_.Exception.Message -ForegroundColor DarkYellow
            }
            else {
                Write-Host $_
            }
        }
        $code = $LASTEXITCODE
        if (-not $AllowFailure -and $code -ne 0) {
            throw "Command failed ($code): $Exe $($CmdArgs -join ' ')"
        }
        return $code
    }
    finally {
        $ErrorActionPreference = $prev
    }
}

function Read-SecretValue {
    param([string]$KeyName, [string]$Hint = "")
    $prompt = if ($Hint) { "Enter value for $KeyName ($Hint, leave blank to skip)" } else { "Enter value for $KeyName (leave blank to skip)" }
    $secure = Read-Host -Prompt $prompt -AsSecureString
    $bstr = [System.IntPtr]::Zero
    try {
        $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        $raw = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        if ($null -eq $raw) { return "" }
        $clean = $raw.Trim()
        if ($clean.StartsWith("$KeyName=")) {
            $clean = $clean.Substring($KeyName.Length + 1).Trim()
        }
        if (($clean.StartsWith('"') -and $clean.EndsWith('"')) -or ($clean.StartsWith("'") -and $clean.EndsWith("'"))) {
            if ($clean.Length -ge 2) {
                $clean = $clean.Substring(1, $clean.Length - 2).Trim()
            }
        }
        return $clean
    }
    finally {
        if ($bstr -ne [System.IntPtr]::Zero) {
            [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
}

Push-Location $RepoRoot
try {
    # 1. Optional virtual environment setup
    if ($UseVenv) {
        $venvDir = Join-Path $RepoRoot ".venv"
        $venvPython = Join-Path $venvDir "Scripts\python.exe"
        Write-Step "Preparing virtual environment at $venvDir"
        if (-not (Test-Path $venvPython)) {
            if ($DryRun) {
                Write-Host "[DRY-RUN] Would create virtual environment at $venvDir"
            }
            elseif (Get-Command uv -ErrorAction SilentlyContinue) {
                [void](Invoke-Native -Exe "uv" -CmdArgs @("venv", $venvDir))
            }
            else {
                [void](Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "venv", $venvDir))
            }
        }
        if (Test-Path $venvPython) {
            $PythonExe = $venvPython
        }
    }

    # 2. Local editable install
    if (-not $SkipInstall) {
        Write-Step "Installing savage-web locally (editable + dev tools)"
        if ($DryRun) {
            Write-Host "[DRY-RUN] $PythonExe -m pip install -e `".[dev]`""
        }
        elseif ($UseVenv -and (Get-Command uv -ErrorAction SilentlyContinue)) {
            [void](Invoke-Native -Exe "uv" -CmdArgs @("pip", "install", "--python", $PythonExe, "-e", ".[dev]"))
        }
        else {
            [void](Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "pip", "install", "-e", ".[dev]"))
        }
    }

    $env:PYTHONPATH = Join-Path $RepoRoot "src"

    # 3. Initialize state & audit
    Write-Step "Initializing savage-web"
    [void](Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "savage_web", "--root", $RepoRoot, "init"))

    # 4. Check existing credentials
    Write-Step "Checking stored credentials"
    $checkArgs = @("-m", "savage_web", "--root", $RepoRoot, "keys", "check")
    if ($Keys -and $Keys.Count -gt 0) {
        $checkArgs += "--keys"
        $checkArgs += $Keys
    }
    $checkArgs += "--json"

    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $checkJson = & $PythonExe @checkArgs 2>$null
    $checkExit = $LASTEXITCODE
    $ErrorActionPreference = $oldEap

    if (-not $checkJson) {
        throw "Failed to run savage-web keys check (exit code $checkExit)."
    }

    $report = $checkJson | ConvertFrom-Json
    $missing = @($report.missing_keys)
    $keysToPrompt = @(if ($RotateKeys) {
        $report.statuses | ForEach-Object { $_.key }
    }
    else {
        $missing
    })

    if ($keysToPrompt.Count -eq 0) {
        Write-Host "All required credentials are already stored." -ForegroundColor Green
    }
    else {
        if ($RotateKeys) {
            Write-Host ("Updating credentials (-RotateKeys): " + ($keysToPrompt -join ", ")) -ForegroundColor Yellow
        }
        else {
            Write-Host ("Missing credentials: " + ($keysToPrompt -join ", ")) -ForegroundColor Yellow
        }
        $ghAuthed = $false
        if (Get-Command gh -ErrorAction SilentlyContinue) {
            $oldErr = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            & gh auth status *> $null
            $ghAuthed = ($LASTEXITCODE -eq 0)
            $ErrorActionPreference = $oldErr
        }

        $gcloudAuthed = $false
        if (Get-Command gcloud -ErrorAction SilentlyContinue) {
            $oldErr = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $gcAcct = & gcloud auth list --filter="status:ACTIVE" --format="value(account)" 2>$null
            $gcloudAuthed = ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace(($gcAcct | Out-String)))
            $ErrorActionPreference = $oldErr
        }

        $statusByKey = @{}
        foreach ($st in $report.statuses) {
            $statusByKey[$st.key] = $st
        }

        foreach ($keyName in $keysToPrompt) {
            $meta = $statusByKey[$keyName]
            $manageUrl = if ($meta -and $meta.manage_url) { $meta.manage_url } else { "" }

            if ($DryRun) {
                $urlNote = if ($manageUrl) { " (console: $manageUrl)" } else { "" }
                Write-Host "[DRY-RUN] Would prompt securely for '$keyName'$urlNote and store via: savage-web keys set $keyName --stdin"
                continue
            }
            if ($NoPrompt) {
                $urlNote = if ($manageUrl) { " ($manageUrl)" } else { "" }
                Write-Host "Skipping prompt for '$keyName' (-NoPrompt). Run: savage-web keys set $keyName$urlNote" -ForegroundColor DarkYellow
                continue
            }

            if ($manageUrl) {
                Write-Host "  Manage $keyName at: $manageUrl" -ForegroundColor DarkCyan
            }

            $hint = ""
            if ($keyName -eq "GITHUB_TOKEN" -and $ghAuthed) {
                $hint = "optional if using interactive gh CLI"
            }
            elseif ($keyName -eq "GOOGLE_API_KEY" -and $gcloudAuthed) {
                $hint = "optional if using active gcloud CLI auth"
            }

            $secretVal = Read-SecretValue -KeyName $keyName -Hint $hint
            if ([string]::IsNullOrWhiteSpace($secretVal)) {
                Write-Host "Skipped '$keyName'." -ForegroundColor DarkYellow
                continue
            }

            $prev = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                $secretVal | & $PythonExe -m savage_web --root $RepoRoot keys set $keyName --stdin
                $setExit = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $prev
                $secretVal = $null
            }
            if ($setExit -ne 0) {
                throw "Failed to store credential '$keyName'."
            }

            $expInput = (Read-Host -Prompt "  Expiration for $keyName (days like 90, date YYYY-MM-DD, or blank for none)").Trim()
            $rotInput = (Read-Host -Prompt "  Enable auto-rotate reminder/policy for $keyName? (y/N)").Trim()
            $policyArgs = @("-m", "savage_web", "--root", $RepoRoot, "keys", "policy", $keyName)
            if ($expInput -match "^\d+$") {
                $policyArgs += @("--expires-days", $expInput)
            }
            elseif ($expInput -match "^\d{4}-\d{2}-\d{2}$") {
                $policyArgs += @("--expires-at", $expInput)
            }
            if ($rotInput -match "^[yY]") {
                $policyArgs += "--auto-rotate"
            }
            else {
                $policyArgs += "--no-auto-rotate"
            }
            [void](Invoke-Native -Exe $PythonExe -CmdArgs $policyArgs)
        }
    }

    # 5. Optional Cloudflare verification
    if (-not $SkipVerify -and -not $DryRun) {
        $oldErr = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $cfCheck = & $PythonExe -m savage_web --root $RepoRoot keys check --keys CF_API_TOKEN --json 2>$null | ConvertFrom-Json
        $ErrorActionPreference = $oldErr

        if ($cfCheck -and $cfCheck.all_present) {
            Write-Step "Verifying Cloudflare API token"
            $cfExit = Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "savage_web", "--root", $RepoRoot, "pipeline", "cloudflare", "verify", "--no-prompt") -AllowFailure
            if ($cfExit -ne 0) {
                Write-Warning "Cloudflare rejected the stored CF_API_TOKEN (must be a Cloudflare API Token, not Global API Key)."
                if (-not $NoPrompt) {
                    $retry = Read-Host -Prompt "Re-enter CF_API_TOKEN now? (y/N)"
                    if ($retry -match "^[yY]") {
                        $newToken = Read-SecretValue -KeyName "CF_API_TOKEN"
                        if (-not [string]::IsNullOrWhiteSpace($newToken)) {
                            $prev = $ErrorActionPreference
                            $ErrorActionPreference = "Continue"
                            try {
                                $newToken | & $PythonExe -m savage_web --root $RepoRoot keys set CF_API_TOKEN --stdin
                            }
                            finally {
                                $ErrorActionPreference = $prev
                                $newToken = $null
                            }
                            $cfExit = Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "savage_web", "--root", $RepoRoot, "pipeline", "cloudflare", "verify", "--no-prompt") -AllowFailure
                            if ($cfExit -ne 0) {
                                Write-Warning "Cloudflare still rejected CF_API_TOKEN. Update later via: savage-web keys set CF_API_TOKEN"
                            }
                        }
                    }
                }
            }
        }
    }

    # 6. Final status
    Write-Step "Platform status"
    [void](Invoke-Native -Exe $PythonExe -CmdArgs @("-m", "savage_web", "--root", $RepoRoot, "status"))
}
finally {
    Pop-Location
}
