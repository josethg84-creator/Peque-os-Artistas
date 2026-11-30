"""Generación masiva por lotes e importación de asientos de regularización.

Cada elemento del lote se genera y valida por separado (validación individual); al final se calcula la validación global
(cuadre del lote, duplicados internos, bloqueos). Los errores no detienen el lote: se registran en el reporte. Se puede
cancelar entre elementos y los errores transitorios de base de datos se reintentan. NINGUNA propuesta se aprueba
automáticamente: el lote queda en «revisión de excepciones» y las propuestas válidas siguen el flujo normal."""
import time
from collections import Counter
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.importers.lectores import ErrorImportacion, detectar_formato, leer_csv, leer_xlsx
from app.importers.normalizacion import es_vacio, normalizar_texto, parse_fecha, parse_importe
from app.models import AsientoAjuste, LoteAjustes
from app.regularizacion import servicio
from app.regularizacion.base import CERO, Conflicto, ErrorRegularizacion, Linea, Plan, Propuesta, evento, exigir, huella, js, lj
from app.regularizacion import validacion as va

AGRUPACIONES = ("INDIVIDUAL", "TERCERO", "CUENTA", "CENTRO_COSTO", "PROYECTO", "ACTIVO")
MAX_ITEMS = 20000
REINTENTOS = 2


def crear_lote(db, empresa_id, usuario, motor: str, items: list[dict], agrupacion="INDIVIDUAL", ejercicio=None, periodo=None) -> LoteAjustes:
    exigir(db, empresa_id, usuario, "elaborar")
    if motor not in servicio.MOTORES:
        raise ErrorRegularizacion("Motor no válido.")
    if not items:
        raise ErrorRegularizacion("Seleccione al menos un elemento.")
    if len(items) > MAX_ITEMS:
        raise ErrorRegularizacion(f"Máximo {MAX_ITEMS} elementos por lote.")
    if agrupacion not in AGRUPACIONES:
        raise ErrorRegularizacion("Agrupación no válida.")
    n = db.scalar(select(func.count()).select_from(LoteAjustes).where(LoteAjustes.empresa_id == empresa_id)) or 0
    lote = LoteAjustes(empresa_id=empresa_id, codigo=f"LOTE-{n + 1:05d}", motor=motor, agrupacion=agrupacion, total=len(items), usuario=usuario,
                       parametros=js({"items": items, "ejercicio": ejercicio, "periodo": periodo}), estado="EN_COLA")
    db.add(lote)
    db.flush()
    evento(db, empresa_id, usuario, "CREAR_LOTE", "lote", lote.id, {"motor": motor, "total": len(items), "agrupacion": agrupacion})
    return lote


def _agrupar(items: list[dict], agrupacion: str) -> list[dict]:
    """Agrupación configurable para motores que admiten listas (reclasificación por líneas, extornos)."""
    if agrupacion == "INDIVIDUAL":
        return items
    campo = {"TERCERO": "tercero", "CUENTA": "cuenta_origen", "CENTRO_COSTO": "centro_costo", "PROYECTO": "proyecto", "ACTIVO": "codigo"}[agrupacion]
    grupos: dict = {}
    for it in items:
        k = it.get(campo) or "(sin dato)"
        g = grupos.setdefault(k, {**it, "lineas_ids": [], "codigos": []})
        g["lineas_ids"] += it.get("lineas_ids") or []
        if it.get("codigo"):
            g["codigos"].append(it["codigo"])
    return list(grupos.values())


def ejecutar(db, lote_id: int, avance=None) -> dict:
    lote = db.get(LoteAjustes, lote_id)
    if lote.estado in ("COMPLETADO", "CANCELADO", "REVISION_EXCEPCIONES"):
        return {"lote": lote.codigo, "estado": lote.estado}
    t0 = time.perf_counter()
    p = lj(lote.parametros)
    items = _agrupar(p["items"], lote.agrupacion)
    lote.total, lote.estado, lote.intentos = len(items), "PROCESANDO", lote.intentos + 1
    db.commit()
    plan = Plan(db, lote.empresa_id)
    errores, generadas, dups, sin = [], [], 0, 0
    inicio = lote.procesadas if lote.intentos > 1 else 0   # reintento: continúa desde donde quedó
    for i, it in enumerate(items):
        if i < inicio:
            continue
        if i % 25 == 0:
            db.refresh(lote)
            if lote.cancelar:
                lote.estado = "CANCELADO"
                break
        ej, per = int(it.get("ejercicio") or p.get("ejercicio")), int(it.get("periodo") or p.get("periodo"))
        for intento in range(REINTENTOS + 1):
            try:
                with db.begin_nested():
                    r = servicio.generar(db, lote.empresa_id, lote.usuario, lote.motor, ej, per, it, request_id=it.get("request_id"),
                                         batch_id=lote.id, plan=plan)
                generadas += [e.id for e in r["propuestas"]]
                dups += len(r["duplicadas"])
                sin += len(r["sin_asiento"])
                for d in r["duplicadas"]:
                    errores.append({"elemento": i + 1, "tipo": "DUPLICADO", "mensaje": d["mensaje"]})
                for s in r["sin_asiento"]:
                    errores.append({"elemento": i + 1, "tipo": "SIN_ASIENTO", "mensaje": s["justificacion"]})
                break
            except OperationalError as e:      # bloqueo transitorio: reintento controlado
                db.rollback()
                if intento == REINTENTOS:
                    errores.append({"elemento": i + 1, "tipo": "ERROR", "mensaje": f"Error de base de datos tras {REINTENTOS + 1} intentos: {e.orig}"})
                time.sleep(0.05 * (intento + 1))
            except (ErrorRegularizacion, LookupError, Conflicto) as e:
                errores.append({"elemento": i + 1, "tipo": "ERROR", "mensaje": str(e).strip("'")})
                break
        lote.procesadas = i + 1
        if avance and (i % 20 == 0 or i == len(items) - 1):
            avance(int(100 * (i + 1) / max(len(items), 1)), f"Elemento {i + 1} de {len(items)}")
        if i % 200 == 199:
            db.commit()
    # validación global del lote
    ents = list(db.scalars(select(AsientoAjuste).where(AsientoAjuste.batch_id == lote.id)))
    bloq = 0
    for e in ents:
        vals = servicio.ultimas_validaciones(db, e)
        if va.bloqueantes(vals):
            bloq += 1
    firmas = Counter(va.firma_lineas(servicio.lineas_de(db, e.id)) for e in ents) if len(ents) <= 2000 else Counter()
    internos = sum(n - 1 for n in firmas.values() if n > 1)
    td = sum((e.total_debe for e in ents), CERO)
    th = sum((e.total_haber for e in ents), CERO)
    lote.generadas, lote.duplicadas, lote.con_errores, lote.con_bloqueos = len(ents), dups, sum(1 for x in errores if x["tipo"] == "ERROR"), bloq
    lote.errores = js(errores[:5000])
    lote.validacion_global = js({"propuestas": len(ents), "total_debe": td, "total_haber": th, "cuadra": td == th, "con_bloqueos": bloq,
                                 "duplicados_internos": internos, "sin_asiento": sin, "duplicados_detectados": dups,
                                 "nota": "Ninguna propuesta del lote se aprueba automáticamente."})
    if lote.estado != "CANCELADO":
        lote.estado = "REVISION_EXCEPCIONES" if errores or bloq else "COMPLETADO"
    lote.duracion_ms = int((time.perf_counter() - t0) * 1000)
    db.commit()
    return {"lote": lote.codigo, "estado": lote.estado, "generadas": len(ents), "errores": len(errores), "duracion_ms": lote.duracion_ms}


def continuar(db, empresa_id, lote_id, usuario) -> dict:
    """Tras revisar las excepciones, envía a revisión las propuestas del lote sin bloqueos (nunca las aprueba)."""
    exigir(db, empresa_id, usuario, "elaborar")
    lote = db.get(LoteAjustes, lote_id)
    if not lote or lote.empresa_id != empresa_id:
        raise LookupError("Lote no encontrado")
    if lote.estado not in ("REVISION_EXCEPCIONES", "COMPLETADO"):
        raise ErrorRegularizacion("El lote no está listo para continuar.")
    enviadas, retenidas = [], []
    for e in db.scalars(select(AsientoAjuste).where(AsientoAjuste.batch_id == lote.id, AsientoAjuste.estado == "PROPUESTO")):
        try:
            with db.begin_nested():
                servicio.accion(db, empresa_id, e.id, usuario, "solicitar_revision", "Envío del lote a revisión")
            enviadas.append(e.codigo)
        except ErrorRegularizacion as x:
            retenidas.append({"codigo": e.codigo, "motivo": str(x)})
    lote.estado = "COMPLETADO"
    evento(db, empresa_id, usuario, "CONTINUAR_LOTE", "lote", lote.id, {"enviadas": len(enviadas), "retenidas": len(retenidas)})
    return {"enviadas": enviadas, "retenidas": retenidas}


# ------------------------------------------------------------------ importación de asientos (CSV / XLSX)
COLUMNAS = {"asiento": ("asiento", "numero_asiento", "n_asiento", "voucher"), "fecha": ("fecha", "fecha_contable"),
            "cuenta": ("cuenta", "codigo_cuenta", "cuenta_contable"), "debe": ("debe", "debe_mn", "cargo"), "haber": ("haber", "haber_mn", "abono"),
            "glosa": ("glosa", "descripcion", "detalle"), "tercero": ("tercero", "ruc", "documento_tercero", "dni"),
            "centro_costo": ("centro_costo", "cc", "ccosto"), "proyecto": ("proyecto",), "tipo_documento": ("tipo_documento", "td"),
            "serie": ("serie",), "numero": ("numero", "numero_documento"), "moneda": ("moneda",), "tipo_cambio": ("tipo_cambio", "tc"),
            "debe_me": ("debe_me",), "haber_me": ("haber_me",)}


def importar(db, empresa_id, usuario, nombre: str, contenido: bytes) -> dict:
    exigir(db, empresa_id, usuario, "elaborar")
    try:
        fmt = detectar_formato(nombre, contenido)
        hoja = leer_xlsx(contenido) if fmt == "XLSX" else leer_csv(contenido)
    except ErrorImportacion as e:
        raise ErrorRegularizacion(str(e))
    filas = hoja.filas if hasattr(hoja, "filas") else hoja
    if not filas:
        raise ErrorRegularizacion("El archivo está vacío.")
    enc = [normalizar_texto(str(x or "")).lower().replace(" ", "_") for x in filas[0]]
    idx = {}
    for campo, sins in COLUMNAS.items():
        for j, h in enumerate(enc):
            if h in sins:
                idx[campo] = j
                break
    falt = [c for c in ("asiento", "fecha", "cuenta", "debe", "haber") if c not in idx]
    if falt:
        raise ErrorRegularizacion(f"Faltan columnas: {', '.join(falt)}.")
    grupos: dict[str, list] = {}
    for n, f in enumerate(filas[1:], 2):
        if all(es_vacio(x) for x in f):
            continue
        g = lambda c: f[idx[c]] if c in idx and idx[c] < len(f) else None
        grupos.setdefault(str(g("asiento")).strip(), []).append((n, g))
    plan = Plan(db, empresa_id)
    creadas, errores = [], []
    for num, ls in grupos.items():
        try:
            fecha = parse_fecha(ls[0][1]("fecha"))
            if not fecha:
                raise ErrorRegularizacion("Fecha no válida.")
            lineas = []
            for n, g in ls:
                lineas.append(Linea(cuenta=str(g("cuenta") or "").strip(), debe=_imp(g("debe")), haber=_imp(g("haber")), debe_me=_imp(g("debe_me")),
                                    haber_me=_imp(g("haber_me")), glosa=(str(g("glosa")) if g("glosa") else None), tercero=_t(g("tercero")),
                                    centro_costo=_t(g("centro_costo")), proyecto=_t(g("proyecto")), tipo_documento=_t(g("tipo_documento")),
                                    serie=_t(g("serie")), numero=_t(g("numero"))))
            moneda = _t(ls[0][1]("moneda")) or "PEN"
            tc = _imp(ls[0][1]("tipo_cambio"), None) or None
            p = Propuesta(tipo="MANUAL", motor="MANUAL", glosa=(lineas[0].glosa or f"Asiento importado {num}")[:255], lineas=lineas, moneda=moneda,
                          tipo_cambio=tc, fuente_tc=f"Archivo importado {nombre}" if tc else None,
                          huella=huella("IMP", empresa_id, nombre, num, sum((x.debe for x in lineas), CERO)),
                          problema="Asiento de regularización importado", sustento=f"Archivo {nombre}, asiento {num}",
                          evidencias=[{"tipo": "ARCHIVO", "descripcion": f"Importado de {nombre} (filas {ls[0][0]}–{ls[-1][0]})"}])
            with db.begin_nested():
                e = servicio.crear(db, empresa_id, usuario, p, fecha.year, fecha.month, fecha=fecha, estado="BORRADOR", plan=plan)
            creadas.append(e.codigo)
        except (ErrorRegularizacion, Conflicto) as x:
            errores.append({"asiento": num, "mensaje": str(x)})
    evento(db, empresa_id, usuario, "IMPORTAR_ASIENTOS", "archivo", None, {"archivo": nombre, "creadas": len(creadas), "errores": len(errores)})
    return {"creadas": creadas, "errores": errores}


def _imp(v, defecto=CERO):
    if v in (None, ""):
        return defecto
    x = parse_importe(v)
    return Decimal(str(x)).quantize(Decimal("0.01")) if x is not None else defecto


def _t(v):
    return str(v).strip() if v not in (None, "") else None
