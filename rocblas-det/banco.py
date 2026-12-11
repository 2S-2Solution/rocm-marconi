"""Banco di splitk_det: correttezza (contro fp64, accanto all'errore di rocBLAS), ripetibilita' al bit, tempi
contro rocBLAS (atomiche permesse, come in addestramento normale)."""
import os, sys, itertools
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import splitk_det as sk

g = torch.Generator(device="cuda").manual_seed(1)


def tempo(f, n=100):
    for _ in range(10): f()
    torch.cuda.synchronize()
    s, e = torch.cuda.Event(True), torch.cuda.Event(True)
    t = []
    for _ in range(5):
        s.record()
        for _ in range(n): f()
        e.record(); e.synchronize(); t.append(s.elapsed_time(e) * 1000 / n)
    return min(t)


def viste(ta, tb, m, n, k, lda, ldb, ldc, Ab, Bb, Cb):
    opA = Ab.as_strided((m, k), (1, lda)) if ta == 0 else Ab.as_strided((m, k), (lda, 1))
    opB = Bb.as_strided((k, n), (1, ldb)) if tb == 0 else Bb.as_strided((k, n), (ldb, 1))
    Cv = Cb.as_strided((m, n), (1, ldc))
    return opA, opB, Cv


def prova(ta, tb, m, n, k, lda=None, ldb=None, ldc=None, beta=1.0, alpha=1.0, tempi=False):
    lda = lda or (m if ta == 0 else k); ldb = ldb or (k if tb == 0 else n); ldc = ldc or m
    Ab = torch.randn(lda * (k if ta == 0 else m), device="cuda", generator=g)
    Bb = torch.randn(ldb * (n if tb == 0 else k), device="cuda", generator=g)
    C0 = torch.randn(ldc * n, device="cuda", generator=g)
    opA, opB, _ = viste(ta, tb, m, n, k, lda, ldb, ldc, Ab, Bb, C0)
    ref = alpha * (opA.double() @ opB.double()) + beta * C0.as_strided((m, n), (1, ldc)).double()
    # rocBLAS via torch: C^T (n x m, riga-maggiore con passo ldc) = op(B)^T op(A)^T
    def roc():
        Cr = C0.clone()
        Ct = Cr.as_strided((n, m), (ldc, 1))
        Ct.addmm_(opB.t(), opA.t(), beta=beta, alpha=alpha)
        return Cr
    def nostro():
        Cn = C0.clone()
        S = sk.gemm(ta, tb, m, n, k, alpha, Ab.data_ptr(), lda, Bb.data_ptr(), ldb, beta, Cn.data_ptr(), ldc)
        return Cn, S
    Cr = roc(); Cn, S = nostro()
    scala = ref.abs().max().item() + 1e-30
    er = (Cr.as_strided((m, n), (1, ldc)).double() - ref).abs().max().item() / scala
    en = (Cn.as_strided((m, n), (1, ldc)).double() - ref).abs().max().item() / scala
    # le celle fuori dalla vista (ldc > m) non devono cambiare
    maschera = torch.ones(ldc * n, dtype=torch.bool, device="cuda")
    maschera.as_strided((m, n), (1, ldc)).fill_(False)
    intatte = bool(torch.equal(Cn[maschera], C0[maschera]))
    rip = [nostro()[0] for _ in range(10)]
    uguali = sum(int(torch.equal(Cn, x)) for x in rip)
    tr = tn = float("nan")
    if tempi:
        tr = tempo(roc); tn = tempo(lambda: nostro())
    print("%s%s %5d %5d %6d ld %4d %4d %4d b%.0f | S %2d | err roc %.1e nostro %.1e | bit %2d/10 intatte %s | "
          "roc %8.1f nostro %8.1f us  x%.1f" % ("NT"[ta], "NT"[tb], m, n, k, lda, ldb, ldc, beta, S, er, en, uguali,
                                                intatte, tr, tn, tr / tn), flush=True)
    return en, er, uguali, intatte


print("== forme strette e lunghe di un addestramento ricorrente (colonna-maggiore, come le chiama rocBLAS) ==")
strette = [(0, 1, 32, 96, 3072, 128, 128, 32, 1), (0, 1, 32, 96, 2944, 128, 128, 32, 1),
        (0, 1, 32, 96, 1408, 128, 128, 32, 1), (0, 1, 32, 96, 2116, 128, 128, 32, 1),
        (0, 1, 3, 96, 1536, 3, 128, 3, 1), (0, 1, 3, 96, 1104, 3, 128, 3, 1),
        (0, 1, 16, 96, 3072, 16, 128, 16, 1), (0, 1, 32, 32, 3072, 32, 32, 32, 0),
        (0, 0, 32, 1, 3072, 32, 3072, 32, 0), (0, 0, 32, 1, 2208, 32, 2208, 32, 0),
        (0, 1, 64, 3, 128, 64, 3, 64, 0), (1, 0, 96, 36000, 32, 32, 128, 128, 1)]
for ta, tb, m, n, k, lda, ldb, ldc, beta in strette:
    prova(ta, tb, m, n, k, lda, ldb, ldc, beta=float(beta))

print("== tutte le trasposizioni, bordi irregolari, alpha/beta ==")
for ta, tb in itertools.product((0, 1), (0, 1)):
    prova(ta, tb, 37, 53, 5003, beta=0.0, alpha=0.5, tempi=False)
    prova(ta, tb, 70, 130, 777, beta=-2.0, alpha=1.5, tempi=False)
    prova(ta, tb, 1, 1, 40000, beta=1.0, tempi=False)

print("== griglia gradienti dei pesi (N,T) ==")
for m, n, k in itertools.product((8, 32, 64, 128, 256), (32, 96, 256), (1024, 4096, 16384, 65536)):
    prova(0, 1, m, n, k, beta=1.0)
