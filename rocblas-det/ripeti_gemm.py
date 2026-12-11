"""Le GEMM fp32 ripetono al bit? 17 forme x 3 trasposizioni = 51 combinazioni, 30 ripetizioni ciascuna, tempo medio ed errore contro fp64. Con ROCBLAS_DET=0 il ponte e' un passante (= rocBLAS originale)."""
import time, torch
import os
print("torch", torch.__version__, "| ROCBLAS_DET =", os.environ.get("ROCBLAS_DET", "-"), "| blas preferito:", torch.backends.cuda.preferred_blas_library())
FORME = [(32, 96, 36000), (96, 32, 36000), (192, 64, 6144), (64, 192, 6144), (192, 64, 1536), (192, 64, 36000),
         (16, 16, 65536), (64, 64, 8192), (128, 128, 8192), (256, 256, 4096), (32, 1, 20000), (1, 64, 30000),
         (24, 64, 1500), (64, 64, 1500), (512, 512, 512), (1024, 1024, 1024), (2048, 2048, 2048)]
g = torch.Generator(device="cuda").manual_seed(0)
tot_inst = 0
for m, n, k in FORME:
    for ta, tb in ((0, 0), (1, 0), (0, 1)):
        A = torch.randn(k, m, device="cuda", generator=g).t() if ta else torch.randn(m, k, device="cuda", generator=g)
        B = torch.randn(n, k, device="cuda", generator=g).t() if tb else torch.randn(k, n, device="cuda", generator=g)
        ref = A @ B; torch.cuda.synchronize()
        diversi = 0
        t = time.perf_counter()
        for _ in range(30):
            C = A @ B
            diversi += int(not torch.equal(C, ref))
        torch.cuda.synchronize(); us = (time.perf_counter() - t) / 30 * 1e6
        err = float(((ref.double() - (A.double() @ B.double())).abs().max()) / (A.double() @ B.double()).abs().max())
        tot_inst += diversi > 0
        print(f"  {m:5d}x{n:5d}x{k:6d} {'TN'[ta]}{'TN'[tb]}  diversi {diversi:2d}/30  {us:9.1f} us  err rel {err:.1e}", flush=True)
print("forme NON ripetibili:", tot_inst)
