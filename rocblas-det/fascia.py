"""Fascia scoperta dal criterio del ponte: lato minore 33-256, 1024 <= k < 32768. Per ogni forma: rocBLAS con atomiche
(deterministico spento), rocBLAS senza (acceso: e' cio' che fa il ponte fuori dal kernel) e il kernel nostro.
Si lancia SENZA ponte (o con ROCBLAS_DET=0). Stampa anche le trasposizioni NN e TN per la forma GRU 192x64x6144."""
import os, sys, itertools
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import splitk_det as sk

g = torch.Generator(device="cuda").manual_seed(1)


def turno(f, n):
    s, e = torch.cuda.Event(True), torch.cuda.Event(True)
    s.record()
    for _ in range(n): f()
    e.record(); e.synchronize()
    return s.elapsed_time(e) * 1000 / n


def misura(ta, tb, m, n, k):
    lda = m if ta == 0 else k; ldb = k if tb == 0 else n; ldc = m
    Ab = torch.randn(lda * (k if ta == 0 else m), device="cuda", generator=g)
    Bb = torch.randn(ldb * (n if tb == 0 else k), device="cuda", generator=g)
    Cb = torch.randn(ldc * n, device="cuda", generator=g)
    opA = Ab.as_strided((m, k), (1, lda)) if ta == 0 else Ab.as_strided((m, k), (lda, 1))
    opB = Bb.as_strided((k, n), (1, ldb)) if tb == 0 else Bb.as_strided((k, n), (ldb, 1))
    Ct = Cb.as_strided((n, m), (ldc, 1))
    bT, aT = opB.t(), opA.t()
    roc = lambda: Ct.addmm_(bT, aT, beta=1.0)
    nostro, S = sk.prepara(ta, tb, m, n, k, 1.0, Ab.data_ptr(), lda, Bb.data_ptr(), ldb, 1.0, Cb.data_ptr(), ldc)
    nr = 20
    t = {}
    for det in (False, True):
        torch.use_deterministic_algorithms(det)
        for _ in range(5): roc()
        t[det] = min(turno(roc, nr) for _ in range(5))
    torch.use_deterministic_algorithms(False)
    for _ in range(5): nostro()
    tn = min(turno(nostro, nr) for _ in range(5))
    print("RIGA %s%s %4d %4d %6d | atom %8.1f | noatom %8.1f | nostro %8.1f S%-2d | nostro/noatom %.2f" %
          ("NT"[ta], "NT"[tb], m, n, k, t[False], t[True], tn, S, tn / t[True]), flush=True)


for ta, tb in ((0, 1), (0, 0), (1, 0)):
    misura(ta, tb, 192, 64, 6144)
coppie = [(48, 64), (64, 64), (64, 96), (64, 192), (192, 64), (96, 96), (128, 64), (128, 128), (192, 192),
          (256, 64), (256, 128), (256, 256), (64, 256)]
for (m, n), k in itertools.product(coppie, (1024, 1536, 2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576)):
    misura(0, 1, m, n, k)
