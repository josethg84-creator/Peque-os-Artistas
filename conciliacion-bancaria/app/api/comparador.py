"""API del Comparador contable inteligente 360 (fase 9). Todo se acota a `empresa_id` y al rol del usuario. Las fuentes originales
no se modifican; las causas de las diferencias son sugerencias hasta que un usuario las confirme."""
import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DB, Usuario
from app.comparador import (consultas as cq, fuentes as fu, homologacion as hm, incidencias as inc, informes as inf, migracion as mig, motor as mo,
                            parametrizacion as pa, proyectos as pr, sugerencias as sg)
from app.comparador.base import PERMISOS, Conflicto, ErrorComparador, SinPermiso, exigir, lj, proyecto, puede, rol, verificar_bitacora
from app.contable import trabajos
from app.core import config
from app.core.database import SessionLocal
from app.models import (ConfiguracionComparacion, ConjuntoHomologacion, EjecucionComparacion, Empresa, EventoComparacion, EvidenciaComparacion,
                        FuenteComparacion, InformeComparacion, ProyectoComparacion, ProyectoMigracion, ReglaDimension, ReglaHomologacion,
                        ResultadoValidacionMigracion, SnapshotConfiguracion, ToleranciaComparacion, ValidacionMigracion, VersionFuente)
from app.models.comparador import CLASIFICACIONES, ESTADOS_INCIDENCIA, TIPOS_COMPARACION

router = APIRouter(prefix="/comparador", tags=["Comparador contable 360"])
ERRORES = (SinPermiso, ErrorComparador, Conflicto, LookupError)


def _ok(fn, *a, **k):
    try:
        return fn(*a, **k)
    except ERRORES as exc:
        if isinstance(exc, LookupError):
            raise HTTPException(404, str(exc).strip("'"))
        raise HTTPException(exc.status, str(exc))


def _consultar(db, e, u):
    if not db.get(Empresa, e):
        raise HTTPException(404, "Empresa no encontrada")
    return _ok(exigir, db, e, u, "consultar")


def _run(db, e, rid) -> EjecucionComparacion:
    r = db.get(EjecucionComparacion, rid)
    if not r or r.empresa_id != e:
        raise HTTPException(404, "Ejecución no encontrada")
    return r


# ------------------------------------------------------------------ catálogo y tablero
@router.get("/catalogo")
def catalogo(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    pr.sembrar(db)
    db.commit()
    return {"tipos": list(TIPOS_COMPARACION), "pasos": pr.PASOS, "clasificaciones": list(CLASIFICACIONES), "estados_incidencia": list(ESTADOS_INCIDENCIA),
            "sistemas": list(fu.SISTEMAS), "contenidos": list(fu.TIPO_FASE2) + ["CONFIG"], "origenes": ["ARCHIVO", "SISTEMA", "LOTE", "AJUSTADO", "PRESUPUESTO"],
            "informes": inf.TIPOS, "hojas_excel": inf.HOJAS, "lineas_presentacion": list(pa.LINEAS), "presentaciones": pa.PRESENTACION,
            "modulos_migracion": list(mig.MODULOS), "elementos": cq.ELEMENTOS,
            "plantillas": [{"id": x.id, "nombre": x.nombre, "tipo": x.tipo, "referencial": x.referencial, "configuracion": lj(x.configuracion), "global": x.empresa_id is None}
                           for x in db.scalars(select(ConfiguracionComparacion).where((ConfiguracionComparacion.empresa_id == empresa_id) |
                                                                                      ConfiguracionComparacion.empresa_id.is_(None)))],
            "rol": rol(db, empresa_id, usuario), "permisos": {k: puede(db, empresa_id, usuario, k) for k in PERMISOS},
            "aviso": inf.AVISO}


@router.get("/tablero")
def tablero(db: DB, usuario: Usuario, empresa_id: int, project_id: int | None = None):
    _consultar(db, empresa_id, usuario)
    return cq.tablero(db, empresa_id, project_id)


@router.get("/trabajos/{tid}")
def trabajo(tid: str):
    t = trabajos.obtener(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    return t


# ------------------------------------------------------------------ proyectos (asistente)
class ProyectoIn(BaseModel):
    tipo: str | None = None
    nombre: str | None = None
    sistema_a: str | None = None
    sistema_b: str | None = None
    ejercicio: int | None = None
    periodo: int | None = None
    fecha_corte: str | None = None
    moneda: str | None = None
    nivel_cuenta: int | None = None
    filtros: dict | None = None
    tolerancia_monto: str | None = None
    tolerancia_pct: str | None = None
    opciones: dict | None = None
    mapping_set_id: int | None = None
    migration_id: int | None = None
    settings_id: int | None = None
    paso: int | None = None
    lock_version: int | None = None


@router.get("/proyectos")
def proyectos(db: DB, usuario: Usuario, empresa_id: int, pendientes: bool = False):
    _consultar(db, empresa_id, usuario)
    q = select(ProyectoComparacion).where(ProyectoComparacion.empresa_id == empresa_id)
    if pendientes:
        q = q.where(ProyectoComparacion.estado == "BORRADOR")
    return [cq.fila(p) | {"paso_nombre": pr.PASOS.get(p.paso)} for p in db.scalars(q.order_by(ProyectoComparacion.id.desc()).limit(300))]


@router.post("/proyectos", status_code=201)
def crear_proyecto(d: ProyectoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    p = _ok(pr.crear, db, empresa_id, usuario, d.model_dump(exclude_none=True))
    db.commit()
    return cq.proyecto_dict(db, p)


@router.get("/proyectos/{pid}")
def ver_proyecto(pid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return cq.proyecto_dict(db, _ok(proyecto, db, empresa_id, pid))


@router.patch("/proyectos/{pid}")
def actualizar_proyecto(pid: int, d: ProyectoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    p = _ok(pr.actualizar, db, empresa_id, usuario, pid, d.model_dump(exclude_unset=True))
    db.commit()
    return cq.proyecto_dict(db, p)


class NombreIn(BaseModel):
    nombre: str


@router.post("/proyectos/{pid}/plantilla", status_code=201)
def guardar_plantilla(pid: int, d: NombreIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(pr.guardar_plantilla, db, empresa_id, usuario, pid, d.nombre)
    db.commit()
    return cq.fila(x)


# ------------------------------------------------------------------ fuentes
class FuenteIn(BaseModel):
    lado: str
    contenido: str
    origen: str
    nombre: str | None = None
    sistema: str | None = None
    parametros: dict | None = None


@router.post("/proyectos/{pid}/fuentes", status_code=201)
def crear_fuente(pid: int, d: FuenteIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(proyecto, db, empresa_id, pid)
    f = _ok(fu.crear_fuente, db, empresa_id, usuario, pid, d.model_dump())
    v = None
    if f.origen not in ("ARCHIVO", "PRESUPUESTO"):
        v = _ok(fu.cargar_sistema, db, empresa_id, usuario, f)
    db.commit()
    return cq.fila(f) | {"version": cq.fila(v, ("ruta", "ruta_normalizado")) | {"normalizacion": lj(v.normalizacion)} if v else None}


def _fuente(db, e, fid) -> FuenteComparacion:
    f = db.get(FuenteComparacion, fid)
    if not f or f.empresa_id != e:
        raise HTTPException(404, "Fuente no encontrada")
    return f


@router.post("/fuentes/{fid}/vista-previa")
def vista_previa(fid: int, db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()], plantilla_id: Annotated[int | None, Form()] = None):
    _consultar(db, empresa_id, usuario)
    f = _fuente(db, empresa_id, fid)
    return _ok(fu.vista_previa, db, empresa_id, archivo.filename or "archivo", archivo.file.read(), f.contenido, f.sistema or "GENERICO", plantilla_id)


@router.post("/fuentes/{fid}/importar", status_code=201)
def importar(fid: int, db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()], mapeo: Annotated[str | None, Form()] = None,
             opciones: Annotated[str | None, Form()] = None, guardar_como: Annotated[str | None, Form()] = None):
    _consultar(db, empresa_id, usuario)
    f = _fuente(db, empresa_id, fid)
    v = _ok(fu.importar_archivo, db, empresa_id, usuario, f, archivo.filename or "archivo", archivo.file.read(), json.loads(mapeo) if mapeo else None,
            json.loads(opciones) if opciones else None, guardar_como)
    db.commit()
    return cq.fila(v, ("ruta", "ruta_normalizado")) | {"normalizacion": lj(v.normalizacion)}


@router.post("/fuentes/{fid}/recargar", status_code=201)
def recargar(fid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    f = _fuente(db, empresa_id, fid)
    if f.origen in ("ARCHIVO", "PRESUPUESTO"):
        raise HTTPException(422, "Las fuentes de archivo se actualizan importando una nueva versión.")
    v = _ok(fu.cargar_sistema, db, empresa_id, usuario, f)
    db.commit()
    return cq.fila(v, ("ruta", "ruta_normalizado")) | {"normalizacion": lj(v.normalizacion)}


@router.get("/fuentes/{fid}/versiones/{vid}/original")
def original(fid: int, vid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _fuente(db, empresa_id, fid)
    v = db.get(VersionFuente, vid)
    if not v or v.source_id != fid or not v.ruta:
        raise HTTPException(404, "Archivo original no disponible")
    return FileResponse(Path(config.DATA_DIR) / v.ruta, filename=v.nombre_archivo)


@router.get("/fuentes/{fid}/versiones/{vid}/saldos")
def saldos(fid: int, vid: int, db: DB, usuario: Usuario, empresa_id: int, pagina: int = 1, por_pagina: int = 200):
    _consultar(db, empresa_id, usuario)
    _fuente(db, empresa_id, fid)
    v = db.get(VersionFuente, vid)
    if not v or v.source_id != fid:
        raise HTTPException(404, "Versión no encontrada")
    filas = fu.saldos_version(db, v)
    return {"total": len(filas), "items": [cq.fila(x) | {"original": lj(x.original)} for x in filas[(pagina - 1) * por_pagina: pagina * por_pagina]]}


# ------------------------------------------------------------------ homologación
class ConjuntoIn(BaseModel):
    nombre: str
    sistema_a: str | None = None
    sistema_b: str | None = None


@router.get("/homologaciones")
def homologaciones(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    out = []
    for s in db.scalars(select(ConjuntoHomologacion).where(ConjuntoHomologacion.empresa_id == empresa_id).order_by(ConjuntoHomologacion.id)):
        reglas = [cq.fila(x) | {"cuentas_origen": lj(x.cuentas_origen, []), "cuentas_destino": lj(x.cuentas_destino, []), "porcentajes": lj(x.porcentajes),
                                "motivos": lj(x.motivos, [])} for x in db.scalars(select(ReglaHomologacion).where(ReglaHomologacion.set_id == s.id).order_by(ReglaHomologacion.id))]
        dims = [cq.fila(x) for x in db.scalars(select(ReglaDimension).where(ReglaDimension.set_id == s.id))]
        out.append(cq.fila(s) | {"reglas": reglas, "dimensiones": dims})
    return out


@router.post("/homologaciones", status_code=201)
def crear_conjunto(d: ConjuntoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    s = _ok(hm.crear_conjunto, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return cq.fila(s)


class ReglaIn(BaseModel):
    cuentas_origen: list[str]
    cuentas_destino: list[str]
    descripcion: str | None = None
    regla_distribucion: str | None = None
    porcentajes: dict | None = None
    vigente_desde: str | None = None
    vigente_hasta: str | None = None
    justificacion: str | None = None
    responsable: str | None = None
    project_id: int | None = None       # valida que las cuentas existan en las fuentes del proyecto
    sugerida: bool = False
    confianza: int | None = None
    nivel_sugerencia: str | None = None
    motivos: list | None = None


def _conocidas(db, empresa_id, pid):
    if not pid:
        return None
    p = _ok(proyecto, db, empresa_id, pid)
    a, b = set(), set()
    for f in mo.fuentes_de(db, p):
        v = fu.version_actual(db, f)
        if not v:
            continue
        codigos = {m["cuenta"] for m in fu.movimientos(v)} if f.contenido == "DIARIO" else {x.cuenta for x in fu.saldos_version(db, v)}
        (a if f.lado == "A" else b).update(codigos)
    return (a, b)


@router.post("/homologaciones/{sid}/reglas", status_code=201)
def crear_regla(sid: int, d: ReglaIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(hm.crear_regla, db, empresa_id, usuario, sid, d.model_dump(), _conocidas(db, empresa_id, d.project_id), "SUGERIDA" if d.sugerida else "PENDIENTE")
    db.commit()
    return cq.fila(x)


class DecisionIn(BaseModel):
    decision: str
    comentario: str | None = None


@router.post("/homologaciones/reglas/{rid}/decision")
def decidir(rid: int, d: DecisionIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(hm.decidir, db, empresa_id, usuario, rid, d.decision, d.comentario)
    db.commit()
    return cq.fila(x)


@router.get("/homologaciones/{sid}/sugerencias")
def sugerencias(sid: int, project_id: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(hm.cargar_conjunto, db, empresa_id, sid)
    p = _ok(proyecto, db, empresa_id, project_id)
    lados = {"A": {}, "B": {}}
    for f in mo.fuentes_de(db, p):
        v = fu.version_actual(db, f)
        if not v or f.contenido not in ("BALANCE", "PLAN"):
            continue
        for x in fu.saldos_version(db, v):
            if not x.es_agregado:
                d = lados["A" if f.lado == "A" else "B"].setdefault(x.cuenta, {"descripcion": x.descripcion, "sf": 0, "naturaleza": x.naturaleza})
                d["descripcion"] = d["descripcion"] or x.descripcion
                d["sf"] = d["sf"] + (x.sf or 0) if f.contenido == "BALANCE" else d["sf"]
                d["naturaleza"] = d["naturaleza"] or x.naturaleza
    return sg.sugerir(db, empresa_id, sid, lados["A"], lados["B"])


class DimensionIn(BaseModel):
    dimension: str
    valor_a: str
    valor_b: str
    justificacion: str | None = None


@router.post("/homologaciones/{sid}/dimensiones", status_code=201)
def regla_dimension(sid: int, d: DimensionIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(hm.regla_dimension, db, empresa_id, usuario, sid, d.model_dump())
    db.commit()
    return cq.fila(x)


@router.post("/homologaciones/dimensiones/{did}/aprobar")
def aprobar_dimension(did: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(hm.aprobar_dimension, db, empresa_id, usuario, did)
    db.commit()
    return cq.fila(x)


# ------------------------------------------------------------------ ejecución
@router.post("/proyectos/{pid}/ejecutar", status_code=202)
def ejecutar(pid: int, db: DB, usuario: Usuario, empresa_id: int, forzar: bool = False):
    _consultar(db, empresa_id, usuario)
    run = _ok(mo.crear_ejecucion, db, empresa_id, usuario, pid, forzar)
    db.commit()
    rid = run.id
    if run.estado_proceso == "REUTILIZADA":
        return {"run_id": rid, "reutilizada": True, "trabajo": {"estado": "COMPLETADO", "progreso": 100}}

    def tarea(avance):
        with SessionLocal() as s:
            return mo.ejecutar(s, rid, avance)
    return {"run_id": rid, "reutilizada": False, "trabajo": trabajos.crear("COMPARACION", tarea)}


@router.post("/ejecuciones/{rid}/cancelar")
def cancelar(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "comparar")
    r = _run(db, empresa_id, rid)
    if r.estado_proceso not in ("EN_COLA", "PROCESANDO"):
        raise HTTPException(409, "La comparación no está en curso.")
    r.cancelar = True
    db.commit()
    return {"ok": True}


@router.post("/ejecuciones/{rid}/reintentar", status_code=202)
def reintentar(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "comparar")
    r = _run(db, empresa_id, rid)
    if r.estado_proceso not in ("ERROR", "CANCELADO"):
        raise HTTPException(409, "Solo se reintentan comparaciones con error o canceladas.")
    from app.models import ResultadoCuenta, ResultadoDocumento, ResultadoMovimiento
    for M in (ResultadoCuenta, ResultadoDocumento, ResultadoMovimiento):      # resultados parciales de un intento fallido
        db.query(M).filter(M.run_id == r.id).delete()
    r.estado_proceso, r.cancelar, r.error = "EN_COLA", False, None
    db.commit()

    def tarea(avance):
        with SessionLocal() as s:
            return mo.ejecutar(s, rid, avance)
    return {"run_id": rid, "trabajo": trabajos.crear("COMPARACION", tarea)}


@router.get("/ejecuciones/{rid}")
def ver_ejecucion(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return cq.ejecucion_dict(_run(db, empresa_id, rid))


@router.get("/ejecuciones/{rid}/resultados")
def resultados(rid: int, db: DB, usuario: Usuario, empresa_id: int, par: str | None = None, elemento: str | None = None, estado: str | None = None,
               clasificacion: str | None = None, ocultar_coincidencias: bool = False, buscar: str | None = None, orden: str | None = None,
               pagina: int = 1, por_pagina: int = 100):
    _consultar(db, empresa_id, usuario)
    return cq.resultados(db, _run(db, empresa_id, rid), {k: v for k, v in locals().items() if k not in ("db", "usuario", "empresa_id", "rid")})


@router.get("/ejecuciones/{rid}/movimientos")
def movimientos(rid: int, db: DB, usuario: Usuario, empresa_id: int, tipo: str | None = None, categoria: str | None = None, pagina: int = 1, por_pagina: int = 100):
    _consultar(db, empresa_id, usuario)
    return cq.movimientos(db, _run(db, empresa_id, rid), {"tipo": tipo, "categoria": categoria, "pagina": pagina, "por_pagina": por_pagina})


@router.get("/ejecuciones/{rid}/documentos")
def documentos(rid: int, db: DB, usuario: Usuario, empresa_id: int, ambito: str | None = None, estado: str | None = None, ocultar_coincidencias: bool = False,
               pagina: int = 1, por_pagina: int = 100):
    _consultar(db, empresa_id, usuario)
    return cq.documentos(db, _run(db, empresa_id, rid), {"ambito": ambito, "estado": estado, "ocultar_coincidencias": ocultar_coincidencias, "pagina": pagina,
                                                         "por_pagina": por_pagina})


@router.get("/ejecuciones/{rid}/rastreo")
def rastreo(rid: int, db: DB, usuario: Usuario, empresa_id: int, nivel: str = "balance", clave: str | None = None):
    _consultar(db, empresa_id, usuario)
    return _ok(cq.rastreo, db, _run(db, empresa_id, rid), nivel, clave)


class ReclasificarIn(BaseModel):
    clasificacion: str
    justificacion: str
    causa_confirmada: str | None = None


@router.post("/resultados/{res_id}/clasificacion")
def reclasificar(res_id: int, d: ReclasificarIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    if d.clasificacion not in CLASIFICACIONES:
        raise HTTPException(422, "Clasificación no válida")
    x = _ok(inc.reclasificar_resultado, db, empresa_id, res_id, usuario, d.clasificacion, d.justificacion, d.causa_confirmada)
    db.commit()
    return cq.fila(x)


@router.get("/ejecuciones/{rid}/excel")
def excel(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    r = _run(db, empresa_id, rid)
    p = proyecto(db, empresa_id, r.project_id)
    datos = _ok(inf.excel, db, empresa_id, usuario, p, r)
    db.commit()
    return Response(datos, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="comparacion_{p.codigo}_{r.numero}.xlsx"'})


# ------------------------------------------------------------------ informes
class InformeIn(BaseModel):
    tipo: str


@router.post("/ejecuciones/{rid}/informes", status_code=201)
def generar_informe(rid: int, d: InformeIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    r = _run(db, empresa_id, rid)
    x = _ok(inf.generar, db, empresa_id, usuario, proyecto(db, empresa_id, r.project_id), r, d.tipo)
    db.commit()
    return cq.fila(x, ("contenido",)) | {"contenido": json.loads(x.contenido)}


@router.get("/informes")
def informes(db: DB, usuario: Usuario, empresa_id: int, project_id: int | None = None):
    _consultar(db, empresa_id, usuario)
    q = select(InformeComparacion).where(InformeComparacion.empresa_id == empresa_id)
    if project_id:
        q = q.where(InformeComparacion.project_id == project_id)
    return [cq.fila(x, ("contenido",)) for x in db.scalars(q.order_by(InformeComparacion.id.desc()).limit(200))]


@router.get("/informes/{iid}/pdf")
def informe_pdf(iid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(exigir, db, empresa_id, usuario, "exportar")
    x = db.get(InformeComparacion, iid)
    if not x or x.empresa_id != empresa_id:
        raise HTTPException(404, "Informe no encontrado")
    return Response(inf.pdf(x, empresa_id), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="informe_{x.tipo.lower()}_v{x.version}.pdf"'})


# ------------------------------------------------------------------ incidencias
@router.get("/incidencias")
def incidencias(db: DB, usuario: Usuario, empresa_id: int, project_id: int | None = None, estado: str | None = None, riesgo: str | None = None,
                categoria: str | None = None, ambito: str | None = None, vigentes: bool = False, pagina: int = 1, por_pagina: int = 50):
    _consultar(db, empresa_id, usuario)
    return cq.incidencias(db, empresa_id, {k: v for k, v in locals().items() if k not in ("db", "usuario", "empresa_id")})


@router.get("/incidencias/{iid}")
def incidencia(iid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return cq.incidencia_detalle(db, _ok(inc.cargar, db, empresa_id, iid))


class EstadoIn(BaseModel):
    estado: str
    comentario: str | None = None
    causa_confirmada: str | None = None
    lock_version: int | None = None


@router.post("/incidencias/{iid}/estado")
def estado_incidencia(iid: int, d: EstadoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(inc.cambiar_estado, db, empresa_id, iid, usuario, d.estado, d.comentario, d.causa_confirmada, d.lock_version)
    db.commit()
    return cq.incidencia_detalle(db, x)


class IncUpd(BaseModel):
    responsable: str | None = None
    fecha_limite: str | None = None
    recomendacion: str | None = None
    categoria: str | None = None
    justificacion: str | None = None


@router.patch("/incidencias/{iid}")
def actualizar_incidencia(iid: int, d: IncUpd, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(inc.actualizar, db, empresa_id, iid, usuario, d.model_dump(exclude_none=True))
    db.commit()
    return cq.incidencia_detalle(db, x)


class TextoIn(BaseModel):
    texto: str


@router.post("/incidencias/{iid}/comentarios", status_code=201)
def comentar(iid: int, d: TextoIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    _ok(inc.comentar, db, empresa_id, iid, usuario, d.texto)
    db.commit()
    return {"ok": True}


@router.post("/incidencias/{iid}/evidencias", status_code=201)
def evidencia(iid: int, db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()], descripcion: Annotated[str | None, Form()] = None):
    _consultar(db, empresa_id, usuario)
    e = _ok(inc.adjuntar, db, empresa_id, iid, usuario, archivo.filename or "evidencia", archivo.file.read(), descripcion)
    db.commit()
    return cq.fila(e, ("ruta",))


@router.get("/evidencias/{eid}")
def descargar_evidencia(eid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    e = db.get(EvidenciaComparacion, eid)
    if not e or e.empresa_id != empresa_id or not e.ruta:
        raise HTTPException(404, "Evidencia no encontrada")
    return FileResponse(Path(config.DATA_DIR) / e.ruta, filename=e.nombre_archivo)


class PlanIn(BaseModel):
    descripcion: str
    responsable: str
    fecha_compromiso: str
    tipo: str | None = None


@router.post("/incidencias/{iid}/planes", status_code=201)
def plan(iid: int, d: PlanIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    x = _ok(inc.plan, db, empresa_id, iid, usuario, d.model_dump())
    db.commit()
    return cq.fila(x)


class SolicitudIn(BaseModel):
    tipo: str = "REGULARIZACION"


@router.post("/incidencias/{iid}/solicitar")
def solicitar(iid: int, d: SolicitudIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    if d.tipo not in ("REGULARIZACION", "PARAMETRIZACION"):
        raise HTTPException(422, "Tipo de solicitud no válido")
    r = _ok(inc.solicitar, db, empresa_id, iid, usuario, d.tipo)
    db.commit()
    return r


# ------------------------------------------------------------------ parametrizaciones
class SnapshotIn(BaseModel):
    nombre: str | None = None
    tipo: str
    sistema: str | None = None
    fecha: str | None = None
    contenido: dict | None = None
    cambios_documentados: list[str] | None = None


@router.get("/configuraciones")
def configuraciones(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [cq.fila(x, ("contenido",)) | {"componentes": {k: len(v) if isinstance(v, dict) else 0 for k, v in lj(x.contenido).items()}}
            for x in db.scalars(select(SnapshotConfiguracion).where(SnapshotConfiguracion.empresa_id == empresa_id).order_by(SnapshotConfiguracion.id.desc()))]


@router.post("/configuraciones", status_code=201)
def crear_configuracion(d: SnapshotIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    s = _ok(pa.crear_snapshot, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return cq.fila(s, ("contenido",))


@router.post("/configuraciones/importar", status_code=201)
def importar_configuracion(db: DB, usuario: Usuario, empresa_id: int, archivo: Annotated[UploadFile, File()], tipo: Annotated[str, Form()],
                           nombre: Annotated[str | None, Form()] = None, sistema: Annotated[str | None, Form()] = None):
    _consultar(db, empresa_id, usuario)
    s = _ok(pa.crear_snapshot, db, empresa_id, usuario, {"tipo": tipo, "nombre": nombre, "sistema": sistema}, (archivo.filename or "config.json", archivo.file.read()))
    db.commit()
    return cq.fila(s, ("contenido",))


@router.post("/configuraciones/{sid}/aprobar")
def aprobar_configuracion(sid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    s = _ok(pa.aprobar_snapshot, db, empresa_id, usuario, sid)
    db.commit()
    return cq.fila(s, ("contenido",))


@router.get("/ejecuciones/{rid}/configuracion")
def diferencias_configuracion(rid: int, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    from app.models import DiferenciaConfiguracion
    r = _run(db, empresa_id, rid)
    return [cq.fila(x) for x in db.scalars(select(DiferenciaConfiguracion).where(DiferenciaConfiguracion.run_id == mo.base_resultados(r)).order_by(DiferenciaConfiguracion.id))]


class PresentacionIn(BaseModel):
    version_id: int
    escenarios: list[dict] | None = None


@router.post("/presentacion/simular")
def simular_presentacion(d: PresentacionIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    v = db.get(VersionFuente, d.version_id)
    f = db.get(FuenteComparacion, v.source_id) if v else None
    if not f or f.empresa_id != empresa_id:
        raise HTTPException(404, "Versión no encontrada")
    return _ok(pa.simular_presentacion, db, empresa_id, d.version_id, d.escenarios)


# ------------------------------------------------------------------ migraciones
class MigracionIn(BaseModel):
    nombre: str
    sistema_origen: str
    sistema_destino: str
    fecha_migracion: str | None = None
    ejercicio: int | None = None
    periodo_desde: int | None = None
    periodo_hasta: int | None = None
    modulos: list[str] = []
    alcance: str | None = None
    responsable: str | None = None
    archivos: list = []
    mapping_set_id: int | None = None
    reglas_transformacion: str | None = None
    configuraciones_aprobadas: list = []
    transformaciones_documentadas: dict = {}


@router.get("/migraciones")
def migraciones(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    out = []
    for m in db.scalars(select(ProyectoMigracion).where(ProyectoMigracion.empresa_id == empresa_id).order_by(ProyectoMigracion.id.desc())):
        vals = []
        for v in db.scalars(select(ValidacionMigracion).where(ValidacionMigracion.migration_id == m.id).order_by(ValidacionMigracion.id.desc()).limit(5)):
            vals.append(cq.fila(v) | {"resumen": lj(v.resumen), "controles": [cq.fila(x) for x in db.scalars(
                select(ResultadoValidacionMigracion).where(ResultadoValidacionMigracion.validation_id == v.id))]})
        out.append(cq.fila(m) | {"alcance": lj(m.alcance), "transformaciones_documentadas": lj(m.transformaciones_documentadas), "validaciones": vals})
    return out


@router.post("/migraciones", status_code=201)
def crear_migracion(d: MigracionIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    m = _ok(mig.crear, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return cq.fila(m)


# ------------------------------------------------------------------ tolerancias y bitácora
class ToleranciaIn(BaseModel):
    ambito: str
    clave: str | None = None
    monto: str | None = None
    porcentaje: str | None = None


@router.get("/tolerancias")
def tolerancias(db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    return [cq.fila(x) for x in db.scalars(select(ToleranciaComparacion).where(ToleranciaComparacion.empresa_id == empresa_id, ToleranciaComparacion.vigente.is_(True)))]


@router.post("/tolerancias", status_code=201)
def guardar_tolerancia(d: ToleranciaIn, db: DB, usuario: Usuario, empresa_id: int):
    _consultar(db, empresa_id, usuario)
    t = _ok(pr.guardar_tolerancia, db, empresa_id, usuario, d.model_dump())
    db.commit()
    return cq.fila(t)


@router.get("/bitacora")
def bitacora(db: DB, usuario: Usuario, empresa_id: int, pagina: int = 1):
    _consultar(db, empresa_id, usuario)
    q = select(EventoComparacion).where(EventoComparacion.empresa_id == empresa_id).order_by(EventoComparacion.id.desc())
    return {"items": [cq.fila(x) for x in db.scalars(q.offset((pagina - 1) * 200).limit(200))], "verificacion": verificar_bitacora(db, empresa_id)}
