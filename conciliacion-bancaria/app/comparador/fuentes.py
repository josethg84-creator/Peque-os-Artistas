"""Fuentes del comparador: importación (XLSX, XLS, CSV, TXT estructurado, JSON) con plantillas configurables por ERP,
fuentes del sistema (balances y diarios de las fases 2 y 3, anexos, plan, centros de costo, balances ajustados de la fase 8)
y la capa de normalización.

Reutiliza el motor de importación de la fase 2 (lectura de archivos, detección de encabezados, sugerencia de columnas y
conversión de valores). No se asume que todos los ERP usan la misma estructura: el mapeo se valida y puede guardarse como
plantilla (plantillas_importacion). El archivo original se conserva intacto con su hash; la información normalizada se guarda
aparte (comparison_balance_snapshots o un archivo comprimido de movimientos). Nunca se escribe en las tablas del sistema."""
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, insert, select

from app.analisis import saldos as s3
from app.contable import archivos as arch, homologacion as hom
from app.contable.campos import Campo, TipoDef, registrar_tipo, tipo_def
from app.core import config
from app.importers.lectores import ErrorImportacion
from app.models import (CentroCosto, CuentaContable, FuenteComparacion, LineaDiario, LoteContable, PlantillaImportacion, SaldoCuenta,
                        SaldoFuente, VersionFuente)
from app.comparador.base import CERO, ErrorComparador, dec, evento, exigir, js, lj

# ------------------------------------------------------------------ tipo de importación «balance comparable» (fase 2)
_EXTRA = [
    Campo("inventario_activo", "Inventario · activo", "importe", ("INVENTARIO ACTIVO", "ACTIVO INVENTARIO", "INVENTARIO DEUDOR")),
    Campo("inventario_pasivo", "Inventario · pasivo y patrimonio", "importe", ("INVENTARIO PASIVO", "PASIVO INVENTARIO", "INVENTARIO ACREEDOR")),
    Campo("resultado_perdida", "Resultados por naturaleza · pérdidas", "importe",
          ("PERDIDAS", "RESULTADO PERDIDAS", "PERDIDAS POR NATURALEZA", "NATURALEZA PERDIDAS", "RESULTADOS PERDIDAS")),
    Campo("resultado_ganancia", "Resultados por naturaleza · ganancias", "importe",
          ("GANANCIAS", "RESULTADO GANANCIAS", "GANANCIAS POR NATURALEZA", "NATURALEZA GANANCIAS", "RESULTADOS GANANCIAS")),
    Campo("funcion_perdida", "Resultados por función · pérdidas", "importe", ("PERDIDAS POR FUNCION", "FUNCION PERDIDAS")),
    Campo("funcion_ganancia", "Resultados por función · ganancias", "importe", ("GANANCIAS POR FUNCION", "FUNCION GANANCIAS")),
    Campo("saldo_me", "Saldo en moneda extranjera", "importe", ("SALDO ME", "SALDO MONEDA EXTRANJERA", "SALDO USD", "SALDO DOLARES")),
]
_EXTRA_SIN = {
    "saldo_inicial": ("SALDO ARRASTRE", "SALDO DE ARRASTRE", "BALANCE CARRYFORWARD", "SALDO APERTURA", "SALDO INICIAL"),
    "movimiento_debe": ("PERIODO INFORME DEBE", "DEBE DEL PERIODO", "SUMAS DEBE", "SUMAS DEL DEBE", "MOVIMIENTO DEBE", "DEBE", "CARGOS"),
    "movimiento_haber": ("PERIODO INFORME HABER", "HABER DEL PERIODO", "SUMAS HABER", "SUMAS DEL HABER", "MOVIMIENTO HABER", "HABER", "ABONOS"),
    "saldo_final": ("SALDO ACUMULADO", "ACCUMULATED BALANCE", "SALDO", "SALDO FINAL"),
    "saldo_final_debe": ("SALDOS DEUDOR", "SALDO DEUDOR", "SALDOS DEUDORES"),
    "saldo_final_haber": ("SALDOS ACREEDOR", "SALDO ACREEDOR", "SALDOS ACREEDORES"),
    "descripcion_cuenta": ("TEXTO EXPLICATIVO", "TEXTO BREVE", "DENOMINACION", "NOMBRE DE CUENTA", "DESCRIPCION"),
}
registrar_tipo(TipoDef("COMP_BALANCE", "Balance para comparación", "Balance de comprobación de cualquier ERP (incluye 8 columnas).",
                       ("cuenta", "descripcion_cuenta", "saldo_inicial_debe", "saldo_inicial_haber", "saldo_inicial", "movimiento_debe",
                        "movimiento_haber", "saldo_final_debe", "saldo_final_haber", "saldo_final", "inventario_activo", "inventario_pasivo",
                        "resultado_perdida", "resultado_ganancia", "funcion_perdida", "funcion_ganancia", "saldo_me", "moneda",
                        "centro_costo", "proyecto", "documento_tercero", "periodo"),
                       (frozenset({"cuenta"}), frozenset({"movimiento_debe", "movimiento_haber", "saldo_final_debe", "saldo_final_haber",
                                                          "saldo_final", "inventario_activo", "inventario_pasivo"})),
                       extra=_EXTRA_SIN, transaccional=False), _EXTRA)
TIPO_FASE2 = {"BALANCE": "COMP_BALANCE", "DIARIO": "DIARIO", "PLAN": "PLAN_CUENTAS", "ANEXO": "CXC", "CENTROS": "CENTROS_COSTO"}
SISTEMAS = ("SAP", "PROFICONT", "STARSOFT", "CONCAR", "SISCONT", "ODOO", "DYNAMICS", "ORACLE", "GENERICO", "PERSONALIZADO", "SISTEMA")


def _dir(empresa_id) -> Path:
    d = Path(config.DATA_DIR) / "comparador" / str(empresa_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ lectura de archivos
def leer(nombre: str, contenido: bytes, hoja: str | None = None, delimitador: str = "AUTO") -> tuple[str, list[list]]:
    if not contenido:
        raise ErrorComparador("El archivo está vacío.")
    if nombre.lower().endswith(".json") or contenido.lstrip()[:1] in (b"[", b"{"):
        try:
            datos = json.loads(contenido.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as e:
            raise ErrorComparador(f"JSON no válido: {e}")
        filas = datos.get("filas") or datos.get("rows") or datos.get("data") if isinstance(datos, dict) else datos
        if not isinstance(filas, list) or not filas or not isinstance(filas[0], dict):
            raise ErrorComparador("El JSON debe contener una lista de objetos (una por fila).")
        claves = list(dict.fromkeys(k for f in filas for k in f))
        return "JSON", [claves] + [[f.get(k) for k in claves] for f in filas]
    try:
        fmt = arch.detectar_formato(nombre, contenido)
        return fmt, arch.leer_filas(contenido, fmt, hoja, delimitador)
    except ErrorImportacion as e:
        raise ErrorComparador(str(e))


def vista_previa(db, empresa_id, nombre, contenido, contenido_tipo: str, sistema="GENERICO", plantilla_id=None) -> dict:
    tipo = TIPO_FASE2[contenido_tipo]
    fmt, filas = leer(nombre, contenido)
    fila, n, puntaje = arch.detectar_encabezado(filas, tipo)
    enc = arch.construir_encabezado(filas, fila, n)
    plantilla = db.get(PlantillaImportacion, plantilla_id) if plantilla_id else _plantilla(db, empresa_id, sistema, tipo)
    sug = hom.sugerir_mapeo(tipo, enc.nombres, lj(plantilla.mapeo) if plantilla else None)
    return {"formato": fmt, "filas": len(filas), "encabezado": {"fila": fila, "filas": n, "puntaje": puntaje}, "columnas": enc.nombres,
            "mapeo_sugerido": {k: v["columna"] for k, v in sug.items()}, "confianza": {k: v["confianza"] for k, v in sug.items()},
            "plantilla": plantilla.nombre if plantilla else None, "muestra": [[arch.valor_texto(c) for c in f] for f in filas[enc.inicio_datos:enc.inicio_datos + 8]],
            "campos": list(tipo_def(tipo).campos)}


def _plantilla(db, empresa_id, sistema, tipo):
    return db.scalar(select(PlantillaImportacion).where(PlantillaImportacion.sistema_origen == sistema, PlantillaImportacion.tipo_informacion == tipo,
                                                        (PlantillaImportacion.empresa_id == empresa_id) | PlantillaImportacion.empresa_id.is_(None))
                     .order_by(PlantillaImportacion.empresa_id.desc().nullslast(), PlantillaImportacion.usos.desc()).limit(1))


def guardar_plantilla(db, empresa_id, usuario, sistema, contenido_tipo, nombre, mapeo_nombres: dict, opciones: dict) -> PlantillaImportacion:
    tipo = TIPO_FASE2[contenido_tipo]
    t = db.scalar(select(PlantillaImportacion).where(PlantillaImportacion.empresa_id == empresa_id, PlantillaImportacion.sistema_origen == sistema,
                                                     PlantillaImportacion.tipo_informacion == tipo, PlantillaImportacion.nombre == nombre))
    t = t or PlantillaImportacion(empresa_id=empresa_id, sistema_origen=sistema, tipo_informacion=tipo, nombre=nombre, usuario=usuario)
    t.mapeo, t.opciones, t.usuario = js(mapeo_nombres), js(opciones), usuario
    db.add(t)
    db.flush()
    return t


# ------------------------------------------------------------------ normalización
def limpiar_codigo(v, quitar_separadores=True) -> str:
    """Conserva los ceros a la izquierda; quita separadores de presentación (puntos, guiones, espacios)."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return re.sub(r"[\s.\-_/]", "", s) if quitar_separadores else s


def normalizar_balance(registros: list[dict], opciones: dict) -> tuple[list[dict], dict]:
    """Registros extraídos (fase 2) → filas firmadas {cuenta, si, debe, haber, sf…} + informe de normalización.
    Distingue movimientos del periodo de acumulados (saldo inicial incluido en debe/haber) para no sumarlo dos veces."""
    filas, avisos = [], []
    for r in registros:
        c = limpiar_codigo(r.get("cuenta"), opciones.get("quitar_separadores", True))
        if not c:
            continue
        g = lambda k: dec(r.get(k)) if r.get(k) not in (None, "") else None
        si = g("saldo_inicial")
        if si is None and (g("saldo_inicial_debe") is not None or g("saldo_inicial_haber") is not None):
            si = (g("saldo_inicial_debe") or CERO) - (g("saldo_inicial_haber") or CERO)
        sf = g("saldo_final")
        if sf is None and (g("saldo_final_debe") is not None or g("saldo_final_haber") is not None):
            sf = (g("saldo_final_debe") or CERO) - (g("saldo_final_haber") or CERO)
        if sf is None and (g("inventario_activo") is not None or g("inventario_pasivo") is not None):
            sf = (g("inventario_activo") or CERO) - (g("inventario_pasivo") or CERO)
        if sf is None and (g("resultado_perdida") is not None or g("resultado_ganancia") is not None):
            sf = (g("resultado_perdida") or CERO) - (g("resultado_ganancia") or CERO)
        filas.append({"cuenta": c, "descripcion": (r.get("descripcion_cuenta") or None), "si": si, "debe": abs(g("movimiento_debe") or CERO),
                      "haber": abs(g("movimiento_haber") or CERO), "sf": sf,
                      "inv_activo": g("inventario_activo"), "inv_pasivo": g("inventario_pasivo"), "res_perdida": g("resultado_perdida"),
                      "res_ganancia": g("resultado_ganancia"), "fun_perdida": g("funcion_perdida"), "fun_ganancia": g("funcion_ganancia"),
                      "saldo_me": g("saldo_me"), "moneda": r.get("moneda"), "centro_costo": r.get("centro_costo"), "proyecto": r.get("proyecto"),
                      "documento_tercero": limpiar_codigo(r.get("documento_tercero"), False) or None, "periodo": r.get("periodo"),
                      "fila": r.get("_fila"), "original": {k: (str(v) if v is not None else None) for k, v in r.items() if not k.startswith("_")}})
    # ¿El saldo inicial está incluido en las columnas debe / haber?
    modo = opciones.get("movimientos") or "AUTO"
    if modo == "AUTO":
        per = acu = 0
        for f in filas:
            if f["si"] in (None, CERO) or f["sf"] is None:
                continue
            if f["sf"] == f["si"] + f["debe"] - f["haber"]:
                per += 1
            elif f["sf"] == f["debe"] - f["haber"]:
                acu += 1
        modo = "ACUMULADO_INCLUYE_SI" if acu > per else "PERIODO"
    if modo == "ACUMULADO_INCLUYE_SI":
        for f in filas:
            si = f["si"] or CERO
            if si > 0:
                f["debe"] -= si
            elif si < 0:
                f["haber"] += si
        avisos.append("Las columnas debe/haber incluían el saldo inicial: se separaron para no sumarlo dos veces.")
    sin_si = sum(1 for f in filas if f["si"] is None)
    if sin_si == len(filas) and filas:
        avisos.append("La fuente no trae saldos iniciales: se consideran cero (comparación de saldos iniciales no disponible).")
    incons = []
    for f in filas:
        f["si"] = f["si"] or CERO
        calc = f["si"] + f["debe"] - f["haber"]
        if f["sf"] is None:
            f["sf"] = calc
        elif f["sf"] != calc and (f["debe"] or f["haber"]):
            incons.append(f["cuenta"])
    if incons:
        avisos.append(f"{len(incons)} cuentas cuyo saldo final no es igual a saldo inicial + debe − haber: {', '.join(incons[:10])}.")
    # jerarquía: cuentas título que agregan a sus subcuentas no se suman (se comparan las hojas)
    codigos = sorted({f["cuenta"] for f in filas})
    agregados = {c for c in codigos if any(o != c and o.startswith(c) for o in codigos)}
    hojas = defaultdict(lambda: CERO)
    for f in filas:
        if f["cuenta"] not in agregados:
            for a in agregados:
                if f["cuenta"].startswith(a):
                    hojas[a] += f["sf"]
    residuales = []
    for f in filas:
        f["es_agregado"] = f["cuenta"] in agregados
    tot_ag = defaultdict(lambda: CERO)
    for f in filas:
        if f["es_agregado"]:
            tot_ag[f["cuenta"]] += f["sf"]
    for a in agregados:
        # el agregado más cercano: comparar con la suma de sus hijos directos o profundos (solo hojas)
        if tot_ag[a] and tot_ag[a] != hojas[a] and not any(b != a and b.startswith(a) and b in agregados for b in agregados):
            residuales.append(a)
    if agregados:
        avisos.append(f"{len(agregados)} cuentas de nivel superior con subcuentas en el archivo: se excluyen de las sumas para no duplicar.")
    if residuales:
        avisos.append(f"Cuentas de nivel superior cuyo saldo no coincide con el de sus subcuentas: {', '.join(residuales[:10])}.")
    clave = Counter((f["cuenta"], f["centro_costo"], f["proyecto"], f["documento_tercero"], f["moneda"]) for f in filas if not f["es_agregado"])
    dup = sorted({k[0] for k, n in clave.items() if n > 1})
    if dup:
        avisos.append(f"Cuentas repetidas en la fuente (posible duplicidad): {', '.join(dup[:10])}.")
    hojas_ = [f for f in filas if not f["es_agregado"]]
    td = sum((f["debe"] for f in hojas_), CERO)
    th = sum((f["haber"] for f in hojas_), CERO)
    elementos = sorted({f["cuenta"][:1] for f in hojas_})
    completo = td == th and {"1", "4", "5"} <= set(elementos)
    tsf = sum((f["sf"] for f in hojas_), CERO)
    informe = {"modo_movimientos": modo, "avisos": avisos, "cuentas": len(hojas_), "agregados": sorted(agregados), "duplicadas": dup,
               "inconsistentes": incons, "total_debe": str(td), "total_haber": str(th), "suma_saldos": str(tsf), "elementos": elementos,
               "alcance": "COMPLETO" if completo and tsf == 0 else "PARCIAL",
               "nota_alcance": None if completo and tsf == 0 else "Balance parcial (no cuadran sumas o saldos, o faltan elementos): las "
                                                                   "validaciones de igualdad se informan, no se fuerzan."}
    return filas, informe


def normalizar_movimientos(registros: list[dict], opciones: dict) -> tuple[list[dict], dict]:
    out = []
    for i, r in enumerate(registros):
        c = limpiar_codigo(r.get("cuenta"), opciones.get("quitar_separadores", True))
        if not c:
            continue
        d, hb = dec(r.get("debe_mn")), dec(r.get("haber_mn"))
        out.append({"id": r.get("_id") or f"F{r.get('_fila') or i}", "cuenta": c, "fecha": r.get("fecha_contable"), "periodo": r.get("periodo"),
                    "ejercicio": r.get("ejercicio"), "subdiario": r.get("subdiario"), "asiento": limpiar_codigo(r.get("numero_asiento"), False) or None,
                    "td": r.get("tipo_documento"), "serie": limpiar_codigo(r.get("serie"), False) or None,
                    "numero": _num_doc(r.get("numero_documento")), "ruc": limpiar_codigo(r.get("documento_tercero"), False) or None,
                    "razon_social": r.get("razon_social"), "moneda": r.get("moneda") or "PEN", "debe": d, "haber": hb,
                    "debe_me": dec(r.get("debe_me")), "haber_me": dec(r.get("haber_me")), "glosa": r.get("glosa"),
                    "referencia": r.get("documento_referencia"), "centro_costo": r.get("centro_costo"), "proyecto": r.get("proyecto"),
                    "maquinaria": r.get("activo_maquinaria"), "fila": r.get("_fila")})
    td = sum((x["debe"] for x in out), CERO)
    th = sum((x["haber"] for x in out), CERO)
    return out, {"movimientos": len(out), "total_debe": str(td), "total_haber": str(th), "cuadra": td == th,
                 "asientos": len({(x["subdiario"], x["asiento"], x["periodo"]) for x in out if x["asiento"]}),
                 "documentos": len({(x["ruc"], x["td"], x["serie"], x["numero"]) for x in out if x["numero"]}),
                 "terceros": len({x["ruc"] for x in out if x["ruc"]})}


def _num_doc(v):
    """Número de documento comparable: se conserva tal cual (ceros incluidos) y se agrega la forma sin ceros para cotejo."""
    s = limpiar_codigo(v, False)
    return s or None


def num_cotejo(v) -> str | None:
    return (v or "").lstrip("0") or (v and "0")


# ------------------------------------------------------------------ fuentes y versiones
def crear_fuente(db, empresa_id, usuario, project_id, d: dict) -> FuenteComparacion:
    r = exigir(db, empresa_id, usuario, "comparar")
    if d.get("contenido") not in TIPO_FASE2 and d.get("contenido") != "CONFIG":
        raise ErrorComparador("Contenido de fuente no válido.")
    if d.get("origen") not in ("ARCHIVO", "SISTEMA", "LOTE", "AJUSTADO", "PRESUPUESTO"):
        raise ErrorComparador("Origen de fuente no válido.")
    lado = (d.get("lado") or "A").upper()
    f = db.scalar(select(FuenteComparacion).where(FuenteComparacion.project_id == project_id, FuenteComparacion.lado == lado,
                                                  FuenteComparacion.contenido == d["contenido"]))
    if not f:
        f = FuenteComparacion(empresa_id=empresa_id, project_id=project_id, lado=lado, contenido=d["contenido"], origen=d["origen"],
                              nombre=d.get("nombre") or f"Fuente {lado}", sistema=d.get("sistema"), parametros=js(d.get("parametros") or {}),
                              usuario=usuario)
        db.add(f)
    else:
        f.origen, f.sistema = d["origen"], d.get("sistema") or f.sistema
        f.nombre, f.parametros = d.get("nombre") or f.nombre, js(d.get("parametros") or lj(f.parametros))
    db.flush()
    evento(db, empresa_id, usuario, "FUENTE", "fuente", f.id, {"lado": lado, "contenido": f.contenido, "origen": f.origen}, r)
    return f


def _nueva_version(db, f, usuario, **kw) -> VersionFuente:
    f.version_actual += 1
    v = VersionFuente(source_id=f.id, version=f.version_actual, usuario=usuario, **kw)
    db.add(v)
    db.flush()
    return v


def _guardar_saldos(db, v, filas):
    cols = {c.key for c in SaldoFuente.__table__.columns}
    lote = []
    for f in filas:
        reg = {k: f.get(k) for k in cols if k in f and k not in ("id", "version_id", "original")}
        reg["version_id"] = v.id
        reg["original"] = js(f["original"]) if f.get("original") else None
        reg.setdefault("es_agregado", False)
        lote.append(reg)
        if len(lote) >= 5000:
            db.execute(insert(SaldoFuente), lote)
            lote = []
    if lote:
        db.execute(insert(SaldoFuente), lote)


def _guardar_movimientos(db, f, v, movs):
    ruta = _dir(f.empresa_id) / f"fuente{f.id}_v{v.version}.jsonl.gz"
    datos = "\n".join(json.dumps(m, default=str, ensure_ascii=False) for m in movs).encode()
    with gzip.open(ruta, "wb") as fh:
        fh.write(datos)
    v.ruta_normalizado = str(ruta.relative_to(Path(config.DATA_DIR)))
    v.hash_normalizado = hashlib.sha256(datos).hexdigest()


def movimientos(v: VersionFuente) -> list[dict]:
    if not v.ruta_normalizado:
        return []
    with gzip.open(Path(config.DATA_DIR) / v.ruta_normalizado, "rb") as fh:
        out = [json.loads(x) for x in fh.read().decode().splitlines() if x]
    for m in out:
        m["debe"], m["haber"] = Decimal(m["debe"]), Decimal(m["haber"])
        m["debe_me"], m["haber_me"] = Decimal(m.get("debe_me") or 0), Decimal(m.get("haber_me") or 0)
    return out


def importar_archivo(db, empresa_id, usuario, f: FuenteComparacion, nombre: str, contenido: bytes, mapeo: dict | None = None,
                     opciones: dict | None = None, guardar_como: str | None = None) -> VersionFuente:
    """Importa un archivo a una nueva versión de la fuente. `mapeo`: {campo: índice de columna} validado por el usuario
    (o el sugerido por la plantilla / sinónimos). El archivo original se guarda intacto."""
    r = exigir(db, empresa_id, usuario, "comparar")
    opciones = opciones or {}
    tipo = TIPO_FASE2[f.contenido]
    fmt, filas = leer(nombre, contenido, opciones.get("hoja"), opciones.get("delimitador") or "AUTO")
    fila_enc, n, _ = arch.detectar_encabezado(filas, tipo) if not opciones.get("fila_encabezado") else (int(opciones["fila_encabezado"]), 1, 0)
    enc = arch.construir_encabezado(filas, fila_enc, n)
    if not mapeo:
        plantilla = _plantilla(db, empresa_id, f.sistema or "GENERICO", tipo)
        mapeo = {k: v["columna"] for k, v in hom.sugerir_mapeo(tipo, enc.nombres, lj(plantilla.mapeo) if plantilla else None).items()}
    mapeo = {k: int(v) for k, v in mapeo.items() if v not in (None, "")}
    faltan = [g for g in tipo_def(tipo).requeridos if not g & set(mapeo)]
    if faltan:
        raise ErrorComparador("El mapeo no reconoce columnas obligatorias: " + "; ".join(" / ".join(sorted(g)) for g in faltan)
                              + ". Revise la homologación de columnas.")
    op = hom.OpcionesLectura(separador_decimal=opciones.get("separador_decimal") or "AUTO", formato_fecha=opciones.get("formato_fecha") or "AUTO",
                             sistema_origen=f.sistema if f.sistema in ("SAP", "STARSOFT", "PROFICONT", "CONCAR") else "GENERICO",
                             ejercicio=opciones.get("ejercicio"), periodo=opciones.get("periodo"))
    ex = hom.extraer(tipo, filas, enc.inicio_datos, mapeo, op)
    hs = hashlib.sha256(contenido).hexdigest()
    ruta = _dir(empresa_id) / f"original_{hs[:16]}_{Path(nombre).name}"
    if not ruta.exists():
        ruta.write_bytes(contenido)
    plantilla_id = None
    if guardar_como:
        t = guardar_plantilla(db, empresa_id, usuario, f.sistema or "GENERICO", f.contenido, guardar_como,
                              {k: enc.nombres[i] for k, i in mapeo.items() if i < len(enc.nombres)}, opciones)
        plantilla_id = t.id
    v = _nueva_version(db, f, usuario, nombre_archivo=Path(nombre).name, ruta=str(ruta.relative_to(Path(config.DATA_DIR))), hash=hs, formato=fmt,
                       mapeo=js({k: enc.nombres[i] if i < len(enc.nombres) else f"#{i}" for k, i in mapeo.items()}), opciones=js(opciones),
                       plantilla_id=plantilla_id, filas=ex.filas_leidas)
    obs = [{"codigo": o.codigo, "fila": o.fila, "mensaje": o.mensaje} for o in ex.observaciones[:200]]
    if f.contenido == "DIARIO":
        movs, inf = normalizar_movimientos(ex.registros, opciones)
        _guardar_movimientos(db, f, v, movs)
        v.registros = len(movs)
    else:
        filas_n, inf = (normalizar_balance(ex.registros, opciones) if f.contenido == "BALANCE" else _normalizar_simple(f.contenido, ex.registros, opciones))
        _guardar_saldos(db, v, filas_n)
        v.registros = len(filas_n)
    inf["observaciones_lectura"] = obs
    inf["excluidos"] = ex.excluidos
    inf["filas_subtotal"] = ex.filas_subtotal
    v.normalizacion = js(inf)
    evento(db, empresa_id, usuario, "IMPORTAR_FUENTE", "fuente", f.id, {"version": v.version, "archivo": v.nombre_archivo, "hash": hs,
                                                                         "registros": v.registros}, r)
    return v


def _normalizar_simple(contenido, registros, opciones) -> tuple[list[dict], dict]:
    """Plan de cuentas, anexo (documentos pendientes) o centros de costo → filas comparables."""
    out = []
    for r in registros:
        if contenido == "PLAN":
            c = limpiar_codigo(r.get("cuenta"), opciones.get("quitar_separadores", True))
            if c:
                nat = (str(r.get("naturaleza") or "").strip().upper()[:1] or None)
                out.append({"cuenta": c, "descripcion": r.get("descripcion_cuenta"), "naturaleza": {"A": "A", "H": "A", "C": "A"}.get(nat, nat),
                            "tipo_cuenta": "MOVIMIENTO" if r.get("admite_movimiento") in (True, None) else "TITULO",
                            "destino_debe": limpiar_codigo(r.get("cuenta_destino_debe")) or None, "fila": r.get("_fila"),
                            "original": {k: str(v) for k, v in r.items() if not k.startswith("_") and v is not None}})
        elif contenido == "ANEXO":
            c = limpiar_codigo(r.get("cuenta"), opciones.get("quitar_separadores", True)) or opciones.get("cuenta") or ""
            imp = dec(r.get("saldo_pendiente") if r.get("saldo_pendiente") is not None else r.get("total"))
            doc = "-".join(x for x in (r.get("tipo_documento"), r.get("serie"), r.get("numero_documento")) if x)
            out.append({"cuenta": c, "documento_tercero": limpiar_codigo(r.get("documento_tercero"), False) or None, "documento": doc or None,
                        "descripcion": r.get("razon_social"), "sf": imp, "moneda": r.get("moneda"), "fecha_vencimiento": r.get("fecha_vencimiento"),
                        "fila": r.get("_fila"), "original": {k: str(v) for k, v in r.items() if not k.startswith("_") and v is not None}})
        else:
            cc = limpiar_codigo(r.get("centro_costo"), False)
            if cc:
                out.append({"cuenta": cc, "centro_costo": cc, "descripcion": r.get("descripcion"), "destino_debe": r.get("cuenta_destino"),
                            "fila": r.get("_fila"), "original": {k: str(v) for k, v in r.items() if not k.startswith("_") and v is not None}})
    return out, {"registros": len(out), "avisos": []}


# ------------------------------------------------------------------ fuentes del sistema (instantánea congelada)
def cargar_sistema(db, empresa_id, usuario, f: FuenteComparacion) -> VersionFuente:
    """Congela en una versión la información del sistema (no la modifica): balance o diario de un rango, lote de la fase 2,
    plan, centros, anexo por documento o balance ajustado de la fase 8."""
    r = exigir(db, empresa_id, usuario, "comparar")
    p = lj(f.parametros)
    ej = int(p.get("ejercicio") or 0)
    desde, hasta = int(p.get("desde") or 1), int(p.get("hasta") or 12)
    filas, movs, inf = [], None, {"avisos": []}
    if f.origen == "LOTE":
        lote = db.get(LoteContable, int(p["lote_id"]))
        if not lote or lote.empresa_id != empresa_id:
            raise ErrorComparador("Lote no encontrado.")
        if lote.tipo_informacion in ("BALANCE", "SALDOS_INICIALES"):
            for x in db.scalars(select(SaldoCuenta).where(SaldoCuenta.lote_id == lote.id).order_by(SaldoCuenta.id)):
                filas.append({"cuenta": x.cuenta, "descripcion": x.descripcion_cuenta, "documento_tercero": x.documento_tercero, "moneda": x.moneda,
                              "si": x.saldo_inicial_debe - x.saldo_inicial_haber, "debe": x.movimiento_debe, "haber": x.movimiento_haber,
                              "sf": x.saldo_final_debe - x.saldo_final_haber if lote.tipo_informacion == "BALANCE" else x.saldo_inicial_debe - x.saldo_inicial_haber,
                              "fila": x.fila_origen, "original": {"lote": lote.id, "archivo": lote.nombre_archivo, "fila": x.fila_origen}})
        else:
            movs = [_mov_linea(x) for x in db.scalars(select(LineaDiario).where(LineaDiario.lote_id == lote.id).order_by(LineaDiario.id))]
        hs = lote.hash_archivo
        inf["lote"] = {"id": lote.id, "archivo": lote.nombre_archivo, "tipo": lote.tipo_informacion}
    elif f.origen == "AJUSTADO":
        from app.models import AsientoAjuste
        from app.regularizacion import simulador
        estados = {"PROPUESTOS": None, "APROBADOS": ("APROBADO", "EXPORTADO", "CONTABILIZADO", "REVERTIDO"), "CONTABILIZADOS": ("CONTABILIZADO",)}
        sel = estados[p.get("escenario") or "APROBADOS"]
        q = select(AsientoAjuste).where(AsientoAjuste.empresa_id == empresa_id, AsientoAjuste.ejercicio == ej, AsientoAjuste.periodo >= desde,
                                        AsientoAjuste.periodo <= hasta, AsientoAjuste.vigente.is_(True), AsientoAjuste.estado.notin_(("RECHAZADO", "ANULADO")))
        if sel:
            q = q.where(AsientoAjuste.estado.in_(sel))
        ents = list(db.scalars(q))
        res = simulador.simular(db, empresa_id, ej, desde, hasta, ents)
        for x in res["filas"]:
            filas.append({"cuenta": x["cuenta"], "descripcion": x["descripcion"], "si": x["saldo_inicial"], "debe": x["debe"] + x["ajuste_debe"],
                          "haber": x["haber"] + x["ajuste_haber"], "sf": x["deudor_proyectado"] - x["acreedor_proyectado"],
                          "original": {"ajustes": x["referencias"], "simulado": True}})
        hs = hashlib.sha256(js([res["version_datos"], sorted(res["asientos"].items())]).encode()).hexdigest()
        inf = {"avisos": ["Balance SIMULADO con propuestas de regularización (fase 8): no son saldos contabilizados."] + res["advertencias"],
               "asientos": res["codigos"], "escenario": p.get("escenario") or "APROBADOS", "simulado": True}
    elif f.contenido == "BALANCE":
        fu = s3.fuentes(db, empresa_id, ej)
        dim = p.get("dimension")
        if dim in ("centro_costo", "proyecto"):
            col = getattr(LineaDiario, dim)
            q0 = select(LineaDiario.cuenta, col, s3.cent(LineaDiario.debe_mn) - s3.cent(LineaDiario.haber_mn)).where(
                fu.filtro_lineas(0 if fu.apertura == "DIARIO_00" else 1, desde - 1, incluir_apertura_diario=fu.apertura == "DIARIO_00")).group_by(LineaDiario.cuenta, col)
            si = {(c, d_): s3.dec(v) for c, d_, v in db.execute(q0)}
            q1 = select(LineaDiario.cuenta, col, s3.cent(LineaDiario.debe_mn), s3.cent(LineaDiario.haber_mn)).where(
                fu.filtro_lineas(desde, hasta)).group_by(LineaDiario.cuenta, col)
            for c, d_, de, ha in db.execute(q1):
                s = si.pop((c, d_), CERO)
                filas.append({"cuenta": c, dim: d_, "si": s, "debe": s3.dec(de), "haber": s3.dec(ha), "sf": s + s3.dec(de) - s3.dec(ha)})
            for (c, d_), s in si.items():
                filas.append({"cuenta": c, dim: d_, "si": s, "debe": CERO, "haber": CERO, "sf": s})
            inf["avisos"].append("Saldos por dimensión desde el diario (los saldos iniciales importados sin dimensión no se incluyen).")
        else:
            hojas = s3.saldos_hoja(db, fu, desde, hasta)
            plan = s3.plan_de(db, empresa_id)
            for c, x in sorted(hojas.items()):
                si, de, ha = s3.dec(x.si), s3.dec(x.debe), s3.dec(x.haber)
                filas.append({"cuenta": c, "descripcion": plan[c].descripcion if c in plan else None, "si": si, "debe": de, "haber": ha,
                              "sf": si + de - ha})
            inf["avisos"] += fu.advertencias
            inf["apertura"] = fu.apertura
        hs = hashlib.sha256(js([s3.version_datos(db, empresa_id), ej, desde, hasta, dim]).encode()).hexdigest()
    elif f.contenido == "DIARIO":
        fu = s3.fuentes(db, empresa_id, ej)
        movs = [_mov_linea(x) for x in db.scalars(select(LineaDiario).where(fu.filtro_lineas(desde, hasta)).order_by(LineaDiario.id))]
        hs = hashlib.sha256(js([s3.version_datos(db, empresa_id), ej, desde, hasta, "D"]).encode()).hexdigest()
    elif f.contenido == "PLAN":
        for x in db.scalars(select(CuentaContable).where(CuentaContable.empresa_id == empresa_id).order_by(CuentaContable.codigo)):
            filas.append({"cuenta": x.codigo, "descripcion": x.descripcion, "naturaleza": x.naturaleza,
                          "tipo_cuenta": "MOVIMIENTO" if x.admite_movimiento else "TITULO", "destino_debe": x.cuenta_destino_debe})
        hs = hashlib.sha256(js([(x["cuenta"], x["descripcion"], x["naturaleza"], x["tipo_cuenta"], x["destino_debe"]) for x in filas]).encode()).hexdigest()
    elif f.contenido == "CENTROS":
        for x in db.scalars(select(CentroCosto).where(CentroCosto.empresa_id == empresa_id).order_by(CentroCosto.codigo)):
            filas.append({"cuenta": x.codigo, "centro_costo": x.codigo, "descripcion": x.descripcion, "destino_debe": x.cuenta_destino})
        hs = hashlib.sha256(js([(x["cuenta"], x["descripcion"], x["destino_debe"]) for x in filas]).encode()).hexdigest()
    elif f.contenido == "ANEXO":
        from app.regularizacion import datos as d8
        pref = p.get("cuentas") or ["12", "42"]
        sal = d8.saldos(db, empresa_id, ej, hasta, pref, ("cuenta", "documento_tercero", "serie", "numero_documento", "moneda"))
        for (c, t, se, nu, mo), v in sal.items():
            if v["mn"]:
                filas.append({"cuenta": c, "documento_tercero": t, "documento": "-".join(x for x in (se, nu) if x) or None, "moneda": mo, "sf": v["mn"],
                              "saldo_me": v["me"] or None})
        fu = s3.fuentes(db, empresa_id, ej)
        if fu.apertura == "SALDOS_INICIALES":
            for c, t, v in db.execute(select(SaldoCuenta.cuenta, SaldoCuenta.documento_tercero,
                                             func.sum(SaldoCuenta.saldo_inicial_debe - SaldoCuenta.saldo_inicial_haber))
                                      .where(SaldoCuenta.lote_id.in_(fu.lotes_apertura)).group_by(SaldoCuenta.cuenta, SaldoCuenta.documento_tercero)):
                if any(c.startswith(x) for x in pref) and v:
                    filas.append({"cuenta": c, "documento_tercero": t, "documento": "(saldo inicial)", "sf": dec(v)})
        hs = hashlib.sha256(js([s3.version_datos(db, empresa_id), ej, hasta, pref, "ANX"]).encode()).hexdigest()
    else:
        raise ErrorComparador("Combinación de contenido y origen no soportada.")
    v = _nueva_version(db, f, usuario, hash=hs, formato="SISTEMA", opciones=js(p))
    if movs is not None:
        _guardar_movimientos(db, f, v, movs)
        td = sum((m["debe"] for m in movs), CERO)
        th = sum((m["haber"] for m in movs), CERO)
        inf.update(movimientos=len(movs), total_debe=str(td), total_haber=str(th), cuadra=td == th,
                   asientos=len({(m["subdiario"], m["asiento"], m["periodo"]) for m in movs if m["asiento"]}),
                   documentos=len({(m["ruc"], m["td"], m["serie"], m["numero"]) for m in movs if m["numero"]}),
                   terceros=len({m["ruc"] for m in movs if m["ruc"]}))
        v.registros = len(movs)
    else:
        if f.contenido == "BALANCE" and f.origen != "AJUSTADO":
            for x in filas:
                x.setdefault("original", {"sistema": "fase 3", "ejercicio": ej, "rango": [desde, hasta]})
        _guardar_saldos(db, v, filas)
        v.registros = len(filas)
        if f.contenido == "BALANCE":
            td = sum((dec(x["debe"]) for x in filas), CERO)
            th = sum((dec(x["haber"]) for x in filas), CERO)
            tsf = sum((dec(x["sf"]) for x in filas), CERO)
            inf.update(cuentas=len(filas), total_debe=str(td), total_haber=str(th), suma_saldos=str(tsf), modo_movimientos="PERIODO",
                       alcance="COMPLETO" if td == th and tsf == 0 else "PARCIAL", duplicadas=[], agregados=[])
    v.normalizacion = js(inf)
    evento(db, empresa_id, usuario, "CARGAR_FUENTE_SISTEMA", "fuente", f.id, {"version": v.version, "origen": f.origen, "hash": hs}, r)
    return v


def _mov_linea(x: LineaDiario) -> dict:
    return {"id": f"L{x.id}", "linea_id": x.id, "cuenta": x.cuenta, "fecha": x.fecha_contable.isoformat() if x.fecha_contable else None,
            "periodo": x.periodo, "ejercicio": x.ejercicio, "subdiario": x.subdiario, "asiento": x.numero_asiento, "td": x.tipo_documento,
            "serie": x.serie, "numero": x.numero_documento, "ruc": x.documento_tercero, "razon_social": x.razon_social, "moneda": x.moneda or "PEN",
            "debe": x.debe_mn, "haber": x.haber_mn, "debe_me": x.debe_me, "haber_me": x.haber_me, "glosa": x.glosa,
            "referencia": x.documento_referencia, "centro_costo": x.centro_costo, "proyecto": x.proyecto, "maquinaria": x.activo_maquinaria,
            "fila": x.fila_origen, "lote_id": x.lote_id}


def version_actual(db, f: FuenteComparacion) -> VersionFuente | None:
    return db.scalar(select(VersionFuente).where(VersionFuente.source_id == f.id, VersionFuente.version == f.version_actual))


def saldos_version(db, v: VersionFuente) -> list[SaldoFuente]:
    return list(db.scalars(select(SaldoFuente).where(SaldoFuente.version_id == v.id).order_by(SaldoFuente.id)))
