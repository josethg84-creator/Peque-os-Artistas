"""Servicio del centro de regularizaciones: solicitudes, propuestas, validación, flujo de aprobación, versiones y periodos.

Flujo: BORRADOR → PROPUESTO → (PENDIENTE_DOCUMENTACION) → PENDIENTE_REVISION → VALIDADO | OBSERVADO → PENDIENTE_APROBACION →
APROBADO | RECHAZADO → EXPORTADO → CONTABILIZADO (solo con confirmación externa) → REVERTIDO (al aprobarse su reversión).
Separación de funciones: elabora ≠ revisa ≠ aprueba; exporta y confirma usuarios con permiso (quien exporta no confirma).
Una propuesta aprobada se congela (versión inmutable con hash); cambiarla exige una nueva versión (antes de exportar) o una
propuesta de reversión. Nada modifica los registros originales importados."""
import hashlib
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func, select, update

from app.core import config
from app.models import (AprobacionAjuste, AsientoAjuste, DiferenciaConciliacion, EvidenciaAjuste, Hallazgo, HallazgoAnexo, HallazgoAuditoria,
                        LineaAjuste, PartidaAbierta, PeriodoAjuste, ReglaAjuste, ReversionAjuste, RevisionAjuste, SolicitudAjuste,
                        TipoAjuste, ValidacionAjuste, VersionAjuste)
from app.regularizacion import catalogo, motores_a as ma, motores_b as mb, validacion as va
from app.regularizacion.base import (CERO, Conflicto, ErrorRegularizacion, Plan, Propuesta, SinPermiso, afecta_resultado, dec,
                                     efecto_rubros, evento, exigir, fin_mes, huella, js, periodo_cerrado, puede, rol)

MOTORES = {"MANUAL": ma.manual, "RECLASIFICACION": ma.reclasificacion, "EXTORNO": ma.extorno, "PROVISIONES": ma.provision,
           "ANTICIPADOS": ma.anticipado, "DIFERENCIA_CAMBIO": ma.diferencia_cambio, "DEPRECIACION": ma.depreciacion, "DETERIORO": ma.deterioro,
           "SERVICIOS": mb.servicios, "DESTINO": mb.destino, "CUENTAS": mb.cuentas, "BANCARIA": mb.bancaria, "PLANILLAS": mb.planillas,
           "TRIBUTARIA": mb.tributaria, "PRESTAMOS": mb.prestamos, "NIC8": mb.nic8}
EDITABLES = ("BORRADOR", "PROPUESTO", "OBSERVADO", "PENDIENTE_DOCUMENTACION")
ANULABLES = ("BORRADOR", "PROPUESTO", "PENDIENTE_DOCUMENTACION", "PENDIENTE_REVISION", "OBSERVADO", "VALIDADO", "PENDIENTE_APROBACION", "RECHAZADO")
NO_VIGENTES = ("RECHAZADO", "ANULADO", "REVERTIDO")


def _hist(db, empresa_id, entidad, eid, usuario, rol_, de=None, a=None, comentario=None, cambios=None, version=None):
    db.add(RevisionAjuste(empresa_id=empresa_id, entidad=entidad, entidad_id=eid, version=version, de_estado=de, a_estado=a, comentario=comentario,
                          cambios=js(cambios) if cambios else None, usuario=usuario, rol=rol_))


def tipo_de(db, codigo) -> TipoAjuste:
    t = db.scalar(select(TipoAjuste).where(TipoAjuste.codigo == codigo, TipoAjuste.empresa_id.is_(None)))
    if not t:
        raise ErrorRegularizacion(f"Tipo de regularización no válido: {codigo}.")
    return t


def cargar(db, empresa_id, eid) -> AsientoAjuste:
    e = db.get(AsientoAjuste, eid)
    if not e or e.empresa_id != empresa_id:
        raise LookupError("Propuesta no encontrada")
    return e


def lineas_de(db, eid) -> list[LineaAjuste]:
    return list(db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == eid).order_by(LineaAjuste.numero_linea)))


def _codigo(db, empresa_id, ej, p) -> str:
    pref = f"REG-{ej}{p:02d}-"
    n = db.scalar(select(func.count()).select_from(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, AsientoAjuste.codigo.like(pref + "%")))
    return f"{pref}{n + 1:05d}"


# ------------------------------------------------------------------ solicitudes (integración con las fases 3–7)
CLAS_HALLAZGO = {"REQUIERE_AJUSTE": "REQUIERE_ASIENTO", "REQUIERE_RECLASIFICACION": "REQUIERE_RECLASIFICACION",
                 "REQUIERE_DOCUMENTACION": "REQUIERE_DOCUMENTACION", "REQUIERE_PARAMETRIZACION": "REQUIERE_CORRECCION_PARAMETRIZACION",
                 "REQUIERE_CONCILIACION": "REQUIERE_DOCUMENTACION", "REQUIERE_EVALUACION_TRIBUTARIA": "REQUIERE_EVALUACION_TRIBUTARIA",
                 "REQUIERE_EVALUACION_LEGAL": "REQUIERE_EVALUACION_LEGAL", "NO_REQUIERE_AJUSTE": "NO_REQUIERE_ASIENTO"}
TIPO_MODULO = {"INTEGRIDAD": "MANUAL", "ASIENTOS": "MANUAL", "DUPLICIDADES": "EXTORNO", "CXC": "CXC", "CXP": "CXP", "TESORERIA": "BANCARIA",
               "GASTOS": "RECLASIFICACION", "ORIGEN_DESTINO": "ORIGEN_DESTINO", "PARAMETRIZACION": "PARAMETRIZACION", "INGRESOS": "MANUAL",
               "SERVICIOS": "SERVICIOS_PROCESO", "ACTIVOS": "DEPRECIACION", "INVENTARIOS": "DETERIORO", "PLANILLAS": "PLANILLA",
               "TRIBUTARIA": "REPARO_TRIBUTARIO", "DEVENGOS": "PROVISION_DEVENGO", "ESTADISTICA": "MANUAL", "CONFIGURABLE": "MANUAL"}
CLAS_DIFERENCIA = {"REGISTRO_FALTANTE_CONTABILIDAD": ("REQUIERE_ASIENTO", None), "REGISTRO_FALTANTE_FUENTE_EXTERNA": ("REQUIERE_DOCUMENTACION", "DOCUMENTACION"),
                   "DIFERENCIA_MONETARIA": ("REQUIERE_AJUSTE_IMPORTE", "AJUSTE_IMPORTE"), "DIFERENCIA_TEMPORAL": ("NO_REQUIERE_ASIENTO", "SIN_ASIENTO"),
                   "DIFERENCIA_TIPO_CAMBIO": ("REQUIERE_AJUSTE_IMPORTE", "DIFERENCIA_CAMBIO"), "DIFERENCIA_CLASIFICACION": ("REQUIERE_RECLASIFICACION", "RECLASIFICACION"),
                   "DOCUMENTO_DUPLICADO": ("REQUIERE_EXTORNO", "EXTORNO"), "DOCUMENTO_PENDIENTE_SUSTENTO": ("REQUIERE_DOCUMENTACION", "DOCUMENTACION"),
                   "DIFERENCIA_CORTE": ("REQUIERE_ASIENTO", "PROVISION_DEVENGO"), "DIFERENCIA_PARAMETRIZACION": ("REQUIERE_CORRECCION_PARAMETRIZACION", "PARAMETRIZACION"),
                   "DIFERENCIA_NO_IDENTIFICADA": ("REQUIERE_DOCUMENTACION", "DOCUMENTACION"), "COINCIDENCIA_AMBIGUA": ("REQUIERE_DOCUMENTACION", "DOCUMENTACION")}
SIN_ASIENTO_CLAS = ("REQUIERE_CORRECCION_PARAMETRIZACION", "REQUIERE_DOCUMENTACION", "REQUIERE_EVALUACION_TRIBUTARIA", "REQUIERE_EVALUACION_LEGAL",
                    "NO_REQUIERE_ASIENTO")
MOTIVO_SIN_ASIENTO = {
    "REQUIERE_CORRECCION_PARAMETRIZACION": "Error de parametrización o de presentación de reportes: se corrige la configuración (ERP o estado de "
                                           "resultados); no se genera un asiento.",
    "REQUIERE_DOCUMENTACION": "Se requiere documentación o identificación antes de evaluar un ajuste.",
    "REQUIERE_EVALUACION_TRIBUTARIA": "Evaluación tributaria (reparo, diferencia permanente, rectificación): no genera asiento contable automático.",
    "REQUIERE_EVALUACION_LEGAL": "Requiere evaluación legal (exigibilidad, prescripción o extinción) antes de cualquier ajuste.",
    "NO_REQUIERE_ASIENTO": "El hecho no requiere registro contable (p. ej. diferencia temporal).",
}


def _nueva_solicitud(db, empresa_id, usuario, h, **kw) -> tuple[SolicitudAjuste, bool]:
    ya = db.scalar(select(SolicitudAjuste).where(SolicitudAjuste.empresa_id == empresa_id, SolicitudAjuste.huella == h))
    if ya:
        return ya, False
    n = db.scalar(select(func.count()).select_from(SolicitudAjuste).where(SolicitudAjuste.empresa_id == empresa_id)) or 0
    s = SolicitudAjuste(empresa_id=empresa_id, codigo=f"SOL-{n + 1:06d}", huella=h, usuario=usuario, **kw)
    if s.clasificacion in SIN_ASIENTO_CLAS:
        s.estado = "SIN_ASIENTO"
        s.motivo_sin_asiento = s.motivo_sin_asiento or MOTIVO_SIN_ASIENTO[s.clasificacion]
    db.add(s)
    db.flush()
    _hist(db, empresa_id, "REQUEST", s.id, usuario, None, None, s.estado, f"Origen {s.origen}")
    return s, True


def crear_solicitud(db, empresa_id, usuario, d: dict) -> tuple[SolicitudAjuste, bool]:
    r = exigir(db, empresa_id, usuario, "elaborar")
    if d.get("clasificacion") not in catalogo.TIPO and d.get("clasificacion") not in {t[3] for t in catalogo.TIPOS}:
        raise ErrorRegularizacion("Clasificación no válida.")
    h = d.get("huella") or huella("MAN", empresa_id, d.get("titulo"), d.get("cuenta"), d.get("importe"), d.get("periodo"))
    s, nueva = _nueva_solicitud(db, empresa_id, usuario, h, origen="MANUAL", clasificacion=d["clasificacion"], tipo_sugerido=d.get("tipo_sugerido"),
                                titulo=d.get("titulo") or "Solicitud manual", descripcion=d.get("descripcion"), cuenta=d.get("cuenta"),
                                tercero=d.get("tercero"), importe=dec(d.get("importe")), ejercicio=d.get("ejercicio"), periodo=d.get("periodo"),
                                responsable=d.get("responsable"))
    evento(db, empresa_id, usuario, "CREAR_SOLICITUD", "solicitud", s.id, {"nueva": nueva}, r)
    return s, nueva


def desde_hallazgos(db, empresa_id, usuario, ids: list[int] | None = None) -> dict:
    """Hallazgos CONFIRMADOS de la auditoría (fase 7) → solicitudes. Los hallazgos superpuestos (mismo grupo de exposición) generan
    una sola solicitud: un hecho económico, una propuesta."""
    r = exigir(db, empresa_id, usuario, "elaborar")
    q = select(HallazgoAuditoria).where(HallazgoAuditoria.empresa_id == empresa_id, HallazgoAuditoria.tipo == "CONFIRMADO")
    q = q.where(HallazgoAuditoria.id.in_(ids)) if ids else q.where(HallazgoAuditoria.en_bandeja_regularizacion.is_(True))
    creadas, existentes, omitidos = [], [], []
    for h in db.scalars(q.order_by(HallazgoAuditoria.id)):
        if not h.regularizacion:
            omitidos.append({"hallazgo": h.codigo, "motivo": "Sin clasificación de regularización (fase 7)."})
            continue
        clas = CLAS_HALLAZGO[h.regularizacion]
        tipo = TIPO_MODULO.get(h.modulo, "MANUAL")
        if clas == "REQUIERE_CORRECCION_PARAMETRIZACION":
            tipo = "PARAMETRIZACION"
        elif clas == "REQUIERE_EVALUACION_TRIBUTARIA":
            tipo = "REPARO_TRIBUTARIO"
        elif clas == "REQUIERE_RECLASIFICACION" and tipo in ("MANUAL", "EXTORNO"):
            tipo = "RECLASIFICACION"
        s, nueva = _nueva_solicitud(db, empresa_id, usuario, huella("HECHO", empresa_id, h.clave_exposicion), origen="AUDITORIA",
                                    origen_tabla="audit_findings", origen_id=h.id, finding_id=h.id, clasificacion=clas, tipo_sugerido=tipo,
                                    titulo=h.titulo[:255], descripcion=h.condicion, cuenta=h.cuenta, tercero=h.tercero, documento=h.documento,
                                    asiento=h.asiento, linea_id=h.linea_id, importe=h.importe_confirmado or h.importe, ejercicio=h.periodo // 100,
                                    periodo=h.periodo % 100, responsable=h.responsable,
                                    datos=js({"modulo": h.modulo, "regla": h.regla_codigo, "recomendacion": h.recomendacion, "criterio": h.criterio}))
        (creadas if nueva else existentes).append(s.codigo)
        if nueva:
            db.add(EvidenciaAjuste(empresa_id=empresa_id, request_id=s.id, tipo="HALLAZGO", tabla="audit_findings", registro_id=h.id,
                                   descripcion=f"Hallazgo confirmado {h.codigo}: {h.titulo}"))
    evento(db, empresa_id, usuario, "SOLICITUDES_DESDE_AUDITORIA", "solicitud", None, {"creadas": creadas, "existentes": existentes}, r)
    return {"creadas": creadas, "existentes": existentes, "omitidos": omitidos}


def desde_conciliacion(db, empresa_id, usuario, ids: list[int]) -> dict:
    r = exigir(db, empresa_id, usuario, "elaborar")
    creadas, existentes = [], []
    for d in db.scalars(select(DiferenciaConciliacion).where(DiferenciaConciliacion.empresa_id == empresa_id, DiferenciaConciliacion.id.in_(ids))):
        clas, tipo = CLAS_DIFERENCIA.get(d.clasificacion, ("REQUIERE_DOCUMENTACION", "DOCUMENTACION"))
        if tipo is None:
            tipo = {"BANCARIA": "BANCARIA", "PLANILLAS": "PLANILLA"}.get(d.tipo_conciliacion, "MANUAL")
        s, nueva = _nueva_solicitud(db, empresa_id, usuario, huella("CONC", empresa_id, d.origen_id or d.id, d.huella), origen="CONCILIACION",
                                    origen_tabla="reconciliation_differences", origen_id=d.id, clasificacion=clas, tipo_sugerido=tipo,
                                    titulo=f"{d.clasificacion.replace('_', ' ').capitalize()} — {d.documento or d.cuenta or ''}"[:255],
                                    descripcion=d.explicacion, cuenta=d.cuenta, tercero=d.tercero, documento=d.documento, importe=abs(d.importe),
                                    ejercicio=d.fecha.year if d.fecha else None, periodo=d.fecha.month if d.fecha else None,
                                    datos=js({"tipo_conciliacion": d.tipo_conciliacion, "clasificacion": d.clasificacion}))
        (creadas if nueva else existentes).append(s.codigo)
        if nueva:
            db.add(EvidenciaAjuste(empresa_id=empresa_id, request_id=s.id, tipo="CONCILIACION", tabla="reconciliation_differences", registro_id=d.id,
                                   descripcion=f"Diferencia {d.codigo}: {d.explicacion}"))
    evento(db, empresa_id, usuario, "SOLICITUDES_DESDE_CONCILIACION", "solicitud", None, {"creadas": creadas}, r)
    return {"creadas": creadas, "existentes": existentes}


def desde_anexos(db, empresa_id, usuario, ids: list[int]) -> dict:
    r = exigir(db, empresa_id, usuario, "elaborar")
    creadas, existentes = [], []
    for h in db.scalars(select(HallazgoAnexo).where(HallazgoAnexo.empresa_id == empresa_id, HallazgoAnexo.id.in_(ids))):
        s, nueva = _nueva_solicitud(db, empresa_id, usuario, huella("ANX", empresa_id, h.huella), origen="ANEXOS", origen_tabla="annex_findings",
                                    origen_id=h.id, clasificacion="REQUIERE_DOCUMENTACION" if not h.importe else "REQUIERE_ASIENTO",
                                    tipo_sugerido="MANUAL", titulo=h.titulo[:255], descripcion=h.detalle, importe=h.importe or CERO)
        (creadas if nueva else existentes).append(s.codigo)
    evento(db, empresa_id, usuario, "SOLICITUDES_DESDE_ANEXOS", "solicitud", None, {"creadas": creadas}, r)
    return {"creadas": creadas, "existentes": existentes}


def desde_analisis(db, empresa_id, usuario, ids: list[int]) -> dict:
    r = exigir(db, empresa_id, usuario, "elaborar")
    creadas, existentes = [], []
    for h in db.scalars(select(Hallazgo).where(Hallazgo.empresa_id == empresa_id, Hallazgo.id.in_(ids), Hallazgo.estado == "CONFIRMADO")):
        s, nueva = _nueva_solicitud(db, empresa_id, usuario, huella("HECHO", empresa_id, h.clave_exposicion), origen="ANALISIS",
                                    origen_tabla="account_analysis_findings", origen_id=h.id, clasificacion="REQUIERE_ASIENTO", tipo_sugerido="MANUAL",
                                    titulo=h.titulo[:255], descripcion=h.explicacion, cuenta=h.cuenta, tercero=h.tercero, documento=h.documento,
                                    asiento=h.asiento, linea_id=h.linea_id, importe=h.importe)
        (creadas if nueva else existentes).append(s.codigo)
    evento(db, empresa_id, usuario, "SOLICITUDES_DESDE_ANALISIS", "solicitud", None, {"creadas": creadas}, r)
    return {"creadas": creadas, "existentes": existentes}


def desde_compensacion(db, empresa_id, usuario, ids: list[int]) -> dict:
    r = exigir(db, empresa_id, usuario, "elaborar")
    creadas, existentes = [], []
    for it in db.scalars(select(PartidaAbierta).where(PartidaAbierta.empresa_id == empresa_id, PartidaAbierta.id.in_(ids))):
        lado = "CXC" if it.cuenta[:1] == "1" else "CXP"
        s, nueva = _nueva_solicitud(db, empresa_id, usuario, huella("PART", empresa_id, it.clave_fuente), origen="COMPENSACION", origen_tabla="open_items",
                                    origen_id=it.id, clasificacion="REQUIERE_RECLASIFICACION", tipo_sugerido=lado,
                                    titulo=f"Partida pendiente {it.cuenta} {it.serie or ''}-{it.numero or ''} {it.razon_social or ''}"[:255],
                                    cuenta=it.cuenta, tercero=it.tercero, documento=f"{it.serie or ''}-{it.numero or ''}",
                                    importe=it.importe - it.importe_comprometido)
        (creadas if nueva else existentes).append(s.codigo)
    evento(db, empresa_id, usuario, "SOLICITUDES_DESDE_COMPENSACION", "solicitud", None, {"creadas": creadas}, r)
    return {"creadas": creadas, "existentes": existentes}


def actualizar_solicitud(db, empresa_id, sid, usuario, d: dict) -> SolicitudAjuste:
    r = exigir(db, empresa_id, usuario, "elaborar")
    s = db.get(SolicitudAjuste, sid)
    if not s or s.empresa_id != empresa_id:
        raise LookupError("Solicitud no encontrada")
    antes = {"clasificacion": s.clasificacion, "estado": s.estado}
    if d.get("clasificacion"):
        if d["clasificacion"] not in {t[3] for t in catalogo.TIPOS}:
            raise ErrorRegularizacion("Clasificación no válida.")
        s.clasificacion = d["clasificacion"]
        if s.clasificacion in SIN_ASIENTO_CLAS:
            if len((d.get("motivo") or "").strip()) < 15:
                raise ErrorRegularizacion("Explique por qué no requiere asiento (mínimo 15 caracteres).")
            s.estado, s.motivo_sin_asiento = "SIN_ASIENTO", d["motivo"]
        elif s.estado == "SIN_ASIENTO":
            s.estado = "PENDIENTE"
    if d.get("estado") == "DESCARTADA":
        if len((d.get("motivo") or "").strip()) < 15:
            raise ErrorRegularizacion("Justifique el descarte (mínimo 15 caracteres).")
        s.estado, s.motivo_sin_asiento = "DESCARTADA", d["motivo"]
    for k in ("responsable", "tipo_sugerido", "accion_alternativa"):
        if d.get(k) is not None:
            setattr(s, k, d[k])
    _hist(db, empresa_id, "REQUEST", s.id, usuario, r, antes["estado"], s.estado, d.get("motivo"), {"antes": antes})
    evento(db, empresa_id, usuario, "ACTUALIZAR_SOLICITUD", "solicitud", s.id, d, r)
    return s


# ------------------------------------------------------------------ generación de propuestas
def generar(db, empresa_id, usuario, motor: str, ejercicio: int, periodo: int, params: dict, request_id: int | None = None,
            batch_id: int | None = None, fecha: date | None = None, estado="PROPUESTO", plan: Plan | None = None) -> dict:
    """Ejecuta un generador y guarda sus propuestas. Devuelve {propuestas, sin_asiento, duplicadas}."""
    r = exigir(db, empresa_id, usuario, "elaborar")
    if motor not in MOTORES:
        raise ErrorRegularizacion("Motor de regularización no válido.")
    sol = None
    if request_id:
        sol = db.get(SolicitudAjuste, request_id)
        if not sol or sol.empresa_id != empresa_id:
            raise LookupError("Solicitud no encontrada")
        if sol.estado in ("DESCARTADA",):
            raise ErrorRegularizacion("La solicitud fue descartada.")
    ctx = ma.Ctx(db, empresa_id, usuario, plan or Plan(db, empresa_id), ejercicio, periodo)
    res = MOTORES[motor](ctx, params)
    props = res if isinstance(res, list) else [res]
    out = {"propuestas": [], "sin_asiento": [], "duplicadas": []}
    for p in props:
        if p.sin_asiento:
            out["sin_asiento"].append({"tipo": p.tipo, "glosa": p.glosa, "clasificacion": p.clasificacion, "justificacion": p.justificacion,
                                       "accion_alternativa": p.accion_alternativa, "calculo": p.calculo})
            if sol and len(props) == 1:
                sol.clasificacion, sol.estado = p.clasificacion or sol.clasificacion, "SIN_ASIENTO"
                sol.motivo_sin_asiento, sol.accion_alternativa = p.justificacion, p.accion_alternativa
                _hist(db, empresa_id, "REQUEST", sol.id, usuario, r, None, "SIN_ASIENTO", p.justificacion)
            continue
        try:
            e = crear(db, empresa_id, usuario, p, ejercicio, periodo, fecha=p.fecha or fecha, request=sol, batch_id=batch_id, estado=estado, plan=ctx.plan)
        except Conflicto as ex:
            out["duplicadas"].append({"glosa": p.glosa, "mensaje": str(ex)})
            continue
        out["propuestas"].append(e)
        if p.fecha_reversion:   # reversión programada de la provisión, pendiente de aprobación
            out["propuestas"].append(_reversion_programada(db, empresa_id, usuario, e, p.fecha_reversion, ctx.plan))
    evento(db, empresa_id, usuario, "GENERAR", "motor", None, {"motor": motor, "propuestas": [e.codigo for e in out["propuestas"]],
                                                                 "sin_asiento": len(out["sin_asiento"]), "duplicadas": len(out["duplicadas"])}, r)
    return out


def _reversion_programada(db, empresa_id, usuario, e: AsientoAjuste, fecha: date, plan) -> AsientoAjuste:
    ls = []
    for x in lineas_de(db, e.id):
        ls.append(ma.Linea(cuenta=x.cuenta, debe=x.haber_mn, haber=x.debe_mn, glosa=f"Reversión programada de {e.codigo}"[:255], tercero=x.documento_tercero,
                           razon_social=x.razon_social, centro_costo=x.centro_costo, proyecto=x.proyecto, referencia_original=f"{e.codigo} L{x.numero_linea}"))
    p = Propuesta(tipo="EXTORNO", motor="EXTORNO", glosa=f"Reversión programada de {e.codigo}", lineas=ls, huella=huella("REVPROG", e.id),
                  problema=f"La provisión {e.codigo} debe revertirse cuando se registre el comprobante definitivo.",
                  sustento=f"Propuesta de origen {e.codigo}.", justificacion="Evita duplicar el gasto al contabilizar el comprobante definitivo.",
                  reversion_de_id=None, reversion={"tipo": "PROGRAMADA", "importe": e.total_debe, "motivo": "Reversión programada", "fecha_programada": fecha},
                  evidencias=[{"tipo": "PROPUESTA", "tabla": "adjustment_entries", "registro_id": e.id, "descripcion": f"Provisión {e.codigo}"}])
    r = crear(db, empresa_id, usuario, p, fecha.year, fecha.month, fecha=fecha, estado="BORRADOR", plan=plan, origen_reversion=e.id)
    return r


def crear(db, empresa_id, usuario, p: Propuesta, ejercicio: int, periodo: int, *, fecha: date | None = None, request: SolicitudAjuste | None = None,
          batch_id: int | None = None, estado="PROPUESTO", plan: Plan | None = None, template=None, origen_reversion: int | None = None) -> AsientoAjuste:
    r = exigir(db, empresa_id, usuario, "elaborar")
    if not p.lineas:
        raise ErrorRegularizacion("La propuesta no tiene líneas.")
    if p.huella:
        dup = db.scalar(select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, AsientoAjuste.huella_hecho == p.huella,
                                                    AsientoAjuste.vigente.is_(True), AsientoAjuste.estado.notin_(NO_VIGENTES)))
        if dup:
            raise Conflicto(f"Ya existe la propuesta {dup.codigo} ({dup.estado}) para el mismo hecho económico.")
    t = tipo_de(db, p.tipo)
    plan = plan or Plan(db, empresa_id)
    fecha = fecha or fin_mes(ejercicio, periodo)
    td, th = p.total()
    e = AsientoAjuste(empresa_id=empresa_id, codigo=_codigo(db, empresa_id, ejercicio, periodo), ejercicio=ejercicio, periodo=periodo,
                      fecha_contable=fecha, subdiario=None, tipo=p.tipo, motor=p.motor, glosa=p.glosa[:255], moneda=p.moneda or "PEN",
                      tipo_cambio=p.tipo_cambio, fuente_tipo_cambio=(p.fuente_tc or None) and p.fuente_tc[:120], request_id=request.id if request else None,
                      finding_id=request.finding_id if request else None, template_id=template.id if template else None,
                      template_version=template.version if template else None, regla=p.calculo.get("regla") if isinstance(p.calculo, dict) else None,
                      batch_id=batch_id, documento_sustento=p.documento_sustento, problema=p.problema, sustento=p.sustento,
                      justificacion=p.justificacion, efecto=p.efecto, documentacion_requerida=p.documentacion or None,
                      responsable_aprobacion=p.responsable, advertencias=js(p.advertencias) if p.advertencias else None,
                      calculo=js(p.calculo) if p.calculo else None, impacto=js(efecto_rubros(p.lineas)), total_debe=td, total_haber=th,
                      afecta_resultados=afecta_resultado(p.lineas), afecta_patrimonio=any(x.cuenta.startswith("5") for x in p.lineas),
                      validacion_profesional=p.validacion_profesional or t.validacion_profesional,
                      aprobacion_especial=p.aprobacion_especial or t.aprobacion_especial or any(x.cuenta.startswith("5") for x in p.lineas),
                      huella_hecho=p.huella, reversion_de_id=p.reversion_de_id or origen_reversion, asiento_original=p.asiento_original,
                      fecha_reversion_prevista=(p.reversion or {}).get("fecha_programada"), estado=estado, usuario=usuario)
    db.add(e)
    db.flush()
    _guardar_lineas(db, e, p.lineas, plan)
    for ev in p.evidencias:
        db.add(EvidenciaAjuste(empresa_id=empresa_id, entry_id=e.id, origen="SISTEMA", tipo=ev.get("tipo", "OTRO"), tabla=ev.get("tabla"),
                               registro_id=ev.get("registro_id"), descripcion=ev.get("descripcion") or "", datos=js(ev["datos"]) if ev.get("datos") else None))
    if p.calculo:
        db.add(EvidenciaAjuste(empresa_id=empresa_id, entry_id=e.id, origen="SISTEMA", tipo="CALCULO", descripcion=f"Cálculo del motor {p.motor}",
                               datos=js(p.calculo)))
    if request:
        db.add(EvidenciaAjuste(empresa_id=empresa_id, entry_id=e.id, origen="SISTEMA", tipo="SOLICITUD", tabla="adjustment_requests",
                               registro_id=request.id, descripcion=f"Solicitud {request.codigo}: {request.titulo}"))
        if request.finding_id:
            db.add(EvidenciaAjuste(empresa_id=empresa_id, entry_id=e.id, origen="SISTEMA", tipo="HALLAZGO", tabla="audit_findings",
                                   registro_id=request.finding_id, descripcion="Hallazgo de auditoría confirmado (fase 7)"))
        request.estado = "EN_PROPUESTA"
    if p.reversion:
        db.add(ReversionAjuste(empresa_id=empresa_id, tipo=p.reversion["tipo"], original_entry_id=p.reversion_de_id or origen_reversion,
                               asiento_original=p.asiento_original, reversal_entry_id=e.id, importe=dec(p.reversion["importe"]),
                               fecha_programada=p.reversion.get("fecha_programada"), motivo=p.reversion.get("motivo") or "", usuario=usuario))
    db.flush()
    revalidar(db, e, usuario, plan)
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, None, estado, f"Generada por el motor {p.motor}", version=1)
    evento(db, empresa_id, usuario, "CREAR_PROPUESTA", "propuesta", e.id, {"codigo": e.codigo, "motor": p.motor, "tipo": p.tipo, "total": str(td),
                                                                           "request": request.codigo if request else None}, r)
    return e


def _guardar_lineas(db, e, lineas, plan: Plan):
    for i, x in enumerate(lineas, 1):
        db.add(LineaAjuste(entry_id=e.id, empresa_id=e.empresa_id, numero_linea=i, cuenta=x.cuenta, descripcion_cuenta=(plan.descripcion(x.cuenta) or "")[:255],
                           debe_mn=dec(x.debe), haber_mn=dec(x.haber), debe_me=dec(x.debe_me), haber_me=dec(x.haber_me),
                           documento_tercero=x.tercero, razon_social=x.razon_social, tipo_documento=x.tipo_documento, serie=x.serie,
                           numero_documento=x.numero, fecha_emision=x.fecha_emision, fecha_vencimiento=x.fecha_vencimiento,
                           centro_costo=x.centro_costo, proyecto=x.proyecto, maquinaria=x.maquinaria, unidad_negocio=x.unidad_negocio,
                           glosa=(x.glosa or e.glosa)[:255], linea_original_id=x.linea_original_id, referencia_original=x.referencia_original))
    db.flush()


def revalidar(db, e: AsientoAjuste, usuario, plan=None) -> list[dict]:
    ls = lineas_de(db, e.id)
    res = va.validar(db, e, ls, usuario, plan)
    for x in res:
        db.add(ValidacionAjuste(entry_id=e.id, version=e.version, usuario=usuario, **x))
    db.flush()
    return res


def ultimas_validaciones(db, e) -> list[dict]:
    filas = db.scalars(select(ValidacionAjuste).where(ValidacionAjuste.entry_id == e.id, ValidacionAjuste.version == e.version)
                       .order_by(ValidacionAjuste.id.desc())).all()
    vistos, out = set(), []
    for v in filas:
        if v.codigo in vistos:
            continue
        vistos.add(v.codigo)
        out.append({"codigo": v.codigo, "control": v.control, "severidad": v.severidad, "resultado": v.resultado, "mensaje": v.mensaje, "linea": v.linea})
    return sorted(out, key=lambda x: x["codigo"])


# ------------------------------------------------------------------ edición
def editar(db, empresa_id, eid, usuario, d: dict) -> AsientoAjuste:
    r = exigir(db, empresa_id, usuario, "elaborar")
    e = cargar(db, empresa_id, eid)
    if e.estado not in EDITABLES:
        raise ErrorRegularizacion(f"No se puede editar una propuesta en estado {e.estado}: "
                                  + ("genere una nueva versión o una propuesta de reversión." if e.estado in ("APROBADO", "EXPORTADO", "CONTABILIZADO")
                                     else "solicite su devolución (observación) primero."))
    _lock(db, e, d.get("lock_version"))
    antes = snapshot(db, e)
    for k in ("glosa", "subdiario", "numero_asiento", "documento_sustento", "problema", "sustento", "justificacion", "efecto", "documentacion_requerida",
              "moneda", "fuente_tipo_cambio"):
        if k in d and d[k] is not None:
            setattr(e, k, d[k])
    if d.get("tipo_cambio") not in (None, ""):
        e.tipo_cambio = dec(d["tipo_cambio"], None)
    if d.get("fecha_contable"):
        f = date.fromisoformat(d["fecha_contable"])
        e.fecha_contable, e.ejercicio, e.periodo = f, f.year, f.month if e.periodo != 13 else 13
    if d.get("lineas") is not None:
        plan = Plan(db, empresa_id)
        for x in lineas_de(db, e.id):
            db.delete(x)
        db.flush()
        nuevas = [ma.Linea.de_dict(x) for x in d["lineas"] if (x.get("cuenta") or "").strip()]
        _guardar_lineas(db, e, nuevas, plan)
        e.total_debe = sum((x.debe for x in nuevas), CERO)
        e.total_haber = sum((x.haber for x in nuevas), CERO)
        e.impacto = js(efecto_rubros(nuevas))
        e.afecta_resultados = afecta_resultado(nuevas)
        e.afecta_patrimonio = any(x.cuenta.startswith("5") for x in nuevas)
        e.aprobacion_especial = e.aprobacion_especial or e.afecta_patrimonio
    db.flush()
    revalidar(db, e, usuario)
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, e.estado, e.estado, d.get("comentario") or "Edición", {"antes": antes}, e.version)
    evento(db, empresa_id, usuario, "EDITAR_PROPUESTA", "propuesta", e.id, {"codigo": e.codigo}, r)
    return e


def _lock(db, e, lock_version):
    if lock_version is None:
        e.lock_version += 1
        return
    n = db.execute(update(AsientoAjuste).where(AsientoAjuste.id == e.id, AsientoAjuste.lock_version == int(lock_version))
                   .values(lock_version=AsientoAjuste.lock_version + 1)).rowcount
    if not n:
        raise Conflicto("La propuesta fue modificada por otro usuario: recargue antes de continuar.")
    db.refresh(e)


def snapshot(db, e) -> dict:
    cols = ("codigo", "ejercicio", "periodo", "fecha_contable", "subdiario", "numero_asiento", "tipo", "motor", "glosa", "moneda", "tipo_cambio",
            "fuente_tipo_cambio", "request_id", "finding_id", "template_id", "template_version", "documento_sustento", "problema", "sustento",
            "justificacion", "efecto", "documentacion_requerida", "total_debe", "total_haber", "version", "usuario", "revisado_por", "aprobado_por")
    return {**{k: getattr(e, k) for k in cols}, "lineas": [{c.key: getattr(x, c.key) for c in LineaAjuste.__table__.columns if c.key not in ("id", "entry_id")}
                                                         for x in lineas_de(db, e.id)]}


# ------------------------------------------------------------------ flujo de estados
ACCIONES = {
    # acción: (permiso, estados de origen, estado destino)
    "proponer": ("elaborar", {"BORRADOR"}, "PROPUESTO"),
    "solicitar_revision": ("elaborar", {"BORRADOR", "PROPUESTO", "OBSERVADO", "PENDIENTE_DOCUMENTACION"}, "PENDIENTE_REVISION"),
    "observar": ("revisar", {"PENDIENTE_REVISION", "VALIDADO", "PENDIENTE_APROBACION"}, "OBSERVADO"),
    "validar": ("revisar", {"PENDIENTE_REVISION"}, "VALIDADO"),
    "solicitar_aprobacion": ("revisar", {"VALIDADO"}, "PENDIENTE_APROBACION"),
    "aprobar": ("aprobar", {"PENDIENTE_APROBACION"}, "APROBADO"),
    "rechazar": ("revisar", {"PENDIENTE_REVISION", "VALIDADO", "PENDIENTE_APROBACION"}, "RECHAZADO"),
    "anular": ("elaborar", set(ANULABLES), "ANULADO"),
}


def accion(db, empresa_id, eid, usuario, nombre: str, comentario: str | None = None, lock_version=None) -> AsientoAjuste:
    if nombre not in ACCIONES:
        raise ErrorRegularizacion("Acción no válida.")
    permiso, origen, destino = ACCIONES[nombre]
    if nombre == "rechazar" and not (puede(db, empresa_id, usuario, "revisar") or puede(db, empresa_id, usuario, "aprobar")):
        raise SinPermiso("Sin permiso para rechazar.")
    r = exigir(db, empresa_id, usuario, permiso) if nombre != "rechazar" else rol(db, empresa_id, usuario)
    e = cargar(db, empresa_id, eid)
    if e.estado not in origen:
        raise ErrorRegularizacion(f"No se puede «{nombre.replace('_', ' ')}» una propuesta en estado {e.estado}.")
    if nombre in ("observar", "rechazar", "anular") and len((comentario or "").strip()) < 10:
        raise ErrorRegularizacion("Indique el motivo (mínimo 10 caracteres).")
    _lock(db, e, lock_version)
    de = e.estado
    res = revalidar(db, e, usuario) if nombre in ("solicitar_revision", "validar", "solicitar_aprobacion", "aprobar") else None
    if nombre == "solicitar_revision":
        falla_doc = any(x["codigo"] == "V09" and x["resultado"] == "FALLA" for x in res)
        bloq = va.bloqueantes(res, ignorar=("V09",))
        if bloq:
            raise ErrorRegularizacion("La propuesta tiene validaciones bloqueantes: " + " · ".join(f"{b['codigo']} {b['mensaje']}" for b in bloq))
        destino = "PENDIENTE_DOCUMENTACION" if falla_doc else destino
    if nombre == "validar":
        if usuario.lower() == e.usuario.lower():
            raise SinPermiso("Quien elabora la propuesta no puede revisarla (separación de funciones).")
        bloq = va.bloqueantes(res)
        if bloq:
            raise ErrorRegularizacion("No se puede validar con controles bloqueantes: " + " · ".join(f"{b['codigo']} {b['mensaje']}" for b in bloq))
        e.revisado_por = usuario
        db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="REVISION", decision="VALIDADO", comentario=comentario, usuario=usuario, rol=r))
    if nombre == "observar":
        db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="REVISION", decision="OBSERVADO", comentario=comentario, usuario=usuario, rol=r))
    if nombre == "aprobar":
        if usuario.lower() in {e.usuario.lower(), (e.revisado_por or "").lower()}:
            raise SinPermiso("Quien elabora o revisa la propuesta no puede aprobarla (separación de funciones).")
        bloq = va.bloqueantes(res)
        if bloq:
            raise ErrorRegularizacion("No se aprueba con controles bloqueantes (p. ej. asiento descuadrado): "
                                      + " · ".join(f"{b['codigo']} {b['mensaje']}" for b in bloq))
        if e.validacion_profesional and not e.validado_profesional_por:
            raise ErrorRegularizacion("La propuesta se basa en una estimación o juicio profesional: requiere validación profesional previa.")
        if (e.aprobacion_especial or e.excepcion_periodo) and not puede(db, empresa_id, usuario, "aprobar_especial"):
            raise SinPermiso("La propuesta afecta patrimonio, ejercicios anteriores o un periodo cerrado: requiere aprobación especializada.")
        e.aprobado_por, e.aprobado_en = usuario, datetime.now()
        snap = snapshot(db, e)
        snap["aprobado_por"] = usuario
        contenido = js(snap)
        e.hash_aprobado = hashlib.sha256(contenido.encode()).hexdigest()
        db.add(VersionAjuste(entry_id=e.id, version=e.version, motivo="APROBACION", contenido=contenido, hash=e.hash_aprobado, usuario=usuario))
        db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="ESPECIAL" if e.aprobacion_especial else "APROBACION", decision="APROBADO",
                                comentario=comentario, usuario=usuario, rol=r))
        if e.reversion_de_id:     # al aprobarse la reversión, la propuesta revertida queda REVERTIDA
            o = db.get(AsientoAjuste, e.reversion_de_id)
            if o and o.estado in ("APROBADO", "EXPORTADO", "CONTABILIZADO") and e.tipo == "EXTORNO" and not e.fecha_reversion_prevista:
                _hist(db, empresa_id, "ENTRY", o.id, usuario, r, o.estado, "REVERTIDO", f"Revertida por {e.codigo}", version=o.version)
                o.estado = "REVERTIDO"
        if e.request_id:
            s = db.get(SolicitudAjuste, e.request_id)
            if s:
                s.estado = "ATENDIDA"
    if nombre == "rechazar":
        if usuario.lower() == e.usuario.lower():
            raise SinPermiso("Quien elabora la propuesta no puede rechazarla; puede anularla.")
        db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="APROBACION", decision="RECHAZADO", comentario=comentario, usuario=usuario, rol=r))
        if e.request_id:
            s = db.get(SolicitudAjuste, e.request_id)
            if s and s.estado == "EN_PROPUESTA":
                s.estado = "PENDIENTE"
    if nombre == "anular" and e.request_id:
        s = db.get(SolicitudAjuste, e.request_id)
        if s and s.estado == "EN_PROPUESTA":
            s.estado = "PENDIENTE"
    e.estado = destino
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, de, destino, comentario, version=e.version)
    evento(db, empresa_id, usuario, nombre.upper(), "propuesta", e.id, {"codigo": e.codigo, "de": de, "a": destino, "comentario": comentario}, r)
    return e


def validar_profesional(db, empresa_id, eid, usuario, comentario: str) -> AsientoAjuste:
    r = exigir(db, empresa_id, usuario, "validar_profesional")
    e = cargar(db, empresa_id, eid)
    if not e.validacion_profesional:
        raise ErrorRegularizacion("La propuesta no requiere validación profesional.")
    if usuario.lower() == e.usuario.lower():
        raise SinPermiso("Quien elabora la estimación no puede validarla profesionalmente.")
    if len((comentario or "").strip()) < 20:
        raise ErrorRegularizacion("Documente la conclusión profesional (mínimo 20 caracteres).")
    if e.estado not in ("PROPUESTO", "PENDIENTE_DOCUMENTACION", "PENDIENTE_REVISION", "VALIDADO", "PENDIENTE_APROBACION"):
        raise ErrorRegularizacion(f"No se valida una propuesta en estado {e.estado}.")
    e.validado_profesional_por = usuario
    db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="PROFESIONAL", decision="VALIDADO", comentario=comentario, usuario=usuario, rol=r))
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, e.estado, e.estado, f"Validación profesional: {comentario}", version=e.version)
    evento(db, empresa_id, usuario, "VALIDACION_PROFESIONAL", "propuesta", e.id, {"codigo": e.codigo}, r)
    return e


def autorizar_excepcion(db, empresa_id, eid, usuario, motivo: str) -> AsientoAjuste:
    r = exigir(db, empresa_id, usuario, "aprobar_especial")
    e = cargar(db, empresa_id, eid)
    if not periodo_cerrado(db, empresa_id, e.ejercicio, e.periodo):
        raise ErrorRegularizacion("El periodo de la propuesta no está cerrado.")
    if len((motivo or "").strip()) < 20:
        raise ErrorRegularizacion("Documente el procedimiento excepcional (mínimo 20 caracteres).")
    if usuario.lower() == e.usuario.lower():
        raise SinPermiso("Quien elabora la propuesta no puede autorizar su excepción de periodo.")
    e.excepcion_periodo, e.excepcion_autorizada_por = True, usuario
    db.add(AprobacionAjuste(entry_id=e.id, version=e.version, nivel="EXCEPCION_PERIODO", decision="APROBADO", comentario=motivo, usuario=usuario, rol=r))
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, e.estado, e.estado, f"Excepción de periodo cerrado: {motivo}", version=e.version)
    evento(db, empresa_id, usuario, "EXCEPCION_PERIODO", "propuesta", e.id, {"codigo": e.codigo, "motivo": motivo}, r)
    revalidar(db, e, usuario)
    return e


def nueva_version(db, empresa_id, eid, usuario, motivo: str) -> AsientoAjuste:
    r = exigir(db, empresa_id, usuario, "elaborar")
    e = cargar(db, empresa_id, eid)
    if e.estado in ("EXPORTADO", "CONTABILIZADO"):
        raise ErrorRegularizacion("La propuesta ya fue exportada o contabilizada: genere una propuesta de reversión.")
    if e.estado not in ("APROBADO", "RECHAZADO", "OBSERVADO"):
        raise ErrorRegularizacion("Solo se versionan propuestas aprobadas (no exportadas), rechazadas u observadas; las demás se editan.")
    if not e.vigente:
        raise ErrorRegularizacion("La propuesta ya fue reemplazada por otra versión.")
    if len((motivo or "").strip()) < 10:
        raise ErrorRegularizacion("Indique el motivo de la nueva versión (mínimo 10 caracteres).")
    snap = snapshot(db, e)
    db.add(VersionAjuste(entry_id=e.id, version=e.version, motivo="REEMPLAZO", contenido=js(snap), hash=hashlib.sha256(js(snap).encode()).hexdigest(),
                         usuario=usuario))
    n = AsientoAjuste(**{c.key: getattr(e, c.key) for c in AsientoAjuste.__table__.columns
                         if c.key not in ("id", "codigo", "estado", "version", "anterior_id", "vigente", "revisado_por", "aprobado_por", "aprobado_en",
                                          "exportado_por", "hash_aprobado", "lock_version", "creado_en", "actualizado_en", "validado_profesional_por",
                                          "excepcion_autorizada_por", "usuario")})
    n.codigo, n.version, n.anterior_id, n.estado, n.usuario = f"{e.codigo.split('-v')[0]}-v{e.version + 1}", e.version + 1, e.id, "BORRADOR", usuario
    n.excepcion_periodo = False
    de = e.estado
    e.vigente = False
    if e.estado == "APROBADO":
        e.estado = "ANULADO"
    db.add(n)
    db.flush()
    for x in lineas_de(db, e.id):
        db.add(LineaAjuste(**{c.key: getattr(x, c.key) for c in LineaAjuste.__table__.columns if c.key not in ("id", "entry_id")}, entry_id=n.id))
    for ev in db.scalars(select(EvidenciaAjuste).where(EvidenciaAjuste.entry_id == e.id)):
        db.add(EvidenciaAjuste(**{c.key: getattr(ev, c.key) for c in EvidenciaAjuste.__table__.columns if c.key not in ("id", "entry_id", "creado_en")},
                               entry_id=n.id))
    db.flush()
    revalidar(db, n, usuario)
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, de, e.estado, f"Reemplazada por {n.codigo}: {motivo}", version=e.version)
    _hist(db, empresa_id, "ENTRY", n.id, usuario, r, None, "BORRADOR", f"Nueva versión de {e.codigo}: {motivo}", version=n.version)
    evento(db, empresa_id, usuario, "NUEVA_VERSION", "propuesta", n.id, {"de": e.codigo, "a": n.codigo, "motivo": motivo}, r)
    return n


def adjuntar(db, empresa_id, eid, usuario, nombre: str, contenido: bytes, descripcion: str) -> EvidenciaAjuste:
    r = exigir(db, empresa_id, usuario, "elaborar") if not puede(db, empresa_id, usuario, "revisar") else rol(db, empresa_id, usuario)
    e = cargar(db, empresa_id, eid)
    if not contenido:
        raise ErrorRegularizacion("Archivo vacío.")
    hs = hashlib.sha256(contenido).hexdigest()
    carpeta = Path(config.DATA_DIR) / "regularizacion" / str(empresa_id)
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{e.id}_{hs[:12]}_{Path(nombre).name}"
    ruta.write_bytes(contenido)
    ev = EvidenciaAjuste(empresa_id=empresa_id, entry_id=e.id, origen="USUARIO", tipo="ARCHIVO", descripcion=descripcion or Path(nombre).name,
                         nombre_archivo=Path(nombre).name[:255], ruta=str(ruta.relative_to(Path(config.DATA_DIR))), hash=hs, usuario=usuario)
    db.add(ev)
    db.flush()
    evento(db, empresa_id, usuario, "ADJUNTAR_EVIDENCIA", "propuesta", e.id, {"archivo": ev.nombre_archivo, "hash": hs}, r)
    if e.estado in EDITABLES or e.estado == "PENDIENTE_REVISION":
        revalidar(db, e, usuario)
    return ev


def comentar(db, empresa_id, eid, usuario, texto: str):
    r = rol(db, empresa_id, usuario)
    if r is None:
        raise SinPermiso("Sin rol en la empresa.")
    e = cargar(db, empresa_id, eid)
    if len((texto or "").strip()) < 3:
        raise ErrorRegularizacion("Comentario vacío.")
    _hist(db, empresa_id, "ENTRY", e.id, usuario, r, None, None, texto, version=e.version)
    evento(db, empresa_id, usuario, "COMENTAR", "propuesta", e.id, {"texto": texto[:200]}, r)


# ------------------------------------------------------------------ periodos y reglas
def cambiar_periodo(db, empresa_id, usuario, ejercicio: int, periodo: int, estado: str, motivo: str | None) -> PeriodoAjuste:
    r = exigir(db, empresa_id, usuario, "configurar")
    if estado not in ("ABIERTO", "CERRADO"):
        raise ErrorRegularizacion("Estado de periodo no válido.")
    if estado == "ABIERTO" and len((motivo or "").strip()) < 15:
        raise ErrorRegularizacion("La reapertura de un periodo requiere motivo (mínimo 15 caracteres).")
    p = db.scalar(select(PeriodoAjuste).where(PeriodoAjuste.empresa_id == empresa_id, PeriodoAjuste.ejercicio == ejercicio, PeriodoAjuste.periodo == periodo))
    if not p:
        p = PeriodoAjuste(empresa_id=empresa_id, ejercicio=ejercicio, periodo=periodo, usuario=usuario)
        db.add(p)
    p.estado, p.usuario, p.motivo = estado, usuario, motivo
    db.flush()
    evento(db, empresa_id, usuario, f"PERIODO_{estado}", "periodo", p.id, {"ejercicio": ejercicio, "periodo": periodo, "motivo": motivo}, r)
    return p


TIPOS_REGLA = ("CUENTAS", "DIMENSIONES", "DIFERENCIA_CAMBIO", "TRIBUTARIA", "TIPO_CAMBIO", "CLASIFICACION", "MASIVO")


def guardar_regla(db, empresa_id, usuario, d: dict) -> ReglaAjuste:
    r = exigir(db, empresa_id, usuario, "configurar")
    tipo = d.get("tipo")
    if tipo not in TIPOS_REGLA:
        raise ErrorRegularizacion(f"Tipo de regla no válido: {', '.join(TIPOS_REGLA)}.")
    clave = d.get("clave") or "*"
    params = d.get("parametros") or {}
    plan = Plan(db, empresa_id)
    if tipo == "CUENTAS":
        for k, v in params.items():
            if v and not plan.existe(v):
                raise ErrorRegularizacion(f"La cuenta {v} ({k}) no existe en el plan de cuentas.")
    normativa = tipo in ("TRIBUTARIA", "TIPO_CAMBIO")
    if normativa and not (d.get("fuente_oficial") or "").strip():
        raise ErrorRegularizacion("Las reglas tributarias y de tipo de cambio requieren fuente oficial (no se inventan normas ni tasas).")
    if tipo == "TRIBUTARIA" and not (d.get("norma_referencia") or "").strip():
        raise ErrorRegularizacion("Indique la norma de referencia de la regla tributaria.")
    previa = db.scalar(select(ReglaAjuste).where(ReglaAjuste.empresa_id == empresa_id, ReglaAjuste.tipo == tipo, ReglaAjuste.clave == clave,
                                                 ReglaAjuste.vigente.is_(True)))
    if previa:
        previa.vigente = False
    f = lambda k: date.fromisoformat(d[k]) if d.get(k) else None
    x = ReglaAjuste(empresa_id=empresa_id, tipo=tipo, clave=clave, version=(previa.version + 1) if previa else 1, parametros=js(params),
                    prioridad=int(d.get("prioridad") or 100), vigente_desde=f("vigente_desde"), vigente_hasta=f("vigente_hasta"), normativa=normativa,
                    norma_referencia=d.get("norma_referencia"), fuente_oficial=d.get("fuente_oficial"),
                    estado_validacion="PENDIENTE" if tipo == "TRIBUTARIA" else "NO_REQUIERE", usuario=usuario)
    db.add(x)
    db.flush()
    evento(db, empresa_id, usuario, "GUARDAR_REGLA", "regla", x.id, {"tipo": tipo, "clave": clave, "version": x.version}, r)
    return x


def validar_regla(db, empresa_id, rid, usuario) -> ReglaAjuste:
    r = exigir(db, empresa_id, usuario, "aprobar_especial")
    x = db.get(ReglaAjuste, rid)
    if not x or x.empresa_id != empresa_id:
        raise LookupError("Regla no encontrada")
    if x.estado_validacion != "PENDIENTE":
        raise ErrorRegularizacion("La regla no está pendiente de validación.")
    if usuario.lower() == x.usuario.lower():
        raise SinPermiso("Quien registra la regla tributaria no puede validarla.")
    x.estado_validacion, x.validada_por = "VALIDADA", usuario
    evento(db, empresa_id, usuario, "VALIDAR_REGLA", "regla", x.id, {"clave": x.clave}, r)
    return x
