param(
    [string]$Destination = "source-copy",
    [switch]$Combine,
    [string]$CombinedFile
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

if ([System.IO.Path]::IsPathRooted($Destination)) {
    $destinationPath = [System.IO.Path]::GetFullPath($Destination)
}
else {
    $destinationPath = [System.IO.Path]::GetFullPath(
        (Join-Path $projectRoot $Destination)
    )
}

if ($destinationPath -eq [System.IO.Path]::GetFullPath($projectRoot)) {
    throw "Destination must not be the project root."
}

$files = @()
$rootFiles = @(
    "main.py",
    "README.md",
    "requirements.txt",
    "requirements-build.txt",
    "build.ps1",
    "build.spec",
    "video_catalog.json"
)

foreach ($name in $rootFiles) {
    $path = Join-Path $projectRoot $name
    if (Test-Path $path -PathType Leaf) {
        $files += Get-Item $path
    }
}

foreach ($directory in @("core", "ui", "utils", "workers", "tests")) {
    $path = Join-Path $projectRoot $directory
    if (Test-Path $path -PathType Container) {
        $files += Get-ChildItem -Path $path -Filter "*.py" -File -Recurse
    }
}

if ($files.Count -eq 0) {
    throw "No source files were found to copy."
}

New-Item -ItemType Directory -Path $destinationPath -Force | Out-Null
$copiedNames = @{}

foreach ($file in $files) {
    $relativePath = $file.FullName.Substring($projectRoot.Length).TrimStart("\")
    $flatName = $relativePath -replace "[\\/]", "_"
    if ($copiedNames.ContainsKey($flatName)) {
        throw "Flattened filename collision: $flatName"
    }

    $copiedNames[$flatName] = $true
    Copy-Item -LiteralPath $file.FullName `
        -Destination (Join-Path $destinationPath $flatName) -Force
}

Write-Host "Copied $($files.Count) files to: $destinationPath"

if ($Combine) {
    if ($CombinedFile) {
        if ([System.IO.Path]::IsPathRooted($CombinedFile)) {
            $combinedPath = [System.IO.Path]::GetFullPath($CombinedFile)
        }
        else {
            $combinedPath = [System.IO.Path]::GetFullPath(
                (Join-Path $projectRoot $CombinedFile)
            )
        }
    }
    else {
        $combinedPath = "$destinationPath.txt"
    }

    $combinedDirectory = Split-Path -Parent $combinedPath
    if ($combinedDirectory) {
        New-Item -ItemType Directory -Path $combinedDirectory -Force | Out-Null
    }

    $content = New-Object System.Text.StringBuilder
    foreach ($name in $copiedNames.Keys | Sort-Object) {
        [void]$content.Append("==== $name")
        [void]$content.AppendLine()
        [void]$content.Append(
            [System.IO.File]::ReadAllText((Join-Path $destinationPath $name))
        )
        [void]$content.AppendLine()
        [void]$content.AppendLine()
    }

    [System.IO.File]::WriteAllText(
        $combinedPath,
        $content.ToString(),
        (New-Object System.Text.UTF8Encoding($false))
    )
    Write-Host "Combined $($files.Count) files into: $combinedPath"
}
