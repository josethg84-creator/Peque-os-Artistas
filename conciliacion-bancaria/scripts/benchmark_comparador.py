"""Prueba de rendimiento del comparador contable inteligente (fase 9) con datos sintéticos.

Uso:  python scripts/benchmark_comparador.py CUENTAS MOVIMIENTOS [directorio_temporal]

- CUENTAS > 0: genera dos balances (CSV) de CUENTAS cuentas con ~1 % de diferencias, los importa (lectura, mapeo y
  normalización de la fase 2 / 9) y ejecuta la comparación de balances (homologación por identidad, clasificación,
  ocho columnas, validaciones, incidencias).
- MOVIMIENTOS > 0: genera dos diarios (CSV) de MOVIMIENTOS líneas cada uno (asientos de dos líneas con documento y RUC;
  ~0,5 % de documentos omitidos y ~0,5 % de importes distintos en B), los importa y ejecuta la comparación de
  movimientos (vinculación por documento + cuenta homologada, asiento + fecha + importe, sugeridas, omitidos y duplicados).

Se ejecuta además una segunda vez sin cambios (reutilización incremental). Informa tiempos reales y memoria máxima."""
import os
import resource
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def balance(n: int, variar: bool) -> bytes:
    filas = ["Cuenta;Descripcion;Saldo Inicial;Debe;Haber;Saldo Final"]
    for i in range(n):
        c = f"{(i % 9) + 1}{i:07d}"
        si, de, ha = (i % 50) * 10, 100 + i % 997, 50 + i % 311
        if variar and i % 100 == 7:
            de += 25
        filas.append(f"{c};CUENTA {i};{si};{de};{ha};{si + de - ha}")
    return ("\n".join(filas) + "\n").encode()


def diario(n: int, variar: bool) -> bytes:
    filas = ["Subdiario;Asiento;Fecha;Cuenta;RUC;Glosa;Tipo Doc;Serie;Numero;Debe;Haber"]
    for i in range(n // 2):
        if variar and i % 200 == 3:          # documento omitido en B
            continue
        imp = 100 + i % 997
        if variar and i % 200 == 11:         # importe distinto en B
            imp += 5
        p = i % 12 + 1
        f = f"{i % 28 + 1:02d}/{p:02d}/2026"
        ruc = f"20{100000000 + i % 3000:09d}"
        filas.append(f"11;A{i};{f};6311;;SERVICIO {i};;;;{imp};")
        filas.append(f"11;A{i};{f};4212;{ruc};FACTURA {i};01;F{i % 50:03d};{i};;{imp}")
    return ("\n".join(filas) + "\n").encode()


def main(n_cuentas: int, n_mov: int, carpeta: str | None):
    carpeta = carpeta or tempfile.mkdtemp(prefix="bench9_")
    os.environ["CONCILIACION_DATA_DIR"] = carpeta
    from app.core import config, database
    config.DATA_DIR = Path(carpeta)
    database.configurar(f"sqlite:///{carpeta}/bench.db")
    database.init_db()
    from app.comparador import fuentes as fu, motor as mo, proyectos as pr
    from app.core.database import SessionLocal
    from app.models import Empresa

    contenido, gen, n = ("BALANCE", balance, n_cuentas) if n_cuentas else ("DIARIO", diario, n_mov)
    tipo = "BALANCES" if n_cuentas else "MOVIMIENTOS"
    t0 = time.perf_counter()
    a, b = gen(n, False), gen(n, True)
    t1 = time.perf_counter()
    with SessionLocal() as db:
        emp = Empresa(ruc="20609876540", razon_social="Benchmark SAC")
        db.add(emp)
        db.flush()
        p = pr.crear(db, emp.id, "bench", {"tipo": tipo, "ejercicio": 2026, "periodo": 12, "fecha_corte": "2026-12-31"})
        fa = fu.crear_fuente(db, emp.id, "bench", p.id, {"lado": "A", "contenido": contenido, "origen": "ARCHIVO"})
        fb = fu.crear_fuente(db, emp.id, "bench", p.id, {"lado": "B", "contenido": contenido, "origen": "ARCHIVO"})
        db.commit()
        va = fu.importar_archivo(db, emp.id, "bench", fa, "a.csv", a)
        db.commit()
        t2 = time.perf_counter()
        vb = fu.importar_archivo(db, emp.id, "bench", fb, "b.csv", b)
        db.commit()
        t3 = time.perf_counter()
        print(f"versiones: A {va.registros} registros · B {vb.registros} registros")
        run = mo.crear_ejecucion(db, emp.id, "bench", p.id)
        db.commit()
        rid, pid = run.id, p.id
    t4 = time.perf_counter()
    with SessionLocal() as db:
        mo.ejecutar(db, rid)
    t5 = time.perf_counter()
    with SessionLocal() as db:
        from app.models import EjecucionComparacion
        import json
        r = db.get(EjecucionComparacion, rid)
        ind = json.loads(r.indicadores)
        run2 = mo.crear_ejecucion(db, r.empresa_id, "bench", pid)
        db.commit()
        reutilizada = run2.estado_proceso == "REUTILIZADA"
    t6 = time.perf_counter()
    mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f"comparación {tipo.lower()} · {n:,} {'cuentas' if n_cuentas else 'líneas'} por fuente")
    print(f"  generación de archivos sintéticos: {t1 - t0:.1f} s ({len(a) / 1e6:.1f} MB + {len(b) / 1e6:.1f} MB)")
    print(f"  importación A (lectura + mapeo + normalización): {t2 - t1:.1f} s")
    print(f"  importación B: {t3 - t2:.1f} s")
    print(f"  ejecución de la comparación: {t5 - t4:.1f} s (estado {r.estado_proceso}, duración registrada {r.duracion_ms / 1000:.1f} s)")
    print(f"  segunda ejecución sin cambios: {t6 - t5:.2f} s · reutilizada={reutilizada}")
    print(f"  cuentas comparadas {ind.get('cuentas_comparadas')} · con diferencias {ind.get('cuentas_con_diferencias')} · "
          f"documentos comparados {ind.get('documentos_comparados', '—')} · omitidos {ind.get('documentos_omitidos', '—')} · "
          f"incidencias {ind.get('incidencias', {}).get('nuevas')}")
    print(f"  memoria máxima del proceso: {mem:.0f} MB")


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)
