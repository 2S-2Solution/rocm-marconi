# rocblas-det: GEMM fp32 ripetibili al bit su gfx906 (Radeon VII)

Su gfx906, rocBLAS (Tensile) calcola molte GEMM fp32 strette e lunghe dividendo la somma su `k` fra più blocchi e
ricomponendola con addizioni **atomiche** (split-K, «GlobalSplitU»). L'ordine delle addizioni cambia a ogni
esecuzione, e con esso l'ultimo bit del risultato. In PyTorch è il caso normale: con
`torch.use_deterministic_algorithms` spento le atomiche sono permesse. Sono proprio le GEMM dei gradienti dei pesi
(`m`, `n` piccoli, `k` = lotto × passi), quindi due addestramenti identici divergono dopo il primo passo.

Il **ponte** è una DLL che si chiama `rocblas.dll` e si mette al posto della rocBLAS originale, che viene rinominata
e resta accanto. Inoltra al linker tutte le funzioni tranne quattro:

- `rocblas_create_handle` e `rocblas_set_atomics_mode`: le atomiche restano sempre vietate.
- `rocblas_sgemm` e `rocblas_gemm_ex` (solo fp32 → fp32, puntatori host, nessuna soluzione forzata): le forme strette
  e lunghe vanno a un kernel split-K **deterministico** (`splitk_kernel.hip`). Ogni blocco scrive la sua somma
  parziale; l'ultimo blocco di ogni tessera, scelto con un contatore, le somma in ordine fisso `s = 0..S-1` e applica
  `alpha` e `beta`. Un solo lancio, nessuna atomica sui dati. Criterio:
  `k ≥ 1024 e max(m, n) ≤ 256 e (min(m, n) ≤ 32 o k ≥ 8192 o (k ≥ 6144 e m·n ≤ 16384))`.
  Tutto il resto va alla rocBLAS originale, con le atomiche vietate.

Il risultato è ripetibile al bit **senza** la modalità deterministica di PyTorch, e le forme strette diventano più
veloci.

## Le due varianti

| | La Ruota 2.5 | La Ruota 2.15 |
|---|---|---|
| rocBLAS | 5.7 | della ROCm 10.1 (pacchetti `rocm_sdk`) |
| cartella della rocBLAS | `<venv>\Lib\site-packages\torch\lib` | `<venv>\Lib\site-packages\_rocm_sdk_libraries\bin` |
| originale rinominato | `rocblas_ruota57.dll` | `rocblas_ruota101.dll` |
| runtime HIP usato dal ponte | `amdhip64.dll` | `amdhip64_7.dll` |
| esportazioni (inoltrate) | 2.071 (2.067) | 4.379 (4.375) |
| allegato della release | `rocblas-det_ruota-2.5.dll` | `rocblas-det_ruota-2.15.dll` |
| sha256 | `5D8DD189E11BAAB4BE4883468BC7B06D1A909322D9F3388942E2273D1DA134CC` | `19D5FB8EDA7F76898C0B5319A296E05B37599539324A879E08328F83333DFBA2` |

Il ponte usa sempre lo stesso runtime HIP che importa la rocBLAS originale: `genera.py` lo legge dall'originale.
Il codice gfx906 del kernel è lo stesso nelle due varianti (176.976 byte, sha256 `bae6c9a5d3bd99ad…`).

## Installare e tornare indietro

Con nessun processo Python della Ruota aperto (PowerShell):

```powershell
# La Ruota 2.5
.\installa_ponte.ps1 -Cartella <venv>\Lib\site-packages\torch\lib -Ponte .\rocblas-det_ruota-2.5.dll -Originale rocblas_ruota57
.\ripristina_ponte.ps1 -Cartella <venv>\Lib\site-packages\torch\lib -Originale rocblas_ruota57

# La Ruota 2.15
.\installa_ponte.ps1 -Cartella <venv>\Lib\site-packages\_rocm_sdk_libraries\bin -Ponte .\rocblas-det_ruota-2.15.dll -Originale rocblas_ruota101
.\ripristina_ponte.ps1 -Cartella <venv>\Lib\site-packages\_rocm_sdk_libraries\bin -Originale rocblas_ruota101
```

Con `-Sha256 <impronta>` gli script verificano che la DLL da rinominare sia l'originale attesa. L'installazione
rinomina l'originale (funziona anche se un processo la tiene aperta) e copia il ponte col nome `rocblas.dll`.

Interruttori d'ambiente, letti alla prima chiamata:

- `ROCBLAS_DET=0`: passante puro, cioè la rocBLAS originale;
- `ROCBLAS_DET_KERNEL=0`: solo le atomiche vietate, senza il kernel;
- `ROCBLAS_DET_LOG=1`: stampa su stderr ogni forma instradata al kernel, una volta per forma.

## Costruire

Servono MSVC (Build Tools 2022) e un Python con torch ROCm e hipRTC per gfx906, per compilare il kernel.

```bat
set PY=<venv>\Scripts\python.exe
costruisci.cmd <venv>\Lib\site-packages\torch\lib\rocblas.dll rocblas_ruota57 costruzione57
costruisci.cmd <venv>\Lib\site-packages\_rocm_sdk_libraries\bin\rocblas.dll rocblas_ruota101 costruzione101
```

`genera.py` scrive le esportazioni inoltrate (`rocblas.def`) e la libreria d'importazione dell'originale: il linker
crea un inoltro solo se trova il simbolo di destinazione. Scrive anche il codice gfx906 incorporato (`splitk_co.h`) e
il nome dell'originale e del runtime HIP (`ponte_conf.h`). Una nuova costruzione dà un binario equivalente, non
identico al byte (marca temporale del linker). I binari della release sono quelli collaudati.

## Misure (Radeon VII, Windows 10)

**51 combinazioni di GEMM** (`ripeti_gemm.py`: 17 forme × 3 trasposizioni, 30 ripetizioni ciascuna):

| | 2.5 senza ponte | 2.5 col ponte | 2.15 senza ponte | 2.15 col ponte |
|---|---|---|---|---|
| combinazioni non ripetibili | 11 / 51 | **0 / 51** | 18 / 51 | **0 / 51** |

Tempi in µs, senza ponte → col ponte:

| forma (m×n×k) | 2.5 | 2.15 |
|---|---|---|
| 16×16×65536 | 2.684–6.596 → 227–240 | 902–4.425 → 245–273 |
| 32×96×36000 (NT, TN) | 1.162–6.732 → 287–292 | 1.178–1.776 → 297–301 |
| 192×64×36000 | 1.151–6.755 → 616–622 | 492–1.943 → 616–631 |
| 192×64×6144 | 193–711 → 221–230 | 195–733 → 225–230 |
| 64×64×8192 | 218–648 → 244–246 | 206–621 → 263–264 |
| 2048×2048×2048 | 2.052–2.487, invariato | 2.046–2.463, invariato |

Dove rocBLAS usava le atomiche (192×64×6144 NT, 64×64×8192) la versione ripetibile costa da 10 a 60 µs in più.
Dove non le usava, le forme strette guadagnano da 3 a 28 volte. Le GEMM grandi non passano dal kernel: 4096³ fp32
resta a 12,3 ms.

**Un piccolo addestramento** (`ripetibilita.py`: GRU a 2 strati, lineare su ogni passo, lotti da 256, tre
addestramenti identici, modalità deterministica di PyTorch spenta):

| | senza ponte | col ponte |
|---|---|---|
| La Ruota 2.5 | 11 parametri diversi al bit su 12 | **0 su 12** |
| La Ruota 2.15 | 11 su 12 | **0 su 12** |

**Correttezza:**

- `banco.py` (kernel da Python, 84 casi: tutte le trasposizioni, bordi irregolari, `alpha`/`beta`, `ld` più larghi
  della matrice) contro fp64. L'errore è pari o inferiore a quello di rocBLAS in 81 casi su 84; negli altri 3
  (k = 777) è al più 1,6 volte quello di rocBLAS (5e-7). Le 10 ripetizioni sono uguali al bit e le celle fuori dalla
  matrice restano intatte.
- `prova_ponte.py` (15 forme attraverso torch): uguali al bit su 10 esecuzioni.
- `prova_resto.py`: rocsolver (solve, cholesky, qr), MIOpen (conv2d, LSTM, GRU con i gradienti), fp16, bmm e
  gradiente di una Linear grande, tutti contro la CPU.

Tutto passa sulle due varianti.

## Limiti

- Ripetibile a parità di ponte, librerie e GPU; non uguale al bit alla CPU né a un'altra scheda.
- Il kernel copre solo fp32. fp16 e le GEMM a lotti (`*_strided_batched`) vanno alla rocBLAS originale con le
  atomiche vietate: sono ripetibili, ma senza il guadagno di velocità.
- Le altre fonti di non ripetibilità di PyTorch (`index_add`, `scatter`, alcune backward) non passano da rocBLAS:
  per quelle serve ancora `torch.use_deterministic_algorithms`.
- Solo gfx906: il codice incorporato è compilato per gfx906. Su un'altra scheda il caricamento fallisce e il ponte
  resta con le sole atomiche vietate.

## File

| file | cosa |
|---|---|
| `splitk_kernel.hip` | il kernel (16 varianti: trasposizioni × tessere 32/64) |
| `splitk_det.py` | lo stesso kernel da Python (hipRTC, `HIPRTC_DLL` per indicarla) |
| `rocblas_det.cpp` | la DLL ponte |
| `genera.py`, `costruisci.cmd` | costruzione |
| `installa_ponte.ps1`, `ripristina_ponte.ps1` | installazione e ripristino |
| `banco.py`, `prova_ponte.py`, `ripeti_gemm.py`, `ripetibilita.py`, `prova_resto.py` | prove |
| `fascia.py` | misura che ha fissato il criterio (si lancia senza ponte) |

## Licenza

MIT, come il resto di rocm-marconi (2 Solution). Il ponte non contiene codice di rocBLAS: inoltra per nome le
funzioni alla `rocblas.dll` originale, che resta un file separato con la sua licenza.
