"""Exportación a sistemas ERP mediante plantillas configurables y confirmación de la contabilización externa.

Las plantillas predefinidas (SAP, Proficont, Starsoft, CONCAR) son REFERENCIALES: no se afirma compatibilidad con un ERP
sin validar su formato real de importación (`formato_validado` queda en falso hasta que un usuario autorizado lo confirme).
Exportar no es contabilizar: la propuesta pasa a EXPORTADO y solo queda CONTABILIZADA cuando se registra la confirmación
del ERP y coincide con lo aprobado; las diferencias quedan pendientes de revisión. Cada exportación tiene un identificador
y no se reexporta una propuesta sin autorización expresa."""
import csv
import hashlib
import io
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from app.core import config
from app.importers.lectores import ErrorImportacion, detectar_formato, leer_csv, leer_xlsx
from app.importers.normalizacion import normalizar_texto, parse_fecha, parse_importe
from app.models import AsientoAjuste, ConfirmacionExterna, LineaAjuste, LoteExportacion, PlantillaExportacion
from app.regularizacion.base import CERO, ErrorRegularizacion, SinPermiso, dec, evento, exigir, js, lj, puede

CAMPOS = {
    "codigo_empresa": "Código de empresa", "subdiario": "Subdiario", "numero_asiento": "Número de asiento", "fecha": "Fecha contable",
    "moneda": "Moneda", "tipo_cambio": "Tipo de cambio", "glosa": "Glosa general", "cuenta": "Cuenta", "descripcion_cuenta": "Descripción cuenta",
    "debe": "Debe MN", "haber": "Haber MN", "debe_me": "Debe ME", "haber_me": "Haber ME", "importe": "Importe (con signo)", "dh": "D/H",
    "tercero": "RUC / documento tercero", "razon_social": "Razón social", "tipo_documento": "Tipo de documento", "serie": "Serie",
    "numero_documento": "Número de documento", "fecha_emision": "Fecha de emisión", "fecha_vencimiento": "Fecha de vencimiento",
    "centro_costo": "Centro de costo", "proyecto": "Proyecto", "maquinaria": "Maquinaria", "unidad_negocio": "Unidad de negocio",
    "glosa_linea": "Glosa detallada", "referencia": "Referencia (propuesta)", "identificador_exportacion": "Identificador de exportación",
    "numero_linea": "Número de línea",
}
_C = lambda *ks: [{"campo": k, "encabezado": CAMPOS[k]} for k in ks]
PREDEFINIDAS = [
    ("SAP — referencial", "SAP", "CSV", _C("codigo_empresa", "fecha", "subdiario", "referencia", "glosa", "numero_linea", "cuenta", "dh", "importe",
                                         "moneda", "centro_costo", "proyecto", "tercero", "glosa_linea"), "%d.%m.%Y", ",", ";"),
    ("Proficont — referencial", "PROFICONT", "XLSX", _C("subdiario", "numero_asiento", "fecha", "moneda", "tipo_cambio", "glosa", "cuenta", "debe",
                                                        "haber", "tercero", "tipo_documento", "serie", "numero_documento", "fecha_emision",
                                                        "centro_costo", "glosa_linea"), "%d/%m/%Y", ".", ","),
    ("Starsoft — referencial", "STARSOFT", "XLSX", _C("subdiario", "numero_asiento", "fecha", "cuenta", "debe", "haber", "debe_me", "haber_me",
                                                      "moneda", "tipo_cambio", "tercero", "tipo_documento", "serie", "numero_documento",
                                                      "centro_costo", "glosa_linea"), "%d/%m/%Y", ".", ","),
    ("CONCAR — referencial", "CONCAR", "TXT", _C("subdiario", "numero_asiento", "fecha", "moneda", "tipo_cambio", "glosa", "cuenta", "tercero",
                                                 "centro_costo", "dh", "importe", "tipo_documento", "serie", "numero_documento", "fecha_emision",
                                                 "glosa_linea"), "%d/%m/%Y", ".", "|"),
    ("Genérico JSON", "OTRO", "JSON", _C("subdiario", "numero_asiento", "fecha", "moneda", "tipo_cambio", "glosa", "cuenta", "debe", "haber", "debe_me",
                                         "haber_me", "tercero", "tipo_documento", "serie", "numero_documento", "centro_costo", "proyecto",
                                         "glosa_linea", "referencia"), "%Y-%m-%d", ".", ","),
]
NOTA = ("Formato referencial preparado con columnas habituales; NO está validado con el formato real de importación de su versión del "
        "ERP. Valídelo con un archivo de prueba antes de usarlo y márquelo como validado.")


def sembrar(db, empresa_id, usuario="sistema"):
    ya = set(db.scalars(select(PlantillaExportacion.nombre).where(PlantillaExportacion.empresa_id == empresa_id)))
    for nombre, sis, fmt, cols, ffecha, dec_, sep in PREDEFINIDAS:
        if nombre not in ya:
            db.add(PlantillaExportacion(empresa_id=empresa_id, nombre=nombre, sistema=sis, formato=fmt, columnas=json.dumps(cols, ensure_ascii=False),
                                        formato_fecha=ffecha, separador_decimal=dec_, separador_campos=sep, nota_validacion=NOTA, usuario=usuario))
    db.flush()


def guardar_plantilla(db, empresa_id, usuario, d: dict, tid: int | None = None) -> PlantillaExportacion:
    r = exigir(db, empresa_id, usuario, "configurar")
    cols = d.get("columnas") or []
    if not cols:
        raise ErrorRegularizacion("Defina las columnas y su orden.")
    for c in cols:
        if c.get("campo") not in CAMPOS and c.get("campo") != "fijo":
            raise ErrorRegularizacion(f"Campo no válido: {c.get('campo')}.")
    if d.get("formato") not in ("XLSX", "CSV", "TXT", "JSON", "PERSONALIZADO"):
        raise ErrorRegularizacion("Formato no válido.")
    if d.get("separador_decimal", ".") not in (".", ","):
        raise ErrorRegularizacion("Separador decimal no válido.")
    try:
        date(2026, 1, 31).strftime(d.get("formato_fecha") or "%d/%m/%Y")
    except ValueError:
        raise ErrorRegularizacion("Formato de fecha no válido.")
    t = db.get(PlantillaExportacion, tid) if tid else None
    if tid and (not t or t.empresa_id != empresa_id):
        raise LookupError("Plantilla no encontrada")
    t = t or PlantillaExportacion(empresa_id=empresa_id, usuario=usuario)
    for k in ("nombre", "sistema", "formato", "formato_fecha", "separador_decimal", "separador_campos", "codigo_empresa", "subdiario", "numeracion"):
        if d.get(k) is not None:
            setattr(t, k, d[k])
    t.decimales = int(d.get("decimales") or 2)
    t.encabezados = d.get("encabezados", True)
    t.columnas = json.dumps(cols, ensure_ascii=False)
    t.formato_validado, t.validado_por = False, None    # cualquier cambio exige volver a validar con el ERP
    t.nota_validacion = d.get("nota_validacion") or NOTA
    db.add(t)
    db.flush()
    evento(db, empresa_id, usuario, "GUARDAR_PLANTILLA_EXPORTACION", "plantilla_exportacion", t.id, {"nombre": t.nombre}, r)
    return t


def marcar_validada(db, empresa_id, tid, usuario, nota: str) -> PlantillaExportacion:
    r = exigir(db, empresa_id, usuario, "configurar")
    t = db.get(PlantillaExportacion, tid)
    if not t or t.empresa_id != empresa_id:
        raise LookupError("Plantilla no encontrada")
    if len((nota or "").strip()) < 20:
        raise ErrorRegularizacion("Describa la prueba de importación realizada en el ERP (mínimo 20 caracteres).")
    t.formato_validado, t.validado_por, t.nota_validacion = True, usuario, nota
    evento(db, empresa_id, usuario, "VALIDAR_FORMATO_ERP", "plantilla_exportacion", t.id, {"nota": nota}, r)
    return t


def _fmt_num(v: Decimal, t: PlantillaExportacion) -> str:
    s = f"{dec(v, Decimal(1).scaleb(-t.decimales)):.{t.decimales}f}"
    return s.replace(".", ",") if t.separador_decimal == "," else s


def _valor(campo, e: AsientoAjuste, x: LineaAjuste, t: PlantillaExportacion, ident: str, numero: str, fijo=None):
    f = lambda d_: d_.strftime(t.formato_fecha) if d_ else ""
    neto = x.debe_mn - x.haber_mn
    return {"codigo_empresa": t.codigo_empresa or "", "subdiario": e.subdiario or t.subdiario or "", "numero_asiento": numero, "fecha": f(e.fecha_contable),
            "moneda": e.moneda, "tipo_cambio": f"{e.tipo_cambio}" if e.tipo_cambio else "", "glosa": e.glosa, "cuenta": x.cuenta,
            "descripcion_cuenta": x.descripcion_cuenta or "", "debe": _fmt_num(x.debe_mn, t), "haber": _fmt_num(x.haber_mn, t),
            "debe_me": _fmt_num(x.debe_me, t), "haber_me": _fmt_num(x.haber_me, t), "importe": _fmt_num(abs(neto), t), "dh": "D" if neto > 0 else "H",
            "tercero": x.documento_tercero or "", "razon_social": x.razon_social or "", "tipo_documento": x.tipo_documento or "", "serie": x.serie or "",
            "numero_documento": x.numero_documento or "", "fecha_emision": f(x.fecha_emision), "fecha_vencimiento": f(x.fecha_vencimiento),
            "centro_costo": x.centro_costo or "", "proyecto": x.proyecto or "", "maquinaria": x.maquinaria or "", "unidad_negocio": x.unidad_negocio or "",
            "glosa_linea": x.glosa or "", "referencia": e.codigo, "identificador_exportacion": ident, "numero_linea": str(x.numero_linea),
            "fijo": fijo or ""}[campo]


def exportar(db, empresa_id, usuario, template_id: int, ids: list[int], motivo_reexportacion: str | None = None) -> LoteExportacion:
    r = exigir(db, empresa_id, usuario, "exportar")
    t = db.get(PlantillaExportacion, template_id)
    if not t or t.empresa_id != empresa_id or not t.activa:
        raise LookupError("Plantilla de exportación no encontrada")
    ents = [db.get(AsientoAjuste, i) for i in ids]
    if not ents or any(e is None or e.empresa_id != empresa_id for e in ents):
        raise ErrorRegularizacion("Seleccione propuestas de la empresa.")
    reexp = [e for e in ents if e.estado in ("EXPORTADO", "CONTABILIZADO")]
    no_aprob = [e.codigo for e in ents if e.estado not in ("APROBADO", "EXPORTADO")]
    if no_aprob:
        raise ErrorRegularizacion(f"Solo se exportan propuestas aprobadas: {', '.join(no_aprob)}.")
    if reexp:
        if not puede(db, empresa_id, usuario, "aprobar_especial") or len((motivo_reexportacion or "").strip()) < 15:
            raise SinPermiso("Propuestas ya exportadas (" + ", ".join(e.codigo for e in reexp) + "): la reexportación requiere autorización de "
                             "supervisión y un motivo (mínimo 15 caracteres), para evitar duplicados en el ERP.")
    for e in ents:     # integridad de la versión aprobada
        ls = db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == e.id)).all()
        if sum((x.debe_mn for x in ls), CERO) != sum((x.haber_mn for x in ls), CERO):
            raise ErrorRegularizacion(f"{e.codigo} está descuadrada: no se exporta.")
    n = db.scalar(select(func.count()).select_from(LoteExportacion).where(LoteExportacion.empresa_id == empresa_id)) or 0
    ident = f"EXP-{datetime.now():%Y%m%d}-{n + 1:05d}"
    filas, estructura = [], []
    for i, e in enumerate(ents, 1):
        numero = e.numero_asiento or t.numeracion.format(correlativo=n * 1000 + i, codigo=e.codigo, periodo=e.periodo, ejercicio=e.ejercicio)
        ls = db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == e.id).order_by(LineaAjuste.numero_linea)).all()
        cab = {"referencia": e.codigo, "version": e.version, "numero_asiento": numero, "hash_aprobado": e.hash_aprobado, "lineas": []}
        for x in ls:
            fila = [_valor(c["campo"], e, x, t, ident, numero, c.get("valor")) for c in lj(t.columnas, [])]
            filas.append(fila)
            cab["lineas"].append({c["campo"] if c["campo"] != "fijo" else c.get("encabezado", "fijo"): v for c, v in zip(lj(t.columnas, []), fila)})
        if not e.numero_asiento:
            e.numero_asiento = numero
        estructura.append(cab)
    encabezados = [c.get("encabezado") or CAMPOS.get(c["campo"], c["campo"]) for c in lj(t.columnas, [])]
    contenido, ext = _archivo(t, encabezados, filas, estructura, ident)
    hs = hashlib.sha256(contenido).hexdigest()
    carpeta = Path(config.DATA_DIR) / "regularizacion" / str(empresa_id) / "exportaciones"
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"{ident}_{t.sistema.lower()}.{ext}"
    (carpeta / nombre).write_bytes(contenido)
    lote = LoteExportacion(empresa_id=empresa_id, identificador=ident, template_id=t.id, formato=t.formato,
                           asientos=js([{"id": e.id, "codigo": e.codigo, "version": e.version, "numero": e.numero_asiento} for e in ents]),
                           cantidad=len(ents), total_debe=sum((e.total_debe for e in ents), CERO), nombre_archivo=nombre,
                           ruta=str((carpeta / nombre).relative_to(Path(config.DATA_DIR))), hash=hs, reexportacion=bool(reexp),
                           autorizado_por=usuario if reexp else None, motivo=motivo_reexportacion, usuario=usuario)
    db.add(lote)
    from app.regularizacion.servicio import _hist
    for e in ents:
        de = e.estado
        e.estado, e.exportado_por = "EXPORTADO", usuario
        _hist(db, empresa_id, "ENTRY", e.id, usuario, r, de, "EXPORTADO", f"Exportación {ident} ({t.nombre})"
              + ("" if t.formato_validado else " · formato no validado con el ERP"), version=e.version)
    db.flush()
    evento(db, empresa_id, usuario, "EXPORTAR", "exportacion", lote.id, {"identificador": ident, "asientos": [e.codigo for e in ents],
                                                                        "plantilla": t.nombre, "reexportacion": bool(reexp)}, r)
    return lote


def _archivo(t, encabezados, filas, estructura, ident) -> tuple[bytes, str]:
    if t.formato == "XLSX":
        from openpyxl import Workbook
        wb = Workbook(write_only=True)
        ws = wb.create_sheet("Asientos")
        if t.encabezados:
            ws.append(encabezados)
        for f in filas:
            ws.append(f)
        b = io.BytesIO()
        wb.save(b)
        return b.getvalue(), "xlsx"
    if t.formato == "JSON":
        return json.dumps({"identificador": ident, "formato_validado": t.formato_validado, "asientos": estructura}, ensure_ascii=False, indent=2,
                          default=str).encode(), "json"
    if t.formato == "CSV":
        b = io.StringIO()
        w = csv.writer(b, delimiter=t.separador_campos or ",", lineterminator="\r\n")
        if t.encabezados:
            w.writerow(encabezados)
        w.writerows(filas)
        return b.getvalue().encode("utf-8-sig"), "csv"
    # TXT estructurado / PERSONALIZADO: delimitado o de ancho fijo (si las columnas definen «ancho»)
    cols = lj(t.columnas, [])
    out = []
    if t.encabezados and t.formato == "PERSONALIZADO":
        out.append((t.separador_campos or "|").join(encabezados))
    for f in filas:
        if any(c.get("ancho") for c in cols):
            out.append("".join(str(v)[: int(c.get("ancho") or len(str(v)))].ljust(int(c.get("ancho") or len(str(v)))) for v, c in zip(f, cols)))
        else:
            out.append((t.separador_campos or "|").join(str(v) for v in f))
    return ("\r\n".join(out) + "\r\n").encode("utf-8"), "txt"


# ------------------------------------------------------------------ confirmación de contabilización externa
def confirmar(db, empresa_id, usuario, entry_id: int, d: dict, archivo: tuple[str, bytes] | None = None) -> ConfirmacionExterna:
    r = exigir(db, empresa_id, usuario, "confirmar")
    e = db.get(AsientoAjuste, entry_id)
    if not e or e.empresa_id != empresa_id:
        raise LookupError("Propuesta no encontrada")
    if e.estado != "EXPORTADO":
        raise ErrorRegularizacion("Solo se confirman propuestas exportadas: exportar no equivale a contabilizar, y sin exportación no hay "
                                  "trazabilidad con el ERP.")
    if (e.exportado_por or "").lower() == usuario.lower():
        raise SinPermiso("Quien exporta no confirma la contabilización externa (separación de funciones).")
    for k in ("numero_asiento_erp", "fecha_contabilizacion", "importe_contabilizado"):
        if d.get(k) in (None, ""):
            raise ErrorRegularizacion(f"Falta {k.replace('_', ' ')}.")
    fecha = d["fecha_contabilizacion"] if isinstance(d["fecha_contabilizacion"], date) else date.fromisoformat(str(d["fecha_contabilizacion"]))
    imp = dec(d["importe_contabilizado"])
    difs = []
    if imp != e.total_debe:
        difs.append({"concepto": "Importe total", "aprobado": e.total_debe, "contabilizado": imp, "diferencia": imp - e.total_debe})
    if fecha.year != e.ejercicio or fecha.month != min(e.periodo, 12):
        difs.append({"concepto": "Periodo de contabilización", "aprobado": f"{e.periodo:02d}/{e.ejercicio}", "contabilizado": f"{fecha:%m/%Y}"})
    lineas = d.get("lineas") or []
    if lineas:
        ap = {}
        for x in db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == e.id)):
            ap[x.cuenta] = ap.get(x.cuenta, CERO) + x.debe_mn - x.haber_mn
        reg = {}
        for x in lineas:
            reg[str(x["cuenta"])] = reg.get(str(x["cuenta"]), CERO) + dec(x.get("debe")) - dec(x.get("haber"))
        for c in sorted(set(ap) | set(reg)):
            if ap.get(c, CERO) != reg.get(c, CERO):
                difs.append({"concepto": f"Cuenta {c}", "aprobado": ap.get(c, CERO), "contabilizado": reg.get(c, CERO),
                             "diferencia": reg.get(c, CERO) - ap.get(c, CERO)})
    lote = None
    if d.get("export_batch_id"):
        lote = db.get(LoteExportacion, int(d["export_batch_id"]))
    else:
        lote = next((x for x in db.scalars(select(LoteExportacion).where(LoteExportacion.empresa_id == empresa_id).order_by(LoteExportacion.id.desc()))
                     if any(a["id"] == e.id for a in lj(x.asientos, []))), None)
    c = ConfirmacionExterna(empresa_id=empresa_id, entry_id=e.id, export_batch_id=lote.id if lote else None, numero_asiento_erp=str(d["numero_asiento_erp"]),
                            fecha_contabilizacion=fecha, usuario_erp=d.get("usuario_erp"), importe_contabilizado=imp,
                            lineas=js(lineas) if lineas else None, resultado="CONFORME" if not difs else "CON_DIFERENCIAS",
                            diferencias=js(difs) if difs else None, usuario=usuario)
    if archivo:
        nombre, contenido = archivo
        hs = hashlib.sha256(contenido).hexdigest()
        carpeta = Path(config.DATA_DIR) / "regularizacion" / str(empresa_id) / "confirmaciones"
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / f"{e.id}_{hs[:12]}_{Path(nombre).name}"
        ruta.write_bytes(contenido)
        c.nombre_archivo, c.ruta, c.hash_documento = Path(nombre).name, str(ruta.relative_to(Path(config.DATA_DIR))), hs
    db.add(c)
    from app.regularizacion.servicio import _hist
    if not difs:
        e.estado = "CONTABILIZADO"
        _hist(db, empresa_id, "ENTRY", e.id, usuario, r, "EXPORTADO", "CONTABILIZADO", f"Contabilizado en el ERP: asiento {c.numero_asiento_erp}",
              version=e.version)
    else:
        _hist(db, empresa_id, "ENTRY", e.id, usuario, r, "EXPORTADO", "EXPORTADO",
              f"Confirmación con {len(difs)} diferencias: pendiente de revisión (no se marca como contabilizado).", version=e.version)
    db.flush()
    evento(db, empresa_id, usuario, "CONFIRMAR_CONTABILIZACION", "propuesta", e.id, {"codigo": e.codigo, "erp": c.numero_asiento_erp,
                                                                                     "resultado": c.resultado, "diferencias": len(difs)}, r)
    return c


def revisar_confirmacion(db, empresa_id, cid, usuario, decision: str, comentario: str) -> ConfirmacionExterna:
    """Resuelve una confirmación con diferencias: ACEPTAR (diferencia explicada → contabilizado) o RECHAZAR (sigue exportado)."""
    r = exigir(db, empresa_id, usuario, "aprobar")
    c = db.get(ConfirmacionExterna, cid)
    if not c or c.empresa_id != empresa_id:
        raise LookupError("Confirmación no encontrada")
    if c.resultado != "CON_DIFERENCIAS" or c.revisado:
        raise ErrorRegularizacion("La confirmación no está pendiente de revisión.")
    if len((comentario or "").strip()) < 20:
        raise ErrorRegularizacion("Explique la resolución de las diferencias (mínimo 20 caracteres).")
    c.revisado, c.revisado_por = True, usuario
    e = db.get(AsientoAjuste, c.entry_id)
    from app.regularizacion.servicio import _hist
    if decision == "ACEPTAR":
        e.estado = "CONTABILIZADO"
        _hist(db, empresa_id, "ENTRY", e.id, usuario, r, "EXPORTADO", "CONTABILIZADO", f"Diferencias aceptadas: {comentario}", version=e.version)
    else:
        c.resultado = "RECHAZADA"
        _hist(db, empresa_id, "ENTRY", e.id, usuario, r, e.estado, e.estado, f"Confirmación rechazada: {comentario}", version=e.version)
    evento(db, empresa_id, usuario, "REVISAR_CONFIRMACION", "confirmacion", c.id, {"decision": decision, "comentario": comentario}, r)
    return c


def importar_respuesta(db, empresa_id, usuario, nombre: str, contenido: bytes) -> dict:
    """Archivo de respuesta del ERP: columnas propuesta/referencia, asiento_erp, fecha, importe y opcionalmente cuenta, debe, haber."""
    exigir(db, empresa_id, usuario, "confirmar")
    try:
        filas = leer_xlsx(contenido) if detectar_formato(nombre, contenido) == "XLSX" else leer_csv(contenido)
    except ErrorImportacion as e:
        raise ErrorRegularizacion(str(e))
    enc = [normalizar_texto(str(x or "")).lower().replace(" ", "_") for x in filas[0]]
    pos = lambda *ns: next((enc.index(n) for n in ns if n in enc), None)
    ip, ia, ifch, ii = pos("propuesta", "referencia", "codigo"), pos("asiento_erp", "asiento", "numero_asiento"), pos("fecha", "fecha_contabilizacion"), pos("importe", "total")
    ic, idb, ih = pos("cuenta"), pos("debe"), pos("haber")
    if None in (ip, ia, ifch, ii):
        raise ErrorRegularizacion("El archivo debe tener columnas: propuesta, asiento_erp, fecha e importe.")
    grupos = {}
    for f in filas[1:]:
        if not f or not f[ip]:
            continue
        g = grupos.setdefault(str(f[ip]).strip(), {"asiento": f[ia], "fecha": parse_fecha(f[ifch]), "importe": parse_importe(f[ii]), "lineas": []})
        if ic is not None and f[ic]:
            g["lineas"].append({"cuenta": str(f[ic]).strip(), "debe": parse_importe(f[idb]) if idb is not None else 0,
                                "haber": parse_importe(f[ih]) if ih is not None else 0})
    ok, errores = [], []
    for cod, g in grupos.items():
        e = db.scalar(select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, AsientoAjuste.codigo == cod))
        if not e:
            errores.append({"propuesta": cod, "mensaje": "Propuesta no encontrada"})
            continue
        try:
            with db.begin_nested():
                c = confirmar(db, empresa_id, usuario, e.id, {"numero_asiento_erp": g["asiento"], "fecha_contabilizacion": g["fecha"],
                                                              "importe_contabilizado": g["importe"], "lineas": g["lineas"]}, (nombre, contenido))
            ok.append({"propuesta": cod, "resultado": c.resultado})
        except (ErrorRegularizacion, SinPermiso, LookupError) as x:
            errores.append({"propuesta": cod, "mensaje": str(x)})
    return {"procesadas": ok, "errores": errores}
