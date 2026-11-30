"""Análisis horizontal, vertical, comparación de periodos equivalentes y detección de cuentas estacionales o recurrentes.

Horizontal: variación absoluta = importe comparado − importe base; variación % = variación / |base| × 100 (base cero: «no
aplicable»). Convención para saldos negativos (acreedores): se usa el valor absoluto de la base, por lo que el signo del
porcentaje sigue al del cambio del saldo con signo. Vertical: participación sobre una base configurable; no se calcula si la
base no existe o no es apropiada (cero o de signo contrario al esperado); el cambio entre periodos se muestra en puntos
porcentuales. Se distinguen saldos a una fecha, movimientos del periodo y movimientos acumulados."""
import calendar
import statistics
from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.comparador.base import CERO, pct

MEDIDAS = ("SALDO", "MOVIMIENTO", "ACUMULADO")
RUBROS_V = {"ACTIVO_CORRIENTE": ["10", "11", "12", "13", "14", "16", "17", "18", "19", "2"], "ACTIVO_NO_CORRIENTE": ["3"],
            "PASIVO_CORRIENTE": ["40", "41", "42", "43", "44", "46", "47", "48"], "PASIVO_NO_CORRIENTE": ["45", "49"], "PATRIMONIO": ["5"],
            "INGRESOS": ["70", "71", "72", "73", "74", "75", "76", "77"], "COSTOS": ["69"], "GASTOS": ["60", "61", "62", "63", "64", "65", "66",
                                                                                                     "67", "68"]}
BASES = {"ACTIVOS_TOTALES": ("ACTIVO_CORRIENTE", "ACTIVO_NO_CORRIENTE"), "PASIVO_MAS_PATRIMONIO": ("PASIVO_CORRIENTE", "PASIVO_NO_CORRIENTE", "PATRIMONIO"),
         "INGRESOS_NETOS": ("INGRESOS",), "TOTAL_GASTOS": ("GASTOS",), "TOTAL_COSTOS": ("COSTOS",)}
SIGNO = {"ACTIVO_CORRIENTE": 1, "ACTIVO_NO_CORRIENTE": 1, "PASIVO_CORRIENTE": -1, "PASIVO_NO_CORRIENTE": -1, "PATRIMONIO": -1, "INGRESOS": -1,
         "COSTOS": 1, "GASTOS": 1}


def valor(x: dict, medida: str) -> Decimal:
    if medida == "MOVIMIENTO":
        return x["debe"] - x["haber"]
    return x["sf"]


def horizontal(fa: dict, fb: dict, medida="SALDO", tol_pct=Decimal("10"), materialidad: Decimal | None = None) -> list[dict]:
    out = []
    for c in sorted(set(fa) | set(fb)):
        a = valor(fa[c], medida) if c in fa else None
        b = valor(fb[c], medida) if c in fb else None
        base, comp = a or CERO, b or CERO
        var = comp - base
        p = pct(comp, base)
        if a is None or (base == 0 and comp != 0):
            clas = "CUENTA_NUEVA"
        elif b is None or (comp == 0 and base != 0 and medida != "SALDO"):
            clas = "SIN_MOVIMIENTO"
        elif base and comp and (base > 0) != (comp > 0):
            clas = "CAMBIO_NATURALEZA"
        elif p is not None and p >= tol_pct:
            clas = "INCREMENTO_SIGNIFICATIVO"
        elif p is not None and p <= -tol_pct:
            clas = "DISMINUCION_SIGNIFICATIVA"
        else:
            clas = "DENTRO_TOLERANCIA" if var else "SIN_VARIACION"
        out.append({"cuenta": c, "descripcion": (fa.get(c) or fb.get(c) or {}).get("descripcion"), "base": base, "comparado": comp,
                    "variacion": var, "variacion_pct": p, "pct_aplicable": p is not None, "clasificacion": clas,
                    "material": bool(materialidad and abs(var) >= materialidad),
                    "tendencia": "CRECIENTE" if var > 0 else "DECRECIENTE" if var < 0 else "ESTABLE"})
    return out


def rubros(agg: dict) -> dict:
    r = defaultdict(lambda: CERO)
    for c, x in agg.items():
        for rb, prefs in RUBROS_V.items():
            if any(c.startswith(p) for p in prefs):
                r[rb] += x["sf"]
                break
    return {k: v * SIGNO[k] for k, v in r.items()}


def vertical(agg_a: dict, agg_b: dict, base_a="ACTIVOS_TOTALES", base_resultados="INGRESOS_NETOS") -> dict:
    ra, rb = rubros(agg_a), rubros(agg_b)
    filas = []
    for rubro in RUBROS_V:
        base_k = base_resultados if rubro in ("INGRESOS", "COSTOS", "GASTOS") else (base_a if rubro.startswith("ACTIVO") else "PASIVO_MAS_PATRIMONIO")
        ba = sum((ra.get(x, CERO) for x in BASES[base_k]), CERO)
        bb = sum((rb.get(x, CERO) for x in BASES[base_k]), CERO)
        va, vb = ra.get(rubro, CERO), rb.get(rubro, CERO)
        pa = (va / ba * 100).quantize(Decimal("0.01")) if ba > 0 else None   # base inexistente o inapropiada (≤ 0): no se calcula
        pb = (vb / bb * 100).quantize(Decimal("0.01")) if bb > 0 else None
        filas.append({"rubro": rubro, "base": base_k, "importe_a": va, "importe_b": vb, "participacion_a": pa, "participacion_b": pb,
                      "cambio_pp": (pb - pa) if pa is not None and pb is not None else None,
                      "nota": None if pa is not None and pb is not None else "Base inexistente o inapropiada: porcentaje no calculado."})
    return {"filas": filas, "bases": {"activos": base_a, "resultados": base_resultados},
            "nota": "Preparado para los estados financieros de la fase 10: los rubros siguen el PCGE por defecto."}


# ------------------------------------------------------------------ periodos equivalentes
def rango(tipo: str, ejercicio: int, periodo: int) -> tuple[tuple, tuple, str | None]:
    """((ej, desde, hasta) base, (ej, desde, hasta) comparado, advertencia de duración)."""
    if tipo == "MES_ANTERIOR":
        b = (ejercicio, periodo - 1, periodo - 1) if periodo > 1 else (ejercicio - 1, 12, 12)
        return b, (ejercicio, periodo, periodo), None
    if tipo == "MISMO_MES_ANIO_ANTERIOR":
        return (ejercicio - 1, periodo, periodo), (ejercicio, periodo, periodo), None
    if tipo == "TRIMESTRE":
        q = (periodo - 1) // 3
        b = (ejercicio, q * 3 - 2, q * 3) if q else (ejercicio - 1, 10, 12)
        return b, (ejercicio, q * 3 + 1, q * 3 + 3), None
    if tipo == "SEMESTRE":
        s_ = 0 if periodo <= 6 else 1
        b = (ejercicio, 1, 6) if s_ else (ejercicio - 1, 7, 12)
        return b, (ejercicio, s_ * 6 + 1, s_ * 6 + 6), None
    if tipo == "EJERCICIO":
        return (ejercicio - 1, 1, 12), (ejercicio, 1, 12), None
    if tipo == "ACUMULADO":
        return (ejercicio - 1, 1, periodo), (ejercicio, 1, periodo), None
    raise ValueError("Tipo de periodo no válido")


def advertencia_duracion(ra: tuple, rb: tuple) -> str | None:
    da, db = ra[2] - ra[1] + 1, rb[2] - rb[1] + 1
    if da != db:
        return f"Se comparan periodos de distinta duración ({da} y {db} meses): las variaciones de movimientos no son homogéneas."
    dias = lambda r: sum(calendar.monthrange(r[0], m)[1] for m in range(r[1], r[2] + 1))
    if dias(ra) != dias(rb):
        return f"Los periodos tienen distinto número de días ({dias(ra)} y {dias(rb)})."
    return None


def estacionalidad(movs: list[dict]) -> list[dict]:
    """Cuentas recurrentes (movimiento en ≥ 10 meses) y estacionales (meses con movimiento > 2 × el promedio)."""
    por = defaultdict(lambda: defaultdict(lambda: CERO))
    for m in movs:
        if m.get("periodo") and 1 <= int(m["periodo"]) <= 12:
            por[m["cuenta"]][int(m["periodo"])] += abs(m["debe"] - m["haber"])
    out = []
    for c, meses in por.items():
        vals = [float(meses.get(i, 0)) for i in range(1, 13)]
        activos = sum(1 for v in vals if v)
        prom = statistics.mean(vals)
        picos = [i + 1 for i, v in enumerate(vals) if prom and v > 2 * prom]
        tipo = "RECURRENTE" if activos >= 10 and not picos else "ESTACIONAL" if picos and activos >= 2 else "ESPORADICA"
        out.append({"cuenta": c, "meses_con_movimiento": activos, "meses_pico": picos, "tipo": tipo})
    return sorted(out, key=lambda x: x["cuenta"])


def fin(ej, p):
    return date(ej, p, calendar.monthrange(ej, p)[1])
