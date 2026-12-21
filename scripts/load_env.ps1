
$envFile = Join-Path $PSScriptRoot "..\.env"

Get-Content $envFile | ForEach-Object {
    $line = $_.Trim()

    if ($line -and -not $line.StartsWith("#")) {
        $parts = $line -split "=", 2

        if ($parts.Count -eq 2) {
            [Environment]::SetEnvironmentVariable(
                $parts[0].Trim(),
                $parts[1].Trim(),
                "Process"
            )
        }
    }
}

$env:CASATRAM_DB_DSN = (
    "postgresql://{0}:{1}@{2}:{3}/{4}" -f
    $env:DBT_USER,
    [uri]::EscapeDataString($env:DBT_PASSWORD),
    $env:DBT_HOST,
    $env:DBT_PORT,
    $env:DBT_DB
)

Write-Host "Variables CasaTram chargees."
