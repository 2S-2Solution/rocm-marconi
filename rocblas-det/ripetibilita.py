"""Ripetibilita' al bit di un piccolo addestramento, con il ponte e senza.

Una GRU a 2 strati (16 -> 64), uno strato lineare 64 -> 64 su ogni passo e una testa lineare; 3000 sequenze di 24
passi, lotti da 256, Adam, 3 epoche. I gradienti dei pesi sono GEMM strette e lunghe (192 x 64 e 64 x 64 con
k = lotto x passi = 6144), proprio quelle che rocBLAS somma con le atomiche. Si addestra
TRE volte con lo stesso seme e si contano i parametri diversi al bit fra un giro e l'altro. La modalita' deterministica
di PyTorch resta SPENTA.

    python ripetibilita.py            due processi figli: ROCBLAS_DET=0 (ponte passante = rocBLAS originale) e =1
    python ripetibilita.py --figlio   un solo processo, con l'ambiente che trova
"""
import os
import subprocess
import sys
import time


def addestra(seme=0):
    import torch
    import torch.nn as nn
    torch.manual_seed(seme)
    g = torch.Generator().manual_seed(7)
    X = torch.randn(3000, 24, 16, generator=g)
    y = torch.randn(3000, 1, generator=g)

    class Rete(nn.Module):
        def __init__(self):
            super().__init__()
            self.rnn = nn.GRU(16, 64, num_layers=2, batch_first=True)
            self.passo = nn.Linear(64, 64)
            self.testa = nn.Linear(64, 1)

        def forward(self, x):
            return self.testa(torch.relu(self.passo(self.rnn(x)[0])).mean(1))

    rete = Rete().cuda()
    opt = torch.optim.Adam(rete.parameters(), lr=1e-3)
    Xg, yg = X.cuda(), y.cuda()
    ordine = torch.Generator().manual_seed(seme)
    for _ in range(3):
        perm = torch.randperm(len(X), generator=ordine)
        for i in range(0, len(X), 256):
            idx = perm[i:i + 256].cuda()
            opt.zero_grad()
            nn.functional.mse_loss(rete(Xg[idx]), yg[idx]).backward()
            opt.step()
    torch.cuda.synchronize()
    return [p.detach().cpu().clone() for p in rete.parameters()]


def figlio():
    import torch
    torch.use_deterministic_algorithms(False)
    t = time.time()
    giri = [addestra() for _ in range(3)]
    s = time.time() - t
    a, b, c = giri
    d_ab = sum(int(not torch.equal(p, q)) for p, q in zip(a, b))
    d_bc = sum(int(not torch.equal(p, q)) for p, q in zip(b, c))
    scarto = max(float((p - q).abs().max()) for p, q in zip(a, b))
    print("ROCBLAS_DET=%s | parametri diversi al bit: giro1-giro2 %d, giro2-giro3 %d su %d | scarto max %.1e | %.1f s"
          % (os.environ.get("ROCBLAS_DET", "-"), d_ab, d_bc, len(a), scarto, s), flush=True)


if __name__ == "__main__":
    if "--figlio" in sys.argv:
        figlio()
    else:
        for v in ("0", "1"):
            env = dict(os.environ, ROCBLAS_DET=v)
            subprocess.run([sys.executable, os.path.abspath(__file__), "--figlio"], env=env, check=False)
