"""Simulador de impacto contable: escenarios, balance de comprobación ajustado, estados financieros e indicadores.

La base es el balance original de la fase 3 (`analisis.saldos`); los ajustes se aplican EN MEMORIA y nunca se escriben en los
registros originales. Una propuesta se incorpora una sola vez por escenario (restricción única) y nunca se incorporan
propuestas rechazadas o anuladas; el escenario «aprobados» solo admite propuestas aprobadas, exportadas o contabilizadas.
Los saldos proyectados no son estados financieros definitivos ni saldos contabilizados."""
import hashlib
import threading
import time
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select

from app.analisis import saldos as s3
from app.models import AsientoAjuste, Escenario, EscenarioAsiento, LineaAjuste, LineaDiario, ResultadoSimulacion
from app.regularizacion.base import C2, CERO, ErrorRegularizacion, Plan, evento, exigir, js, lj, parametro

APROBADOS = ("APROBADO", "EXPORTADO", "CONTABILIZADO", "REVERTIDO")
EXCLUIDOS = ("RECHAZADO", "ANULADO")
AVISO = ("Simulación: los saldos proyectados incorporan propuestas de regularización que no están contabilizadas en el ERP. No constituyen "
         "estados financieros definitivos.")

CLASIF_DEFECTO = [  # prefijo → rubro (configurable con la regla CLASIFICACION)
    ("19", "ACTIVO_CORRIENTE"), ("29", "ACTIVO_CORRIENTE"), ("39", "ACTIVO_NO_CORRIENTE"),
    ("10", "ACTIVO_CORRIENTE"), ("11", "ACTIVO_CORRIENTE"), ("12", "ACTIVO_CORRIENTE"), ("13", "ACTIVO_CORRIENTE"), ("14", "ACTIVO_CORRIENTE"),
    ("16", "ACTIVO_CORRIENTE"), ("17", "ACTIVO_CORRIENTE"), ("18", "ACTIVO_CORRIENTE"), ("2", "ACTIVO_CORRIENTE"), ("3", "ACTIVO_NO_CORRIENTE"),
    ("45", "PASIVO_NO_CORRIENTE"), ("49", "PASIVO_NO_CORRIENTE"), ("4", "PASIVO_CORRIENTE"), ("5", "PATRIMONIO"),
    ("79", "ANALITICA"), ("70", "INGRESOS"), ("71", "INGRESOS"), ("72", "INGRESOS"), ("73", "INGRESOS"), ("74", "INGRESOS"), ("75", "INGRESOS"),
    ("76", "INGRESOS"), ("77", "INGRESOS"), ("78", "GASTOS"), ("69", "COSTO_VENTAS"), ("6", "GASTOS"), ("8", "INTERMEDIARIO"), ("9", "ANALITICA"),
    ("0", "ORDEN"),
]

_CACHE: dict = {}
_LOCK = threading.Lock()


def clasificacion(db, empresa_id) -> list[tuple[str, str]]:
    conf = parametro(db, empresa_id, "CLASIFICACION", defecto={})
    extra = sorted(conf.items(), key=lambda x: -len(x[0])) if conf else []
    return extra + sorted(CLASIF_DEFECTO, key=lambda x: -len(x[0])), bool(conf)


def rubro_de(cuenta, clas) -> str:
    return next((r for p, r in clas if cuenta.startswith(p)), "ORDEN")


def _base(db, empresa_id, ejercicio, desde, hasta):
    version = s3.version_datos(db, empresa_id)
    k = (empresa_id, ejercicio, desde, hasta, version)
    with _LOCK:
        if k in _CACHE:
            return _CACHE[k]
    f = s3.fuentes(db, empresa_id, ejercicio)
    hojas = s3.saldos_hoja(db, f, desde, hasta)
    plan = s3.plan_de(db, empresa_id)
    nodos = s3.construir_arbol(hojas, plan)
    control = s3.control_cuadre(db, f, desde, hasta, nodos)
    res = {"version": version, "hojas": {c: (h.si, h.debe, h.haber) for c, h in hojas.items()}, "advertencias": list(f.advertencias),
           "apertura": f.apertura, "control": control, "periodos": sorted(f.por_periodo)}
    faltan = [p for p in range(desde, min(hasta, 12) + 1) if p not in f.por_periodo]
    if faltan:
        res["advertencias"].append(f"Periodos sin información importada: {', '.join(f'{p:02d}' for p in faltan)}.")
    with _LOCK:
        if len(_CACHE) > 32:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[k] = res
    return res


def asientos_de(db, esc: Escenario) -> list[AsientoAjuste]:
    base = select(AsientoAjuste).where(AsientoAjuste.empresa_id == esc.empresa_id, AsientoAjuste.ejercicio == esc.ejercicio,
                                       AsientoAjuste.periodo >= esc.desde, AsientoAjuste.periodo <= max(esc.hasta, esc.hasta if esc.hasta < 13 else 13),
                                       AsientoAjuste.estado.notin_(EXCLUIDOS))
    if esc.tipo == "ORIGINAL":
        return []
    if esc.tipo == "APROBADOS":
        return list(db.scalars(base.where(AsientoAjuste.estado.in_(APROBADOS))))
    if esc.tipo in ("CIERRE_MENSUAL", "CIERRE_ANUAL"):
        q = base.where(AsientoAjuste.vigente.is_(True))
        if esc.tipo == "CIERRE_MENSUAL":
            q = q.where(AsientoAjuste.periodo == esc.hasta)
        excluidos = set(db.scalars(select(EscenarioAsiento.entry_id).where(EscenarioAsiento.scenario_id == esc.id, EscenarioAsiento.activo.is_(False))))
        return [e for e in db.scalars(q) if e.id not in excluidos]
    ids = select(EscenarioAsiento.entry_id).where(EscenarioAsiento.scenario_id == esc.id, EscenarioAsiento.activo.is_(True))
    return list(db.scalars(select(AsientoAjuste).where(AsientoAjuste.id.in_(ids), AsientoAjuste.estado.notin_(EXCLUIDOS))))


def simular(db, empresa_id, ejercicio, desde, hasta, asientos: list[AsientoAjuste], vista="NATURALEZA") -> dict:
    t0 = time.perf_counter()
    b = _base(db, empresa_id, ejercicio, desde, hasta)
    plan = Plan(db, empresa_id)
    vistos, incluidos = set(), []
    for e in asientos:          # nunca dos veces el mismo ajuste
        if e.id in vistos or e.estado in EXCLUIDOS:
            continue
        vistos.add(e.id)
        incluidos.append(e)
    ids = [e.id for e in incluidos]
    aj = defaultdict(lambda: [CERO, CERO, set()])
    lineas_por = defaultdict(list)
    if ids:
        cod = {e.id: e.codigo for e in incluidos}
        for i in range(0, len(ids), 900):
            for x in db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id.in_(ids[i:i + 900]))):
                a = aj[x.cuenta]
                a[0] += x.debe_mn
                a[1] += x.haber_mn
                a[2].add(cod[x.entry_id])
                lineas_por[x.entry_id].append(x)
    filas = []
    cuentas = sorted(set(b["hojas"]) | set(aj))
    tot = defaultdict(lambda: CERO)
    for c in cuentas:
        si, d, h = b["hojas"].get(c, (0, 0, 0))
        si, d, h = s3.dec(si), s3.dec(d), s3.dec(h)
        sf = si + d - h
        ad, ah, refs = aj.get(c, (CERO, CERO, set()))
        sp = sf + ad - ah
        f = {"cuenta": c, "descripcion": plan.descripcion(c), "saldo_inicial": si, "debe": d, "haber": h,
             "deudor_original": sf if sf > 0 else CERO, "acreedor_original": -sf if sf < 0 else CERO, "ajuste_debe": ad, "ajuste_haber": ah,
             "deudor_proyectado": sp if sp > 0 else CERO, "acreedor_proyectado": -sp if sp < 0 else CERO, "variacion": sp - sf,
             "referencias": sorted(refs)}
        filas.append(f)
        for k in ("saldo_inicial", "debe", "haber", "deudor_original", "acreedor_original", "ajuste_debe", "ajuste_haber", "deudor_proyectado",
                  "acreedor_proyectado"):
            tot[k] += f[k]
    clas, configurada = clasificacion(db, empresa_id)
    eeff_o, eeff_p = _eeff(filas, clas, "original"), _eeff(filas, clas, "proyectado")
    adv = list(b["advertencias"])
    if not configurada:
        adv.append("Clasificación financiera por defecto (PCGE): configure la clasificación de la empresa para estados financieros definitivos "
                   "(p. ej. porción corriente de la cuenta 45).")
    if not b["control"]["conciliado"]:
        adv.append("El balance base no concilia con las líneas originales: los estados simulados pueden estar incompletos.")
    if b["apertura"] == "NINGUNA":
        adv.append("Sin saldos iniciales: el estado de situación financiera simulado es incompleto.")
    if eeff_p["intermediario"]:
        adv.append("Hay saldos en la clase 8 (saldos intermediarios): se excluyen para no duplicar el resultado.")
    for nombre, e_ in (("original", eeff_o), ("proyectado", eeff_p)):
        if abs(e_["cuadre"]) > Decimal("0.05"):
            adv.append(f"El estado de situación {nombre} no cuadra (diferencia {e_['cuadre']:,.2f}): la información disponible no permite "
                       "construir un estado financiero completo.")
    integridad = {"debe_original": tot["debe"], "haber_original": tot["haber"], "ajuste_debe": tot["ajuste_debe"], "ajuste_haber": tot["ajuste_haber"],
                  "ajustes_cuadran": tot["ajuste_debe"] == tot["ajuste_haber"],
                  "saldos_proyectados_cuadran": (tot["deudor_proyectado"] - tot["acreedor_proyectado"]) == (tot["deudor_original"] - tot["acreedor_original"])}
    res = {"aviso": AVISO, "ejercicio": ejercicio, "desde": desde, "hasta": hasta, "version_datos": b["version"], "asientos": {e.id: e.version for e in incluidos},
           "codigos": [e.codigo for e in incluidos], "filas": filas, "totales": dict(tot), "integridad": integridad,
           "estados": {"original": eeff_o, "proyectado": eeff_p, "variacion": _dif(eeff_o, eeff_p)},
           "indicadores": {"original": _ratios(eeff_o), "proyectado": _ratios(eeff_p)},
           "efecto_individual": [efecto_individual(e, lineas_por[e.id], clas) for e in incluidos],
           "advertencias": adv, "duracion_ms": int((time.perf_counter() - t0) * 1000)}
    if vista != "NATURALEZA":
        res["vista"] = vista_dimension(db, empresa_id, ejercicio, desde, hasta, vista, ids)
    return res


def _eeff(filas, clas, cual) -> dict:
    r = defaultdict(lambda: CERO)
    det = defaultdict(lambda: CERO)
    for f in filas:
        s = (f["deudor_original"] - f["acreedor_original"]) if cual == "original" else (f["deudor_proyectado"] - f["acreedor_proyectado"])
        if not s:
            continue
        rb = rubro_de(f["cuenta"], clas)
        r[rb] += s
        if rb in ("INGRESOS", "GASTOS", "COSTO_VENTAS"):
            det[f["cuenta"][:2]] += s
    ingresos = -r["INGRESOS"]
    costo = r["COSTO_VENTAS"]
    gastos = r["GASTOS"]
    resultado = ingresos - costo - gastos
    ac, anc = r["ACTIVO_CORRIENTE"], r["ACTIVO_NO_CORRIENTE"]
    pc, pnc = -r["PASIVO_CORRIENTE"], -r["PASIVO_NO_CORRIENTE"]
    pat = -r["PATRIMONIO"]
    return {"activo_corriente": ac, "activo_no_corriente": anc, "activo": ac + anc, "pasivo_corriente": pc, "pasivo_no_corriente": pnc,
            "pasivo": pc + pnc, "patrimonio": pat, "resultado_ejercicio": resultado, "patrimonio_total": pat + resultado,
            "ingresos": ingresos, "costo_ventas": costo, "gastos": gastos, "utilidad_bruta": ingresos - costo,
            "resultados_por_cuenta": {k: (-v if k.startswith("7") else v) for k, v in sorted(det.items())},
            "intermediario": r["INTERMEDIARIO"], "analitica": r["ANALITICA"],
            "cuadre": (ac + anc) - (pc + pnc + pat + resultado)}


def _dif(a, b) -> dict:
    return {k: (b[k] - a[k]) for k in a if isinstance(a[k], Decimal)}


def _div(a, b):
    return (a / b).quantize(Decimal("0.0001")) if b else None


def _ratios(e) -> dict:
    return {"capital_trabajo": e["activo_corriente"] - e["pasivo_corriente"], "liquidez_corriente": _div(e["activo_corriente"], e["pasivo_corriente"]),
            "endeudamiento": _div(e["pasivo"], e["activo"]), "endeudamiento_patrimonial": _div(e["pasivo"], e["patrimonio_total"]),
            "margen_neto": _div(e["resultado_ejercicio"], e["ingresos"]), "rentabilidad_activo": _div(e["resultado_ejercicio"], e["activo"]),
            "rentabilidad_patrimonio": _div(e["resultado_ejercicio"], e["patrimonio_total"])}


def efecto_individual(e: AsientoAjuste, lineas, clas) -> dict:
    r = defaultdict(lambda: CERO)
    for x in lineas:
        r[rubro_de(x.cuenta, clas)] += x.debe_mn - x.haber_mn
    res = -r["INGRESOS"] - r["COSTO_VENTAS"] - r["GASTOS"]
    return {"id": e.id, "codigo": e.codigo, "estado": e.estado, "glosa": e.glosa, "movimiento": e.total_debe,
            "activo": r["ACTIVO_CORRIENTE"] + r["ACTIVO_NO_CORRIENTE"], "pasivo": -(r["PASIVO_CORRIENTE"] + r["PASIVO_NO_CORRIENTE"]),
            "patrimonio": -r["PATRIMONIO"], "resultado": res, "capital_trabajo": r["ACTIVO_CORRIENTE"] + r["PASIVO_CORRIENTE"]}


def vista_dimension(db, empresa_id, ejercicio, desde, hasta, vista, ids) -> list[dict]:
    """Balance por centro de costo, proyecto, moneda o función (clase 9): movimientos originales del rango + ajustes."""
    col = {"CENTRO_COSTO": "centro_costo", "PROYECTO": "proyecto", "MONEDA": "moneda", "FUNCION": "cuenta"}.get(vista)
    if not col:
        raise ErrorRegularizacion("Vista no válida: NATURALEZA, FUNCION, CENTRO_COSTO, PROYECTO o MONEDA.")
    f = s3.fuentes(db, empresa_id, ejercicio)
    cond = f.filtro_lineas(desde, hasta)
    q = select(getattr(LineaDiario, col), s3.cent(LineaDiario.debe_mn) - s3.cent(LineaDiario.haber_mn)).where(cond)
    if vista == "FUNCION":
        q = q.where(LineaDiario.cuenta.like("9%"))
    orig = {k or "(sin dato)": s3.dec(v) for k, v in db.execute(q.group_by(getattr(LineaDiario, col)))}
    aj = defaultdict(lambda: CERO)
    if ids:
        colm = {"centro_costo": LineaAjuste.centro_costo, "proyecto": LineaAjuste.proyecto, "cuenta": LineaAjuste.cuenta}.get(col)
        if col == "moneda":
            for m, d_, h_ in db.execute(select(AsientoAjuste.moneda, func.sum(LineaAjuste.debe_mn), func.sum(LineaAjuste.haber_mn))
                                        .join(AsientoAjuste, AsientoAjuste.id == LineaAjuste.entry_id).where(LineaAjuste.entry_id.in_(ids))
                                        .group_by(AsientoAjuste.moneda)):
                aj[m or "(sin dato)"] += Decimal(d_ or 0) - Decimal(h_ or 0)
        else:
            q2 = select(colm, func.sum(LineaAjuste.debe_mn), func.sum(LineaAjuste.haber_mn)).where(LineaAjuste.entry_id.in_(ids))
            if vista == "FUNCION":
                q2 = q2.where(LineaAjuste.cuenta.like("9%"))
            for k, d_, h_ in db.execute(q2.group_by(colm)):
                aj[k or "(sin dato)"] += Decimal(d_ or 0) - Decimal(h_ or 0)
    return [{"clave": k, "original": orig.get(k, CERO), "ajuste": aj.get(k, CERO).quantize(C2), "proyectado": (orig.get(k, CERO) + aj.get(k, CERO)).quantize(C2)}
            for k in sorted(set(orig) | set(aj))]


def mayor(db, empresa_id, ejercicio, desde, hasta, cuenta, ids) -> dict:
    f = s3.fuentes(db, empresa_id, ejercicio)
    q = select(LineaDiario.periodo, s3.cent(LineaDiario.debe_mn), s3.cent(LineaDiario.haber_mn), func.count()).where(
        f.filtro_lineas(desde, hasta), LineaDiario.cuenta == cuenta).group_by(LineaDiario.periodo).order_by(LineaDiario.periodo)
    orig = [{"periodo": p, "debe": s3.dec(d), "haber": s3.dec(h), "lineas": n} for p, d, h, n in db.execute(q)]
    ajs = []
    if ids:
        for x, e in db.execute(select(LineaAjuste, AsientoAjuste).join(AsientoAjuste, AsientoAjuste.id == LineaAjuste.entry_id)
                               .where(LineaAjuste.entry_id.in_(ids), LineaAjuste.cuenta == cuenta)):
            ajs.append({"propuesta": e.codigo, "estado": e.estado, "periodo": e.periodo, "glosa": x.glosa, "debe": x.debe_mn, "haber": x.haber_mn})
    return {"cuenta": cuenta, "original": orig, "ajustes": ajs}


def anexo(db, empresa_id, ejercicio, hasta, prefijo, ids) -> list[dict]:
    from app.regularizacion import datos
    sal = datos.saldos(db, empresa_id, ejercicio, hasta, [prefijo], ("cuenta", "documento_tercero"))
    aj = defaultdict(lambda: CERO)
    if ids:
        for c, t, d_, h_ in db.execute(select(LineaAjuste.cuenta, LineaAjuste.documento_tercero, func.sum(LineaAjuste.debe_mn), func.sum(LineaAjuste.haber_mn))
                                       .where(LineaAjuste.entry_id.in_(ids), LineaAjuste.cuenta.like(prefijo + "%"))
                                       .group_by(LineaAjuste.cuenta, LineaAjuste.documento_tercero)):
            aj[(c, t)] += Decimal(d_ or 0) - Decimal(h_ or 0)
    claves = set(sal) | set(aj)
    return [{"cuenta": k[0], "tercero": k[1], "original": sal.get(k, {}).get("mn", CERO), "ajuste": aj.get(k, CERO),
             "proyectado": sal.get(k, {}).get("mn", CERO) + aj.get(k, CERO)} for k in sorted(claves, key=lambda z: (z[0], z[1] or ""))]


# ------------------------------------------------------------------ escenarios persistidos
def crear_escenario(db, empresa_id, usuario, d: dict) -> Escenario:
    exigir(db, empresa_id, usuario, "simular")
    if d.get("tipo") not in ("ORIGINAL", "SELECCIONADOS", "APROBADOS", "CIERRE_MENSUAL", "CIERRE_ANUAL", "PERSONALIZADO"):
        raise ErrorRegularizacion("Tipo de escenario no válido.")
    hasta = int(d.get("hasta") or 12)
    e = Escenario(empresa_id=empresa_id, nombre=d.get("nombre") or d["tipo"].replace("_", " ").capitalize(), tipo=d["tipo"],
                  ejercicio=int(d["ejercicio"]), desde=int(d.get("desde") or 1), hasta=hasta, descripcion=d.get("descripcion"), usuario=usuario)
    db.add(e)
    db.flush()
    if d.get("asientos"):
        fijar(db, empresa_id, e.id, usuario, [int(x) for x in d["asientos"]], True)
    evento(db, empresa_id, usuario, "CREAR_ESCENARIO", "escenario", e.id, {"tipo": e.tipo, "nombre": e.nombre})
    return e


def cargar_escenario(db, empresa_id, sid) -> Escenario:
    e = db.get(Escenario, sid)
    if not e or e.empresa_id != empresa_id:
        raise LookupError("Escenario no encontrado")
    return e


def fijar(db, empresa_id, sid, usuario, entry_ids: list[int], activo: bool) -> Escenario:
    exigir(db, empresa_id, usuario, "simular")
    esc = cargar_escenario(db, empresa_id, sid)
    if esc.tipo == "ORIGINAL":
        raise ErrorRegularizacion("El escenario original no incorpora ajustes.")
    for i in entry_ids:
        a = db.get(AsientoAjuste, i)
        if not a or a.empresa_id != empresa_id:
            raise ErrorRegularizacion(f"Propuesta {i} no encontrada.")
        if activo and a.estado in EXCLUIDOS:
            raise ErrorRegularizacion(f"{a.codigo} está {a.estado.lower()}: no se incorpora a escenarios.")
        if activo and esc.tipo == "APROBADOS" and a.estado not in APROBADOS:
            raise ErrorRegularizacion(f"{a.codigo} no está aprobada: el escenario de aprobados no admite propuestas pendientes.")
        x = db.scalar(select(EscenarioAsiento).where(EscenarioAsiento.scenario_id == sid, EscenarioAsiento.entry_id == i))
        if x:
            x.activo = activo
        else:
            db.add(EscenarioAsiento(scenario_id=sid, entry_id=i, activo=activo, usuario=usuario))
    esc.version += 1
    db.flush()
    return esc


def ejecutar_escenario(db, empresa_id, sid, usuario, vista="NATURALEZA", guardar=True) -> dict:
    exigir(db, empresa_id, usuario, "simular")
    esc = cargar_escenario(db, empresa_id, sid)
    ents = asientos_de(db, esc)
    version = s3.version_datos(db, empresa_id)
    h = hashlib.sha256(js([version, esc.desde, esc.hasta, vista, sorted((e.id, e.version, e.lock_version) for e in ents)]).encode()).hexdigest()
    previo = db.scalar(select(ResultadoSimulacion).where(ResultadoSimulacion.scenario_id == sid, ResultadoSimulacion.huella == h))
    if previo:   # simulación incremental: mismos datos y mismos ajustes → se reutiliza
        r = lj(previo.resumen)
        r["reutilizado"] = True
        return r
    res = simular(db, empresa_id, esc.ejercicio, esc.desde, esc.hasta, ents, vista)
    res["escenario"] = {"id": esc.id, "nombre": esc.nombre, "tipo": esc.tipo, "version": esc.version}
    if guardar:
        db.add(ResultadoSimulacion(scenario_id=sid, version=esc.version, huella=h, asientos=js(res["asientos"]), resumen=js(res),
                                   advertencias=js(res["advertencias"]), duracion_ms=res["duracion_ms"], usuario=usuario))
        db.flush()
    res["reutilizado"] = False
    return lj(js(res))


def comparar(db, empresa_id, a_id, b_id, usuario) -> dict:
    a = ejecutar_escenario(db, empresa_id, a_id, usuario)
    b = ejecutar_escenario(db, empresa_id, b_id, usuario)
    fa = {f["cuenta"]: f for f in a["filas"]}
    fb = {f["cuenta"]: f for f in b["filas"]}
    dif = []
    for c in sorted(set(fa) | set(fb)):
        sa = Decimal(fa[c]["deudor_proyectado"]) - Decimal(fa[c]["acreedor_proyectado"]) if c in fa else CERO
        sb = Decimal(fb[c]["deudor_proyectado"]) - Decimal(fb[c]["acreedor_proyectado"]) if c in fb else CERO
        if sa != sb:
            dif.append({"cuenta": c, "escenario_a": sa, "escenario_b": sb, "diferencia": sb - sa})
    ea, eb = a["estados"]["proyectado"], b["estados"]["proyectado"]
    return {"a": a["escenario"], "b": b["escenario"], "cuentas": dif,
            "estados": {k: {"a": ea[k], "b": eb[k], "diferencia": str(Decimal(str(eb[k])) - Decimal(str(ea[k])))} for k in ea if not isinstance(ea[k], dict)},
            "solo_en_a": sorted(set(a["codigos"]) - set(b["codigos"])), "solo_en_b": sorted(set(b["codigos"]) - set(a["codigos"])), "aviso": AVISO}
