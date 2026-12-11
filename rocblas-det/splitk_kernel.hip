/* GEMM fp32 a somma divisa DETERMINISTICA per gfx906 (agente Rocm, 11 dic 2026).
   D = alpha op(A) op(B) + beta C, colonna-maggiore come BLAS (C e D possono coincidere).
   Griglia: tessere_m x tessere_n x S pezzi di k. Ogni gruppo somma il suo pezzo nell'ordine di k e lo scrive in P;
   l'ultimo gruppo che arriva sulla tessera (contatore atomico intero: l'ordine di arrivo non conta) somma i pezzi
   sempre nell'ordine s = 0..S-1, applica alpha e beta, scrive D e azzera il contatore. Risultato uguale al bit a
   ogni esecuzione, a parita' di S. */
#define KB 32

template <int TA, int TB, int RM, int RN>
__device__ __forceinline__ void corpo(int m, int n, int k, float alpha, float beta,
                                      const float* __restrict__ A, long long lda,
                                      const float* __restrict__ B, long long ldb,
                                      const float* C, long long ldc, float* D, long long ldd,
                                      float* P, unsigned* cnt, int S, int chunk)
{
    constexpr int TM = 16 * RM, TN = 16 * RN;
    constexpr int NA = TM * KB / 256, NB = TN * KB / 256;
    __shared__ float As[KB][TM + 1];
    __shared__ float Bs[KB][TN + 1];
    __shared__ int ultimo;
    const int tid = threadIdx.x, tx = tid & 15, ty = tid >> 4;
    const int tm = blockIdx.x, tn = blockIdx.y, s = blockIdx.z;
    const int i0 = tm * TM, j0 = tn * TN;
    const int p0 = s * chunk;
    const int p1 = min(k, p0 + chunk);
    float acc[RM][RN];
#pragma unroll
    for (int i = 0; i < RM; i++)
#pragma unroll
        for (int j = 0; j < RN; j++) acc[i][j] = 0.f;
    float ra[NA], rb[NB];

    /* op(A)(i, p): TA=0 -> A[i + p lda] (contigua su i); TA=1 -> A[p + i lda] (contigua su p)
       op(B)(p, j): TB=0 -> B[p + j ldb] (contigua su p); TB=1 -> B[j + p ldb] (contigua su j) */
    auto carica = [&](int pb) {
#pragma unroll
        for (int r = 0; r < NA; r++) {
            const int idx = tid + 256 * r; int i, p;
            if (TA == 0) { i = idx % TM; p = idx / TM; } else { p = idx % KB; i = idx / KB; }
            const int gi = i0 + i, gp = pb + p;
            ra[r] = (gi < m && gp < p1) ? ((TA == 0) ? A[gi + (long long)gp * lda] : A[gp + (long long)gi * lda]) : 0.f;
        }
#pragma unroll
        for (int r = 0; r < NB; r++) {
            const int idx = tid + 256 * r; int j, p;
            if (TB == 1) { j = idx % TN; p = idx / TN; } else { p = idx % KB; j = idx / KB; }
            const int gj = j0 + j, gp = pb + p;
            rb[r] = (gj < n && gp < p1) ? ((TB == 0) ? B[gp + (long long)gj * ldb] : B[gj + (long long)gp * ldb]) : 0.f;
        }
    };

    carica(p0);
    for (int pb = p0; pb < p1; pb += KB) {
#pragma unroll
        for (int r = 0; r < NA; r++) {
            const int idx = tid + 256 * r; int i, p;
            if (TA == 0) { i = idx % TM; p = idx / TM; } else { p = idx % KB; i = idx / KB; }
            As[p][i] = ra[r];
        }
#pragma unroll
        for (int r = 0; r < NB; r++) {
            const int idx = tid + 256 * r; int j, p;
            if (TB == 1) { j = idx % TN; p = idx / TN; } else { p = idx % KB; j = idx / KB; }
            Bs[p][j] = rb[r];
        }
        __syncthreads();
        if (pb + KB < p1) carica(pb + KB);
#pragma unroll 8
        for (int p = 0; p < KB; p++) {
            float a[RM], b[RN];
#pragma unroll
            for (int i = 0; i < RM; i++) a[i] = As[p][ty + 16 * i];
#pragma unroll
            for (int j = 0; j < RN; j++) b[j] = Bs[p][tx + 16 * j];
#pragma unroll
            for (int i = 0; i < RM; i++)
#pragma unroll
                for (int j = 0; j < RN; j++) acc[i][j] = __builtin_fmaf(a[i], b[j], acc[i][j]);
        }
        __syncthreads();
    }

    if (S == 1) {
#pragma unroll
        for (int i = 0; i < RM; i++)
#pragma unroll
            for (int j = 0; j < RN; j++) {
                const int gi = i0 + ty + 16 * i, gj = j0 + tx + 16 * j;
                if (gi < m && gj < n) {
                    const float v = alpha * acc[i][j];
                    D[gi + (long long)gj * ldd] = (beta == 0.f) ? v : __builtin_fmaf(beta, C[gi + (long long)gj * ldc], v);
                }
            }
        return;
    }

    const long long tessere = (long long)gridDim.x * gridDim.y;
    const long long tessera = (long long)tn * gridDim.x + tm;
    float* Ps = P + ((long long)s * tessere + tessera) * (TM * TN);
#pragma unroll
    for (int i = 0; i < RM; i++)
#pragma unroll
        for (int j = 0; j < RN; j++) Ps[(ty + 16 * i) * TN + tx + 16 * j] = acc[i][j];
    __threadfence();
    __syncthreads();
    if (tid == 0) ultimo = (atomicAdd(&cnt[tessera], 1u) == (unsigned)(S - 1));
    __syncthreads();
    if (!ultimo) return;
    __threadfence();
    const volatile float* Pv = P;
#pragma unroll
    for (int i = 0; i < RM; i++)
#pragma unroll
        for (int j = 0; j < RN; j++) {
            const int l = (ty + 16 * i) * TN + tx + 16 * j;
            float somma = 0.f;
            for (int q = 0; q < S; q++) somma += Pv[((long long)q * tessere + tessera) * (TM * TN) + l];
            const int gi = i0 + ty + 16 * i, gj = j0 + tx + 16 * j;
            if (gi < m && gj < n) {
                const float v = alpha * somma;
                D[gi + (long long)gj * ldd] = (beta == 0.f) ? v : __builtin_fmaf(beta, C[gi + (long long)gj * ldc], v);
            }
        }
    if (tid == 0) cnt[tessera] = 0u;
}

#define VARIANTE(TA, TB, RM, RN)                                                                                   \
    extern "C" __global__ __launch_bounds__(256) void splitk_##TA##TB##RM##RN(                                     \
        int m, int n, int k, float alpha, float beta, const float* A, long long lda, const float* B, long long ldb, \
        const float* C, long long ldc, float* D, long long ldd, float* P, unsigned* cnt, int S, int chunk)          \
    { corpo<TA, TB, RM, RN>(m, n, k, alpha, beta, A, lda, B, ldb, C, ldc, D, ldd, P, cnt, S, chunk); }
#define QUATTRO(TA, TB) VARIANTE(TA, TB, 2, 2) VARIANTE(TA, TB, 2, 4) VARIANTE(TA, TB, 4, 2) VARIANTE(TA, TB, 4, 4)
QUATTRO(0, 0)
QUATTRO(0, 1)
QUATTRO(1, 0)
QUATTRO(1, 1)
