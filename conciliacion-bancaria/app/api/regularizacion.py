"""API del Centro inteligente de regularizaciones contables (fase 8). Todo se acota a `empresa_id` y al rol del usuario.
Herramienta complementaria al ERP: genera, valida, simula, aprueba y exporta propuestas; no modifica los registros originales
ni contabiliza en sistemas externos."""
import json
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, Usuario
from app.contable import trabajos
from app.core import config
from app.core.database import SessionLocal
from app.models import (AsientoAjuste, ConfirmacionExterna, Empresa, Escenario, EvidenciaAjuste, LineaDiario, LoteAjustes, LoteExportacion, PeriodoAjuste,
                        PlantillaExportacion, ReglaAjuste, SolicitudAjuste, Tercero, CentroCosto)
from app.regularizacion import (catalogo, consultas, exportar as ex, masivo, plantillas as pl, servicio, simulador, validacion as va)
from app.regularizacion.base import Conflicto, ErrorRegularizacion, Plan, SinPermiso, exigir

router = APIRouter(prefix="/regularizacion", tags=["Regularizaciones contables"])
ERRORES = (SinPermiso, ErrorRegularizacion, Conflicto, LookupError)


def _ok(fn, *a, **k):
    try:
        return fn(*a, **k)
    except ERRORES as exc:
        if isinstance(exc, LookupError):
            raise HTTPException(404, str(exc).strip("'"))
        raise HTTPException(exc.status, str(exc))


def _consultar(db, empresa_id, usuario):
    if not db.get(Empresa, empresa_id):
        raise HTTPException(404, "Empresa no encontrada")
    catalogo.sembrar(db)
    return _ok(exigir, db, empresa_id, usuario, "consultar")


def _x(datos, nombre, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
    return Response(datos, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


# ------------------------------------------------------------------ catálogo, tablero, búsquedas
@router.get("/catalogo")
def catalogo_(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    ex.sembrar(db, empresa_id)
    db.commit()
    return consultas.catalogo(db, empresa_id, usuario)


@router.get("/tablero")
def tablero(db: DB, usuario: Usuario, empresa_id: int, ejercicio: int | None = None):
    _consultar(db, empresa_id, usuario)
    return consultas.tablero(db, empresa_id, ejercicio)


@router.get("/cuentas")
def buscar_cuentas(db: DB, usuario: Usuario, empresa_id: int, q: str = "", limite: int = 20):
    """Autocompletado del editor: solo cuentas del plan de la empresa (o usadas en el libro si no hay plan)."""
    _consultar(db, empresa_id, usuario)
    plan = Plan(db, empresa_id)
    t = q.strip().upper()
    out = []
    for c, x in sorted(plan.cuentas.items()):
        if c.startswith(t) or t in (x.descripcion or "").upper():
            out.append({"cuenta": c, "descripcion": x.descripcion, "movimiento": x.admite_movimiento, "activa": x.activa,
                        "requiere_centro_costo": x.requiere_centro_costo})
            if len(out) >= limite:
                break
    if not plan.cuentas:
        out = [{"cuenta": c, "descripcion": plan.descripcion(c), "movimiento": True, "activa": True} for c in sorted(plan.usadas) if c.startswith(t)][:limite]
    return out


@router.get("/terceros")
def buscar_terceros(db: DB, usuario: Usuario, empresa_id: int, q: str = "", limite: int = 20):
    _consultar(db, empresa_id, usuario)
    t = f"%{q.strip()}%"
    out = [{"documento": x.numero_documento, "razon_social": x.razon_social, "rol": x.rol} for x in db.scalars(
        select(Tercero).where(Tercero.empresa_id == empresa_id, (Tercero.numero_documento.like(t)) | (Tercero.razon_social.ilike(t))).limit(limite))]
    if len(out) < limite:
        vistos = {x["documento"] for x in out}
        for d, r in db.execute(select(LineaDiario.documento_tercero, LineaDiario.razon_social).where(
                LineaDiario.empresa_id == empresa_id, (LineaDiario.documento_tercero.like(t)) | (LineaDiario.razon_social.ilike(t))).distinct().limit(limite)):
            if d and d not in vistos:
                vistos.add(d)
                out.append({"documento": d, "razon_social": r, "rol": None})
    return out[:limite]


@router.get("/centros")
def centros(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    cc = [{"codigo": x.codigo, "descripcion": x.descripcion} for x in db.scalars(select(CentroCosto).where(CentroCosto.empresa_id == empresa_id))]
    if not cc:
        cc = [{"codigo": c, "descripcion": None} for c in db.scalars(select(LineaDiario.centro_costo).where(
            LineaDiario.empresa_id == empresa_id, LineaDiario.centro_costo.isnot(None)).distinct())]
    return sorted(cc, key=lambda x: x["codigo"])


@router.get("/trabajos/{tid}")
def trabajo(tid: str):
    t = trabajos.obtener(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    return t


# ------------------------------------------------------------------ solicitudes
class SolicitudIn(BaseModel):
    clasificacion: str
    titulo: str
    tipo_sugerido: str | None = None
    descripcion: str | None = None
    cuenta: str | None = None
    tercero: str | None = None
    importe: str | None = None
    ejercicio: int | None = None
    periodo: int | None = None
    responsable: str | None = None


class IdsIn(BaseModel):
    ids: list[int] = []


@router.get("/solicitudes")
def solicitudes(db: DB, usuario: Usuario, empresa_id: int, estado: str | None = None, clasificacion: str | None = None, origen: str | None = None,
                pagina: int = 1, por_pagina: int = 50):
    _consultar(db, empresa_id, usuario)
    return consultas.solicitudes(db, empresa_id, {"estado": estado, "clasificacion": clasificacion, "origen": origen, "pagina": pagina,
                                                  "por_pagina": por_pagina})


@router.post("/solicitudes", status_code=201)
def crear_solicitud(d: SolicitudIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    s, nueva = _ok(servicio.crear_solicitud, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return {**consultas.fila(s), "nueva": nueva}


@router.post("/solicitudes/desde/{origen}")
def solicitudes_desde(origen: str, d: IdsIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    fn = {"auditoria": servicio.desde_hallazgos, "conciliacion": servicio.desde_conciliacion, "anexos": servicio.desde_anexos,
          "analisis": servicio.desde_analisis, "compensacion": servicio.desde_compensacion}.get(origen)
    if not fn:
        raise HTTPException(404, "Origen no válido")
    if origen != "auditoria" and not d.ids:
        raise HTTPException(422, "Seleccione los registros de origen.")
    r = _ok(fn, db, empresa_id, usuario, d.ids or None)
    db.commit()
    return r


class SolicitudUpd(BaseModel):
    clasificacion: str | None = None
    estado: str | None = None
    motivo: str | None = None
    responsable: str | None = None
    tipo_sugerido: str | None = None
    accion_alternativa: str | None = None


@router.patch("/solicitudes/{sid}")
def actualizar_solicitud(sid: int, d: SolicitudUpd, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    s = _ok(servicio.actualizar_solicitud, db, empresa_id, sid, usuario, d.model_dump(exclude_none=True))
    db.commit()
    return consultas.fila(s)


# ------------------------------------------------------------------ generación
class GenerarIn(BaseModel):
    motor: str
    ejercicio: int
    periodo: int = Field(ge=1, le=13)
    parametros: dict = {}
    request_id: int | None = None
    fecha: date | None = None


@router.post("/generar", status_code=201)
def generar(d: GenerarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    r = _ok(servicio.generar, db, empresa_id, usuario, d.motor, d.ejercicio, d.periodo, d.parametros, d.request_id, fecha=d.fecha)
    db.commit()
    return {"propuestas": [consultas.entrada_dict(e) for e in r["propuestas"]], "sin_asiento": r["sin_asiento"], "duplicadas": r["duplicadas"]}


@router.post("/manual", status_code=201)
def manual(d: GenerarIn, db: DB, usuario: Usuario, empresa_id: int):
    """Asiento manual desde el editor (queda en BORRADOR)."""
    _consultar(db, empresa_id, usuario)
    r = _ok(servicio.generar, db, empresa_id, usuario, "MANUAL", d.ejercicio, d.periodo, d.parametros, d.request_id, fecha=d.fecha, estado="BORRADOR")
    db.commit()
    if not r["propuestas"]:
        raise HTTPException(409, (r["duplicadas"] or [{"mensaje": "Sin propuesta"}])[0]["mensaje"])
    return consultas.entrada_dict(r["propuestas"][0])


class ValidarIn(BaseModel):
    cabecera: dict = {}
    lineas: list[dict] = []


@router.post("/validar")
def validar_libre(d: ValidarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return va.validar_lineas_libres(db, empresa_id, d.cabecera, d.lineas)


@router.post("/importar", status_code=201)
def importar(db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()]):
    _consultar(db, empresa_id, usuario)
    r = _ok(masivo.importar, db, empresa_id, usuario, archivo.filename or "asientos.csv", archivo.file.read())
    db.commit()
    return r


# ------------------------------------------------------------------ propuestas
@router.get("/propuestas")
def propuestas(db: DB, usuario: Usuario, empresa_id: int, estado: str | None = None, tipo: str | None = None, motor: str | None = None,
               ejercicio: int | None = None, periodo: int | None = None, lote: int | None = None, cuenta: str | None = None, buscar: str | None = None,
               request_id: int | None = None, todas_versiones: bool = False, pagina: int = 1, por_pagina: int = 50):
    _consultar(db, empresa_id, usuario)
    return consultas.propuestas(db, empresa_id, {k: v for k, v in locals().items() if k not in ("db", "usuario", "empresa_id")})


@router.get("/propuestas/{eid}")
def propuesta(eid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return _ok(consultas.detalle, db, empresa_id, eid, usuario)


class EditarIn(BaseModel):
    glosa: str | None = None
    subdiario: str | None = None
    numero_asiento: str | None = None
    fecha_contable: str | None = None
    moneda: str | None = None
    tipo_cambio: str | None = None
    fuente_tipo_cambio: str | None = None
    documento_sustento: str | None = None
    problema: str | None = None
    sustento: str | None = None
    justificacion: str | None = None
    efecto: str | None = None
    documentacion_requerida: str | None = None
    lineas: list[dict] | None = None
    comentario: str | None = None
    lock_version: int | None = None


@router.put("/propuestas/{eid}")
def editar(eid: int, d: EditarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(servicio.editar, db, empresa_id, eid, usuario, d.model_dump())
    db.commit()
    return consultas.detalle(db, empresa_id, eid, usuario)


class AccionIn(BaseModel):
    accion: str
    comentario: str | None = None
    lock_version: int | None = None


@router.post("/propuestas/{eid}/accion")
def accion(eid: int, d: AccionIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    if d.accion == "validar_profesional":
        _ok(servicio.validar_profesional, db, empresa_id, eid, usuario, d.comentario)
    elif d.accion == "autorizar_excepcion":
        _ok(servicio.autorizar_excepcion, db, empresa_id, eid, usuario, d.comentario)
    elif d.accion == "nueva_version":
        n = _ok(servicio.nueva_version, db, empresa_id, eid, usuario, d.comentario)
        db.commit()
        return consultas.detalle(db, empresa_id, n.id, usuario)
    elif d.accion == "comentar":
        _ok(servicio.comentar, db, empresa_id, eid, usuario, d.comentario)
    else:
        _ok(servicio.accion, db, empresa_id, eid, usuario, d.accion, d.comentario, d.lock_version)
    db.commit()
    return consultas.detalle(db, empresa_id, eid, usuario)


class AccionMasivaIn(BaseModel):
    ids: list[int]
    accion: str
    comentario: str | None = None


@router.post("/propuestas/accion-masiva")
def accion_masiva(d: AccionMasivaIn, db: DB, usuario: Usuario, empresa_id: int):
    """Aplica una acción a varias propuestas una por una (cada una con sus propias validaciones; las que fallan se informan)."""
    _consultar(db, empresa_id, usuario)
    ok, errores = [], []
    for i in d.ids:
        try:
            with db.begin_nested():
                e = servicio.accion(db, empresa_id, i, usuario, d.accion, d.comentario)
            ok.append(e.codigo)
        except ERRORES as x:
            errores.append({"id": i, "mensaje": str(x).strip("'")})
    db.commit()
    return {"ok": ok, "errores": errores}


@router.post("/propuestas/{eid}/evidencias", status_code=201)
def adjuntar(eid: int, db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()],
             descripcion: Annotated[str | None, Form()] = None):
    _consultar(db, empresa_id, usuario)
    ev = _ok(servicio.adjuntar, db, empresa_id, eid, usuario, archivo.filename or "evidencia", archivo.file.read(), descripcion)
    db.commit()
    return consultas.fila(ev, ("ruta",))


@router.get("/evidencias/{evid}")
def descargar_evidencia(evid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    ev = db.get(EvidenciaAjuste, evid)
    if not ev or ev.empresa_id != empresa_id or not ev.ruta:
        raise HTTPException(404, "Evidencia no encontrada")
    return FileResponse(Path(config.DATA_DIR) / ev.ruta, filename=ev.nombre_archivo)


# ------------------------------------------------------------------ lotes masivos
class LoteIn(BaseModel):
    motor: str
    items: list[dict]
    agrupacion: str = "INDIVIDUAL"
    ejercicio: int
    periodo: int


@router.post("/lotes", status_code=202)
def crear_lote(d: LoteIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    lote = _ok(masivo.crear_lote, db, empresa_id, usuario, d.motor, d.items, d.agrupacion, d.ejercicio, d.periodo)
    db.commit()
    lid = lote.id

    def tarea(avance):
        with SessionLocal() as s:
            return masivo.ejecutar(s, lid, avance)
    return {"lote_id": lid, "trabajo": trabajos.crear("REGULARIZACION_LOTE", tarea)}


@router.get("/lotes")
def lotes(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [consultas.fila(x, ("parametros",)) for x in db.scalars(select(LoteAjustes).where(LoteAjustes.empresa_id == empresa_id)
                                                                   .order_by(LoteAjustes.id.desc()).limit(100))]


@router.get("/lotes/{lid}")
def lote(lid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = db.get(LoteAjustes, lid)
    if not x or x.empresa_id != empresa_id:
        raise HTTPException(404, "Lote no encontrado")
    d = consultas.fila(x, ("parametros",))
    d["errores"] = json.loads(x.errores or "[]")
    d["validacion_global"] = json.loads(x.validacion_global or "{}")
    return d


@router.post("/lotes/{lid}/cancelar")
def cancelar_lote(lid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "elaborar")
    x = db.get(LoteAjustes, lid)
    if not x or x.empresa_id != empresa_id:
        raise HTTPException(404, "Lote no encontrado")
    x.cancelar = True
    db.commit()
    return {"ok": True}


@router.post("/lotes/{lid}/reintentar", status_code=202)
def reintentar_lote(lid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "elaborar")
    x = db.get(LoteAjustes, lid)
    if not x or x.empresa_id != empresa_id:
        raise HTTPException(404, "Lote no encontrado")
    if x.estado not in ("ERROR", "CANCELADO"):
        raise HTTPException(409, "Solo se reintentan lotes con error o cancelados.")
    x.estado, x.cancelar = "EN_COLA", False
    db.commit()

    def tarea(avance):
        with SessionLocal() as s:
            return masivo.ejecutar(s, lid, avance)
    return {"lote_id": lid, "trabajo": trabajos.crear("REGULARIZACION_LOTE", tarea)}


@router.post("/lotes/{lid}/continuar")
def continuar_lote(lid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    r = _ok(masivo.continuar, db, empresa_id, lid, usuario)
    db.commit()
    return r


# ------------------------------------------------------------------ plantillas
@router.get("/plantillas")
def plantillas_(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return consultas.plantillas(db, empresa_id)


class PlantillaIn(BaseModel):
    codigo: str | None = None
    nombre: str | None = None
    categoria: str | None = None
    descripcion: str | None = None
    condiciones: str | None = None
    dimensiones_obligatorias: list[str] | None = None
    documentacion_requerida: str | None = None
    glosa_sugerida: str | None = None
    vigente_desde: str | None = None
    vigente_hasta: str | None = None
    responsable_aprobacion: str | None = None
    activa: bool = True
    motivo: str | None = None
    lineas: list[dict]


@router.post("/plantillas", status_code=201)
def guardar_plantilla(d: PlantillaIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    t = _ok(pl.guardar, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return consultas.fila(t)


class AplicarIn(BaseModel):
    codigo: str
    ejercicio: int
    periodo: int
    variables: dict = {}
    cuentas: dict = {}
    dimensiones: dict = {}
    glosa: str | None = None
    problema: str | None = None
    justificacion: str | None = None
    request_id: int | None = None


@router.post("/plantillas/aplicar", status_code=201)
def aplicar_plantilla(d: AplicarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)

    def f():
        from app.regularizacion.base import Propuesta, huella
        plan = Plan(db, empresa_id)
        t = pl.vigente(db, empresa_id, d.codigo, None)
        ls, glosa = pl.aplicar(db, empresa_id, t, d.variables, d.cuentas, plan, d.dimensiones, d.glosa)
        p = Propuesta(tipo=t.categoria, motor="MANUAL", glosa=glosa, lineas=ls, problema=d.problema or t.descripcion or "", justificacion=d.justificacion or "",
                      documentacion=t.documentacion_requerida or "", responsable=t.responsable_aprobacion,
                      huella=huella("TPL", empresa_id, d.codigo, json.dumps(d.variables, sort_keys=True, default=str), json.dumps(d.cuentas, sort_keys=True),
                                    json.dumps(d.dimensiones, sort_keys=True), d.ejercicio, d.periodo),
                      calculo={"plantilla": t.codigo, "version": t.version, "variables": d.variables, "cuentas": d.cuentas},
                      evidencias=[{"tipo": "PLANTILLA", "tabla": "adjustment_templates", "registro_id": t.id, "descripcion": f"Plantilla {t.codigo} v{t.version}"}])
        sol = db.get(SolicitudAjuste, d.request_id) if d.request_id else None
        return servicio.crear(db, empresa_id, usuario, p, d.ejercicio, d.periodo, request=sol, plan=plan, template=t, estado="BORRADOR")
    e = _ok(f)
    db.commit()
    return consultas.entrada_dict(e)


# ------------------------------------------------------------------ simulador
class SimularIn(BaseModel):
    ejercicio: int
    desde: int = 1
    hasta: int = 12
    ids: list[int] = []
    vista: str = "NATURALEZA"


@router.post("/simular")
def simular(d: SimularIn, db: DB, usuario: Usuario, empresa_id: int):
    """Simulación individual o de varios ajustes sin guardar escenario."""
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "simular")
    ents = [e for e in (db.get(AsientoAjuste, i) for i in d.ids) if e and e.empresa_id == empresa_id]
    r = _ok(simulador.simular, db, empresa_id, d.ejercicio, d.desde, d.hasta, ents, d.vista)
    return json.loads(json.dumps(r, default=str))


@router.post("/simular/excel")
def simular_excel(d: SimularIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    ents = [e for e in (db.get(AsientoAjuste, i) for i in d.ids) if e and e.empresa_id == empresa_id]
    r = _ok(simulador.simular, db, empresa_id, d.ejercicio, d.desde, d.hasta, ents)
    return _x(consultas.balance_excel(json.loads(json.dumps(r, default=str))), f"balance_ajustado_{d.ejercicio}.xlsx")


@router.get("/mayor")
def mayor(db: DB, usuario: Usuario, empresa_id: int, ejercicio: int, cuenta: str, desde: int = 1, hasta: int = 12, ids: str = ""):
    _consultar(db, empresa_id, usuario)
    r = simulador.mayor(db, empresa_id, ejercicio, desde, hasta, cuenta, [int(x) for x in ids.split(",") if x])
    return json.loads(json.dumps(r, default=str))


@router.get("/anexo")
def anexo(db: DB, usuario: Usuario, empresa_id: int, ejercicio: int, cuenta: str, hasta: int = 12, ids: str = ""):
    _consultar(db, empresa_id, usuario)
    r = simulador.anexo(db, empresa_id, ejercicio, hasta, cuenta, [int(x) for x in ids.split(",") if x])
    return json.loads(json.dumps(r, default=str))


class EscenarioIn(BaseModel):
    nombre: str | None = None
    tipo: str
    ejercicio: int
    desde: int = 1
    hasta: int = 12
    descripcion: str | None = None
    asientos: list[int] = []


@router.get("/escenarios")
def escenarios(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    from app.models import EscenarioAsiento
    out = []
    for e in db.scalars(select(Escenario).where(Escenario.empresa_id == empresa_id).order_by(Escenario.id.desc())):
        d = consultas.fila(e)
        d["asientos"] = [{"entry_id": x.entry_id, "activo": x.activo} for x in db.scalars(select(EscenarioAsiento).where(EscenarioAsiento.scenario_id == e.id))]
        out.append(d)
    return out


@router.post("/escenarios", status_code=201)
def crear_escenario(d: EscenarioIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    e = _ok(simulador.crear_escenario, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return consultas.fila(e)


class FijarIn(BaseModel):
    ids: list[int]
    activo: bool = True


@router.post("/escenarios/{sid}/asientos")
def fijar(sid: int, d: FijarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    e = _ok(simulador.fijar, db, empresa_id, sid, usuario, d.ids, d.activo)
    db.commit()
    return consultas.fila(e)


@router.post("/escenarios/{sid}/ejecutar")
def ejecutar_escenario(sid: int, db: DB, usuario: Usuario, empresa_id: int, vista: str = "NATURALEZA"):
    _consultar(db, empresa_id, usuario)
    r = _ok(simulador.ejecutar_escenario, db, empresa_id, sid, usuario, vista)
    db.commit()
    return r


@router.get("/escenarios/comparar")
def comparar(a: int, b: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    r = _ok(simulador.comparar, db, empresa_id, a, b, usuario)
    db.commit()
    return json.loads(json.dumps(r, default=str))


# ------------------------------------------------------------------ exportación y confirmación
@router.get("/exportacion/plantillas")
def plantillas_exportacion(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    ex.sembrar(db, empresa_id)
    db.commit()
    return [{**consultas.fila(t), "columnas": json.loads(t.columnas)} for t in db.scalars(select(PlantillaExportacion).where(
        PlantillaExportacion.empresa_id == empresa_id).order_by(PlantillaExportacion.id))]


class PlantillaExpIn(BaseModel):
    nombre: str
    sistema: str
    formato: str
    columnas: list[dict]
    formato_fecha: str = "%d/%m/%Y"
    separador_decimal: str = "."
    separador_campos: str = ","
    decimales: int = 2
    encabezados: bool = True
    codigo_empresa: str | None = None
    subdiario: str | None = None
    numeracion: str = "{correlativo:05d}"


@router.post("/exportacion/plantillas", status_code=201)
def guardar_plantilla_exp(d: PlantillaExpIn, db: DB, usuario: Usuario, empresa_id: int, tid: int | None = None):
    _consultar(db, empresa_id, usuario)
    t = _ok(ex.guardar_plantilla, db, empresa_id, usuario, d.model_dump(), tid)
    db.commit()
    return consultas.fila(t)


class NotaIn(BaseModel):
    nota: str


@router.post("/exportacion/plantillas/{tid}/validar")
def validar_formato(tid: int, d: NotaIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    t = _ok(ex.marcar_validada, db, empresa_id, tid, usuario, d.nota)
    db.commit()
    return consultas.fila(t)


class ExportarIn(BaseModel):
    template_id: int
    ids: list[int]
    motivo_reexportacion: str | None = None


@router.post("/exportar", status_code=201)
def exportar(d: ExportarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    lote = _ok(ex.exportar, db, empresa_id, usuario, d.template_id, d.ids, d.motivo_reexportacion)
    db.commit()
    return consultas.fila(lote, ("ruta",))


@router.get("/exportaciones")
def exportaciones(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [{**consultas.fila(x, ("ruta",)), "asientos": json.loads(x.asientos)} for x in db.scalars(
        select(LoteExportacion).where(LoteExportacion.empresa_id == empresa_id).order_by(LoteExportacion.id.desc()).limit(200))]


@router.get("/exportaciones/{xid}/archivo")
def descargar_exportacion(xid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = db.get(LoteExportacion, xid)
    if not x or x.empresa_id != empresa_id:
        raise HTTPException(404, "Exportación no encontrada")
    return FileResponse(Path(config.DATA_DIR) / x.ruta, filename=x.nombre_archivo)


@router.post("/propuestas/{eid}/confirmacion", status_code=201)
def confirmar(eid: int, db: DB, usuario: Usuario, empresa_id: int, numero_asiento_erp: Annotated[str, Form()],
              fecha_contabilizacion: Annotated[date, Form()], importe_contabilizado: Annotated[str, Form()],
              usuario_erp: Annotated[str | None, Form()] = None, lineas: Annotated[str | None, Form()] = None,
              archivo: Annotated[UploadFile | None, File()] = None):
    _consultar(db, empresa_id, usuario)
    arch = (archivo.filename, archivo.file.read()) if archivo and archivo.filename else None
    c = _ok(ex.confirmar, db, empresa_id, usuario, eid, {"numero_asiento_erp": numero_asiento_erp, "fecha_contabilizacion": fecha_contabilizacion,
                                                          "importe_contabilizado": importe_contabilizado, "usuario_erp": usuario_erp,
                                                          "lineas": json.loads(lineas) if lineas else []}, arch)
    db.commit()
    return {**consultas.fila(c, ("ruta",)), "diferencias": json.loads(c.diferencias or "[]")}


@router.post("/confirmaciones/importar")
def importar_confirmaciones(db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()]):
    _consultar(db, empresa_id, usuario)
    r = _ok(ex.importar_respuesta, db, empresa_id, usuario, archivo.filename or "respuesta.csv", archivo.file.read())
    db.commit()
    return r


class RevisarConfIn(BaseModel):
    decision: str
    comentario: str


@router.post("/confirmaciones/{cid}/revisar")
def revisar_confirmacion(cid: int, d: RevisarConfIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    c = _ok(ex.revisar_confirmacion, db, empresa_id, cid, usuario, d.decision, d.comentario)
    db.commit()
    return consultas.fila(c, ("ruta",))


@router.get("/confirmaciones")
def confirmaciones(db: DB, usuario: Usuario, empresa_id: int, pendientes: bool = False):
    _consultar(db, empresa_id, usuario)
    q = select(ConfirmacionExterna).where(ConfirmacionExterna.empresa_id == empresa_id)
    if pendientes:
        q = q.where(ConfirmacionExterna.resultado == "CON_DIFERENCIAS", ConfirmacionExterna.revisado.is_(False))
    return [{**consultas.fila(x, ("ruta",)), "diferencias": json.loads(x.diferencias or "[]")} for x in db.scalars(q.order_by(ConfirmacionExterna.id.desc()))]


# ------------------------------------------------------------------ configuración, periodos, historial
class ReglaIn(BaseModel):
    tipo: str
    clave: str = "*"
    parametros: dict = {}
    prioridad: int = 100
    vigente_desde: str | None = None
    vigente_hasta: str | None = None
    norma_referencia: str | None = None
    fuente_oficial: str | None = None


@router.get("/reglas")
def reglas(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [{**consultas.fila(x), "parametros": json.loads(x.parametros)} for x in db.scalars(
        select(ReglaAjuste).where(ReglaAjuste.empresa_id == empresa_id, ReglaAjuste.vigente.is_(True)).order_by(ReglaAjuste.tipo, ReglaAjuste.clave))]


@router.post("/reglas", status_code=201)
def guardar_regla(d: ReglaIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(servicio.guardar_regla, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return consultas.fila(x)


@router.post("/reglas/{rid}/validar")
def validar_regla(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(servicio.validar_regla, db, empresa_id, rid, usuario)
    db.commit()
    return consultas.fila(x)


class PeriodoIn(BaseModel):
    ejercicio: int
    periodo: int = Field(ge=1, le=13)
    estado: str
    motivo: str | None = None


@router.get("/periodos")
def periodos(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [consultas.fila(x) for x in db.scalars(select(PeriodoAjuste).where(PeriodoAjuste.empresa_id == empresa_id)
                                                  .order_by(PeriodoAjuste.ejercicio, PeriodoAjuste.periodo))]


@router.post("/periodos")
def cambiar_periodo(d: PeriodoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    p = _ok(servicio.cambiar_periodo, db, empresa_id, usuario, d.ejercicio, d.periodo, d.estado, d.motivo)
    db.commit()
    return consultas.fila(p)


@router.get("/historial")
def historial(db: DB, usuario: Usuario, empresa_id: int, usuario_filtro: str | None = None, pagina: int = 1):
    _consultar(db, empresa_id, usuario)
    return consultas.historial(db, empresa_id, {"usuario": usuario_filtro, "pagina": pagina})


@router.get("/bitacora")
def bitacora(db: DB, usuario: Usuario, empresa_id: int, pagina: int = 1):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "revisar")
    return consultas.bitacora(db, empresa_id, pagina)
