# Toglie il ponte rocblas_det e rimette la rocblas.dll originale. Nessun processo deve tenere caricato il ponte.
# Stessi -Cartella e -Originale dell'installazione; -Sha256 facoltativo. Solo ASCII (PowerShell 5.1).
param([Parameter(Mandatory=$true)][string]$Cartella,
      [Parameter(Mandatory=$true)][string]$Originale,
      [string]$Sha256 = "")
$ErrorActionPreference = "Stop"
if (-not (Test-Path "$Cartella\$Originale.dll")) { throw "$Originale.dll non c'e': ponte non installato" }
$h = (Get-FileHash "$Cartella\$Originale.dll").Hash
if ($Sha256 -and $h -ne $Sha256.ToUpper()) { throw "$Originale.dll non e' l'originale atteso ($h)" }
Remove-Item "$Cartella\rocblas.dll"
Rename-Item "$Cartella\$Originale.dll" "rocblas.dll"
"ripristinato: rocblas.dll originale $h"
