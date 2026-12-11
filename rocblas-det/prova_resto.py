"""Il ponte non rompe il resto: rocsolver (linalg), MIOpen (conv, LSTM, GRU), fp16/bf16, GEMM a lotti, backward di
una Linear grande. Ogni risultato contro la CPU (fp64 dove serve); tempi grezzi per confronto fra ponte e originale."""
import os, time
import torch
import torch.nn.functional as F

print("torch da:", os.path.dirname(torch.__file__), "| ROCBLAS_DET =", os.environ.get("ROCBLAS_DET", "-"))
torch.manual_seed(0)
fallite = 0


def verifica(nome, gpu, cpu, tol):
    global fallite
    e = (gpu.double().cpu() - cpu.double()).abs().max().item() / (cpu.double().abs().max().item() + 1e-30)
    ok = e < tol
    fallite += not ok
    print("%-34s err %.1e  %s" % (nome, e, "ok" if ok else "FALLITA"), flush=True)


def tempo(f, n=20):
    f(); torch.cuda.synchronize(); t = time.perf_counter()
    for _ in range(n): f()
    torch.cuda.synchronize(); return (time.perf_counter() - t) / n * 1e3


A = torch.randn(512, 512, dtype=torch.float64); b = torch.randn(512, 8, dtype=torch.float64)
Ag = A.float().cuda(); bg = b.float().cuda()
verifica("linalg.solve 512 (rocsolver)", torch.linalg.solve(Ag, bg), torch.linalg.solve(A.float(), b.float()), 1e-3)
S = A @ A.T + 512 * torch.eye(512, dtype=torch.float64)
verifica("cholesky 512 (rocsolver)", torch.linalg.cholesky(S.float().cuda()), torch.linalg.cholesky(S), 1e-5)
verifica("qr 300x200 (R, abs)", torch.linalg.qr(Ag[:300, :200])[1].abs(), torch.linalg.qr(A[:300, :200])[1].abs(), 1e-4)

x = torch.randn(8, 3, 64, 64); w = torch.randn(16, 3, 3, 3)
verifica("conv2d 3->16 (MIOpen)", F.conv2d(x.cuda(), w.cuda(), padding=1), F.conv2d(x, w, padding=1), 1e-4)
xg = x.cuda().requires_grad_(); wg = w.cuda().requires_grad_()
F.conv2d(xg, wg, padding=1).square().sum().backward()
xc = x.clone().requires_grad_(); wc = w.clone().requires_grad_()
F.conv2d(xc, wc, padding=1).square().sum().backward()
verifica("conv2d grad pesi", wg.grad, wc.grad, 1e-4)

for cls in (torch.nn.LSTM, torch.nn.GRU):
    torch.manual_seed(1)
    r = cls(16, 64, num_layers=2, batch_first=True)
    xs = torch.randn(32, 40, 16)
    rg = cls(16, 64, num_layers=2, batch_first=True).cuda(); rg.load_state_dict(r.state_dict())
    yc, _ = r(xs); yc.square().sum().backward()
    yg, _ = rg(xs.cuda()); yg.square().sum().backward()
    verifica(f"{cls.__name__} 2 strati uscita (MIOpen)", yg, yc, 1e-4)
    verifica(f"{cls.__name__} grad primo peso", rg.weight_ih_l0.grad, r.weight_ih_l0.grad, 1e-3)

a = torch.randn(1024, 1024); bb = torch.randn(1024, 1024)
ref = (a.double() @ bb.double())
verifica("matmul fp16 1024", (a.half().cuda() @ bb.half().cuda()), ref, 2e-2)
verifica("matmul fp32 1024", (a.cuda() @ bb.cuda()), ref, 1e-5)
x3 = torch.randn(64, 48, 2000); y3 = torch.randn(64, 2000, 40)
verifica("bmm 64 x (48x2000 @ 2000x40)", torch.bmm(x3.cuda(), y3.cuda()), torch.bmm(x3.double(), y3.double()), 1e-5)

lin = torch.nn.Linear(2560, 4096); xin = torch.randn(512, 2560)
lg = torch.nn.Linear(2560, 4096).cuda(); lg.load_state_dict(lin.state_dict())
lin(xin).square().mean().backward(); lg(xin.cuda()).square().mean().backward()
verifica("Linear 2560->4096 grad pesi", lg.weight.grad, lin.weight.grad, 1e-4)

xa = torch.randn(4096, 4096, device="cuda"); xb = torch.randn(4096, 4096, device="cuda")
xh, yh = xa.half(), xb.half()
wl = torch.randn(36000, 96, device="cuda"); gl = torch.randn(36000, 32, device="cuda")
print("tempi ms: fp32 4096^3 %.2f | fp16 4096^3 %.2f | dW 32x96 k=36000 %.3f" % (
    tempo(lambda: xa @ xb), tempo(lambda: xh @ yh), tempo(lambda: gl.t() @ wl)))
print("ESITO:", "tutte ok" if not fallite else f"{fallite} fallite")
