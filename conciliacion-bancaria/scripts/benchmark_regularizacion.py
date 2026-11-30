"""Prueba de rendimiento del generador de regularizaciones (fase 8) con datos sintéticos.

Uso:  python scripts/benchmark_regularizacion.py PROPUESTAS MOVIMIENTOS [directorio_temporal]

Inserta MOVIMIENTOS líneas de diario (balance grande), genera un lote de PROPUESTAS reclasificaciones (validación individual y
global incluidas), simula el escenario con todas ellas (balance ajustado, estados e indicadores), repite la simulación
(reutilización incremental) e informa tiempos reales y memoria máxima del proceso."""
import os
import resource
import sys
import tempfile
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main(n_prop: int, n_mov: int, carpeta: str | None):
    carpeta = carpeta or tempfile.mkdtemp(prefix="bench8_")
    os.environ["CONCILIACION_DATA_DIR"] = carpeta
    from app.core import config, database
    config.DATA_DIR = Path(carpeta)
    database.configurar(f"sqlite:///{carpeta}/bench.db")
    database.init_db()
    from sqlalchemy import insert
    from app.core.database import SessionLocal
    from app.models import CuentaContable, Empresa, LineaDiario, LoteContable
    from app.regularizacion import catalogo, masivo, simulador

    t0 = time.perf_counter()
    with SessionLocal() as db:
        emp = Empresa(ruc="20609876540", razon_social="Benchmark SAC")
        db.add(emp)
        db.flush()
        cuentas = ["104101", "1212", "4212", "40111", "5011", "6311", "6361", "6391", "7011", "9411", "791"]
        for c in cuentas:
            db.add(CuentaContable(empresa_id=emp.id, codigo=c, descripcion=f"Cuenta {c}", admite_movimiento=True, activa=True))
        lote = LoteContable(empresa_id=emp.id, tipo_informacion="DIARIO", ejercicio=2026, nombre_archivo="bench.csv", hash_archivo="c" * 64,
                            usuario="bench", registros_importados=n_mov)
        db.add(lote)
        db.flush()
        filas = []
        for i in range(n_mov // 2):
            p = i % 12 + 1
            imp = Decimal(100 + (i % 997))
            base = dict(lote_id=lote.id, empresa_id=emp.id, ejercicio=2026, periodo=p, fecha_contable=date(2026, p, i % 28 + 1), subdiario="11",
                        numero_asiento=f"B{i}", moneda="PEN")
            filas.append({**base, "numero_linea": 1, "cuenta": "6311", "debe_mn": imp, "haber_mn": 0, "centro_costo": f"CC{i % 12}", "glosa": "SERVICIO"})
            filas.append({**base, "numero_linea": 2, "cuenta": "4212", "debe_mn": 0, "haber_mn": imp, "documento_tercero": f"20{100000000 + i % 300:09d}",
                          "tipo_documento": "01", "serie": "F001", "numero_documento": str(i)})
            if len(filas) >= 20000:
                db.execute(insert(LineaDiario), filas)
                filas = []
        if filas:
            db.execute(insert(LineaDiario), filas)
        catalogo.sembrar(db)
        db.commit()
        t1 = time.perf_counter()
        items = [{"cuenta_origen": "6311", "cuenta_destino": "6361", "importe": f"{1 + i / 100:.2f}", "centro_costo": "CC1",
                  "glosa": f"Reclasificación {i}"} for i in range(n_prop)]
        lt = masivo.crear_lote(db, emp.id, "bench", "RECLASIFICACION", items, "INDIVIDUAL", 2026, 12)
        db.commit()
        r = masivo.ejecutar(db, lt.id)
        t2 = time.perf_counter()
        esc = simulador.crear_escenario(db, emp.id, "bench", {"tipo": "CIERRE_ANUAL", "ejercicio": 2026, "desde": 1, "hasta": 12})
        db.commit()
        s = simulador.ejecutar_escenario(db, emp.id, esc.id, "bench")
        db.commit()
        t3 = time.perf_counter()
        s2 = simulador.ejecutar_escenario(db, emp.id, esc.id, "bench")
        t4 = time.perf_counter()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(f"movimientos={n_mov} propuestas={r['generadas']} estado_lote={r['estado']} errores={r['errores']} "
              f"insercion={t1 - t0:.1f}s lote={t2 - t1:.1f}s ({(t2 - t1) / max(r['generadas'], 1) * 1000:.1f} ms/propuesta) "
              f"simulacion={t3 - t2:.1f}s propuestas_simuladas={len(s['codigos'])} cuadra={s['integridad']['ajustes_cuadran']} "
              f"resimulacion={t4 - t3:.2f}s reutilizada={s2['reutilizado']} memoria_max={rss:.0f}MB")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10000, int(sys.argv[2]) if len(sys.argv) > 2 else 200000,
         sys.argv[3] if len(sys.argv) > 3 else None)
