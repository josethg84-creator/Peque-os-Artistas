"""Consultas del comparador: tablero ejecutivo, resultados paginados con filtros y agrupación, rastreo progresivo de diferencias
(balance → elemento → cuenta → subcuenta → tercero → documento → asiento → línea → archivo original) y detalle de proyectos."""
from collections import Counter, defaultdict
from decimal import Decimal

from sqlalchemy import func, or_, select

from app.comparador import fuentes as fu
from app.comparador.base import CERO, lj
from app.comparador.motor import base_resultados
from app.models import (EjecucionComparacion, EvidenciaComparacion, FuenteComparacion, IncidenciaComparacion, PlanAccionComparacion, ProyectoComparacion,
                        ResultadoCuenta, ResultadoDocumento, ResultadoMovimiento, RevisionComparacion, VersionFuente)

ELEMENTOS = {"0": "Cuentas de orden", "1": "Activo disponible y exigible", "2": "Activo realizable", "3": "Activo inmovilizado", "4": "Pasivo",
             "5": "Patrimonio", "6": "Gastos por naturaleza", "7": "Ingresos", "8": "Saldos intermediarios", "9": "Contabilidad analítica"}


def fila(o, excluir=()) -> dict:
    out = {}
    for c in o.__table__.columns:
        if c.key in excluir:
            continue
        v = getattr(o, c.key)
        out[c.key] = str(v) if isinstance(v, Decimal) else (v.isoformat() if hasattr(v, "isoformat") else v)
    return out


def proyecto_dict(db, p) -> dict:
    fs = []
    for f in db.scalars(select(FuenteComparacion).where(FuenteComparacion.project_id == p.id).order_by(FuenteComparacion.lado, FuenteComparacion.contenido)):
        vs = [fila(v, ("ruta", "ruta_normalizado")) | {"normalizacion": lj(v.normalizacion)} for v in
              db.scalars(select(VersionFuente).where(VersionFuente.source_id == f.id).order_by(VersionFuente.version.desc()).limit(5))]
        fs.append(fila(f) | {"parametros": lj(f.parametros), "versiones": vs})
    runs = [fila(r, ("resumen", "indicadores", "validaciones", "resultados_extra", "configuracion")) for r in
            db.scalars(select(EjecucionComparacion).where(EjecucionComparacion.project_id == p.id).order_by(EjecucionComparacion.id.desc()).limit(30))]
    return fila(p) | {"filtros": lj(p.filtros), "opciones": lj(p.opciones), "fuentes": fs, "ejecuciones": runs}


def ejecucion_dict(run) -> dict:
    return fila(run, ("resumen", "indicadores", "validaciones", "resultados_extra", "configuracion", "versiones")) | {
        "resumen": lj(run.resumen), "indicadores": lj(run.indicadores), "validaciones": lj(run.validaciones, []), "extra": lj(run.resultados_extra),
        "configuracion": lj(run.configuracion), "versiones": lj(run.versiones)}


def resultados(db, run, f: dict) -> dict:
    rid = base_resultados(run)
    q = select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid)
    if f.get("par"):
        q = q.where(ResultadoCuenta.par == f["par"])
    if f.get("elemento"):
        q = q.where(ResultadoCuenta.elemento == f["elemento"])
    if f.get("estado"):
        q = q.where(ResultadoCuenta.estado.in_(f["estado"].split(",")))
    if f.get("clasificacion"):
        q = q.where(ResultadoCuenta.clasificacion.in_(f["clasificacion"].split(",")))
    if f.get("ocultar_coincidencias") in (True, "true", "1"):
        q = q.where(ResultadoCuenta.clasificacion != "SIN_DIFERENCIA")
    if f.get("buscar"):
        t = f"%{f['buscar']}%"
        q = q.where(or_(ResultadoCuenta.categoria.ilike(t), ResultadoCuenta.descripcion.ilike(t), ResultadoCuenta.cuentas_a.ilike(t), ResultadoCuenta.cuentas_b.ilike(t)))
    orden = {"materialidad": (func.abs(ResultadoCuenta.dif_sf).desc(), ResultadoCuenta.categoria), "variacion": (func.abs(ResultadoCuenta.var_pct).desc(),),
             "cuenta": (ResultadoCuenta.elemento, ResultadoCuenta.categoria)}.get(f.get("orden") or "cuenta")
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 100), 1000)
    items = db.scalars(q.order_by(*orden).offset((pagina - 1) * pp).limit(pp)).all()
    tot = db.execute(select(func.sum(ResultadoCuenta.sf_a), func.sum(ResultadoCuenta.sf_b), func.sum(func.abs(ResultadoCuenta.dif_sf)), func.sum(ResultadoCuenta.dif_sf))
                     .where(ResultadoCuenta.run_id == rid)).one()
    grupos = {el: {"nombre": ELEMENTOS.get(el, el), "bruta": str(Decimal(b or 0)), "neta": str(Decimal(n or 0)), "cuentas": c} for el, b, n, c in db.execute(
        select(ResultadoCuenta.elemento, func.sum(func.abs(ResultadoCuenta.dif_sf)), func.sum(ResultadoCuenta.dif_sf), func.count())
        .where(ResultadoCuenta.run_id == rid).group_by(ResultadoCuenta.elemento))}
    return {"total": total, "pagina": pagina, "por_pagina": pp, "items": [fila(x) | {"columnas8": lj(x.columnas8), "detalle": lj(x.detalle)} for x in items],
            "totales": {"sf_a": str(Decimal(tot[0] or 0)), "sf_b": str(Decimal(tot[1] or 0)), "bruta": str(Decimal(tot[2] or 0)), "neta": str(Decimal(tot[3] or 0))},
            "por_elemento": grupos}


def movimientos(db, run, f: dict) -> dict:
    rid = base_resultados(run)
    q = select(ResultadoMovimiento).where(ResultadoMovimiento.run_id == rid)
    if f.get("tipo"):
        q = q.where(ResultadoMovimiento.tipo.in_(f["tipo"].split(",")))
    if f.get("categoria"):
        q = q.where(ResultadoMovimiento.categoria == f["categoria"])
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 100), 1000)
    items = db.scalars(q.order_by(ResultadoMovimiento.id).offset((pagina - 1) * pp).limit(pp)).all()
    return {"total": total, "pagina": pagina, "items": [fila(x) | {"lineas_a": lj(x.lineas_a, []), "lineas_b": lj(x.lineas_b, [])} for x in items]}


def documentos(db, run, f: dict) -> dict:
    rid = base_resultados(run)
    q = select(ResultadoDocumento).where(ResultadoDocumento.run_id == rid)
    if f.get("ambito"):
        q = q.where(ResultadoDocumento.ambito == f["ambito"])
    if f.get("estado"):
        q = q.where(ResultadoDocumento.estado.in_(f["estado"].split(",")))
    if f.get("ocultar_coincidencias") in (True, "true", "1"):
        q = q.where(ResultadoDocumento.estado != "COINCIDE")
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 100), 1000)
    items = db.scalars(q.order_by(func.abs(ResultadoDocumento.diferencia).desc(), ResultadoDocumento.id).offset((pagina - 1) * pp).limit(pp)).all()
    return {"total": total, "pagina": pagina, "items": [fila(x) | {"detalle": lj(x.detalle)} for x in items]}


# ------------------------------------------------------------------ rastreo progresivo
def rastreo(db, run, nivel: str, clave: str | None = None) -> dict:
    rid = base_resultados(run)
    vs = {k: db.get(VersionFuente, v) for k, v in lj(run.versiones).items()}
    dia = {k.split(":")[0]: v for k, v in vs.items() if k.endswith(":DIARIO")}
    bal = {k.split(":")[0]: v for k, v in vs.items() if k.endswith(":BALANCE")}
    sin_mov = "Solo se importaron balances resumidos: no es posible identificar el asiento de origen sin información adicional (diario o mayor)."
    if nivel == "balance":
        g = defaultdict(lambda: [CERO, CERO, 0])
        for el, b, n, c in db.execute(select(ResultadoCuenta.elemento, func.sum(func.abs(ResultadoCuenta.dif_sf)), func.sum(ResultadoCuenta.dif_sf),
                                             func.count()).where(ResultadoCuenta.run_id == rid).group_by(ResultadoCuenta.elemento)):
            g[el] = [Decimal(b or 0), Decimal(n or 0), c]
        return {"nivel": "balance", "hijos": [{"nivel": "elemento", "clave": el, "nombre": ELEMENTOS.get(el, el), "bruta": str(v[0]), "neta": str(v[1]),
                                               "cuentas": v[2]} for el, v in sorted(g.items())]}
    if nivel == "elemento":
        rs = db.scalars(select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid, ResultadoCuenta.elemento == clave)
                        .order_by(func.abs(ResultadoCuenta.dif_sf).desc())).all()
        return {"nivel": "elemento", "clave": clave, "hijos": [{"nivel": "cuenta", "clave": str(r.id), "nombre": f"{r.categoria} {r.descripcion or ''}",
                                                                "a": str(r.sf_a), "b": str(r.sf_b), "diferencia": str(r.dif_sf), "clasificacion": r.clasificacion,
                                                                "regla": r.regla} for r in rs]}
    if nivel == "cuenta":
        r = db.get(ResultadoCuenta, int(clave))
        if not r or r.run_id != rid:
            raise LookupError("Resultado no encontrado")
        ca, cb = set((r.cuentas_a or "").split(",")) - {""}, set((r.cuentas_b or "").split(",")) - {""}
        sub = []
        terceros = defaultdict(lambda: [CERO, CERO])
        for lado, cuentas in (("A", ca), ("B", cb)):
            v = bal.get(lado)
            if v:
                for x in fu.saldos_version(db, v):
                    if x.cuenta in cuentas and not x.es_agregado:
                        sub.append({"lado": lado, "cuenta": x.cuenta, "descripcion": x.descripcion, "saldo": str(x.sf), "tercero": x.documento_tercero,
                                    "centro_costo": x.centro_costo, "fila_archivo": x.fila, "archivo": v.nombre_archivo, "original": lj(x.original)})
            if lado in dia:
                for m in fu.movimientos(dia[lado]):
                    if m["cuenta"] in cuentas:
                        terceros[m.get("ruc") or "(sin tercero)"][0 if lado == "A" else 1] += m["debe"] - m["haber"]
        return {"nivel": "cuenta", "resultado": fila(r) | {"detalle": lj(r.detalle)}, "regla_homologacion": r.regla, "subcuentas": sub,
                "evidencia": {"clasificacion": r.clasificacion, "causa_sugerida": r.causa_sugerida, "causa_confirmada": r.causa_confirmada},
                "hijos": [{"nivel": "tercero", "clave": f"{r.id}|{t}", "nombre": t, "a": str(a), "b": str(b), "diferencia": str(b - a)} for t, (a, b) in
                          sorted(terceros.items())] if dia else [], "mensaje": None if dia else sin_mov}
    if nivel in ("tercero", "documento"):
        rid_, t = clave.split("|", 1)[0], clave.split("|", 1)[1]
        r = db.get(ResultadoCuenta, int(rid_))
        ca, cb = set((r.cuentas_a or "").split(",")) - {""}, set((r.cuentas_b or "").split(",")) - {""}
        if not dia:
            return {"nivel": nivel, "mensaje": sin_mov, "hijos": []}
        tercero, doc = (t.split("|", 1) + [None])[:2] if nivel == "documento" else (t, None)
        out = defaultdict(lambda: {"a": [], "b": []})
        for lado, cuentas in (("A", ca), ("B", cb)):
            for m in fu.movimientos(dia.get(lado)) if dia.get(lado) else []:
                if m["cuenta"] in cuentas and (m.get("ruc") or "(sin tercero)") == tercero:
                    d = "-".join(x for x in (m.get("td"), m.get("serie"), m.get("numero")) if x) or f"(asiento {m.get('asiento')})"
                    if doc and d != doc:
                        continue
                    out[d]["a" if lado == "A" else "b"].append({"id": m["id"], "asiento": m.get("asiento"), "fecha": m.get("fecha"), "periodo": m.get("periodo"),
                                                                "cuenta": m["cuenta"], "debe": str(m["debe"]), "haber": str(m["haber"]), "glosa": m.get("glosa"),
                                                                "linea_id": m.get("linea_id"), "fila_archivo": m.get("fila"),
                                                                "archivo": dia[lado].nombre_archivo or "sistema (lineas_diario)"})
        hijos = []
        for d, x in sorted(out.items()):
            a = sum((Decimal(y["debe"]) - Decimal(y["haber"]) for y in x["a"]), CERO)
            b = sum((Decimal(y["debe"]) - Decimal(y["haber"]) for y in x["b"]), CERO)
            hijos.append({"nivel": "documento", "clave": f"{rid_}|{tercero}|{d}", "nombre": d, "a": str(a), "b": str(b), "diferencia": str(b - a),
                          "lineas_a": x["a"], "lineas_b": x["b"]})
        return {"nivel": nivel, "clave": clave, "hijos": hijos,
                "nota": "Cada línea indica su archivo y fila de origen (o la línea del diario del sistema). No se crean movimientos para explicar diferencias."}
    raise LookupError("Nivel de rastreo no válido")


# ------------------------------------------------------------------ tablero ejecutivo
def tablero(db, empresa_id, project_id=None) -> dict:
    qp = select(ProyectoComparacion).where(ProyectoComparacion.empresa_id == empresa_id)
    if project_id:
        qp = qp.where(ProyectoComparacion.id == int(project_id))
    proyectos = db.scalars(qp).all()
    ultimos = []
    for p in proyectos:
        r = db.scalar(select(EjecucionComparacion).where(EjecucionComparacion.project_id == p.id, EjecucionComparacion.estado_proceso.in_(("COMPLETADO", "REUTILIZADA")))
                      .order_by(EjecucionComparacion.id.desc()).limit(1))
        if r:
            ultimos.append((p, r))
    k = Counter()
    bruta = neta = CERO
    por_elemento = defaultdict(lambda: CERO)
    por_cuenta = defaultdict(lambda: CERO)
    por_sistema = defaultdict(lambda: CERO)
    gastos = {"A": CERO, "B": CERO}
    principales = []
    cobertura = []
    for p, r in ultimos:
        ind = lj(r.indicadores)
        for c in ("cuentas_comparadas", "cuentas_coincidentes", "cuentas_con_diferencias", "cuentas_sin_equivalencia"):
            k[c] += ind.get(c) or 0
        bruta += Decimal(str(ind.get("diferencia_bruta") or 0))
        neta += Decimal(str(ind.get("diferencia_neta") or 0))
        if (ind.get("cobertura_homologacion") or {}).get("valor") is not None:
            cobertura.append(ind["cobertura_homologacion"]["valor"])
        rid = base_resultados(r)
        for el, b in db.execute(select(ResultadoCuenta.elemento, func.sum(func.abs(ResultadoCuenta.dif_sf))).where(ResultadoCuenta.run_id == rid).group_by(ResultadoCuenta.elemento)):
            por_elemento[ELEMENTOS.get(el, el)] += Decimal(b or 0)
        for x in db.scalars(select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid, ResultadoCuenta.dif_sf != 0).order_by(func.abs(ResultadoCuenta.dif_sf).desc()).limit(10)):
            por_cuenta[x.categoria] += abs(x.dif_sf)
            principales.append({"proyecto": p.codigo, "cuenta": x.categoria, "descripcion": x.descripcion, "diferencia": str(x.dif_sf), "var_pct": str(x.var_pct) if x.var_pct is not None else None,
                                "run_id": r.id, "resultado_id": x.id})
        por_sistema[f"{p.sistema_a or 'A'} → {p.sistema_b or 'B'}"] += Decimal(str(ind.get("diferencia_bruta") or 0))
        a6, b6 = db.execute(select(func.sum(ResultadoCuenta.sf_a), func.sum(ResultadoCuenta.sf_b)).where(ResultadoCuenta.run_id == rid, ResultadoCuenta.elemento == "6")).one()
        gastos["A"] += Decimal(a6 or 0)
        gastos["B"] += Decimal(b6 or 0)
    qi = select(IncidenciaComparacion).where(IncidenciaComparacion.empresa_id == empresa_id)
    if project_id:
        qi = qi.where(IncidenciaComparacion.project_id == int(project_id))
    incs = db.scalars(qi).all()
    est = Counter(i.estado for i in incs)
    cc = defaultdict(lambda: CERO)
    for p, r in ultimos:
        for d in db.scalars(select(ResultadoDocumento).where(ResultadoDocumento.run_id == base_resultados(r), ResultadoDocumento.ambito == "CENTROS")):
            cc[d.documento or "(sin CC)"] += abs(d.diferencia)
    mensual = defaultdict(lambda: CERO)
    for p, r in ultimos:
        mensual[f"{p.ejercicio or ''}-{(p.periodo or 0):02d}"] += Decimal(str(lj(r.indicadores).get("diferencia_bruta") or 0))
    resultado = [{"proyecto": p.codigo, "par": par, **{lado: {kk: str(vv) for kk, vv in (v.get(lado) or {}).items()} for lado in ("a", "b")}}
                 for p, r in ultimos for par, v in (lj(r.resumen).get("resultado") or {}).items()]
    return {"kpi": {"comparaciones": len(proyectos), "ejecutadas": len(ultimos), **dict(k), "diferencia_bruta": str(bruta), "diferencia_neta": str(neta),
                    "hallazgos_criticos": sum(1 for i in incs if i.riesgo in ("CRITICO", "ALTO") and i.estado not in ("CERRADO", "VERIFICADO", "JUSTIFICADO")),
                    "incidencias_pendientes": sum(1 for i in incs if i.estado not in ("CERRADO", "VERIFICADO", "SUBSANADO", "JUSTIFICADO")),
                    "incidencias_subsanadas": sum(1 for i in incs if i.estado in ("SUBSANADO", "VERIFICADO", "CERRADO")),
                    "cobertura_migracion": round(sum(cobertura) / len(cobertura), 2) if cobertura else None},
            "por_elemento": {k_: str(v) for k_, v in por_elemento.items()}, "por_cuenta": {k_: str(v) for k_, v in sorted(por_cuenta.items(), key=lambda t: -t[1])[:12]},
            "por_sistema": {k_: str(v) for k_, v in por_sistema.items()}, "por_centro_costo": {k_: str(v) for k_, v in sorted(cc.items(), key=lambda t: -t[1])[:12]},
            "evolucion": {k_: str(v) for k_, v in sorted(mensual.items())}, "gastos": {k_: str(v) for k_, v in gastos.items()}, "resultados": resultado,
            "subsanacion": dict(est), "principales_variaciones": sorted(principales, key=lambda x: -abs(Decimal(x["diferencia"])))[:15],
            "nota": "La diferencia neta puede ser cero aunque existan diferencias individuales: se muestran ambas."}


def incidencias(db, empresa_id, f: dict) -> dict:
    q = select(IncidenciaComparacion).where(IncidenciaComparacion.empresa_id == empresa_id)
    for k in ("project_id",):
        if f.get(k):
            q = q.where(getattr(IncidenciaComparacion, k) == int(f[k]))
    for k in ("estado", "riesgo", "categoria", "ambito"):
        if f.get(k):
            q = q.where(getattr(IncidenciaComparacion, k).in_(f[k].split(",")))
    if f.get("vigentes") in (True, "true", "1"):
        q = q.where(IncidenciaComparacion.vigente.is_(True))
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 50), 500)
    items = db.scalars(q.order_by(IncidenciaComparacion.id.desc()).offset((pagina - 1) * pp).limit(pp)).all()
    return {"total": total, "pagina": pagina, "por_pagina": pp, "items": [fila(x, ("evidencia",)) for x in items]}


def incidencia_detalle(db, x) -> dict:
    return fila(x) | {"evidencia": lj(x.evidencia), "evidencias": [fila(e, ("ruta",)) for e in db.scalars(select(EvidenciaComparacion).where(EvidenciaComparacion.finding_id == x.id))],
                      "planes": [fila(p) for p in db.scalars(select(PlanAccionComparacion).where(PlanAccionComparacion.finding_id == x.id))],
                      "historial": [fila(h) for h in db.scalars(select(RevisionComparacion).where(RevisionComparacion.entidad == "INCIDENCIA",
                                                                                                 RevisionComparacion.entidad_id == x.id).order_by(RevisionComparacion.id))]}
