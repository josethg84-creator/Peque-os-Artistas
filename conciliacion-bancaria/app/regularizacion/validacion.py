"""Motor de validación de asientos de regularización.

Cada control devuelve OK o FALLA con severidad BLOQUEANTE (impide revisar/aprobar), ADVERTENCIA o INFORMATIVA. Las
diferencias nunca se corrigen con cuentas puente: un asiento descuadrado queda bloqueado hasta que el usuario lo corrija."""
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from app.analisis import destino as d3, pcge
from app.models import AsientoAjuste, EvidenciaAjuste, LineaAjuste, Moneda, PlantillaAjuste
from app.regularizacion.base import C2, CERO, PERMISOS, Plan, dec, lj, periodo_cerrado, rol

CONTROLES = [
    ("V01", "Igualdad entre debe y haber en moneda funcional", "BLOQUEANTE"),
    ("V02", "Existencia de las cuentas en el plan de la empresa", "BLOQUEANTE"),
    ("V03", "Vigencia de las cuentas", "BLOQUEANTE"),
    ("V04", "Cuentas autorizadas para movimientos", "BLOQUEANTE"),
    ("V05", "Periodo contable habilitado", "BLOQUEANTE"),
    ("V06", "Fecha contable válida para el periodo", "BLOQUEANTE"),
    ("V07", "Moneda válida", "BLOQUEANTE"),
    ("V08", "Tipo de cambio aplicable con fuente verificable", "BLOQUEANTE"),
    ("V09", "Documentación obligatoria", "BLOQUEANTE"),
    ("V10", "Tercero obligatorio en cuentas de cartera", "BLOQUEANTE"),
    ("V11", "Centro de costo obligatorio", "BLOQUEANTE"),
    ("V12", "Proyecto obligatorio", "BLOQUEANTE"),
    ("V13", "Reglas de origen y destino", "ADVERTENCIA"),
    ("V14", "Duplicidad potencial del ajuste", "BLOQUEANTE"),
    ("V15", "Disponibilidad de evidencia", "BLOQUEANTE"),
    ("V16", "Permisos del usuario", "BLOQUEANTE"),
    ("V17", "Líneas con importe y un solo lado", "BLOQUEANTE"),
    ("V18", "Consistencia en moneda extranjera", "ADVERTENCIA"),
]
NOMBRE = {c: (n, s) for c, n, s in CONTROLES}
NO_VIGENTES = ("RECHAZADO", "ANULADO", "REVERTIDO")


@dataclass
class R:
    codigo: str
    ok: bool
    mensaje: str
    severidad: str | None = None
    linea: int | None = None

    def d(self):
        n, s = NOMBRE[self.codigo]
        return {"codigo": self.codigo, "control": n, "severidad": self.severidad or s, "resultado": "OK" if self.ok else "FALLA",
                "mensaje": self.mensaje, "linea": self.linea}


def _dims_obligatorias(db, empresa_id) -> dict:
    from app.regularizacion.base import parametro
    return parametro(db, empresa_id, "DIMENSIONES", defecto={})


def validar(db, e: AsientoAjuste, lineas: list[LineaAjuste], usuario: str, plan: Plan | None = None) -> list[dict]:
    plan = plan or Plan(db, e.empresa_id)
    out: list[R] = []
    td = sum((x.debe_mn for x in lineas), CERO)
    th = sum((x.haber_mn for x in lineas), CERO)
    out.append(R("V01", td == th and td > 0, f"Debe {td:,.2f} · Haber {th:,.2f}" + ("" if td == th else f" · diferencia {td - th:,.2f}")))
    # V17 líneas
    malas = [x.numero_linea for x in lineas if (x.debe_mn > 0) == (x.haber_mn > 0)]
    out.append(R("V17", not malas and len(lineas) >= 2, "Todas las líneas tienen importe en un solo lado." if not malas and len(lineas) >= 2
                 else ("El asiento requiere al menos dos líneas." if len(lineas) < 2 else f"Líneas sin importe o con debe y haber: {malas}.")))
    # V02–V04 cuentas
    inex = [x.cuenta for x in lineas if not plan.existe(x.cuenta)]
    out.append(R("V02", not inex, "Cuentas existentes en el plan." if not inex else f"Cuentas inexistentes: {', '.join(sorted(set(inex)))}."))
    inact = [x.cuenta for x in lineas if x.cuenta in plan.cuentas and not plan.cuentas[x.cuenta].activa]
    out.append(R("V03", not inact, "Cuentas vigentes." if not inact else f"Cuentas inactivas: {', '.join(sorted(set(inact)))}."))
    tit = [x.cuenta for x in lineas if x.cuenta in plan.cuentas and not plan.cuentas[x.cuenta].admite_movimiento]
    pref_sin = [p for p in (_conf(db, e.empresa_id).prefijos_sin_movimiento or "").split(",") if p.strip()]
    tit += [x.cuenta for x in lineas if any(x.cuenta.startswith(p.strip()) for p in pref_sin)]
    out.append(R("V04", not tit, "Cuentas de movimiento." if not tit else f"Cuentas que no admiten movimientos: {', '.join(sorted(set(tit)))}."))
    # V05–V06 periodo y fecha
    cerrado = periodo_cerrado(db, e.empresa_id, e.ejercicio, e.periodo)
    if cerrado:
        out.append(R("V05", bool(e.excepcion_periodo and e.excepcion_autorizada_por),
                     f"Periodo {e.ejercicio}-{e.periodo:02d} cerrado" + (f": excepción autorizada por {e.excepcion_autorizada_por}."
                                                                         if e.excepcion_autorizada_por else
                                                                         ": requiere procedimiento excepcional autorizado.")))
    else:
        out.append(R("V05", 1 <= e.periodo <= 12 or e.periodo == 13, f"Periodo {e.ejercicio}-{e.periodo:02d} habilitado."))
    f_ok = e.fecha_contable.year == e.ejercicio and (e.periodo == 13 and e.fecha_contable.month == 12 or e.fecha_contable.month == e.periodo)
    out.append(R("V06", f_ok, f"Fecha {e.fecha_contable.isoformat()}" + ("" if f_ok else " fuera del periodo del asiento.")))
    # V07–V08 moneda y tipo de cambio
    monedas = {"PEN"} | set(db.scalars(select(Moneda.codigo)))
    out.append(R("V07", e.moneda in monedas, f"Moneda {e.moneda}" + ("" if e.moneda in monedas else " no registrada en el maestro de monedas.")))
    hay_me = any(x.debe_me > 0 or x.haber_me > 0 for x in lineas)
    if e.moneda != "PEN" or hay_me:
        ok = bool(e.tipo_cambio and e.tipo_cambio > 0 and e.fuente_tipo_cambio)
        out.append(R("V08", ok, f"TC {e.tipo_cambio} · {e.fuente_tipo_cambio}" if ok else
                     "Operación en moneda extranjera sin tipo de cambio con fuente y fecha verificables."))
        if ok and e.motor not in ("DIFERENCIA_CAMBIO",):
            tol = Decimal("0.05")
            desv = [x.numero_linea for x in lineas if (x.debe_me or x.haber_me) and
                    abs((x.debe_me - x.haber_me) * e.tipo_cambio - (x.debe_mn - x.haber_mn)) > tol * max(1, abs(x.debe_mn - x.haber_mn) / 100)]
            out.append(R("V18", not desv, "Importes en moneda nacional consistentes con el TC." if not desv else
                         f"Líneas cuyo importe en soles no corresponde al TC ({desv}): verifique la naturaleza de la operación."))
    else:
        out.append(R("V08", True, "Operación en moneda funcional."))
    # V09 documentación
    tpl = db.get(PlantillaAjuste, e.template_id) if e.template_id else None
    exige_doc = bool(e.documentacion_requerida or (tpl and tpl.documentacion_requerida))
    ev_usuario = db.scalar(select(EvidenciaAjuste.id).where(EvidenciaAjuste.entry_id == e.id, EvidenciaAjuste.origen == "USUARIO").limit(1))
    doc_ok = not exige_doc or bool(e.documento_sustento) or bool(ev_usuario)
    out.append(R("V09", doc_ok, "Documento sustentatorio registrado." if doc_ok and exige_doc else
                 ("No requiere documentación específica." if doc_ok else f"Falta documentación: {e.documentacion_requerida or tpl.documentacion_requerida}")))
    # V10 tercero
    sin_t = [x.numero_linea for x in lineas if pcge.perfil(x.cuenta).requiere_tercero and not x.documento_tercero]
    out.append(R("V10", not sin_t, "Terceros identificados." if not sin_t else f"Líneas de cartera sin tercero: {sin_t}."))
    # V11–V12 dimensiones
    dims = _dims_obligatorias(db, e.empresa_id)
    tdims = set(lj(tpl.dimensiones_obligatorias, [])) if tpl else set()
    sin_cc = [x.numero_linea for x in lineas if (x.cuenta in plan.cuentas and plan.cuentas[x.cuenta].requiere_centro_costo or
                                                 any(x.cuenta.startswith(p) for p in dims.get("centro_costo", [])) or
                                                 ("centro_costo" in tdims and x.cuenta[:1] in "69"))
              and not x.centro_costo]
    out.append(R("V11", not sin_cc, "Centros de costo completos." if not sin_cc else f"Líneas sin centro de costo obligatorio: {sin_cc}."))
    sin_p = [x.numero_linea for x in lineas if (any(x.cuenta.startswith(p) for p in dims.get("proyecto", [])) or
                                                ("proyecto" in tdims and x.cuenta[:1] in "2369")) and not x.proyecto]
    out.append(R("V12", not sin_p, "Proyectos completos." if not sin_p else f"Líneas sin proyecto obligatorio: {sin_p}."))
    # V13 origen y destino
    pol = d3.politica(db, e.empresa_id)
    c9 = sum((x.debe_mn - x.haber_mn for x in lineas if d3._empieza(x.cuenta, pol.destino)), CERO)
    c79 = sum((x.haber_mn - x.debe_mn for x in lineas if x.cuenta.startswith(pol.cargas)), CERO)
    orig = sum((x.debe_mn - x.haber_mn for x in lineas if x.cuenta.startswith("6") and d3._empieza(x.cuenta, pol.destinables)), CERO)
    msgs = []
    if c9 != c79:
        msgs.append(f"La clase 9 ({c9:,.2f}) no coincide con las cargas imputables {pol.cargas} ({c79:,.2f}).")
    if pol.usa_destino and pol.modo == "MISMO_ASIENTO" and orig and not c9 and e.tipo != "RECLASIFICACION":
        msgs.append(f"El gasto destinable ({orig:,.2f}) no tiene destino en el mismo asiento: evalúe la distribución según la política.")
    out.append(R("V13", not msgs, "Origen y destino consistentes (la clase 9 no se trata como gasto adicional)." if not msgs else " ".join(msgs),
                 severidad="BLOQUEANTE" if c9 != c79 else None))
    # V14 duplicidad
    dup = None
    if e.huella_hecho:
        dup = db.scalar(select(AsientoAjuste.codigo).where(AsientoAjuste.empresa_id == e.empresa_id, AsientoAjuste.huella_hecho == e.huella_hecho,
                                                           AsientoAjuste.id != e.id, AsientoAjuste.vigente.is_(True),
                                                           AsientoAjuste.estado.notin_(NO_VIGENTES), AsientoAjuste.id != (e.anterior_id or 0)).limit(1))
    if not dup:
        firma = firma_lineas(lineas)
        for o in db.scalars(select(AsientoAjuste).where(AsientoAjuste.empresa_id == e.empresa_id, AsientoAjuste.ejercicio == e.ejercicio,
                                                        AsientoAjuste.periodo == e.periodo, AsientoAjuste.id != e.id, AsientoAjuste.vigente.is_(True),
                                                        AsientoAjuste.estado.notin_(NO_VIGENTES), AsientoAjuste.total_debe == td,
                                                        AsientoAjuste.id != (e.anterior_id or 0))):
            ol = db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == o.id)).all()
            if firma_lineas(ol) == firma:
                dup = o.codigo
                break
    out.append(R("V14", not dup, "Sin propuestas duplicadas del mismo hecho." if not dup else f"Posible duplicidad con la propuesta {dup}."))
    # V15 evidencia
    hay_ev = db.scalar(select(EvidenciaAjuste.id).where(EvidenciaAjuste.entry_id == e.id).limit(1))
    out.append(R("V15", bool(hay_ev), "Evidencia disponible." if hay_ev else "La propuesta no tiene evidencia (sistema o documento adjunto)."))
    # V16 permisos
    r = rol(db, e.empresa_id, e.usuario)
    ok = r in PERMISOS["elaborar"] and (e.tipo != "PLANILLA" or r in PERMISOS["datos_personales"] or not _detalle_personal(lineas))
    out.append(R("V16", ok, f"Elaborado por {e.usuario} ({r})." if ok else f"El usuario {e.usuario} ({r or 'sin rol'}) no puede elaborar esta propuesta."))
    return [x.d() for x in out]


def _detalle_personal(lineas) -> bool:
    return any(x.documento_tercero and len(x.documento_tercero) == 8 for x in lineas)


def firma_lineas(lineas) -> tuple:
    return tuple(sorted((x.cuenta, str(dec(x.debe_mn)), str(dec(x.haber_mn)), x.documento_tercero or "", x.centro_costo or "") for x in lineas))


def _conf(db, empresa_id):
    from app.models import ConfiguracionContable
    return db.scalar(select(ConfiguracionContable).where(ConfiguracionContable.empresa_id == empresa_id)) or ConfiguracionContable()


def bloqueantes(resultados: list[dict], ignorar=()) -> list[dict]:
    return [r for r in resultados if r["resultado"] == "FALLA" and r["severidad"] == "BLOQUEANTE" and r["codigo"] not in ignorar]


def validar_lineas_libres(db, empresa_id, cab: dict, lineas: list[dict]) -> dict:
    """Validación en tiempo real del editor (sin guardar): cuadre, cuentas, tercero y dimensiones."""
    plan = Plan(db, empresa_id)
    td = sum((dec(x.get("debe")) for x in lineas), CERO)
    th = sum((dec(x.get("haber")) for x in lineas), CERO)
    err = []
    for i, x in enumerate(lineas, 1):
        c = (x.get("cuenta") or "").strip()
        if not c:
            continue
        if not plan.existe(c):
            err.append({"linea": i, "mensaje": f"La cuenta {c} no existe en el plan."})
        elif c in plan.cuentas and not plan.cuentas[c].admite_movimiento:
            err.append({"linea": i, "mensaje": f"La cuenta {c} no admite movimientos."})
        if dec(x.get("debe")) > 0 and dec(x.get("haber")) > 0:
            err.append({"linea": i, "mensaje": "Debe y haber en la misma línea."})
        if pcge.perfil(c).requiere_tercero and not x.get("tercero"):
            err.append({"linea": i, "mensaje": "La cuenta de cartera requiere tercero."})
        if c in plan.cuentas and plan.cuentas[c].requiere_centro_costo and not x.get("centro_costo"):
            err.append({"linea": i, "mensaje": "La cuenta requiere centro de costo."})
    cerrado = cab.get("ejercicio") and cab.get("periodo") and periodo_cerrado(db, empresa_id, int(cab["ejercicio"]), int(cab["periodo"]))
    return {"debe": str(td.quantize(C2)), "haber": str(th.quantize(C2)), "diferencia": str((td - th).quantize(C2)), "cuadra": td == th and td > 0,
            "errores": err, "periodo_cerrado": bool(cerrado)}
