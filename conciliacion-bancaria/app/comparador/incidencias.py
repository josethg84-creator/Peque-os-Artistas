"""Centro de incidencias de comparación y seguimiento de subsanaciones.

Las incidencias se generan desde los resultados de una ejecución (diferencias fuera de tolerancia, cuentas sin equivalencia,
documentos omitidos o duplicados, validaciones fallidas y cambios de configuración no documentados) con una HUELLA estable: una
nueva ejecución actualiza la misma incidencia en lugar de duplicarla. Si ya existe un hallazgo de auditoría (fase 7) del mismo
hecho, se vincula en lugar de crear otro. Las regularizaciones y cambios de parametrización se solicitan a la fase 8.

Estados: Detectado, Pendiente de revisión, En investigación, Justificado, Confirmado, Pendiente de corrección, En corrección,
Subsanado, Verificado, Cerrado, Reabierto. Una incidencia no se cierra automáticamente: «Verificado» exige una comparación
posterior a la subsanación en la que la diferencia ya no se reproduce, hecha por un usuario distinto de quien subsanó."""
import hashlib
from datetime import date

from pathlib import Path

from sqlalchemy import func, select, update

from app.comparador.base import CERO, Conflicto, ErrorComparador, SinPermiso, evento, exigir, h, hist, js, lj, rol
from app.core import config
from app.models import (DiferenciaConfiguracion, EjecucionComparacion, EvidenciaComparacion, HallazgoAuditoria, IncidenciaComparacion,
                        PlanAccionComparacion, ResultadoCuenta, ResultadoDocumento)

SIN_INCIDENCIA = ("SIN_DIFERENCIA", "DENTRO_TOLERANCIA", "DIFERENCIA_REDONDEO")
RIESGO = {"MOVIMIENTO_OMITIDO": "ALTO", "MOVIMIENTO_DUPLICADO_POTENCIAL": "ALTO", "ERROR_CONFIRMADO": "ALTO", "PENDIENTE_INVESTIGACION": "MEDIO",
          "DIFERENCIA_HOMOLOGACION": "MEDIO", "RECLASIFICACION": "MEDIO", "DIFERENCIA_TEMPORAL": "BAJO", "DIFERENCIA_MONEDA": "BAJO",
          "DIFERENCIA_ALCANCE": "BAJO", "DIFERENCIA_PARAMETRIZACION": "BAJO"}
TRANS = {
    "PENDIENTE_REVISION": ("gestionar", {"DETECTADO", "REABIERTO"}),
    "EN_INVESTIGACION": ("gestionar", {"DETECTADO", "PENDIENTE_REVISION", "REABIERTO"}),
    "JUSTIFICADO": ("revisar", {"DETECTADO", "PENDIENTE_REVISION", "EN_INVESTIGACION", "REABIERTO", "CONFIRMADO"}),
    "CONFIRMADO": ("revisar", {"DETECTADO", "PENDIENTE_REVISION", "EN_INVESTIGACION", "REABIERTO"}),
    "PENDIENTE_CORRECCION": ("gestionar", {"CONFIRMADO"}),
    "EN_CORRECCION": ("gestionar", {"CONFIRMADO", "PENDIENTE_CORRECCION"}),
    "SUBSANADO": ("gestionar", {"CONFIRMADO", "PENDIENTE_CORRECCION", "EN_CORRECCION"}),
    "VERIFICADO": ("revisar", {"SUBSANADO"}),
    "CERRADO": ("cerrar", {"VERIFICADO", "JUSTIFICADO"}),
    "REABIERTO": ("revisar", {"CERRADO", "VERIFICADO", "SUBSANADO", "JUSTIFICADO"}),
}


def _riesgo(cat, material):
    r = RIESGO.get(cat, "MEDIO")
    if material:
        r = {"ALTO": "CRITICO", "MEDIO": "ALTO", "BAJO": "MEDIO"}.get(r, r)
    return r


def _siguiente_codigo(db, empresa_id):
    n = db.scalar(select(func.count()).select_from(IncidenciaComparacion).where(IncidenciaComparacion.empresa_id == empresa_id)) or 0
    return f"INC-{n + 1:06d}"


def generar(db, p, run) -> dict:
    """Crea o actualiza las incidencias de la ejecución. Las que ya no se reproducen quedan «no vigentes» (no se cierran solas)."""
    rid = run.id
    candidatos = []
    for r in db.scalars(select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid, ResultadoCuenta.clasificacion.notin_(SIN_INCIDENCIA))
                        .order_by(func.abs(ResultadoCuenta.dif_sf).desc()).limit(2000)):
        candidatos.append({"ambito": "CUENTA", "clave": f"{r.par}|{r.categoria}|{r.patron or ''}", "cuenta": r.categoria, "importe_a": r.sf_a, "importe_b": r.sf_b,
                           "diferencia": r.dif_sf, "categoria": r.clasificacion, "material": r.material,
                           "titulo": f"{r.categoria} · {(r.descripcion or '')[:80]} · {r.clasificacion.replace('_', ' ').lower()}",
                           "causa": r.causa_sugerida, "evidencia": {"resultado_id": r.id, "cuentas_a": r.cuentas_a, "cuentas_b": r.cuentas_b, "regla": r.regla,
                                                                   "si": [str(r.si_a), str(r.si_b)], "debe": [str(r.debe_a), str(r.debe_b)],
                                                                   "haber": [str(r.haber_a), str(r.haber_b)], "sf": [str(r.sf_a), str(r.sf_b)]}})
    for d in db.scalars(select(ResultadoDocumento).where(ResultadoDocumento.run_id == rid, ResultadoDocumento.estado.notin_(("COINCIDE",)))
                        .order_by(func.abs(ResultadoDocumento.diferencia).desc()).limit(2000)):
        cat = {"OMITIDO_EN_B": "MOVIMIENTO_OMITIDO", "OMITIDO_EN_A": "PENDIENTE_INVESTIGACION", "DUPLICADO_EN_B": "MOVIMIENTO_DUPLICADO_POTENCIAL",
               "DIFERENCIA_TEMPORAL": "DIFERENCIA_TEMPORAL", "DIFERENCIA_PARAMETRIZACION": "DIFERENCIA_PARAMETRIZACION"}.get(d.estado, "PENDIENTE_INVESTIGACION")
        if d.ambito == "ORIGEN_DESTINO" and d.estado not in ("DIFERENCIA", "DIFERENCIA_PARAMETRIZACION"):
            cat = "DIFERENCIA_PARAMETRIZACION" if "TRANSFERENCIA" in d.estado or "CLASE_9" in d.estado else "PENDIENTE_INVESTIGACION"
        candidatos.append({"ambito": d.ambito, "clave": f"{d.ambito}|{d.categoria}|{d.tercero}|{d.documento}", "cuenta": d.categoria, "tercero": d.tercero,
                           "documento": d.documento, "importe_a": d.importe_a, "importe_b": d.importe_b, "diferencia": d.diferencia, "categoria": cat,
                           "material": False, "titulo": f"{d.ambito.lower()} · {d.documento or d.categoria} · {d.estado.replace('_', ' ').lower()}",
                           "causa": f"Estado del documento: {d.estado.replace('_', ' ').lower()}.", "evidencia": {"documento_id": d.id, **lj(d.detalle)}})
    for v in lj(run.validaciones, []):
        if v.get("resultado") == "DIFERENCIA":
            candidatos.append({"ambito": "VALIDACION", "clave": f"VAL|{v['fuente']}|{v['control']}", "cuenta": None, "importe_a": CERO, "importe_b": CERO,
                               "diferencia": CERO, "categoria": "PENDIENTE_INVESTIGACION", "material": False,
                               "titulo": f"Validación «{v['control']}» (fuente {v['fuente']})", "causa": v.get("detalle"), "evidencia": v})
    for dfc in db.scalars(select(DiferenciaConfiguracion).where(DiferenciaConfiguracion.run_id == rid, DiferenciaConfiguracion.documentado.is_(False))):
        candidatos.append({"ambito": "PARAMETRIZACION", "clave": f"CFG|{dfc.componente}|{dfc.clave}|{dfc.atributo}", "cuenta": dfc.clave, "importe_a": CERO,
                           "importe_b": CERO, "diferencia": CERO, "categoria": "DIFERENCIA_PARAMETRIZACION", "material": False,
                           "titulo": f"Cambio no documentado en {dfc.componente} {dfc.clave} {dfc.atributo or ''}".strip(), "causa": dfc.impacto,
                           "evidencia": {"anterior": dfc.valor_a, "actual": dfc.valor_b, "diferencia_id": dfc.id}})
    vistas = set()
    nuevas = actualizadas = reabiertas = 0
    for c in candidatos:
        hu = h(p.id, c["clave"])
        vistas.add(hu)
        inc = db.scalar(select(IncidenciaComparacion).where(IncidenciaComparacion.empresa_id == p.empresa_id, IncidenciaComparacion.huella == hu))
        if inc:
            inc.ultima_run_id, inc.vigente = rid, True
            inc.importe_a, inc.importe_b, inc.diferencia = c["importe_a"], c["importe_b"], c["diferencia"]
            if inc.estado in ("SUBSANADO", "VERIFICADO", "CERRADO"):
                hist(db, p.empresa_id, "INCIDENCIA", inc.id, "sistema", None, inc.estado, "REABIERTO", f"La diferencia se reproduce en la ejecución #{run.numero}.")
                inc.estado = "REABIERTO"
                reabiertas += 1
            actualizadas += 1
            continue
        ha = None
        if c["cuenta"] and c["diferencia"]:
            ha = db.scalar(select(HallazgoAuditoria.id).where(HallazgoAuditoria.empresa_id == p.empresa_id, HallazgoAuditoria.vigente.is_(True),
                                                              HallazgoAuditoria.cuenta == c["cuenta"].split(" ")[0],
                                                              func.abs(HallazgoAuditoria.importe) == abs(c["diferencia"])).limit(1))
        inc = IncidenciaComparacion(empresa_id=p.empresa_id, codigo=_siguiente_codigo(db, p.empresa_id), project_id=p.id, run_id=rid, ultima_run_id=rid,
                                    sistema_origen=p.sistema_a, sistema_destino=p.sistema_b, ambito=c["ambito"], cuenta=(c.get("cuenta") or None) and c["cuenta"][:120],
                                    tercero=c.get("tercero"), documento=(c.get("documento") or None) and c["documento"][:80], importe_a=c["importe_a"],
                                    importe_b=c["importe_b"], diferencia=c["diferencia"], categoria=c["categoria"], riesgo=_riesgo(c["categoria"], c["material"]),
                                    titulo=c["titulo"][:255], evidencia=js(c["evidencia"]), causa_sugerida=c["causa"],
                                    recomendacion=_recomendacion(c["categoria"]), huella=hu, hallazgo_auditoria_id=ha, usuario="sistema")
        db.add(inc)
        db.flush()
        db.add(EvidenciaComparacion(empresa_id=p.empresa_id, finding_id=inc.id, tipo="RESULTADO", descripcion=f"Ejecución #{run.numero}: {c['titulo'][:200]}",
                                    datos=js(c["evidencia"])))
        if ha:
            hist(db, p.empresa_id, "INCIDENCIA", inc.id, "sistema", None, None, "DETECTADO", f"Vinculada al hallazgo de auditoría #{ha} (no se duplica).")
        nuevas += 1
    no_rep = db.execute(update(IncidenciaComparacion).where(IncidenciaComparacion.project_id == p.id, IncidenciaComparacion.vigente.is_(True),
                                                            IncidenciaComparacion.huella.notin_(vistas) if vistas else IncidenciaComparacion.id > 0)
                        .values(vigente=False, ultima_run_id=rid)).rowcount
    res = {"nuevas": nuevas, "actualizadas": actualizadas, "reabiertas": reabiertas, "no_reproducidas": no_rep}
    ind = lj(run.indicadores)
    ind["incidencias"] = res
    run.indicadores = js(ind)
    return res


def _recomendacion(cat):
    return {"MOVIMIENTO_OMITIDO": "Ubicar el registro en el sistema de origen y completar la migración o regularizar con sustento.",
            "MOVIMIENTO_DUPLICADO_POTENCIAL": "Verificar si el registro está duplicado; de confirmarse, solicitar el extorno (fase 8).",
            "DIFERENCIA_HOMOLOGACION": "Completar la homologación de la cuenta (equivalencia aprobada) y volver a comparar.",
            "RECLASIFICACION": "Confirmar la reclasificación entre cuentas con documentos; si corresponde, solicitar la regularización.",
            "DIFERENCIA_PARAMETRIZACION": "Corregir la parametrización (no corresponde un asiento si solo afecta la presentación).",
            "DIFERENCIA_TEMPORAL": "Verificar el corte de los documentos en ambos sistemas.",
            "DIFERENCIA_MONEDA": "Revisar el tipo de cambio aplicado en la migración.",
            "DIFERENCIA_ALCANCE": "Confirmar si el alcance de la fuente B es parcial.",
            }.get(cat, "Investigar la diferencia con los movimientos de origen antes de concluir.")


def cargar(db, empresa_id, iid) -> IncidenciaComparacion:
    x = db.get(IncidenciaComparacion, iid)
    if not x or x.empresa_id != empresa_id:
        raise LookupError("Incidencia no encontrada")
    return x


def cambiar_estado(db, empresa_id, iid, usuario, nuevo, comentario=None, causa_confirmada=None, lock_version=None) -> IncidenciaComparacion:
    if nuevo not in TRANS:
        raise ErrorComparador("Estado no válido.")
    permiso, origen = TRANS[nuevo]
    r = exigir(db, empresa_id, usuario, permiso)
    x = cargar(db, empresa_id, iid)
    if x.estado not in origen:
        raise ErrorComparador(f"No se puede pasar de {x.estado} a {nuevo}.")
    if lock_version is not None and int(lock_version) != x.lock_version:
        raise Conflicto("La incidencia fue modificada por otro usuario.")
    if nuevo in ("JUSTIFICADO", "CERRADO", "REABIERTO") and len((comentario or "").strip()) < 15:
        raise ErrorComparador("Documente la justificación (mínimo 15 caracteres).")
    if nuevo == "CONFIRMADO":
        if len((causa_confirmada or "").strip()) < 10:
            raise ErrorComparador("Indique la causa confirmada con su evidencia (mínimo 10 caracteres): la causa sugerida no es una conclusión.")
        x.causa_confirmada = causa_confirmada
    if nuevo == "EN_CORRECCION" and not db.scalar(select(PlanAccionComparacion.id).where(PlanAccionComparacion.finding_id == x.id).limit(1)):
        raise ErrorComparador("Registre la acción correctiva antes de iniciar la corrección.")
    if nuevo == "SUBSANADO":
        x.subsanado_por = usuario
        ultima = db.scalar(select(func.max(EjecucionComparacion.id)).where(EjecucionComparacion.project_id == x.project_id))
        x.verificado_run_id = ultima        # la verificación exige una ejecución posterior a este punto
    if nuevo == "VERIFICADO":
        if usuario.lower() == (x.subsanado_por or "").lower():
            raise SinPermiso("Quien registra la subsanación no la verifica (separación de funciones).")
        posterior = db.scalar(select(EjecucionComparacion).where(EjecucionComparacion.project_id == x.project_id,
                                                                 EjecucionComparacion.id > (x.verificado_run_id or 0),
                                                                 EjecucionComparacion.estado_proceso.in_(("COMPLETADO", "REUTILIZADA")))
                              .order_by(EjecucionComparacion.id.desc()).limit(1))
        if not posterior:
            raise ErrorComparador("Ejecute una nueva comparación después de la corrección para verificar la subsanación.")
        if x.vigente and x.ultima_run_id >= posterior.id:
            raise ErrorComparador(f"La diferencia se sigue reproduciendo en la ejecución #{posterior.numero}: no se puede verificar.")
        x.verificado_por, x.verificado_run_id = usuario, posterior.id
    if nuevo == "CERRADO" and usuario.lower() == (x.verificado_por or "").lower():
        raise SinPermiso("Quien verifica no cierra la incidencia.")
    de = x.estado
    x.estado = nuevo
    x.lock_version += 1
    hist(db, empresa_id, "INCIDENCIA", x.id, usuario, r, de, nuevo, comentario or causa_confirmada)
    evento(db, empresa_id, usuario, "ESTADO_INCIDENCIA", "incidencia", x.id, {"de": de, "a": nuevo, "comentario": comentario}, r)
    return x


def actualizar(db, empresa_id, iid, usuario, d: dict) -> IncidenciaComparacion:
    r = exigir(db, empresa_id, usuario, "gestionar")
    x = cargar(db, empresa_id, iid)
    cambios = {}
    for k in ("responsable", "recomendacion"):
        if d.get(k) is not None:
            cambios[k] = (getattr(x, k), d[k])
            setattr(x, k, d[k])
    if d.get("fecha_limite"):
        cambios["fecha_limite"] = (x.fecha_limite, d["fecha_limite"])
        x.fecha_limite = date.fromisoformat(d["fecha_limite"])
    if d.get("categoria"):
        if len((d.get("justificacion") or "").strip()) < 15:
            raise ErrorComparador("La reclasificación de la diferencia requiere justificación documentada (mínimo 15 caracteres).")
        if d["categoria"] == "ERROR_CONFIRMADO":
            exigir(db, empresa_id, usuario, "revisar")
        cambios["categoria"] = (x.categoria, d["categoria"])
        x.categoria = d["categoria"]
    hist(db, empresa_id, "INCIDENCIA", x.id, usuario, r, None, None, d.get("justificacion") or js(cambios))
    evento(db, empresa_id, usuario, "ACTUALIZAR_INCIDENCIA", "incidencia", x.id, js(cambios), r)
    return x


def reclasificar_resultado(db, empresa_id, result_id, usuario, clasificacion, justificacion, causa_confirmada=None) -> ResultadoCuenta:
    """Cambia la clasificación sugerida de una diferencia con justificación documentada (queda en el historial)."""
    r = exigir(db, empresa_id, usuario, "clasificar")
    x = db.get(ResultadoCuenta, result_id)
    run = db.get(EjecucionComparacion, x.run_id) if x else None
    if not x or run.empresa_id != empresa_id:
        raise LookupError("Resultado no encontrado")
    if len((justificacion or "").strip()) < 15:
        raise ErrorComparador("Justifique la clasificación (mínimo 15 caracteres).")
    de = x.clasificacion
    x.clasificacion, x.justificacion, x.clasificado_por = clasificacion, justificacion, usuario
    if causa_confirmada:
        x.causa_confirmada = causa_confirmada
    hist(db, empresa_id, "RESULTADO", x.id, usuario, r, de, clasificacion, justificacion)
    evento(db, empresa_id, usuario, "RECLASIFICAR_DIFERENCIA", "resultado", x.id, {"de": de, "a": clasificacion}, r)
    return x


def plan(db, empresa_id, iid, usuario, d: dict) -> PlanAccionComparacion:
    r = exigir(db, empresa_id, usuario, "gestionar")
    x = cargar(db, empresa_id, iid)
    if not (d.get("descripcion") and d.get("responsable") and d.get("fecha_compromiso")):
        raise ErrorComparador("Indique la acción, el responsable y la fecha de compromiso.")
    pl = PlanAccionComparacion(finding_id=x.id, descripcion=d["descripcion"], tipo=d.get("tipo") or "CORRECCION", responsable=d["responsable"],
                               fecha_compromiso=date.fromisoformat(d["fecha_compromiso"]), usuario=usuario)
    db.add(pl)
    db.flush()
    hist(db, empresa_id, "INCIDENCIA", x.id, usuario, r, None, None, f"Acción correctiva: {pl.descripcion}")
    return pl


def comentar(db, empresa_id, iid, usuario, texto):
    r = rol(db, empresa_id, usuario)
    if not r:
        raise SinPermiso("Sin rol en la empresa.")
    x = cargar(db, empresa_id, iid)
    if len((texto or "").strip()) < 3:
        raise ErrorComparador("Comentario vacío.")
    hist(db, empresa_id, "INCIDENCIA", x.id, usuario, r, None, None, texto)


def adjuntar(db, empresa_id, iid, usuario, nombre, contenido, descripcion) -> EvidenciaComparacion:
    r = exigir(db, empresa_id, usuario, "gestionar") if not rol(db, empresa_id, usuario) in ("AUDITOR",) else "AUDITOR"
    x = cargar(db, empresa_id, iid)
    hs = hashlib.sha256(contenido).hexdigest()
    d = Path(config.DATA_DIR) / "comparador" / str(empresa_id) / "evidencias"
    d.mkdir(parents=True, exist_ok=True)
    ruta = d / f"{x.id}_{hs[:12]}_{Path(nombre).name}"
    ruta.write_bytes(contenido)
    ev = EvidenciaComparacion(empresa_id=empresa_id, finding_id=x.id, origen="USUARIO", tipo="ARCHIVO", descripcion=descripcion or Path(nombre).name,
                              nombre_archivo=Path(nombre).name, ruta=str(ruta.relative_to(Path(config.DATA_DIR))), hash=hs, usuario=usuario)
    db.add(ev)
    db.flush()
    evento(db, empresa_id, usuario, "EVIDENCIA_INCIDENCIA", "incidencia", x.id, {"archivo": ev.nombre_archivo, "hash": hs}, r)
    return ev


CLAS_SOLICITUD = {"RECLASIFICACION": "REQUIERE_RECLASIFICACION", "MOVIMIENTO_DUPLICADO_POTENCIAL": "REQUIERE_EXTORNO", "MOVIMIENTO_OMITIDO": "REQUIERE_ASIENTO",
                  "ERROR_CONFIRMADO": "REQUIERE_ASIENTO", "DIFERENCIA_PARAMETRIZACION": "REQUIERE_CORRECCION_PARAMETRIZACION",
                  "DIFERENCIA_HOMOLOGACION": "REQUIERE_CORRECCION_PARAMETRIZACION", "DIFERENCIA_MONEDA": "REQUIERE_AJUSTE_IMPORTE"}


def solicitar(db, empresa_id, iid, usuario, tipo: str) -> dict:
    """Solicita a la fase 8 una regularización o un cambio de parametrización (no genera asientos aquí)."""
    exigir(db, empresa_id, usuario, "gestionar")
    x = cargar(db, empresa_id, iid)
    if tipo == "REGULARIZACION" and x.estado not in ("CONFIRMADO", "PENDIENTE_CORRECCION", "EN_CORRECCION"):
        raise ErrorComparador("Solo se solicitan regularizaciones de incidencias confirmadas.")
    from app.regularizacion import servicio as s8
    clas = "REQUIERE_CORRECCION_PARAMETRIZACION" if tipo == "PARAMETRIZACION" else CLAS_SOLICITUD.get(x.categoria, "REQUIERE_DOCUMENTACION")
    sol, nueva = s8._nueva_solicitud(db, empresa_id, usuario, h("CMP", empresa_id, x.huella, tipo), origen="COMPARACION", origen_tabla="comparison_findings",
                                     origen_id=x.id, clasificacion=clas, tipo_sugerido="PARAMETRIZACION" if tipo == "PARAMETRIZACION" else None,
                                     titulo=x.titulo[:255], descripcion=x.causa_confirmada or x.causa_sugerida, cuenta=(x.cuenta or "")[:20] or None,
                                     tercero=x.tercero, documento=x.documento, importe=abs(x.diferencia), finding_id=x.hallazgo_auditoria_id)
    x.solicitud_ajuste_id = sol.id
    db.add(PlanAccionComparacion(finding_id=x.id, descripcion=f"Solicitud {sol.codigo} ({clas.replace('_', ' ').lower()}) a la fase 8",
                                 tipo="PARAMETRIZACION" if tipo == "PARAMETRIZACION" else "REGULARIZACION", responsable=usuario,
                                 fecha_compromiso=x.fecha_limite or date.today(), referencia=sol.codigo, usuario=usuario))
    hist(db, empresa_id, "INCIDENCIA", x.id, usuario, rol(db, empresa_id, usuario), None, None, f"Solicitud {sol.codigo} creada en regularizaciones.")
    evento(db, empresa_id, usuario, "SOLICITAR_FASE8", "incidencia", x.id, {"solicitud": sol.codigo, "nueva": nueva}, None)
    return {"solicitud": sol.codigo, "clasificacion": clas, "estado": sol.estado, "nueva": nueva}



