"""Consultas del centro de regularizaciones: tablero, bandejas paginadas, detalle, historial y reportes en Excel."""
import io
from collections import Counter, defaultdict
from decimal import Decimal

from sqlalchemy import func, or_, select

from app.models import (AprobacionAjuste, AsientoAjuste, ConfirmacionExterna, EventoAjuste, EvidenciaAjuste, HallazgoAuditoria, LineaAjuste,
                        LineaDiario, PlantillaAjuste, ReversionAjuste, RevisionAjuste, SolicitudAjuste, TipoAjuste, VersionAjuste)
from app.regularizacion import plantillas as pl, servicio
from app.regularizacion.base import CERO, lj, puede

PENDIENTES = ("BORRADOR", "PROPUESTO", "PENDIENTE_DOCUMENTACION", "PENDIENTE_REVISION", "VALIDADO", "PENDIENTE_APROBACION")


def fila(o, excluir=()) -> dict:
    out = {}
    for c in o.__table__.columns:
        if c.key in excluir:
            continue
        v = getattr(o, c.key)
        out[c.key] = str(v) if isinstance(v, Decimal) else (v.isoformat() if hasattr(v, "isoformat") else v)
    return out


def paginar(db, q, pagina, por_pagina, orden):
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    items = db.scalars(q.order_by(*orden).offset((pagina - 1) * por_pagina).limit(por_pagina)).all()
    return total, items


def _mask(v):
    return (v[:2] + "****" + v[-2:]) if v and len(v) == 8 else v


def entrada_dict(e: AsientoAjuste, personal_ok=True) -> dict:
    d = fila(e, ("calculo", "impacto", "advertencias"))
    d["impacto"] = lj(e.impacto)
    d["advertencias"] = lj(e.advertencias, [])
    return d


def propuestas(db, empresa_id, f: dict) -> dict:
    q = select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id)
    if f.get("estado"):
        q = q.where(AsientoAjuste.estado.in_(f["estado"].split(",")))
    if f.get("tipo"):
        q = q.where(AsientoAjuste.tipo == f["tipo"])
    if f.get("motor"):
        q = q.where(AsientoAjuste.motor == f["motor"])
    if f.get("ejercicio"):
        q = q.where(AsientoAjuste.ejercicio == int(f["ejercicio"]))
    if f.get("periodo"):
        q = q.where(AsientoAjuste.periodo == int(f["periodo"]))
    if f.get("lote"):
        q = q.where(AsientoAjuste.batch_id == int(f["lote"]))
    if f.get("request_id"):
        q = q.where(AsientoAjuste.request_id == int(f["request_id"]))
    if f.get("cuenta"):
        q = q.where(AsientoAjuste.id.in_(select(LineaAjuste.entry_id).where(LineaAjuste.empresa_id == empresa_id, LineaAjuste.cuenta.like(f["cuenta"] + "%"))))
    if f.get("buscar"):
        t = f"%{f['buscar']}%"
        q = q.where(or_(AsientoAjuste.codigo.ilike(t), AsientoAjuste.glosa.ilike(t)))
    if not f.get("todas_versiones"):
        q = q.where(AsientoAjuste.vigente.is_(True))
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 50), 500)
    total, items = paginar(db, q, pagina, pp, (AsientoAjuste.id.desc(),))
    return {"total": total, "pagina": pagina, "por_pagina": pp, "items": [entrada_dict(e) for e in items]}


def solicitudes(db, empresa_id, f: dict) -> dict:
    q = select(SolicitudAjuste).where(SolicitudAjuste.empresa_id == empresa_id)
    if f.get("estado"):
        q = q.where(SolicitudAjuste.estado.in_(f["estado"].split(",")))
    if f.get("clasificacion"):
        q = q.where(SolicitudAjuste.clasificacion == f["clasificacion"])
    if f.get("origen"):
        q = q.where(SolicitudAjuste.origen == f["origen"])
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 50), 500)
    total, items = paginar(db, q, pagina, pp, (SolicitudAjuste.id.desc(),))
    return {"total": total, "pagina": pagina, "por_pagina": pp, "items": [fila(s) for s in items]}


def detalle(db, empresa_id, eid, usuario) -> dict:
    e = servicio.cargar(db, empresa_id, eid)
    personal = puede(db, empresa_id, usuario, "datos_personales") or e.tipo != "PLANILLA"
    ls = []
    for x in servicio.lineas_de(db, e.id):
        d = fila(x)
        if not personal:
            d["documento_tercero"], d["razon_social"] = _mask(x.documento_tercero), None if x.documento_tercero and len(x.documento_tercero) == 8 else x.razon_social
        ls.append(d)
    originales = []
    ids = [x.linea_original_id for x in servicio.lineas_de(db, e.id) if x.linea_original_id]
    ids += [ev.registro_id for ev in db.scalars(select(EvidenciaAjuste).where(EvidenciaAjuste.entry_id == e.id, EvidenciaAjuste.tabla == "lineas_diario"))]
    if ids:
        for x in db.scalars(select(LineaDiario).where(LineaDiario.id.in_(set(ids))).order_by(LineaDiario.id)):
            originales.append({"id": x.id, "asiento": f"{x.subdiario or ''}-{x.numero_asiento or ''}", "periodo": x.periodo, "cuenta": x.cuenta,
                               "glosa": x.glosa, "debe": str(x.debe_mn), "haber": str(x.haber_mn), "tercero": x.documento_tercero if personal else _mask(x.documento_tercero),
                               "documento": f"{x.serie or ''}-{x.numero_documento or ''}".strip("-"), "centro_costo": x.centro_costo, "proyecto": x.proyecto})
    calc = lj(e.calculo)
    if not personal and isinstance(calc.get("filas"), list):
        calc["filas"] = [{**f_, "trabajador": "(protegido)"} if f_.get("trabajador") not in (None, "(agrupado)") else f_ for f_ in calc["filas"]]
    return {**entrada_dict(e), "calculo": calc, "lineas": ls, "originales": originales,
            "validaciones": servicio.ultimas_validaciones(db, e),
            "evidencias": [fila(x, ("ruta",)) for x in db.scalars(select(EvidenciaAjuste).where(EvidenciaAjuste.entry_id == e.id).order_by(EvidenciaAjuste.id))],
            "historial": [fila(x) for x in db.scalars(select(RevisionAjuste).where(RevisionAjuste.entidad == "ENTRY", RevisionAjuste.entidad_id == e.id)
                                                       .order_by(RevisionAjuste.id))],
            "aprobaciones": [fila(x) for x in db.scalars(select(AprobacionAjuste).where(AprobacionAjuste.entry_id == e.id).order_by(AprobacionAjuste.id))],
            "versiones": [fila(x, ("contenido",)) for x in db.scalars(select(VersionAjuste).where(VersionAjuste.entry_id == e.id).order_by(VersionAjuste.id))],
            "reversiones": [fila(x) for x in db.scalars(select(ReversionAjuste).where(or_(ReversionAjuste.reversal_entry_id == e.id,
                                                                                          ReversionAjuste.original_entry_id == e.id)))],
            "confirmaciones": [fila(x, ("ruta",)) for x in db.scalars(select(ConfirmacionExterna).where(ConfirmacionExterna.entry_id == e.id))],
            "solicitud": fila(db.get(SolicitudAjuste, e.request_id)) if e.request_id else None,
            "otras_versiones": [{"id": o.id, "codigo": o.codigo, "version": o.version, "estado": o.estado} for o in db.scalars(
                select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, or_(AsientoAjuste.anterior_id == e.id, AsientoAjuste.id == (e.anterior_id or 0))))],
            "datos_personales_protegidos": not personal}


def tablero(db, empresa_id, ejercicio=None) -> dict:
    q = select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, AsientoAjuste.vigente.is_(True))
    if ejercicio:
        q = q.where(AsientoAjuste.ejercicio == int(ejercicio))
    ents = db.scalars(q).all()
    est = Counter(e.estado for e in ents)
    impacto = {"aprobado": defaultdict(lambda: CERO), "en_proceso": defaultdict(lambda: CERO)}
    movimiento = {"aprobado": CERO, "en_proceso": CERO}
    por_tipo = Counter()
    for e in ents:
        if e.estado in ("RECHAZADO", "ANULADO"):
            continue
        k = "aprobado" if e.estado in ("APROBADO", "EXPORTADO", "CONTABILIZADO", "REVERTIDO") else "en_proceso"
        for r, v in lj(e.impacto).items():
            impacto[k][r] += Decimal(v)
        movimiento[k] += e.total_debe
        por_tipo[e.tipo] += 1
    # hallazgos confirmados pendientes de regularización (sin solicitud)
    con_sol = select(SolicitudAjuste.finding_id).where(SolicitudAjuste.empresa_id == empresa_id, SolicitudAjuste.finding_id.isnot(None))
    pend_h = db.scalar(select(func.count()).select_from(HallazgoAuditoria).where(
        HallazgoAuditoria.empresa_id == empresa_id, HallazgoAuditoria.tipo == "CONFIRMADO", HallazgoAuditoria.regularizacion.isnot(None),
        HallazgoAuditoria.id.notin_(con_sol))) or 0
    sol = Counter(db.scalars(select(SolicitudAjuste.estado).where(SolicitudAjuste.empresa_id == empresa_id)))
    conf_dif = db.scalar(select(func.count()).select_from(ConfirmacionExterna).where(ConfirmacionExterna.empresa_id == empresa_id,
                                                                                     ConfirmacionExterna.resultado == "CON_DIFERENCIAS",
                                                                                     ConfirmacionExterna.revisado.is_(False))) or 0
    return {"kpi": {"propuestas": len(ents), "pendientes": sum(est[s] for s in PENDIENTES), "observadas": est["OBSERVADO"], "aprobadas": est["APROBADO"],
                    "rechazadas": est["RECHAZADO"], "exportadas": est["EXPORTADO"], "contabilizadas": est["CONTABILIZADO"], "revertidas": est["REVERTIDO"],
                    "hallazgos_pendientes": pend_h, "solicitudes_pendientes": sol["PENDIENTE"], "solicitudes_sin_asiento": sol["SIN_ASIENTO"],
                    "confirmaciones_con_diferencias": conf_dif},
            "por_estado": dict(est), "por_tipo": dict(por_tipo.most_common()),
            "impacto": {k: {r: str(v) for r, v in d.items()} for k, d in impacto.items()},
            "movimiento_contable": {k: str(v) for k, v in movimiento.items()},
            "nota": "El impacto económico es el efecto neto por rubro (resultado = ingresos − gastos; activo, pasivo y patrimonio netos). El "
                    "movimiento contable (suma del debe) es un volumen de registro: debe y haber no son dos impactos independientes."}


def historial(db, empresa_id, f: dict) -> dict:
    q = select(RevisionAjuste).where(RevisionAjuste.empresa_id == empresa_id)
    if f.get("usuario"):
        q = q.where(RevisionAjuste.usuario == f["usuario"])
    pagina, pp = int(f.get("pagina") or 1), min(int(f.get("por_pagina") or 100), 500)
    total, items = paginar(db, q, pagina, pp, (RevisionAjuste.id.desc(),))
    cods = {e.id: e.codigo for e in db.scalars(select(AsientoAjuste).where(AsientoAjuste.id.in_([x.entidad_id for x in items if x.entidad == "ENTRY"])))}
    return {"total": total, "pagina": pagina, "items": [{**fila(x), "codigo": cods.get(x.entidad_id)} for x in items]}


def bitacora(db, empresa_id, pagina=1, pp=200) -> dict:
    q = select(EventoAjuste).where(EventoAjuste.empresa_id == empresa_id)
    total, items = paginar(db, q, pagina, pp, (EventoAjuste.id.desc(),))
    from app.regularizacion.base import verificar_bitacora
    return {"total": total, "items": [fila(x) for x in items], "verificacion": verificar_bitacora(db, empresa_id)}


def plantillas(db, empresa_id) -> list[dict]:
    out = []
    propias = {t.codigo for t in db.scalars(select(PlantillaAjuste).where(PlantillaAjuste.empresa_id == empresa_id, PlantillaAjuste.vigente.is_(True)))}
    for t in db.scalars(select(PlantillaAjuste).where(or_(PlantillaAjuste.empresa_id == empresa_id, PlantillaAjuste.empresa_id.is_(None)),
                                                      PlantillaAjuste.vigente.is_(True)).order_by(PlantillaAjuste.codigo)):
        if t.empresa_id is None and t.codigo in propias:
            continue
        d = fila(t)
        d["personalizada"] = t.empresa_id is not None
        d["lineas"] = [fila(x) for x in pl.lineas_de(db, t)]
        d["dimensiones_obligatorias"] = lj(t.dimensiones_obligatorias, [])
        out.append(d)
    return out


def catalogo(db, empresa_id, usuario) -> dict:
    from app.regularizacion import catalogo as cat, exportar as ex, masivo, motores_a as ma, motores_b as mb
    from app.regularizacion.base import PERMISOS, rol
    return {"tipos": [fila(t) for t in db.scalars(select(TipoAjuste).where(TipoAjuste.empresa_id.is_(None)).order_by(TipoAjuste.id))],
            "clasificaciones": sorted({t[3] for t in cat.TIPOS}), "motores": sorted(servicio.MOTORES), "estados": list(servicio.ACCIONES),
            "acciones": {k: {"permiso": v[0], "origen": sorted(v[1]), "destino": v[2]} for k, v in servicio.ACCIONES.items()},
            "conceptos_provision": sorted(ma.CONCEPTOS_PROV), "conceptos_banco": list(mb.CONCEPTOS_BANCO), "conceptos_planilla": sorted(mb.CONCEPTOS_PLANILLA),
            "tratamientos_tributarios": list(mb.TRATAMIENTOS), "naturalezas_nic8": list(mb.NATURALEZAS_NIC8), "metodologias": list(ma.METODOLOGIAS),
            "agrupaciones": list(masivo.AGRUPACIONES), "campos_exportacion": ex.CAMPOS, "variables": cat.VARIABLES,
            "cuentas_configurables": sorted(cat.CUENTAS_DEFECTO), "tipos_regla": list(servicio.TIPOS_REGLA),
            "rol": rol(db, empresa_id, usuario), "permisos": {k: puede(db, empresa_id, usuario, k) for k in PERMISOS}}


def balance_excel(res: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Balance ajustado"
    ws.append(["Balance de comprobación ajustado (SIMULADO)"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([res["aviso"]])
    ws.append([f"Ejercicio {res['ejercicio']} · periodos {res['desde']:02d}–{res['hasta']:02d} · propuestas: {', '.join(res['codigos']) or 'ninguna'}"])
    enc = ["Cuenta", "Descripción", "Saldo inicial", "Debe", "Haber", "Deudor original", "Acreedor original", "Ajuste debe", "Ajuste haber",
           "Deudor proyectado", "Acreedor proyectado", "Variación", "Referencias"]
    ws.append(enc)
    for c in ws[4]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    claves = ["saldo_inicial", "debe", "haber", "deudor_original", "acreedor_original", "ajuste_debe", "ajuste_haber", "deudor_proyectado",
              "acreedor_proyectado", "variacion"]
    for f in res["filas"]:
        ws.append([f["cuenta"], f["descripcion"]] + [float(Decimal(str(f[k]))) for k in claves] + [", ".join(f["referencias"])])
    n = ws.max_row
    ws.append(["TOTALES", ""] + [f"=SUM({chr(67 + i)}5:{chr(67 + i)}{n})" for i in range(9)] + ["", ""])
    for col in "CDEFGHIJKL":
        for c in ws[col][4:]:
            c.number_format = "#,##0.00"
    ws.column_dimensions["B"].width = 40
    ws2 = wb.create_sheet("Estados simulados")
    ws2.append(["Concepto", "Original", "Proyectado", "Variación"])
    eo, ep = res["estados"]["original"], res["estados"]["proyectado"]
    for k, v in eo.items():
        if not isinstance(v, dict):
            ws2.append([k.replace("_", " ").capitalize(), float(Decimal(str(v))), float(Decimal(str(ep[k]))), float(Decimal(str(ep[k])) - Decimal(str(v)))])
    ws2.append([])
    ws2.append(["Indicador", "Original", "Proyectado"])
    for k, v in res["indicadores"]["original"].items():
        p = res["indicadores"]["proyectado"][k]
        ws2.append([k.replace("_", " ").capitalize(), float(v) if v is not None else None, float(p) if p is not None else None])
    ws3 = wb.create_sheet("Efecto por propuesta")
    ws3.append(["Propuesta", "Estado", "Glosa", "Movimiento", "Activo", "Pasivo", "Patrimonio", "Resultado", "Capital de trabajo"])
    for x in res["efecto_individual"]:
        ws3.append([x["codigo"], x["estado"], x["glosa"]] + [float(Decimal(str(x[k]))) for k in ("movimiento", "activo", "pasivo", "patrimonio", "resultado",
                                                                                               "capital_trabajo")])
    ws4 = wb.create_sheet("Advertencias")
    for a in [res["aviso"]] + res["advertencias"]:
        ws4.append([a])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()
