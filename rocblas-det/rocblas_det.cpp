// rocblas_det: DLL ponte davanti a rocBLAS per GEMM fp32 ripetibili al bit su gfx906 (2 Solution, 11 dic 2026).
// Due costruzioni dallo stesso sorgente: La Ruota 2.5 (rocBLAS 5.7, originale rocblas_ruota57.dll, predefinita) e
// La Ruota 2.15 (rocBLAS della ROCm 10.1, originale rocblas_ruota101.dll: costruisci.cmd ... rocblas_ruota101).
//
// Si chiama rocblas.dll e sta nella cartella dell'originale, rinominato come dice ORIGINALE. Tutte le funzioni che
// non tocca sono inoltrate dal linker (rocblas.def). Ne intercetta quattro:
//   rocblas_create_handle, rocblas_set_atomics_mode: le atomiche restano sempre vietate (GEMM split-K di Tensile
//     con addizioni atomiche = risultato che cambia a ogni esecuzione);
//   rocblas_sgemm, rocblas_gemm_ex (solo fp32): le forme strette e lunghe (gradienti dei pesi) vanno al kernel
//     splitk_kernel.hip, che divide la somma e la ricompone in ordine fisso: ripetibile e piu' veloce di Tensile.
// Variabili: ROCBLAS_DET=0 tutto spento (passaggio puro); ROCBLAS_DET_KERNEL=0 solo atomiche vietate;
//            ROCBLAS_DET_LOG=1 scrive su stderr ogni forma instradata (una volta per forma).
#include <windows.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <mutex>
#include <set>
#include <tuple>

#include "ponte_conf.h"  // generato da genera.py: ORIGINALE (L"rocblas_ruota57.dll"...) e HIP_DLL (L"amdhip64.dll"...)

#include "splitk_co.h"   // static const unsigned char SPLITK_CO[]; static const size_t SPLITK_CO_LEN;

typedef int rocblas_status;
typedef void* rocblas_handle;
typedef int rocblas_int;
typedef int rocblas_operation;
typedef int rocblas_datatype;
typedef int rocblas_gemm_algo;
typedef int rocblas_atomics_mode;
typedef int rocblas_pointer_mode;
typedef void* hipStream_t;
typedef void* hipModule_t;
typedef void* hipFunction_t;
typedef int hipError_t;

enum { OP_N = 111, OP_T = 112, OP_C = 113, F32 = 151, ATOM_NO = 0, PTR_HOST = 0, OK = 0 };
static const int BLOCCHI_OBIETTIVO = 240, PEZZO_MIN = 256, S_MAX = 64;

// ---------- funzioni originali ----------
typedef rocblas_status (*t_create)(rocblas_handle*);
typedef rocblas_status (*t_set_atom)(rocblas_handle, rocblas_atomics_mode);
typedef rocblas_status (*t_get_stream)(rocblas_handle, hipStream_t*);
typedef rocblas_status (*t_get_ptr)(rocblas_handle, rocblas_pointer_mode*);
typedef bool (*t_query)(rocblas_handle);
typedef rocblas_status (*t_sgemm)(rocblas_handle, rocblas_operation, rocblas_operation, rocblas_int, rocblas_int,
                                  rocblas_int, const float*, const float*, rocblas_int, const float*, rocblas_int,
                                  const float*, float*, rocblas_int);
typedef rocblas_status (*t_gemm_ex)(rocblas_handle, rocblas_operation, rocblas_operation, rocblas_int, rocblas_int,
                                    rocblas_int, const void*, const void*, rocblas_datatype, rocblas_int, const void*,
                                    rocblas_datatype, rocblas_int, const void*, const void*, rocblas_datatype,
                                    rocblas_int, void*, rocblas_datatype, rocblas_int, rocblas_datatype,
                                    rocblas_gemm_algo, int32_t, uint32_t);
// ---------- HIP: lo stesso runtime di rocBLAS (amdhip64.dll nella 2.5, lo shim amdhip64_7.dll nella 2.15) ----------
typedef hipError_t (*t_hipModuleLoadData)(hipModule_t*, const void*);
typedef hipError_t (*t_hipModuleGetFunction)(hipFunction_t*, hipModule_t, const char*);
typedef hipError_t (*t_hipModuleLaunchKernel)(hipFunction_t, unsigned, unsigned, unsigned, unsigned, unsigned,
                                              unsigned, unsigned, hipStream_t, void**, void**);
typedef hipError_t (*t_hipMalloc)(void**, size_t);
typedef hipError_t (*t_hipFree)(void*);
typedef hipError_t (*t_hipMemset)(void*, int, size_t);
typedef hipError_t (*t_hipStreamSynchronize)(hipStream_t);
typedef hipError_t (*t_hipGetDevice)(int*);

static struct {
    t_create create; t_set_atom set_atom; t_get_stream get_stream; t_get_ptr get_ptr; t_query query;
    t_sgemm sgemm; t_gemm_ex gemm_ex;
    t_hipModuleLoadData load; t_hipModuleGetFunction getf; t_hipModuleLaunchKernel launch; t_hipMalloc malloc_;
    t_hipFree free_; t_hipMemset memset_; t_hipStreamSynchronize sync; t_hipGetDevice getdev;
} O;

static std::once_flag g_init;
static bool g_attivo = true, g_kernel = true, g_log = false, g_hip_ok = false;
static std::mutex g_mx;

extern "C" IMAGE_DOS_HEADER __ImageBase;

static bool env_zero(const char* n) { const char* v = getenv(n); return v && v[0] == '0'; }

static void inizializza() {
    g_attivo = !env_zero("ROCBLAS_DET");
    g_kernel = g_attivo && !env_zero("ROCBLAS_DET_KERNEL");
    const char* lg = getenv("ROCBLAS_DET_LOG");
    g_log = lg && lg[0] == '1';
    wchar_t p[MAX_PATH];
    GetModuleFileNameW((HMODULE)&__ImageBase, p, MAX_PATH);
    wchar_t* b = wcsrchr(p, L'\\');
    if (b) wcscpy_s(b + 1, MAX_PATH - (b + 1 - p), ORIGINALE);
    HMODULE r = LoadLibraryExW(p, nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!r) { fprintf(stderr, "[rocblas_det] %ls non trovata accanto al ponte\n", ORIGINALE); abort(); }
    O.create = (t_create)GetProcAddress(r, "rocblas_create_handle");
    O.set_atom = (t_set_atom)GetProcAddress(r, "rocblas_set_atomics_mode");
    O.get_stream = (t_get_stream)GetProcAddress(r, "rocblas_get_stream");
    O.get_ptr = (t_get_ptr)GetProcAddress(r, "rocblas_get_pointer_mode");
    O.query = (t_query)GetProcAddress(r, "rocblas_is_device_memory_size_query");
    O.sgemm = (t_sgemm)GetProcAddress(r, "rocblas_sgemm");
    O.gemm_ex = (t_gemm_ex)GetProcAddress(r, "rocblas_gemm_ex");
    if (!O.create || !O.set_atom || !O.get_stream || !O.get_ptr || !O.query || !O.sgemm || !O.gemm_ex) {
        fprintf(stderr, "[rocblas_det] funzioni mancanti in %ls\n", ORIGINALE); abort();
    }
    // lo stesso runtime che importa l'originale (gia' caricato con lui)
    HMODULE h = GetModuleHandleW(HIP_DLL);
    if (!h) h = LoadLibraryW(HIP_DLL);
    if (h) {
        O.load = (t_hipModuleLoadData)GetProcAddress(h, "hipModuleLoadData");
        O.getf = (t_hipModuleGetFunction)GetProcAddress(h, "hipModuleGetFunction");
        O.launch = (t_hipModuleLaunchKernel)GetProcAddress(h, "hipModuleLaunchKernel");
        O.malloc_ = (t_hipMalloc)GetProcAddress(h, "hipMalloc");
        O.free_ = (t_hipFree)GetProcAddress(h, "hipFree");
        O.memset_ = (t_hipMemset)GetProcAddress(h, "hipMemset");
        O.sync = (t_hipStreamSynchronize)GetProcAddress(h, "hipStreamSynchronize");
        O.getdev = (t_hipGetDevice)GetProcAddress(h, "hipGetDevice");
        g_hip_ok = O.load && O.getf && O.launch && O.malloc_ && O.free_ && O.memset_ && O.sync && O.getdev;
    }
    if (!g_hip_ok) g_kernel = false;
    if (g_log)
        fprintf(stderr, "[rocblas_det] attivo=%d kernel=%d hip=%ls\n", (int)g_attivo, (int)g_kernel, HIP_DLL);
}
static inline void init() { std::call_once(g_init, inizializza); }

// ---------- modulo per dispositivo e area di appoggio per (dispositivo, flusso) ----------
struct Modulo { bool provato = false; bool ok = false; hipFunction_t f[16] = {}; };
struct Area { float* P = nullptr; size_t capP = 0; unsigned* cnt = nullptr; size_t capCnt = 0; };
static std::map<int, Modulo> g_mod;
static std::map<std::pair<int, hipStream_t>, Area> g_area;
static std::set<std::tuple<int, int, int, int, int>> g_visti;

static bool funzione(int dev, int ta, int tb, int rm, int rn, hipFunction_t* f) {
    Modulo& M = g_mod[dev];
    if (!M.provato) {
        M.provato = true;
        hipModule_t mod = nullptr;
        if (O.load(&mod, SPLITK_CO) != 0) {
            fprintf(stderr, "[rocblas_det] codice gfx906 non caricabile sul dispositivo %d: solo atomiche vietate\n", dev);
            return false;
        }
        M.ok = true;
        for (int i = 0; i < 16; i++) {
            char nome[32];
            snprintf(nome, sizeof nome, "splitk_%d%d%d%d", (i >> 3) & 1, (i >> 2) & 1, (i & 2) ? 4 : 2, (i & 1) ? 4 : 2);
            if (O.getf(&M.f[i], mod, nome) != 0) { M.ok = false; break; }
        }
    }
    if (!M.ok) return false;
    *f = M.f[(ta << 3) | (tb << 2) | ((rm == 4) << 1) | (rn == 4)];
    return true;
}

static bool area(int dev, hipStream_t s, size_t nP, size_t nCnt, Area** out) {
    Area& A = g_area[{dev, s}];
    if (A.capCnt < nCnt) {
        size_t c = nCnt < 65536 ? 65536 : nCnt;
        if (A.cnt) { O.sync(s); O.free_(A.cnt); A.cnt = nullptr; A.capCnt = 0; }
        if (O.malloc_((void**)&A.cnt, c * sizeof(unsigned)) != 0) return false;
        if (O.memset_(A.cnt, 0, c * sizeof(unsigned)) != 0) return false;
        A.capCnt = c;
    }
    if (A.capP < nP) {
        size_t c = nP < (4u << 20) ? (4u << 20) : nP;   // almeno 16 MB
        if (A.P) { O.sync(s); O.free_(A.P); A.P = nullptr; A.capP = 0; }
        if (O.malloc_((void**)&A.P, c * sizeof(float)) != 0) return false;
        A.capP = c;
    }
    *out = &A;
    return true;
}

// Regola misurata l'11 dic 2026 (Radeon VII, contro rocBLAS con atomiche vietate, fascia.py): con lato maggiore
// <= 256 il kernel nostro vince o pareggia se il lato minore e' <= 32 (k >= 1024), oppure se k >= 8192, oppure se
// k >= 6144 e m n <= 16384. Fuori (lato minore > 32 e k corto) rocBLAS resta meglio di 10-30 us.
static inline bool forma_nostra(int m, int n, int k) {
    const int mx = m > n ? m : n, mn = m < n ? m : n;
    if (k < 1024 || mx > 256) return false;
    return mn <= 32 || k >= 8192 || (k >= 6144 && (long long)m * n <= 16384);
}

// true = calcolato qui; false = da passare a rocBLAS
static bool prova_nostro(rocblas_handle h, rocblas_operation opA, rocblas_operation opB, int m, int n, int k,
                         const float* alpha, const float* A, int lda, const float* B, int ldb, const float* beta,
                         const float* C, int ldc, float* D, int ldd) {
    if (!g_kernel || m <= 0 || n <= 0 || !forma_nostra(m, n, k)) return false;
    if (opA != OP_N && opA != OP_T && opA != OP_C) return false;
    if (opB != OP_N && opB != OP_T && opB != OP_C) return false;
    const int ta = opA != OP_N, tb = opB != OP_N;
    if (lda < (ta ? k : m) || ldb < (tb ? n : k) || ldc < m || ldd < m) return false;   // errori: li dia rocBLAS
    if (!alpha || !beta || !A || !B || !D || (!C && *beta != 0.f)) return false;
    if (O.query(h)) return false;
    rocblas_pointer_mode pm;
    if (O.get_ptr(h, &pm) != OK || pm != PTR_HOST) return false;
    const float al = *alpha, be = *beta;
    if (al == 0.f) return false;
    hipStream_t s = nullptr;
    if (O.get_stream(h, &s) != OK) return false;

    const int rm = m <= 32 ? 2 : 4, rn = n <= 32 ? 2 : 4;
    const int tm = (m + 16 * rm - 1) / (16 * rm), tn = (n + 16 * rn - 1) / (16 * rn);
    int S = (BLOCCHI_OBIETTIVO + tm * tn - 1) / (tm * tn);
    if (S > S_MAX) S = S_MAX;
    if (S > k / PEZZO_MIN) S = k / PEZZO_MIN;
    if (S < 1) S = 1;
    int chunk = (k + S - 1) / S;
    chunk = (chunk + 31) / 32 * 32;
    S = (k + chunk - 1) / chunk;

    std::lock_guard<std::mutex> g(g_mx);
    int dev = 0;
    if (O.getdev(&dev) != 0) return false;
    hipFunction_t f;
    if (!funzione(dev, ta, tb, rm, rn, &f)) { g_kernel = false; return false; }
    Area* ar;
    const size_t nP = (size_t)S * tm * tn * 256 * rm * rn;
    if (!area(dev, s, S > 1 ? nP : 1, (size_t)tm * tn, &ar)) return false;
    if (g_log && g_visti.insert({ta, tb, m, n, k}).second)
        fprintf(stderr, "[rocblas_det] %c%c m=%d n=%d k=%d -> splitk S=%d\n", "NT"[ta], "NT"[tb], m, n, k, S);

    long long llda = lda, lldb = ldb, lldc = ldc, lldd = ldd;
    float* P = ar->P;
    unsigned* cnt = ar->cnt;
    const float* Cin = be == 0.f ? D : C;
    void* arg[] = {&m, &n, &k, (void*)&al, (void*)&be, (void*)&A, &llda, (void*)&B, &lldb, (void*)&Cin, &lldc,
                   (void*)&D, &lldd, &P, &cnt, &S, &chunk};
    return O.launch(f, tm, tn, S, 256, 1, 1, 0, s, arg, nullptr) == 0;
}

// ---------- funzioni esportate ----------
extern "C" __declspec(dllexport) rocblas_status rocblas_create_handle(rocblas_handle* handle) {
    init();
    rocblas_status st = O.create(handle);
    if (st == OK && g_attivo) O.set_atom(*handle, ATOM_NO);
    return st;
}

extern "C" __declspec(dllexport) rocblas_status rocblas_set_atomics_mode(rocblas_handle handle, rocblas_atomics_mode m) {
    init();
    return O.set_atom(handle, g_attivo ? ATOM_NO : m);
}

extern "C" __declspec(dllexport) rocblas_status rocblas_sgemm(rocblas_handle handle, rocblas_operation transA,
        rocblas_operation transB, rocblas_int m, rocblas_int n, rocblas_int k, const float* alpha, const float* A,
        rocblas_int lda, const float* B, rocblas_int ldb, const float* beta, float* C, rocblas_int ldc) {
    init();
    if (handle && g_attivo) {
        O.set_atom(handle, ATOM_NO);
        if (prova_nostro(handle, transA, transB, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc, C, ldc)) return OK;
    }
    return O.sgemm(handle, transA, transB, m, n, k, alpha, A, lda, B, ldb, beta, C, ldc);
}

extern "C" __declspec(dllexport) rocblas_status rocblas_gemm_ex(rocblas_handle handle, rocblas_operation transA,
        rocblas_operation transB, rocblas_int m, rocblas_int n, rocblas_int k, const void* alpha, const void* a,
        rocblas_datatype a_type, rocblas_int lda, const void* b, rocblas_datatype b_type, rocblas_int ldb,
        const void* beta, const void* c, rocblas_datatype c_type, rocblas_int ldc, void* d, rocblas_datatype d_type,
        rocblas_int ldd, rocblas_datatype compute_type, rocblas_gemm_algo algo, int32_t solution_index,
        uint32_t flags) {
    init();
    if (handle && g_attivo) {
        O.set_atom(handle, ATOM_NO);
        if (a_type == F32 && b_type == F32 && c_type == F32 && d_type == F32 && compute_type == F32 &&
            solution_index == 0 && flags == 0 &&
            prova_nostro(handle, transA, transB, m, n, k, (const float*)alpha, (const float*)a, lda,
                         (const float*)b, ldb, (const float*)beta, (const float*)c, ldc, (float*)d, ldd))
            return OK;
    }
    return O.gemm_ex(handle, transA, transB, m, n, k, alpha, a, a_type, lda, b, b_type, ldb, beta, c, c_type, ldc,
                     d, d_type, ldd, compute_type, algo, solution_index, flags);
}
