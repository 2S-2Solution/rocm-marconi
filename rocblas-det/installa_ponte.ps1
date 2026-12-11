# Installa il ponte rocblas_det accanto alla rocblas.dll originale.
#   La Ruota 2.5 : -Cartella <venv>\Lib\site-packages\torch\lib                     -Originale rocblas_ruota57
#   La Ruota 2.15: -Cartella <venv>\Lib\site-packages\_rocm_sdk_libraries\bin       -Originale rocblas_ruota101
# L'originale viene RINOMINATO (funziona anche se un processo la tiene aperta), il ponte prende il suo nome.
# -Sha256 (facoltativo): impronta attesa dell'originale, per non installare sopra una DLL sconosciuta.
# Ripristino: ripristina_ponte.ps1 con gli stessi -Cartella e -Originale. Solo ASCII (PowerShell 5.1).
param([Parameter(Mandatory=$true)][string]$Cartella,
      [Parameter(Mandatory=$true)][string]$Ponte,
      [Parameter(Mandatory=$true)][string]$Originale,
      [string]$Sha256 = "")
$ErrorActionPreference = "Stop"
if (Test-Path "$Cartella\$Originale.dll") { throw "$Originale.dll esiste gia': ponte gia' installato?" }
$h = (Get-FileHash "$Cartella\rocblas.dll").Hash
if ($Sha256 -and $h -ne $Sha256.ToUpper()) { throw "rocblas.dll non e' l'originale atteso ($h)" }
Rename-Item "$Cartella\rocblas.dll" "$Originale.dll"
Copy-Item $Ponte "$Cartella\rocblas.dll"
"installato: ponte $((Get-FileHash "$Cartella\rocblas.dll").Hash), originale ($h) come $Originale.dll"
