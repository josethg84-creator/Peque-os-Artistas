"""Auditoría de migraciones ERP: registro del proyecto de migración y controles de validación (cantidades, totales, saldos
iniciales y finales, movimientos por periodo, documentos, auxiliares, centros de costo, proyectos, monedas, activos fijos y
obligaciones financieras).

Una diferencia de cantidad (cuentas, asientos, documentos) no es automáticamente un error: si la consolidación o división de
registros está documentada en el proyecto de migración, el control queda «EXPLICADA». No se afirma integración nativa con
ningún ERP: los controles usan los archivos importados."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select

from app.comparador.base import CERO, ErrorComparador, evento, exigir, js, lj
from app.models import ProyectoMigracion, ResultadoValidacionMigracion, ValidacionMigracion

MODULOS = ("CONTABILIDAD", "CUENTAS_POR_COBRAR", "CUENTAS_POR_PAGAR", "ACTIVOS_FIJOS", "INVENTARIOS", "PLANILLAS", "TESORERIA",
           "OBLIGACIONES_FINANCIERAS", "CENTROS_COSTO")


def crear(db, empresa_id, usuario, d: dict) -> ProyectoMigracion:
    r = exigir(db, empresa_id, usuario, "migracion")
    for k in ("nombre", "sistema_origen", "sistema_destino"):
        if not (d.get(k) or "").strip():
            raise ErrorComparador(f"Falta {k.replace('_', ' ')}.")
    mods = d.get("modulos") or []
    if any(m not in MODULOS for m in mods):
        raise ErrorComparador("Módulo no válido.")
    n = db.scalar(select(func.count()).select_from(ProyectoMigracion).where(ProyectoMigracion.empresa_id == empresa_id)) or 0
    m = ProyectoMigracion(empresa_id=empresa_id, codigo=f"MIG-{n + 1:04d}", nombre=d["nombre"], sistema_origen=d["sistema_origen"],
                          sistema_destino=d["sistema_destino"], fecha_migracion=date.fromisoformat(d["fecha_migracion"]) if d.get("fecha_migracion") else None,
                          ejercicio=d.get("ejercicio"), periodo_desde=d.get("periodo_desde"), periodo_hasta=d.get("periodo_hasta"),
                          alcance=js({"modulos": mods, "descripcion": d.get("alcance")}), responsable=d.get("responsable"),
                          archivos=js(d.get("archivos") or []), mapping_set_id=d.get("mapping_set_id"), reglas_transformacion=d.get("reglas_transformacion"),
                          configuraciones_aprobadas=js(d.get("configuraciones_aprobadas") or []),
                          transformaciones_documentadas=js(d.get("transformaciones_documentadas") or {}), usuario=usuario)
    db.add(m)
    db.flush()
    evento(db, empresa_id, usuario, "CREAR_MIGRACION", "migracion", m.id, {"codigo": m.codigo, "origen": m.sistema_origen, "destino": m.sistema_destino}, r)
    return m


def _res(control, a, b, ok, explicacion=None, documentado=False, disponible=True):
    if not disponible:
        return {"control": control, "valor_a": None, "valor_b": None, "diferencia": None, "resultado": "NO_DISPONIBLE",
                "explicacion": explicacion or "Información no incluida en las fuentes importadas."}
    dif = None
    try:
        dif = str(Decimal(str(b)) - Decimal(str(a))) if a is not None and b is not None else None
    except (InvalidOperation, ValueError):
        dif = None
    return {"control": control, "valor_a": str(a), "valor_b": str(b), "diferencia": dif,
            "resultado": "OK" if ok else ("EXPLICADA" if documentado else "DIFERENCIA"), "explicacion": explicacion}


def validar(db, p, run, vs: dict, filas: list[dict], mov: dict | None) -> dict:
    m = db.get(ProyectoMigracion, p.migration_id)
    trans = lj(m.transformaciones_documentadas)
    from app.comparador import fuentes as fu
    bal = sorted(((k.split(":")[0], v) for k, v in vs.items() if k.endswith(":BALANCE")), key=lambda x: x[0])
    dia = sorted(((k.split(":")[0], v) for k, v in vs.items() if k.endswith(":DIARIO")), key=lambda x: x[0])
    anx = sorted(((k.split(":")[0], v) for k, v in vs.items() if k.endswith(":ANEXO")), key=lambda x: x[0])
    out = []
    if len(bal) >= 2:
        ia, ib = lj(bal[0][1].normalizacion), lj(bal[1][1].normalizacion)
        doc = trans.get("cuentas")
        out.append(_res("Cantidad de cuentas con saldo", ia.get("cuentas"), ib.get("cuentas"), ia.get("cuentas") == ib.get("cuentas"),
                        f"Transformación documentada: {doc}" if doc else None, bool(doc)))
        for k, n in (("total_debe", "Total debe"), ("total_haber", "Total haber")):
            out.append(_res(n, ia.get(k), ib.get(k), ia.get(k) == ib.get(k)))
        si_a = sum((r["si_a"] for r in filas), CERO)
        si_b = sum((r["si_b"] for r in filas), CERO)
        bruta_si = sum((abs(r["dif_si"]) for r in filas), CERO)
        out.append(_res("Saldos iniciales (diferencia bruta por cuenta)", si_a, si_b, bruta_si == 0, f"Diferencia bruta {bruta_si:,.2f}"))
        bruta = sum((abs(r["dif_sf"]) for r in filas), CERO)
        neta = sum((r["dif_sf"] for r in filas), CERO)
        out.append(_res("Saldos finales (diferencia bruta por cuenta)", bruta, neta, bruta == 0,
                        "Una diferencia neta de cero no valida la migración: se exige diferencia bruta cero." if neta == 0 and bruta else None))
        sin_eq = [r["categoria"] for r in filas if r["estado"] == "SIN_EQUIVALENCIA"]
        out.append(_res("Cuentas sin equivalencia", 0, len(sin_eq), not sin_eq, ", ".join(sin_eq[:10]) or None))
        for nombre, pref in (("Activos fijos (33)", "33"), ("Obligaciones financieras (45)", "45"), ("Centros de costo / costos (clase 9)", "9")):
            a = sum((r["sf_a"] for r in filas if r["categoria"].startswith(pref)), CERO)
            b = sum((r["sf_b"] for r in filas if r["categoria"].startswith(pref)), CERO)
            out.append(_res(nombre, a, b, a == b))
        monedas_a = {x.moneda for x in fu.saldos_version(db, bal[0][1]) if x.moneda}
        monedas_b = {x.moneda for x in fu.saldos_version(db, bal[1][1]) if x.moneda}
        out.append(_res("Monedas", ",".join(sorted(monedas_a)) or "—", ",".join(sorted(monedas_b)) or "—", monedas_a == monedas_b,
                        disponible=bool(monedas_a or monedas_b)) if (monedas_a or monedas_b) else _res("Monedas", None, None, True, disponible=False))
    else:
        out.append(_res("Saldos", None, None, True, disponible=False))
    if len(dia) >= 2:
        ia, ib = lj(dia[0][1].normalizacion), lj(dia[1][1].normalizacion)
        for k, n in (("asientos", "Cantidad de asientos"), ("documentos", "Cantidad de documentos"), ("terceros", "Cantidad de terceros")):
            doc = trans.get(k)
            out.append(_res(n, ia.get(k), ib.get(k), ia.get(k) == ib.get(k), f"Transformación documentada: {doc}" if doc else None, bool(doc)))
        ma, mb = fu.movimientos(dia[0][1]), fu.movimientos(dia[1][1])
        pa, pb = defaultdict(lambda: CERO), defaultdict(lambda: CERO)
        for x in ma:
            pa[x.get("periodo")] += x["debe"]
        for x in mb:
            pb[x.get("periodo")] += x["debe"]
        distintos = [str(k) for k in sorted(set(pa) | set(pb), key=lambda z: z or 0) if pa.get(k, CERO) != pb.get(k, CERO)]
        out.append(_res("Movimientos por periodo (debe)", len(pa), len(pb), not distintos, f"Periodos con diferencias: {', '.join(distintos)}" if distintos else None))
        cca, ccb = {x.get("centro_costo") for x in ma if x.get("centro_costo")}, {x.get("centro_costo") for x in mb if x.get("centro_costo")}
        out.append(_res("Centros de costo utilizados", len(cca), len(ccb), len(cca) == len(ccb)))
        pra, prb = {x.get("proyecto") for x in ma if x.get("proyecto")}, {x.get("proyecto") for x in mb if x.get("proyecto")}
        out.append(_res("Proyectos utilizados", len(pra), len(prb), len(pra) == len(prb)))
    else:
        for n in ("Cantidad de asientos", "Cantidad de documentos", "Cantidad de terceros", "Movimientos por periodo"):
            out.append(_res(n, None, None, True, "Solo se importaron balances: no es posible validar asientos ni documentos.", disponible=False))
    if len(anx) >= 2:
        A, B = fu.saldos_version(db, anx[0][1]), fu.saldos_version(db, anx[1][1])
        ta, tb = sum((x.sf for x in A), CERO), sum((x.sf for x in B), CERO)
        out.append(_res("Documentos pendientes (cantidad)", len(A), len(B), len(A) == len(B)))
        out.append(_res("Saldos auxiliares (total)", ta, tb, ta == tb))
    else:
        out.append(_res("Documentos pendientes y saldos auxiliares", None, None, True, disponible=False))
    val = ValidacionMigracion(migration_id=m.id, project_id=p.id, run_id=run.id, usuario=run.usuario,
                              resumen=js({k: sum(1 for x in out if x["resultado"] == k) for k in ("OK", "DIFERENCIA", "EXPLICADA", "NO_DISPONIBLE")}))
    db.add(val)
    db.flush()
    for x in out:
        db.add(ResultadoValidacionMigracion(validation_id=val.id, **x))
    return {"migracion": m.codigo, "controles": out, "resumen": lj(val.resumen),
            "nota": "Los controles usan los archivos importados; no implican integración nativa con los ERP. Un balance que cuadra no garantiza "
                    "una migración correcta."}
