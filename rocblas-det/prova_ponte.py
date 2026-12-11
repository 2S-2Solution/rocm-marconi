"""Prova del ponte rocblas_det dentro torch: quali moduli sono caricati e, per un elenco di GEMM strette e lunghe
(gradienti dei pesi di reti ricorrenti e lineari) piu' alcune forme grandi, errore contro fp64 e ripetibilita' al bit
su 10 esecuzioni. La modalita' deterministica di PyTorch resta SPENTA.

    python prova_ponte.py                  (con ROCBLAS_DET_LOG=1 il ponte stampa le forme che instrada)
"""
import ctypes
import os

import torch

print("torch", torch.__version__, "da", os.path.dirname(torch.__file__))
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetModuleHandleW.restype = ctypes.c_void_p
k32.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
torch.use_deterministic_algorithms(False)
_ = torch.randn(64, 64, device="cuda") @ torch.randn(64, 64, device="cuda")
for nome in ("rocblas.dll", "rocblas_ruota57.dll", "rocblas_ruota101.dll", "amdhip64.dll", "amdhip64_7.dll"):
    h = k32.GetModuleHandleW(nome)
    b = ctypes.create_unicode_buffer(400)
    if h:
        k32.GetModuleFileNameW(h, b, 400)
    print("modulo %-22s %s" % (nome, b.value if h else "-"))

g = torch.Generator(device="cuda").manual_seed(1)
fallite = 0
# (trasposta A, trasposta B, m, n, k, lda, ldb, ldc, beta) nella convenzione colonna-maggiore di rocBLAS
FORME = [(0, 1, 32, 96, 3072, 128, 128, 32, 1), (0, 1, 32, 96, 1408, 128, 128, 32, 1), (0, 1, 3, 96, 1104, 3, 128, 3, 1),
         (0, 1, 16, 96, 3072, 16, 128, 16, 1), (0, 1, 32, 32, 3072, 32, 32, 32, 0), (0, 0, 32, 1, 3072, 32, 3072, 32, 0),
         (0, 1, 32, 96, 36000, 128, 128, 32, 1), (1, 0, 96, 36000, 32, 32, 128, 128, 1), (0, 1, 8, 32, 4096, 8, 32, 8, 1),
         (0, 1, 256, 256, 65536, 256, 256, 256, 1), (0, 0, 1024, 1024, 1024, 1024, 1024, 1024, 0),
         (0, 1, 192, 64, 6144, 192, 64, 192, 1), (1, 0, 192, 64, 6144, 6144, 6144, 192, 1),
         (0, 1, 192, 64, 1536, 192, 64, 192, 1), (0, 1, 192, 64, 36000, 192, 64, 192, 1)]
for ta, tb, m, n, k, lda, ldb, ldc, beta in FORME:
    Ab = torch.randn(lda * (k if ta == 0 else m), device="cuda", generator=g)
    Bb = torch.randn(ldb * (n if tb == 0 else k), device="cuda", generator=g)
    C0 = torch.randn(ldc * n, device="cuda", generator=g)
    opA = Ab.as_strided((m, k), (1, lda)) if ta == 0 else Ab.as_strided((m, k), (lda, 1))
    opB = Bb.as_strided((k, n), (1, ldb)) if tb == 0 else Bb.as_strided((k, n), (ldb, 1))
    ref = opA.double() @ opB.double() + beta * C0.as_strided((m, n), (1, ldc)).double()

    def uno():
        Cr = C0.clone()
        Cr.as_strided((n, m), (ldc, 1)).addmm_(opB.t(), opA.t(), beta=float(beta))
        return Cr
    r = [uno() for _ in range(10)]
    err = (r[0].as_strided((m, n), (1, ldc)).double() - ref).abs().max().item() / ref.abs().max().item()
    uguali = sum(int(torch.equal(r[0], x)) for x in r)
    ok = uguali == 10 and err < 1e-5
    fallite += not ok
    print("%s%s %5d %5d %6d | err %.1e | uguali al bit %2d/10 | %s" % ("NT"[ta], "NT"[tb], m, n, k, err, uguali,
                                                                   "ok" if ok else "FALLITA"), flush=True)
print("ESITO:", "tutte ok" if not fallite else f"{fallite} fallite")
