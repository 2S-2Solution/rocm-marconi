"""GEMM fp32 a somma divisa DETERMINISTICA per gfx906, lato Python (2 Solution, 11 dic 2026).

Il kernel sta in splitk_kernel.hip (lo stesso che la DLL rocblas_det incorpora). Qui: compilazione con hipRTC,
scelta del piano (tessere e pezzi) e lancio sul flusso torch corrente. La regola del piano e' la stessa della DLL.

    import splitk_det
    splitk_det.gemm(ta, tb, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc)   # puntatori interi
    splitk_det.codice_oggetto()                                           # bytes del codice per gfx906
"""
import ctypes
import os
import threading

import torch

vp = ctypes.c_void_p
QUI = os.path.dirname(os.path.abspath(__file__))
BLOCCHI_OBIETTIVO = 240      # 60 CU x 4
PEZZO_MIN = 256              # somma minima per pezzo
S_MAX = 64

_lock = threading.Lock()
_rtc = _hip = _mod = _codice = None
_funzioni = {}
_contatori = {}


def _carica_rtc():
    global _rtc
    if _rtc is None:
        # HIPRTC_DLL = percorso completo; altrimenti la hipRTC accanto a torch; altrimenti quelle nel PATH
        lib = os.path.join(os.path.dirname(torch.__file__), "lib")
        nomi = ("hiprtc07013.dll", "hiprtc0507.dll")
        cand = [os.environ.get("HIPRTC_DLL", "")] + [os.path.join(lib, n) for n in nomi]
        cand += [os.path.join(c, n) for c in os.environ.get("PATH", "").split(os.pathsep) if c for n in nomi]
        for p in cand:
            if p and os.path.exists(p):
                k32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
                k32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, vp, ctypes.c_ulong]
                k32.LoadLibraryExW.restype = vp
                _rtc = ctypes.CDLL(p, handle=k32.LoadLibraryExW(p, None, 0x8))
                break
        else:
            raise RuntimeError("nessuna hipRTC: impostare HIPRTC_DLL")
    return _rtc


def codice_oggetto():
    """Compila splitk_kernel.hip per gfx906 (tutte le 16 varianti) e restituisce il codice oggetto."""
    global _codice
    with _lock:
        if _codice is None:
            rtc = _carica_rtc()
            sorgente = open(os.path.join(QUI, "splitk_kernel.hip"), encoding="utf-8").read()
            prog = vp()
            assert rtc.hiprtcCreateProgram(ctypes.byref(prog), sorgente.encode(), b"splitk_kernel.hip", 0, None, None) == 0
            opz = [b"--offload-arch=gfx906", b"-O3"]
            if rtc.hiprtcCompileProgram(prog, len(opz), (ctypes.c_char_p * len(opz))(*opz)) != 0:
                n = ctypes.c_size_t(); rtc.hiprtcGetProgramLogSize(prog, ctypes.byref(n))
                b = ctypes.create_string_buffer(n.value); rtc.hiprtcGetProgramLog(prog, b)
                raise RuntimeError(b.value.decode(errors="replace"))
            n = ctypes.c_size_t(); rtc.hiprtcGetCodeSize(prog, ctypes.byref(n))
            b = ctypes.create_string_buffer(n.value); rtc.hiprtcGetCode(prog, b)
            _codice = b.raw[:n.value]
    return _codice


def _funzione(ta, tb, rm, rn):
    global _hip, _mod
    nome = f"splitk_{ta}{tb}{rm}{rn}"
    codice = codice_oggetto()
    with _lock:
        if nome not in _funzioni:
            if _hip is None:
                _hip = ctypes.CDLL("amdhip64.dll")
                _hip.hipModuleLaunchKernel.argtypes = [vp] + [ctypes.c_uint] * 7 + [vp, vp, vp]
            if _mod is None:
                _mod = vp()
                assert _hip.hipModuleLoadData(ctypes.byref(_mod), codice) == 0
            f = vp()
            assert _hip.hipModuleGetFunction(ctypes.byref(f), _mod, nome.encode()) == 0
            _funzioni[nome] = f
        return _funzioni[nome]


def piano(m, n, k):
    """Tessere (16 RM x 16 RN), pezzi S e lunghezza del pezzo: stessa regola della DLL."""
    rm = 2 if m <= 32 else 4
    rn = 2 if n <= 32 else 4
    tm, tn = -(-m // (16 * rm)), -(-n // (16 * rn))
    S = max(1, min(S_MAX, -(-BLOCCHI_OBIETTIVO // (tm * tn)), k // PEZZO_MIN))
    chunk = -(-k // S)
    chunk = -(-chunk // 32) * 32
    S = -(-k // chunk)
    return rm, rn, tm, tn, S, chunk


def prepara(ta, tb, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc, D=None, ldd=None):
    """Prepara una volta gli argomenti; restituisce lancia() (per i cicli di misura) e S."""
    D, ldd = (C, ldc) if D is None else (D, ldd)
    rm, rn, tm, tn, S, chunk = piano(m, n, k)
    f = _funzione(ta, tb, rm, rn)
    dev = torch.cuda.current_device()
    stream = torch.cuda.current_stream()
    tessere = tm * tn
    P = torch.empty(max(1, S * tessere * 256 * rm * rn if S > 1 else 1), dtype=torch.float32, device="cuda")
    cnt = _contatori.get((dev, stream.cuda_stream))
    if cnt is None or cnt.numel() < tessere:
        cnt = torch.zeros(max(tessere, 4096), dtype=torch.int32, device="cuda")
        _contatori[(dev, stream.cuda_stream)] = cnt
    arg = [ctypes.c_int(m), ctypes.c_int(n), ctypes.c_int(k), ctypes.c_float(alpha), ctypes.c_float(beta),
           vp(A), ctypes.c_longlong(lda), vp(B), ctypes.c_longlong(ldb), vp(C), ctypes.c_longlong(ldc),
           vp(D), ctypes.c_longlong(ldd), vp(P.data_ptr()), vp(cnt.data_ptr()), ctypes.c_int(S), ctypes.c_int(chunk)]
    a = (vp * len(arg))(*[ctypes.cast(ctypes.byref(v), vp) for v in arg])
    s = vp(stream.cuda_stream)
    lancio = _hip.hipModuleLaunchKernel

    def lancia(_tieni=(P, cnt, arg)):
        rc = lancio(f, tm, tn, S, 256, 1, 1, 0, s, a, None)
        if rc != 0:
            raise RuntimeError(f"hipModuleLaunchKernel rc={rc}")
    return lancia, S


def gemm(ta, tb, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc, D=None, ldd=None):
    lancia, S = prepara(ta, tb, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc, D, ldd)
    lancia()
    return S
