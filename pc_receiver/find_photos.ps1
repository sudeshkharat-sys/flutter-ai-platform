# find_photos.ps1 -- find inspection photos by MODEL CODE, for ANY date (no VIN needed).
#
# It reads every manifest.json under the receiver's data folder (all devices, all apps, all days)
# and lists the inspections whose model code contains the text you give.
#
# Examples (PowerShell, from any folder):
#   .\find_photos.ps1 -ModelCode DL4C -DataDir "D:\received_data"
#   .\find_photos.ps1 -ModelCode DL4C -DataDir "D:\received_data" -From 2026-08-01 -To 2026-08-31
#   .\find_photos.ps1 -ModelCode DL4C -DataDir "D:\received_data" -CopyTo "D:\found_photos"
#
# -ModelCode   part of the model code (not case sensitive)
# -DataDir     the receiver's received_data folder (the one that holds the device folders)
# -From / -To  optional dates, YYYY-MM-DD, both included
# -CopyTo      optional folder: copies the photos found there (and a found.csv list)
#
# Columns:
#   Image     the result photo (full size, JPEG quality 40, with the detection boxes drawn on it)
#   GoodCopy  only for NOT OK results: the quality 95 copy without boxes (empty for OK results)
#   A row with no Image is a "No Inspection Required" submit (no photo was taken).

param(
    [Parameter(Mandatory = $true)][string]$ModelCode,
    [string]$DataDir = ".\received_data",
    [string]$From = "",
    [string]$To = "",
    [string]$CopyTo = ""
)

if (-not (Test-Path $DataDir)) {
    Write-Host "Data folder not found: $DataDir" -ForegroundColor Red
    exit 1
}

$found = New-Object System.Collections.Generic.List[object]
$seen = @{}

Get-ChildItem -Path $DataDir -Recurse -Filter manifest.json -ErrorAction SilentlyContinue | ForEach-Object {
    $batchDir = $_.DirectoryName
    try {
        $items = Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json
    } catch {
        return   # unreadable manifest: skip it
    }
    foreach ($insp in $items) {
        if (-not ("$($insp.modelCode)" -like "*$ModelCode*")) { continue }
        if ($From -and "$($insp.date)" -lt $From) { continue }
        if ($To -and "$($insp.date)" -gt $To) { continue }
        foreach ($task in $insp.tasks) {
            $image = ""
            if ($task.imagePath) { $image = Join-Path $batchDir $task.imagePath }
            $good = ""
            if ($task.negativeImagePath) { $good = Join-Path $batchDir $task.negativeImagePath }

            $result = "NOT OK"
            if ($task.success) { $result = "OK" }
            $row = [pscustomobject]@{
                Date      = $insp.date
                Time      = $insp.time
                ModelCode = $insp.modelCode
                ModelName = $insp.modelName
                Variant   = $insp.modelVariant
                Vin       = $insp.vin
                Task      = $task.taskName
                Result    = $result
                Image     = $image
                GoodCopy  = $good
            }

            # the same inspection can arrive in more than one upload: list it once
            # (keep the copy whose photo file really exists, if the two differ)
            $key = "$($insp.vin)|$($insp.createdAt)|$($task.taskName)"
            if ($seen.ContainsKey($key)) {
                $old = $found[$seen[$key]]
                $oldHasFile = $old.Image -and (Test-Path -LiteralPath $old.Image)
                $newHasFile = $row.Image -and (Test-Path -LiteralPath $row.Image)
                if ($newHasFile -and -not $oldHasFile) { $found[$seen[$key]] = $row }
                continue
            }
            $seen[$key] = $found.Count
            $found.Add($row)
        }
    }
}

$sorted = $found | Sort-Object Date, Time
if (-not $sorted) {
    Write-Host "Nothing found for model code containing '$ModelCode'." -ForegroundColor Yellow
    exit 0
}

$sorted | Format-Table Date, Time, ModelCode, Task, Result, Vin, Image -AutoSize | Out-Host
Write-Host ("{0} rows, {1} with a photo." -f @($sorted).Count, @($sorted | Where-Object { $_.Image }).Count)

if ($CopyTo) {
    New-Item -ItemType Directory -Force -Path $CopyTo | Out-Null
    $n = 0
    foreach ($row in $sorted) {
        foreach ($src in @($row.Image, $row.GoodCopy)) {
            if ($src -and (Test-Path -LiteralPath $src)) {
                $name = "{0}_{1}_{2}" -f $row.Date, ($row.Time -replace ":", ""), (Split-Path $src -Leaf)
                Copy-Item -LiteralPath $src -Destination (Join-Path $CopyTo $name) -Force
                $n++
            }
        }
    }
    $sorted | Export-Csv -Path (Join-Path $CopyTo "found.csv") -NoTypeInformation -Encoding UTF8
    Write-Host "Copied $n photo files and found.csv to $CopyTo"
}
