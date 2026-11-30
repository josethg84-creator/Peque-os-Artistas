"""Comparación de parametrizaciones contables y simulador de configuraciones de presentación.

Versiones de configuración (aprobada, anterior, actual, propuesta) del sistema o importadas (JSON/CSV). Componentes: plan
(naturaleza, tipo, cuentas de destino), centros de costo, reglas de distribución, política de destino (cuentas de transferencia),
agrupaciones de reportes y fórmulas de presentación. Cada diferencia lleva valor anterior y actual, fecha de cambio (si existe),
impacto potencial, evidencia, responsable de revisión y recomendación; las no documentadas se señalan.

Sin configuraciones reales, el análisis se limita a los efectos observados en los datos y reportes. Un problema de configuración
de reportes NO genera asientos contables: se corrige la parametrización."""
import hashlib
import io
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.comparador.base import CERO, ErrorComparador, SinPermiso, evento, exigir, js, lj
from app.models import (CentroCosto, ConfiguracionContable, ConfiguracionImportada, CuentaContable, DiferenciaConfiguracion, ReglaDistribucion,
                        SnapshotConfiguracion)

IMPACTO = {
    "plan.naturaleza": "Cambia el signo esperado del saldo y su presentación deudora/acreedora.",
    "plan.tipo_cuenta": "Una cuenta de movimiento convertida en título (o viceversa) altera qué saldos se suman en los reportes.",
    "plan.destino_debe": "Cambia la cuenta de destino (clase 9) de los gastos: afecta la presentación por función.",
    "plan.destino_haber": "Cambia la cuenta de transferencia del destino.",
    "plan.descripcion": "Solo presentación.",
    "centros.cuenta_destino": "Cambia el destino analítico de los gastos del centro de costo.",
    "distribucion": "Cambia la distribución de gastos a destinos (presentación por función y costos).",
    "politica": "Cambia qué gastos se distribuyen o la cuenta de transferencia (79): afecta el análisis de origen y destino.",
    "presentacion": "Cambia la agrupación del estado de resultados o del estado de situación (presentación, no registros).",
    "rubros": "Cambia la agrupación de cuentas en los reportes financieros.",
}
LINEAS = ("INGRESOS", "COSTOS", "GASTOS_ADMINISTRATIVOS", "GASTOS_VENTAS", "GASTOS_OPERATIVOS", "OTROS_INGRESOS", "OTROS_GASTOS",
          "INGRESOS_FINANCIEROS", "GASTOS_FINANCIEROS", "IMPUESTOS", "EXCLUIR")
PRESENTACION = {
    "NATURALEZA": {"70": "INGRESOS", "71": "OTROS_INGRESOS", "73": "OTROS_INGRESOS", "75": "OTROS_INGRESOS", "76": "OTROS_INGRESOS",
                   "77": "INGRESOS_FINANCIEROS", "78": "OTROS_INGRESOS", "79": "EXCLUIR", "69": "COSTOS", "60": "COSTOS", "61": "COSTOS",
                   "62": "GASTOS_OPERATIVOS", "63": "GASTOS_OPERATIVOS", "64": "GASTOS_OPERATIVOS", "65": "GASTOS_OPERATIVOS",
                   "66": "OTROS_GASTOS", "67": "GASTOS_FINANCIEROS", "68": "GASTOS_OPERATIVOS", "88": "IMPUESTOS", "9": "EXCLUIR"},
    "FUNCION": {"70": "INGRESOS", "73": "OTROS_INGRESOS", "75": "OTROS_INGRESOS", "76": "OTROS_INGRESOS", "77": "INGRESOS_FINANCIEROS",
                "79": "EXCLUIR", "69": "COSTOS", "6": "EXCLUIR", "94": "GASTOS_ADMINISTRATIVOS", "95": "GASTOS_VENTAS", "92": "GASTOS_OPERATIVOS",
                "96": "GASTOS_OPERATIVOS", "97": "GASTOS_FINANCIEROS", "88": "IMPUESTOS", "78": "OTROS_INGRESOS", "71": "OTROS_INGRESOS"},
}


def snapshot_sistema(db, empresa_id) -> dict:
    plan = {x.codigo: {"descripcion": x.descripcion, "naturaleza": x.naturaleza, "tipo_cuenta": "MOVIMIENTO" if x.admite_movimiento else "TITULO",
                       "activa": x.activa, "requiere_cc": x.requiere_centro_costo, "destino_debe": x.cuenta_destino_debe,
                       "destino_haber": x.cuenta_destino_haber} for x in db.scalars(select(CuentaContable).where(CuentaContable.empresa_id == empresa_id))}
    centros = {x.codigo: {"descripcion": x.descripcion, "cuenta_destino": x.cuenta_destino, "unidad_negocio": x.unidad_negocio}
               for x in db.scalars(select(CentroCosto).where(CentroCosto.empresa_id == empresa_id))}
    dist = {f"{x.cuenta_origen}|{x.centro_costo or ''}|{x.proyecto or ''}|{x.cuenta_destino or ''}": {
        "porcentaje": str(x.porcentaje), "excluir": x.excluir, "activa": x.activa, "vigente_desde": x.vigente_desde, "vigente_hasta": x.vigente_hasta,
        "actualizado": x.actualizado_en.date() if x.actualizado_en else None}
        for x in db.scalars(select(ReglaDistribucion).where(ReglaDistribucion.empresa_id == empresa_id))}
    c = db.scalar(select(ConfiguracionContable).where(ConfiguracionContable.empresa_id == empresa_id))
    pol = {"destino": {"usa_clase_9": c.usa_clase_9, "modo_destino": c.modo_destino, "prefijos_destinables": c.prefijos_destinables,
                       "prefijo_destino": c.prefijo_destino, "cuenta_cargas_imputables": c.cuenta_cargas_imputables}} if c else {}
    rubros = {}
    for t in ("RUBROS_UTILIZADOS", "RUBROS_APROBADOS"):
        x = db.scalar(select(ConfiguracionImportada).where(ConfiguracionImportada.empresa_id == empresa_id, ConfiguracionImportada.tipo == t)
                      .order_by(ConfiguracionImportada.version.desc()).limit(1))
        if x:
            rubros = {r.get("cuenta") or r.get("prefijo"): {"rubro": r.get("rubro")} for r in lj(x.contenido, []) if isinstance(r, dict)}
            break
    return json.loads(js({"plan": plan, "centros": centros, "distribucion": dist, "politica": pol, "rubros": rubros}))


def crear_snapshot(db, empresa_id, usuario, d: dict, archivo: tuple[str, bytes] | None = None) -> SnapshotConfiguracion:
    r = exigir(db, empresa_id, usuario, "parametrizacion")
    if d.get("tipo") not in ("APROBADA", "ANTERIOR", "ACTUAL", "PROPUESTA", "OTRA"):
        raise ErrorComparador("Tipo de configuración no válido.")
    if archivo:
        nombre, cont = archivo
        try:
            if nombre.lower().endswith(".json"):
                contenido = json.loads(cont.decode("utf-8-sig"))
            else:
                import csv
                contenido = defaultdict(dict)
                for f in csv.DictReader(io.StringIO(cont.decode("utf-8-sig")), delimiter=";" if b";" in cont[:500] else ","):
                    comp, clave = f.pop("componente"), f.pop("clave")
                    contenido[comp][clave] = {k: v for k, v in f.items() if v not in (None, "")}
                contenido = dict(contenido)
        except (ValueError, KeyError) as e:
            raise ErrorComparador(f"Archivo de configuración no válido (JSON o CSV con columnas componente;clave;atributos…): {e}")
        origen = "ARCHIVO"
    elif d.get("contenido"):
        contenido, origen = d["contenido"], "ARCHIVO"
    else:
        contenido, origen = snapshot_sistema(db, empresa_id), "SISTEMA"
    texto = js(contenido)
    s = SnapshotConfiguracion(empresa_id=empresa_id, nombre=d.get("nombre") or f"Configuración {d['tipo'].lower()}", tipo=d["tipo"], sistema=d.get("sistema"),
                              origen=origen, contenido=texto, hash=hashlib.sha256(texto.encode()).hexdigest(),
                              fecha=date.fromisoformat(d["fecha"]) if d.get("fecha") else date.today(),
                              cambios_documentados=js(d.get("cambios_documentados") or []), usuario=usuario)
    db.add(s)
    db.flush()
    evento(db, empresa_id, usuario, "CONFIGURACION", "configuracion", s.id, {"tipo": s.tipo, "origen": origen, "hash": s.hash}, r)
    return s


def aprobar_snapshot(db, empresa_id, usuario, sid) -> SnapshotConfiguracion:
    r = exigir(db, empresa_id, usuario, "aprobar_homologacion")
    s = db.get(SnapshotConfiguracion, sid)
    if not s or s.empresa_id != empresa_id:
        raise LookupError("Configuración no encontrada")
    if usuario.lower() == s.usuario.lower():
        raise SinPermiso("Quien registra la configuración no la aprueba.")
    s.aprobado_por = usuario
    evento(db, empresa_id, usuario, "APROBAR_CONFIGURACION", "configuracion", s.id, {}, r)
    return s


def _plano(cont: dict) -> dict:
    out = {}
    for comp, items in cont.items():
        if isinstance(items, dict):
            for k, v in items.items():
                if isinstance(v, dict):
                    for attr, val in v.items():
                        out[(comp, k, attr)] = val
                else:
                    out[(comp, k, None)] = v
    return out


def diferencias(a: SnapshotConfiguracion, b: SnapshotConfiguracion) -> list[dict]:
    ca, cb = lj(a.contenido), lj(b.contenido)
    pa, pb = _plano(ca), _plano(cb)
    doc = set(lj(b.cambios_documentados, []))
    claves_a = {(c, k) for c, k, _ in pa}
    claves_b = {(c, k) for c, k, _ in pb}
    out = []
    for c, k in sorted(claves_a - claves_b):
        out.append(_dif(c, k, None, "ELIMINADO", js(ca[c][k]), None, doc, cb))
    for c, k in sorted(claves_b - claves_a):
        out.append(_dif(c, k, None, "AGREGADO", None, js(cb[c][k]), doc, cb))
    for (c, k, attr) in sorted(set(pa) & set(pb), key=lambda t: (t[0], t[1], t[2] or "")):
        if attr in ("actualizado",):
            continue
        if str(pa[(c, k, attr)] or "") != str(pb[(c, k, attr)] or ""):
            out.append(_dif(c, k, attr, "MODIFICADO", pa[(c, k, attr)], pb[(c, k, attr)], doc, cb))
    return out


def _dif(comp, clave, attr, cambio, va, vb, doc, cb):
    imp = IMPACTO.get(f"{comp}.{attr}") or IMPACTO.get(comp) or "Impacto por evaluar según el uso de la configuración."
    fecha = None
    try:
        f = (cb.get(comp, {}).get(clave) or {}).get("actualizado") if isinstance(cb.get(comp, {}).get(clave), dict) else None
        fecha = date.fromisoformat(str(f)[:10]) if f else None
    except ValueError:
        fecha = None
    documentado = f"{comp}:{clave}" in doc or clave in doc
    return {"componente": comp, "clave": str(clave)[:120], "atributo": attr, "cambio": cambio, "valor_a": None if va is None else str(va),
            "valor_b": None if vb is None else str(vb), "fecha_cambio": fecha, "impacto": imp, "documentado": documentado,
            "evidencia": f"Configuración anterior: {va} · actual: {vb}",
            "recomendacion": ("Cambio documentado en la configuración aprobada." if documentado else
                              "Cambio no documentado: verifique la autorización y su efecto; si solo afecta reportes, corrija la "
                              "parametrización (no corresponde un asiento).")}


def comparar_proyecto(db, p, run, paso) -> dict:
    op = lj(p.opciones)
    if not op.get("snapshot_a") or not op.get("snapshot_b"):
        raise ErrorComparador("Seleccione las dos configuraciones a comparar (anterior/aprobada y actual/propuesta).")
    a, b = db.get(SnapshotConfiguracion, int(op["snapshot_a"])), db.get(SnapshotConfiguracion, int(op["snapshot_b"]))
    if not a or not b or a.empresa_id != p.empresa_id or b.empresa_id != p.empresa_id:
        raise ErrorComparador("Configuración no encontrada.")
    paso(40, "Comparando configuraciones")
    difs = diferencias(a, b)
    if op.get("snapshot_propuesta"):     # cambios presentes en la actual y no en la propuesta aprobada: no documentados
        pr = db.get(SnapshotConfiguracion, int(op["snapshot_propuesta"]))
        if pr and pr.aprobado_por:
            aprobados = {(d["componente"], d["clave"], d["atributo"], d["valor_b"]) for d in diferencias(a, pr)}
            for d in difs:
                if (d["componente"], d["clave"], d["atributo"], d["valor_b"]) in aprobados:
                    d["documentado"], d["recomendacion"] = True, "Cambio incluido en la configuración propuesta aprobada."
    for d in difs:
        db.add(DiferenciaConfiguracion(empresa_id=p.empresa_id, run_id=run.id, snapshot_a_id=a.id, snapshot_b_id=b.id,
                                       responsable_revision=op.get("responsable_revision") or p.usuario, **d))
    run.resumen = js({"configuraciones": {"a": a.nombre, "b": b.nombre}, "diferencias": len(difs), "no_documentadas": sum(1 for d in difs if not d["documentado"]),
                      "por_componente": {c: sum(1 for d in difs if d["componente"] == c) for c in sorted({d["componente"] for d in difs})}})
    run.indicadores = js({"diferencias": len(difs), "no_documentadas": sum(1 for d in difs if not d["documentado"])})
    run.validaciones = js([])
    return {"parametrizacion": {"diferencias": len(difs), "nota": "Sin configuraciones reales del ERP el análisis se limita a los efectos observados en "
                                                                   "los datos; las diferencias de configuración no generan asientos."}}


# ------------------------------------------------------------------ simulador de configuraciones de presentación
def estado_resultados(saldos: dict, mapeo: dict) -> dict:
    """saldos: {cuenta: saldo firmado}. mapeo: {prefijo: línea}. Gana el prefijo más largo; cada cuenta se presenta una sola vez."""
    pref = sorted(mapeo.items(), key=lambda t: -len(t[0]))
    lineas = defaultdict(lambda: CERO)
    detalle = defaultdict(list)
    for c, s in saldos.items():
        if c[:1] not in "6789":
            continue
        ln = next((v for k, v in pref if c.startswith(k)), None)
        if not ln:
            ln = "SIN_CLASIFICAR"
        lineas[ln] += -s if ln in ("INGRESOS", "OTROS_INGRESOS", "INGRESOS_FINANCIEROS") else s
        detalle[ln].append(c)
    ing = lineas["INGRESOS"]
    op_ = ing - lineas["COSTOS"] - lineas["GASTOS_ADMINISTRATIVOS"] - lineas["GASTOS_VENTAS"] - lineas["GASTOS_OPERATIVOS"] + lineas["OTROS_INGRESOS"] - lineas["OTROS_GASTOS"]
    fin = lineas["INGRESOS_FINANCIEROS"] - lineas["GASTOS_FINANCIEROS"]
    return {"lineas": {k: v for k, v in lineas.items()}, "resultado_operativo": op_, "resultado_financiero": fin, "resultado_antes_impuestos": op_ + fin,
            "resultado_neto": op_ + fin - lineas["IMPUESTOS"], "sin_clasificar": detalle.get("SIN_CLASIFICAR", []),
            "cuentas_por_linea": {k: v[:50] for k, v in detalle.items()}}


def simular_presentacion(db, empresa_id, version_id: int, escenarios: list[dict]) -> dict:
    from app.comparador import fuentes as fu, motor as mo
    from app.models import VersionFuente
    v = db.get(VersionFuente, version_id)
    if not v:
        raise LookupError("Versión de fuente no encontrada")
    agg, _ = mo.agregar(fu.saldos_version(db, v))
    saldos = {c: x["sf"] for c, x in agg.items()}
    res = []
    for e in escenarios or [{"nombre": "Por naturaleza", "tipo": "NATURALEZA"}, {"nombre": "Por función", "tipo": "FUNCION"}]:
        mapeo = e.get("mapeo") or PRESENTACION.get(e.get("tipo") or "NATURALEZA", {})
        for k, ln in mapeo.items():
            if ln not in LINEAS:
                raise ErrorComparador(f"Línea de presentación no válida: {ln}.")
        r = estado_resultados(saldos, mapeo)
        avisos = []
        if any(c.startswith("9") for c in sum((v for k, v in r["cuentas_por_linea"].items() if k != "EXCLUIR"), [])) and \
                any(c.startswith("6") for c in sum((v for k, v in r["cuentas_por_linea"].items() if k != "EXCLUIR"), [])):
            avisos.append("Se presentan a la vez gastos por naturaleza (clase 6) y por destino (clase 9): duplicidad de presentación.")
        res.append({"nombre": e.get("nombre") or e.get("tipo"), "tipo": e.get("tipo") or "PERSONALIZADO", **r, "avisos": avisos})
    base = res[0]
    for r in res[1:]:
        r["diferencias_vs_" + base["nombre"]] = {k: r[k] - base[k] for k in ("resultado_operativo", "resultado_financiero", "resultado_antes_impuestos",
                                                                              "resultado_neto")}
    return json.loads(js({"escenarios": res, "sin_asiento": True,
                          "nota": "Simulación de presentación: no modifica registros ni genera asientos. Las diferencias por configuración de "
                                  "reportes se corrigen en la parametrización."}))


def _dec(x):
    return Decimal(str(x))
