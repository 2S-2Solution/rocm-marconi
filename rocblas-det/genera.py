"""Prepara la costruzione di rocblas_det: rocblas.def (rimandi a rocblas_ruota57 per tutte le esportazioni tranne le
quattro intercettate) e splitk_co.h (codice gfx906 di splitk_kernel.hip come vettore di byte).
Uso: python genera.py <rocblas.dll originale> [nome dell'originale rinominato, senza .dll; predefinito rocblas_ruota57]
La Ruota 2.15 (rocBLAS della ROCm 10.1): secondo argomento rocblas_ruota101."""
import hashlib, os, re, subprocess, sys

QUI = os.path.dirname(os.path.abspath(__file__))
DUMPBIN = os.environ.get("DUMPBIN", "dumpbin")   # nel PATH dopo vcvars64.bat
INTERCETTATE = {"rocblas_create_handle", "rocblas_set_atomics_mode", "rocblas_sgemm", "rocblas_gemm_ex"}

orig = sys.argv[1]
DEST = sys.argv[2] if len(sys.argv) > 2 else "rocblas_ruota57"
out = subprocess.run([DUMPBIN, "/exports", orig], capture_output=True, text=True).stdout
nomi = []
dentro = False
for r in out.splitlines():
    if re.match(r"\s+ordinal\s+hint\s+RVA\s+name", r):
        dentro = True; continue
    if dentro:
        mm = re.match(r"\s+\d+\s+[0-9A-F]+\s+[0-9A-F]{8}\s+(\S+)", r)
        if mm:
            nomi.append(mm.group(1))
        elif r.strip().startswith("Summary"):
            break
assert len(nomi) > 1000, len(nomi)
mancano = INTERCETTATE - set(nomi)
assert not mancano, mancano
with open(os.path.join(QUI, "rocblas.def"), "w", encoding="ascii", newline="\r\n") as f:
    f.write("LIBRARY rocblas\nEXPORTS\n")
    # prima i nomi C, poi i nomi C++ decorati (che contengono @ e ? e possono confondere il lettore del .def)
    for nm in sorted(nomi, key=lambda x: x.startswith("?")):
        if nm not in INTERCETTATE:
            f.write(f"    {nm} = {DEST}.{nm}\n")
# libreria d'importazione dell'originale: il linker crea un rimando solo se trova il simbolo di destinazione
with open(os.path.join(QUI, DEST + ".def"), "w", encoding="ascii", newline="\r\n") as f:
    f.write(f"LIBRARY {DEST}\nEXPORTS\n")
    for nm in nomi:
        if nm not in INTERCETTATE:
            f.write(f"    {nm}\n")
print("esportazioni:", len(nomi), "rimandi:", len(nomi) - len(INTERCETTATE))

# runtime HIP: quello che importa l'originale (amdhip64.dll per rocBLAS 5.7, amdhip64_7.dll per la 10.1)
dip = subprocess.run([DUMPBIN, "/dependents", orig], capture_output=True, text=True).stdout
hip = [r.strip() for r in dip.splitlines() if re.fullmatch(r"\s*amdhip64\S*\.dll\s*", r, re.I)]
assert len(hip) == 1, hip
with open(os.path.join(QUI, "ponte_conf.h"), "w", encoding="ascii") as f:
    f.write("// generato da genera.py: nome dell'originale rinominato e runtime HIP che importa\n")
    f.write(f'#define ORIGINALE L"{DEST}.dll"\n#define HIP_DLL L"{hip[0]}"\n')
print("originale:", DEST + ".dll", "| runtime HIP:", hip[0])

sys.path.insert(0, QUI)
import splitk_det
co = splitk_det.codice_oggetto()
open(os.path.join(QUI, "splitk_gfx906.co"), "wb").write(co)
with open(os.path.join(QUI, "splitk_co.h"), "w", encoding="ascii") as f:
    f.write("// generato da genera.py da splitk_kernel.hip (gfx906), sha256 %s\n" % hashlib.sha256(co).hexdigest())
    f.write("static const size_t SPLITK_CO_LEN = %d;\nstatic const unsigned char SPLITK_CO[] = {\n" % len(co))
    for i in range(0, len(co), 24):
        f.write("  " + ",".join(str(x) for x in co[i:i + 24]) + ",\n")
    f.write("};\n")
print("codice gfx906:", len(co), "byte, sha256", hashlib.sha256(co).hexdigest()[:16])
