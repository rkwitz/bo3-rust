# Steam sometimes installs BO3 Mod Tools into its own folder
# ("Call of Duty Black Ops III 455130") instead of inside the BO3 folder.
# The tools expect to live in the BO3 folder, so this links each Mod Tools
# folder/file into it: junctions for folders, hard links for files.
# Nothing is copied or moved, Steam can still update the Mod Tools, and it is safe to run again.
#
# Usage (normal PowerShell, no admin needed):
#   powershell -ExecutionPolicy Bypass -File tools\link_modtools.ps1
#   powershell -ExecutionPolicy Bypass -File tools\link_modtools.ps1 -Bo3 "D:\...\Call of Duty Black Ops III"
param(
    [string]$Bo3 = "C:\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops III",
    [string]$ModTools = ""
)
$ErrorActionPreference = "Stop"
if (-not $ModTools) { $ModTools = "$Bo3 455130" }
if (-not (Test-Path "$Bo3\BlackOps3.exe")) { throw "BlackOps3.exe not found in $Bo3" }
if (-not (Test-Path "$ModTools\bin")) { throw "Mod Tools not found in $ModTools" }

$linked = 0; $skipped = 0
foreach ($item in Get-ChildItem -LiteralPath $ModTools -Force) {
    $dest = Join-Path $Bo3 $item.Name
    if (Test-Path -LiteralPath $dest) {
        if ($item.PSIsContainer -and (Get-ChildItem -LiteralPath $item.FullName -Force | Measure-Object).Count -gt 0) {
            Write-Warning "$($item.Name) already exists in the BO3 folder and isn't empty in Mod Tools; skipped, check it by hand"
        }
        $skipped++; continue
    }
    if ($item.PSIsContainer) {
        New-Item -ItemType Junction -Path $dest -Target $item.FullName | Out-Null
    } else {
        New-Item -ItemType HardLink -Path $dest -Target $item.FullName | Out-Null
    }
    $linked++
}
Write-Host "Linked $linked items into $Bo3 ($skipped already there)."
Write-Host "Next: run $Bo3\bin\modlauncher.exe (Mod Tools Launcher) once, then python tools\doctor.py"
