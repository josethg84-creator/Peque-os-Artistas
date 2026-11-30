"""Despacho por tipo de comparación y análisis especializados: saldos iniciales, planes de cuentas, anexos, centros de costo,
servicios en proceso, origen y destino, antes/después de regularizaciones (fase 8), periodos y ejercicios."""
from collections import Counter, defaultdict
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import insert, select

from app.analisis import destino as d3
from app.comparador import analisis as an, clasificar as cl, fuentes as fu, homologacion as hm, motor as mo, movimientos as mv
from app.comparador.base import CERO, js, lj
from app.models import ResultadoDocumento, ResultadoMovimiento, VersionFuente


def _versiones(db, run) -> dict:
    return {k: db.get(VersionFuente, vid) for k, vid in lj(run.versiones).items()}


def _lados(vs: dict, contenido: str) -> list[tuple[str, VersionFuente]]:
    return sorted(((k.split(":")[0], v) for k, v in vs.items() if k.endswith(f":{contenido}")), key=lambda x: x[0])


def _pares(vs, contenido):
    ls = _lados(vs, contenido)
    if len(ls) < 2:
        return []
    base = ls[0]
    return [(base[1], v, f"{base[0]}-{lado}") for lado, v in ls[1:]]


def _guardar_movs(db, run_id, res):
    lote = []
    for x in res["coincidencias"]:
        lote.append({"run_id": run_id, "tipo": x["tipo"], "criterio": x["criterio"][:120], "confianza": x["confianza"], "categoria": (x["categoria"] or "")[:120],
                     "documento": (x["documento"] or None) and x["documento"][:80], "tercero": x["tercero"], "lineas_a": js(x["lineas_a"]),
                     "lineas_b": js(x["lineas_b"]), "importe_a": x["importe_a"], "importe_b": x["importe_b"], "diferencia": x["diferencia"],
                     "periodo_a": x["periodo_a"], "periodo_b": x["periodo_b"], "clasificacion": x["clasificacion"]})
        if len(lote) >= 3000:
            db.execute(insert(ResultadoMovimiento), lote)
            lote = []
    if lote:
        db.execute(insert(ResultadoMovimiento), lote)
    guardar_docs(db, run_id, res["documentos"])


def guardar_docs(db, run_id, docs):
    lote = []
    for d in docs:
        lote.append({"run_id": run_id, "ambito": d["ambito"], "categoria": (d.get("categoria") or "")[:120] or None, "tercero": d.get("tercero"),
                     "documento": (d.get("documento") or None) and d["documento"][:80], "clave": (d.get("clave") or "")[:160] or None,
                     "importe_a": d["importe_a"], "importe_b": d["importe_b"], "diferencia": d["diferencia"], "estado": d["estado"],
                     "detalle": js(d.get("detalle")) if d.get("detalle") else None})
        if len(lote) >= 3000:
            db.execute(insert(ResultadoDocumento), lote)
            lote = []
    if lote:
        db.execute(insert(ResultadoDocumento), lote)


def ejecutar_tipo(db, p, run, paso) -> dict:
    vs = _versiones(db, run)
    op = lj(p.opciones)
    reglas = hm.reglas_vigentes(db, p.mapping_set_id, run.mapping_version, p.fecha_corte)
    identidad = bool(op.get("identidad", (not p.mapping_set_id) or (p.sistema_a and p.sistema_a == p.sistema_b)))
    est = {**mo.ESTRUCTURA, **(op.get("estructura") or {})}
    tol = cl.Tolerancias(db, p.empresa_id, p)
    paso(10, "Preparando fuentes y homologación")
    extra: dict = {"identidad_codigos": identidad, "reglas_aplicadas": len(reglas), "mapping_version": run.mapping_version}
    if p.tipo == "PARAMETRIZACIONES":
        from app.comparador import parametrizacion as pa
        extra.update(pa.comparar_proyecto(db, p, run, paso))
    elif p.tipo == "PLANES":
        extra.update(planes(db, p, run, vs, reglas, identidad))
    elif p.tipo == "ANEXOS":
        extra.update(anexos(db, p, run, vs, reglas, identidad, tol))
    elif p.tipo == "CENTROS_COSTO":
        extra.update(centros(db, p, run, vs, op))
    elif p.tipo == "SERVICIOS_PROCESO":
        extra.update(servicios(db, p, run, vs, op))
    elif p.tipo == "ORIGEN_DESTINO":
        extra.update(origen_destino(db, p, run, vs, op))
    elif p.tipo == "SALDOS_INICIALES":
        extra.update(saldos_iniciales(db, p, run, vs, reglas, identidad, tol, est, op, paso))
    elif p.tipo == "MOVIMIENTOS":
        extra.update(movimientos(db, p, run, vs, reglas, identidad, tol, est, op, paso))
    else:
        extra.update(balances(db, p, run, vs, reglas, identidad, tol, est, op, paso))
    run.resultados_extra = js(extra)
    return {"tipo": p.tipo}


# ------------------------------------------------------------------ balances (ERP, balances, periodos, ejercicios, ajustes, migración)
def balances(db, p, run, vs, reglas, identidad, tol, est, op, paso) -> dict:
    pares = _pares(vs, "BALANCE")
    out = {}
    temporal = {}
    dia = _lados(vs, "DIARIO")
    if len(dia) >= 2:      # con movimientos se puede explicar el corte y rastrear hasta el asiento
        paso(15, "Comparando movimientos")
        ma, mb = fu.movimientos(dia[0][1]), fu.movimientos(dia[1][1])
        cats = hm.Categorias(reglas, {m["cuenta"] for m in ma}, {m["cuenta"] for m in mb}, identidad)
        res = mv.comparar(ma, mb, lambda c: cats.de("A", c), lambda c: cats.de("B", c), {**op, "hasta": p.periodo})
        _guardar_movs(db, run.id, res)
        temporal = res["temporal"]
        out["movimientos"] = res["estadisticas"]
    r = _finalizar(db, p, run, pares, tol, reglas, identidad, est, paso, temporal=temporal, docs=out.get("movimientos"))
    if p.tipo in ("PERIODOS", "EJERCICIOS") and pares:
        va, vb, _ = pares[0]
        fa, _ = mo.agregar(fu.saldos_version(db, va))
        fb, _ = mo.agregar(fu.saldos_version(db, vb))
        medida = op.get("medida", "SALDO")
        out["horizontal"] = an.horizontal(fa, fb, medida, Decimal(str(op.get("tolerancia_variacion", "10"))), tol.materialidad)
        out["vertical"] = an.vertical(fa, fb, op.get("base_balance", "ACTIVOS_TOTALES"), op.get("base_resultados", "INGRESOS_NETOS"))
        fa_, fb_ = [lj(x.opciones) for x in (va, vb)]
        if fa_.get("desde") and fb_.get("desde"):
            out["advertencia_duracion"] = an.advertencia_duracion((int(fa_.get("ejercicio") or 0), int(fa_["desde"]), int(fa_["hasta"])),
                                                                  (int(fb_.get("ejercicio") or 0), int(fb_["desde"]), int(fb_["hasta"])))
        out["medida"] = medida
        if dia:
            out["estacionalidad"] = an.estacionalidad(fu.movimientos(dia[0][1]))
    if p.tipo == "AJUSTES":
        out["ajustes"] = ajustes(db, p, vs, r["filas"])
    if p.tipo == "MIGRACION" and p.migration_id:
        from app.comparador import migracion
        out["migracion"] = migracion.validar(db, p, run, vs, r["filas"], out.get("movimientos"))
    return out


def _finalizar(db, p, run, pares, tol, reglas, identidad, est, paso, temporal=None, docs=None, columna_b="sf", filas_override=None):
    todas, extras = [], {}
    for i, (va, vb, par) in enumerate(pares):
        paso(20 + int(50 * i / max(len(pares), 1)), f"Comparando {par}")
        filas, extra = mo.comparar_balances(db, p, va, vb, par, tol, reglas, identidad, est, columna_b, lj(p.filtros) or None) \
            if not filas_override else filas_override(va, vb, par)
        todas += filas
        extras[par] = extra
    if temporal:
        cl.temporales(todas, temporal)
    paso(75, "Guardando resultados")
    mo.guardar_resultados(db, run.id, todas)
    run.indicadores = js(mo.indicadores(todas, docs))
    run.validaciones = js([v for e in extras.values() for v in e.get("validaciones", [])])
    run.resumen = js({"pares": list(extras), "por_clasificacion": dict(Counter(r["clasificacion"] for r in todas)),
                      "por_elemento": {el: {"bruta": str(sum((abs(r["dif_sf"]) for r in todas if r["elemento"] == el), CERO)),
                                            "neta": str(sum((r["dif_sf"] for r in todas if r["elemento"] == el), CERO))}
                                       for el in sorted({r["elemento"] for r in todas})},
                      "ocho_columnas": {par: e.get("ocho_columnas") for par, e in extras.items()},
                      "resultado": {par: e.get("resultado") for par, e in extras.items()}, "alcance": {par: e.get("alcance") for par, e in extras.items()}})
    return {"filas": todas, "extras": extras}


# ------------------------------------------------------------------ movimientos
def movimientos(db, p, run, vs, reglas, identidad, tol, est, op, paso) -> dict:
    dia = _lados(vs, "DIARIO")
    ma, mb = fu.movimientos(dia[0][1]), fu.movimientos(dia[1][1])
    paso(20, f"Comparando {len(ma)} y {len(mb)} movimientos")
    cats = hm.Categorias(reglas, {m["cuenta"] for m in ma}, {m["cuenta"] for m in mb}, identidad)
    res = mv.comparar(ma, mb, lambda c: cats.de("A", c), lambda c: cats.de("B", c), {**op, "hasta": p.periodo})
    paso(60, "Guardando coincidencias")
    _guardar_movs(db, run.id, res)
    sa, sb = mv.saldos_desde_movimientos(ma), mv.saldos_desde_movimientos(mb)
    infa = {"alcance": "COMPLETO" if lj(dia[0][1].normalizacion).get("cuadra") else "PARCIAL"}
    infb = {"alcance": "COMPLETO" if lj(dia[1][1].normalizacion).get("cuadra") else "PARCIAL"}

    def ov(va, vb, par):
        fa, _ = _agg_mem(sa)
        fb, dup_b = _agg_mem(sb)
        return _comparar_mem(p, fa, fb, set(), par, tol, reglas, identidad, est, infa, infb)
    _finalizar(db, p, run, [(dia[0][1], dia[1][1], f"{dia[0][0]}-{dia[1][0]}")], tol, reglas, identidad, est, paso, temporal=res["temporal"],
               docs=res["estadisticas"], filas_override=ov)
    return {"movimientos": res["estadisticas"]}


def _agg_mem(filas):
    return mo.agregar(filas)


def _comparar_mem(p, fa, fb, dup_b, par, tol, reglas, identidad, est, infa, infb):
    """comparar_balances sobre filas en memoria (movimientos, saldos iniciales transformados)."""
    from app.comparador import motor

    class V:
        def __init__(self, inf):
            self.normalizacion = js(inf)
            self.opciones = None
    return motor.comparar_balances(None, p, V(infa), V(infb), par, tol, reglas, identidad, est, filas_a=_a_filas(fa), filas_b=_a_filas(fb))


def _a_filas(agg):
    return [SimpleNamespace(id=None, cuenta=c, descripcion=x.get("descripcion"), es_agregado=False, si=x["si"], debe=x["debe"], haber=x["haber"], sf=x["sf"],
                            saldo_me=x.get("me"), moneda=None, centro_costo=None, proyecto=None, documento_tercero=None,
                            inv_activo=x.get("inv_activo"), inv_pasivo=x.get("inv_pasivo"), res_perdida=x.get("res_perdida"),
                            res_ganancia=x.get("res_ganancia"), fun_perdida=x.get("fun_perdida"), fun_ganancia=x.get("fun_ganancia"))
            for c, x in agg.items()]


# ------------------------------------------------------------------ saldos iniciales: cierre anterior vs apertura
def saldos_iniciales(db, p, run, vs, reglas, identidad, tol, est, op, paso) -> dict:
    """A = balance al cierre del ejercicio anterior; B = balance del ejercicio actual (se compara su saldo inicial).
    Se consideran los asientos de cierre y la transferencia del resultado: las cuentas de resultados (6, 7, 8, 9) abren en cero y
    el resultado del ejercicio anterior se suma a la cuenta de resultados acumulados configurada. No todas las cuentas deben
    mantener el mismo saldo entre ejercicios."""
    pares = _pares(vs, "BALANCE")
    cuenta_res = op.get("cuenta_resultados")
    resultado_prefijos = op.get("cuentas_resultado", ["6", "7", "8", "9"])
    notas = []

    def ov(va, vb, par):
        fa, dup_a = mo.agregar(fu.saldos_version(db, va))
        fb, dup_b = mo.agregar(fu.saldos_version(db, vb))
        esperado = {}
        resultado = CERO
        for c, x in fa.items():
            if any(c.startswith(r) for r in resultado_prefijos):
                resultado -= x["sf"]
                continue
            esperado[c] = {**x, "si": x["sf"], "debe": CERO, "haber": CERO}
        if cuenta_res:
            e = esperado.setdefault(cuenta_res, {"si": CERO, "debe": CERO, "haber": CERO, "sf": CERO, "descripcion": "Resultados acumulados",
                                                 "me": None, "monedas": set(), "filas": [], "inv_activo": None, "inv_pasivo": None,
                                                 "res_perdida": None, "res_ganancia": None, "fun_perdida": None, "fun_ganancia": None})
            e["si"] -= resultado
            e["sf"] = e["si"]
            notas.append(f"Resultado del ejercicio anterior {resultado:,.2f} transferido a {cuenta_res}.")
        else:
            notas.append("No se configuró la cuenta de resultados acumulados: el resultado del ejercicio anterior no se traslada en el esperado.")
        for x in esperado.values():
            x["sf"] = x["si"]
        apertura = {c: {**x, "debe": CERO, "haber": CERO, "sf": x["si"]} for c, x in fb.items() if x["si"]}
        filas, extra = _comparar_mem(p, esperado, apertura, dup_b, par, tol, reglas, identidad, est, {"alcance": "COMPLETO"}, {"alcance": "COMPLETO"})
        for r in filas:     # saldos migrados parcialmente: mismo signo y menor importe
            if r["clasificacion"] == "PENDIENTE_INVESTIGACION" and r["sf_a"] and r["sf_b"] and (r["sf_a"] > 0) == (r["sf_b"] > 0) and abs(r["sf_b"]) < abs(r["sf_a"]):
                r["patron"], r["causa_sugerida"] = "MIGRADO_PARCIALMENTE", "El saldo de apertura es menor que el de cierre con el mismo signo (posible migración parcial)."
        return filas, extra
    _finalizar(db, p, run, pares, tol, reglas, identidad, est, paso, filas_override=ov)
    aux = auxiliares(db, p, vs)
    return {"notas": notas, "auxiliares": aux}


def auxiliares(db, p, vs) -> list[dict]:
    """Saldos contables (fuente B) vs registros auxiliares de la fase 5: activos fijos y obligaciones financieras."""
    from app.anexos.constructores import _costo_final, _d
    from app.models import RegistroAuxiliar
    bal = _lados(vs, "BALANCE")
    if not bal:
        return []
    fb, _ = mo.agregar(fu.saldos_version(db, bal[-1][1]))
    out = []
    regs = list(db.scalars(select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == p.empresa_id, RegistroAuxiliar.vigente.is_(True),
                                                          RegistroAuxiliar.tipo.in_(("ACTIVO_FIJO", "CONTRATO_FINANCIERO", "CUOTA_FINANCIERA")))))
    af = defaultdict(lambda: CERO)
    for r in regs:
        if r.tipo == "ACTIVO_FIJO" and r.cuenta:
            af[r.cuenta] += _costo_final(lj(r.datos))
    for c, v in af.items():
        cont = sum((x["si"] for k, x in fb.items() if k.startswith(c)), CERO)
        out.append({"tipo": "ACTIVOS_FIJOS", "cuenta": c, "auxiliar": v, "contable": cont, "diferencia": cont - v})
    contratos = {r.clave: r for r in regs if r.tipo == "CONTRATO_FINANCIERO"}
    for k, r in contratos.items():
        pend = sum(((_d(lj(x.datos).get("capital")) or CERO) for x in regs if x.tipo == "CUOTA_FINANCIERA" and str(lj(x.datos).get("contrato")) == k
                    and str(lj(x.datos).get("pagada") or "").upper() not in ("S", "SI", "1")), CERO)
        cont = -sum((x["si"] for c, x in fb.items() if r.cuenta and c.startswith(r.cuenta)), CERO)
        out.append({"tipo": "OBLIGACIONES_FINANCIERAS", "cuenta": r.cuenta, "contrato": k, "auxiliar": pend, "contable": cont, "diferencia": cont - pend})
    return out


# ------------------------------------------------------------------ planes de cuentas
def planes(db, p, run, vs, reglas, identidad) -> dict:
    ls = _lados(vs, "PLAN")
    (la, va), (lb, vb) = ls[0], ls[1]
    A = {}
    rep_b = Counter()
    for x in fu.saldos_version(db, va):
        A[x.cuenta] = x
    B = {}
    for x in fu.saldos_version(db, vb):
        rep_b[x.cuenta] += 1
        B[x.cuenta] = x
    cats = hm.Categorias(reglas, set(A), set(B), identidad)
    filas = []
    vistos_b = set()
    for c, x in sorted(A.items()):
        k = cats.de("A", c)
        bs = [b for b in B if cats.de("B", b) == k] if k else []
        vistos_b |= set(bs)
        difs = []
        for b in bs:
            y = B[b]
            for attr, nom in (("descripcion", "Descripción"), ("naturaleza", "Naturaleza"), ("tipo_cuenta", "Tipo de cuenta"), ("destino_debe", "Cuenta de destino")):
                va_, vb_ = getattr(x, attr), getattr(y, attr)
                if attr == "descripcion":
                    if (va_ or "").strip().upper() != (vb_ or "").strip().upper():
                        difs.append({"atributo": nom, "a": va_, "b": vb_, "cuenta_b": b})
                elif (va_ or None) != (vb_ or None):
                    difs.append({"atributo": nom, "a": va_, "b": vb_, "cuenta_b": b})
        estado = "SIN_EQUIVALENCIA" if not k else ("SOLO_A" if not bs else ("DIFERENCIA" if difs else "COINCIDE"))
        clas = {"SIN_EQUIVALENCIA": "DIFERENCIA_HOMOLOGACION", "SOLO_A": "DIFERENCIA_ALCANCE", "DIFERENCIA": "DIFERENCIA_PARAMETRIZACION" if any(
            d["atributo"] != "Descripción" for d in difs) else "DIFERENCIA_PRESENTACION", "COINCIDE": "SIN_DIFERENCIA"}[estado]
        if clas == "DIFERENCIA_PRESENTACION":
            clas = "DENTRO_TOLERANCIA"
        filas.append(_fila_plan(c, x.descripcion, [c], bs, estado, clas, difs, "CUENTA_DUPLICADA" if any(rep_b[b] > 1 for b in bs) else None,
                                f"{la}-{lb}"))
    for b, y in sorted(B.items()):
        if b in vistos_b:
            continue
        k = cats.de("B", b)
        filas.append(_fila_plan(b, y.descripcion, [], [b], "SOLO_B" if k else "SIN_EQUIVALENCIA", "DIFERENCIA_ALCANCE" if k else "DIFERENCIA_HOMOLOGACION",
                                [], "CUENTA_DUPLICADA" if rep_b[b] > 1 else None, f"{la}-{lb}"))
    mo.guardar_resultados(db, run.id, filas)
    run.indicadores = js(mo.indicadores(filas))
    run.resumen = js({"por_clasificacion": dict(Counter(r["clasificacion"] for r in filas)), "cuentas_a": len(A), "cuentas_b": len(B),
                      "duplicadas_b": sorted(k for k, n in rep_b.items() if n > 1)})
    run.validaciones = js([])
    return {"planes": {"cuentas_a": len(A), "cuentas_b": len(B), "nota": "Las diferencias de descripción se informan como presentación; las de "
                                                                          "naturaleza, tipo o destino como parametrización."}}


def _fila_plan(c, desc, ca, cb, estado, clas, difs, patron, par):
    z = CERO
    return {"par": par, "categoria": c, "elemento": c[:1], "cuentas_a": ca, "cuentas_b": cb, "descripcion": desc, "si_a": z, "si_b": z, "debe_a": z,
            "debe_b": z, "haber_a": z, "haber_b": z, "sf_a": z, "sf_b": z, "dif_si": z, "dif_debe": z, "dif_haber": z, "dif_sf": z, "var_pct": None,
            "estado": estado, "clasificacion": clas, "patron": patron, "causa_sugerida": "; ".join(f"{d['atributo']}: {d['a']} → {d['b']}" for d in difs) or None,
            "dentro_tolerancia": False, "material": False, "regla": None, "detalle": {"atributos": difs}}


# ------------------------------------------------------------------ anexos
def anexos(db, p, run, vs, reglas, identidad, tol) -> dict:
    ls = _lados(vs, "ANEXO")
    (la, va), (lb, vb) = ls[0], ls[1]
    A, B = fu.saldos_version(db, va), fu.saldos_version(db, vb)
    cats = hm.Categorias(reglas, {x.cuenta for x in A}, {x.cuenta for x in B}, identidad)
    comp = defaultdict(lambda: defaultdict(lambda: [CERO, CERO, None]))
    corte = p.fecha_corte
    aging = defaultdict(lambda: defaultdict(lambda: [CERO, CERO]))
    for lado, filas in (("A", A), ("B", B)):
        for x in filas:
            cat = cats.de(lado, x.cuenta) or f"{lado}:{x.cuenta}"
            k = (x.documento_tercero or "", fu.num_cotejo((x.documento or "").replace(" ", "")) or "")
            comp[cat][k][0 if lado == "A" else 1] += x.sf
            comp[cat][k][2] = x.descripcion
            if corte and x.fecha_vencimiento:
                dias = (corte - x.fecha_vencimiento).days
                tramo = "POR_VENCER" if dias <= 0 else "0-30" if dias <= 30 else "31-90" if dias <= 90 else "91-180" if dias <= 180 else "MAS_180"
                aging[cat][tramo][0 if lado == "A" else 1] += x.sf
    filas, docs = [], []
    for cat, ks in comp.items():
        ta = sum((v[0] for v in ks.values()), CERO)
        tb = sum((v[1] for v in ks.values()), CERO)
        distinta = [k for k, v in ks.items() if v[0] != v[1]]
        for k, v in ks.items():
            docs.append({"ambito": "ANEXOS", "categoria": cat, "tercero": k[0] or None, "documento": k[1] or None, "clave": f"{cat}|{k[0]}|{k[1]}",
                         "importe_a": v[0], "importe_b": v[1], "diferencia": v[1] - v[0],
                         "estado": "COINCIDE" if v[0] == v[1] else ("OMITIDO_EN_B" if not v[1] else "OMITIDO_EN_A" if not v[0] else "DIFERENCIA"),
                         "detalle": {"razon_social": v[2]}})
        r = {"par": f"{la}-{lb}", "categoria": cat[2:] if cat[:2] in ("A:", "B:") else cat, "elemento": cat.replace("A:", "").replace("B:", "")[:1],
             "cuentas_a": [cat], "cuentas_b": [cat], "descripcion": "Composición por tercero y documento", "si_a": CERO, "si_b": CERO, "debe_a": CERO,
             "debe_b": CERO, "haber_a": CERO, "haber_b": CERO, "sf_a": ta, "sf_b": tb, "dif_si": CERO, "dif_debe": CERO, "dif_haber": CERO,
             "dif_sf": tb - ta, "var_pct": None, "estado": "DIFERENCIA", "patron": None, "causa_sugerida": None, "dentro_tolerancia": False,
             "material": False, "regla": None, "detalle": {"documentos_con_diferencia": len(distinta), "antiguedad": {t: [str(a), str(b)] for t, (a, b) in aging[cat].items()}}}
        if ta == tb and distinta:
            r["clasificacion"], r["patron"] = "PENDIENTE_INVESTIGACION", "IGUAL_TOTAL_DISTINTA_COMPOSICION"
            r["causa_sugerida"] = (f"El total coincide ({ta:,.2f}) pero {len(distinta)} terceros/documentos difieren: la migración de auxiliares "
                                   "no se considera validada solo porque coinciden los totales.")
        else:
            cl.clasificar(r, tol)
        filas.append(r)
    mo.guardar_resultados(db, run.id, filas)
    guardar_docs(db, run.id, docs)
    st = {"comparados": len(docs), "comparables": sum(1 for d in docs if d["estado"] in ("COINCIDE", "DIFERENCIA")),
          "coinciden": sum(1 for d in docs if d["estado"] == "COINCIDE"), "omitidos": sum(1 for d in docs if d["estado"].startswith("OMITIDO"))}
    run.indicadores = js(mo.indicadores(filas, st))
    run.resumen = js({"por_clasificacion": dict(Counter(r["clasificacion"] for r in filas)), "documentos": st})
    run.validaciones = js([])
    return {"anexos": st}


# ------------------------------------------------------------------ centros de costo
GRUPOS_COSTO = {"PERSONAL": ["62"], "SERVICIOS_TERCEROS": ["63"], "TRIBUTOS": ["64"], "OTROS_GASTOS": ["65"], "FINANCIEROS": ["67"],
                "DEPRECIACION": ["681", "682"], "OTRAS_VALUACIONES": ["68"], "COMBUSTIBLES": ["6052", "6091", "6561"], "REPUESTOS_MANTENIMIENTO": ["6343", "6563"],
                "COSTO_VENTAS": ["69"], "DISTRIBUCION": ["9"]}


def _grupo(c, grupos):
    best = None
    for g, prefs in grupos.items():
        for p_ in prefs:
            if c.startswith(p_) and (best is None or len(p_) > best[1]):
                best = (g, len(p_))
    return best[0] if best else "OTROS"


def centros(db, p, run, vs, op) -> dict:
    grupos = op.get("grupos_costo") or GRUPOS_COSTO
    dims = hm.dimensiones_vigentes(db, p.mapping_set_id, run.mapping_version).get("CENTRO_COSTO", {})
    agg = defaultdict(lambda: [CERO, CERO])
    sin_cc = [CERO, CERO]
    bal = _lados(vs, "BALANCE") or []
    dia = _lados(vs, "DIARIO") or []
    fuentes_ = bal if len(bal) >= 2 else dia
    for i, (lado, v) in enumerate(fuentes_[:2]):
        filas = fu.saldos_version(db, v) if fuentes_ is bal else [SimpleNamespace(cuenta=m["cuenta"], centro_costo=m.get("centro_costo"),
                                                                                    sf=m["debe"] - m["haber"], es_agregado=False) for m in fu.movimientos(v)]
        for x in filas:
            if x.es_agregado or not x.cuenta[:1] in "69":
                continue
            cc = x.centro_costo
            if i == 0 and cc:
                cc = dims.get(cc, cc)
            if not cc:
                sin_cc[i] += x.sf
                continue
            agg[(cc, _grupo(x.cuenta, grupos))][i] += x.sf
    docs = [{"ambito": "CENTROS", "categoria": g, "tercero": None, "documento": cc, "clave": f"{cc}|{g}", "importe_a": a, "importe_b": b,
             "diferencia": b - a, "estado": "COINCIDE" if a == b else ("OMITIDO_EN_B" if not b else "OMITIDO_EN_A" if not a else "DIFERENCIA"),
             "detalle": {"centro_costo": cc, "grupo": g}} for (cc, g), (a, b) in sorted(agg.items())]
    guardar_docs(db, run.id, docs)
    cat = {}
    cs = _lados(vs, "CENTROS")
    if len(cs) >= 2:
        ca = {x.cuenta: x for x in fu.saldos_version(db, cs[0][1])}
        cb = {x.cuenta: x for x in fu.saldos_version(db, cs[1][1])}
        cat = {"solo_a": sorted(c for c in ca if dims.get(c, c) not in cb), "solo_b": sorted(c for c in cb if c not in {dims.get(x, x) for x in ca}),
               "destino_distinto": sorted(c for c in ca if dims.get(c, c) in cb and (ca[c].destino_debe or None) != (cb[dims.get(c, c)].destino_debe or None))}
    st = {"comparados": len(docs), "comparables": sum(1 for d in docs if d["estado"] in ("COINCIDE", "DIFERENCIA")),
          "coinciden": sum(1 for d in docs if d["estado"] == "COINCIDE"), "omitidos": sum(1 for d in docs if d["estado"].startswith("OMITIDO"))}
    run.indicadores = js({**mo.indicadores([], st), "sin_centro_costo": {"a": sin_cc[0], "b": sin_cc[1]}})
    run.resumen = js({"centros": st, "sin_centro_costo": [str(sin_cc[0]), str(sin_cc[1])], "catalogo": cat})
    run.validaciones = js([])
    return {"centros": {"estadisticas": st, "sin_asignacion": {"a": str(sin_cc[0]), "b": str(sin_cc[1])}, "catalogo": cat,
                        "nota": "Cada movimiento se cuenta una sola vez por centro de costo; los proyectos se analizan por separado para no duplicar costos."}}


# ------------------------------------------------------------------ servicios en proceso (23)
def servicios(db, p, run, vs, op) -> dict:
    cuentas = op.get("cuentas_servicio") or ["23"]
    dims = hm.dimensiones_vigentes(db, p.mapping_set_id, run.mapping_version).get("PROYECTO", {})
    bal = _lados(vs, "BALANCE")
    dia = _lados(vs, "DIARIO")
    agg = defaultdict(lambda: [CERO, CERO, set(), set()])
    if len(dia) >= 2:
        for i, (lado, v) in enumerate(dia[:2]):
            for m in fu.movimientos(v):
                if any(m["cuenta"].startswith(c) for c in cuentas):
                    pr = m.get("proyecto") or "(sin proyecto)"
                    pr = dims.get(pr, pr) if i == 0 else pr
                    agg[pr][i] += m["debe"] - m["haber"]
                    agg[pr][2 + i].add(m.get("periodo"))
    else:
        for i, (lado, v) in enumerate(bal[:2]):
            for x in fu.saldos_version(db, v):
                if not x.es_agregado and any(x.cuenta.startswith(c) for c in cuentas):
                    pr = x.proyecto or "(sin proyecto)"
                    pr = dims.get(pr, pr) if i == 0 else pr
                    agg[pr][i] += x.sf
    ta = sum((v[0] for v in agg.values()), CERO)
    tb = sum((v[1] for v in agg.values()), CERO)
    docs = []
    for pr, (a, b, pa, pb) in sorted(agg.items()):
        est = ("COINCIDE" if a == b and pa == pb else "DIFERENCIA_TEMPORAL" if a == b else "OMITIDO_EN_B" if not b else "OMITIDO_EN_A" if not a
               else "DUPLICADO_EN_B" if b == 2 * a else "DIFERENCIA")
        docs.append({"ambito": "PROYECTOS", "categoria": ",".join(cuentas), "tercero": None, "documento": pr, "clave": pr, "importe_a": a, "importe_b": b,
                     "diferencia": b - a, "estado": est, "detalle": {"periodos_a": sorted(x for x in pa if x), "periodos_b": sorted(x for x in pb if x)}})
    proyecto_incorrecto = ta == tb and any(d["diferencia"] for d in docs)
    from app.models import RegistroAuxiliar
    pendientes = []
    for r in db.scalars(select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == p.empresa_id, RegistroAuxiliar.tipo == "SERVICIO_PROCESO",
                                                       RegistroAuxiliar.vigente.is_(True))):
        d = lj(r.datos)
        if str(d.get("estado_operativo") or "").upper() == "CULMINADO" and agg.get(r.clave, [CERO, CERO])[1]:
            pendientes.append({"proyecto": r.clave, "estado_operativo": "CULMINADO", "estado_facturacion": d.get("estado_facturacion"),
                               "costo_en_23": str(agg[r.clave][1])})
    guardar_docs(db, run.id, docs)
    st = {"comparados": len(docs), "comparables": sum(1 for d in docs if not d["estado"].startswith("OMITIDO")),
          "coinciden": sum(1 for d in docs if d["estado"] == "COINCIDE"), "omitidos": sum(1 for d in docs if d["estado"].startswith("OMITIDO"))}
    run.indicadores = js(mo.indicadores([], st))
    run.resumen = js({"servicios": st, "total_a": str(ta), "total_b": str(tb), "proyecto_incorrecto": proyecto_incorrecto})
    run.validaciones = js([])
    return {"servicios": {"estadisticas": st, "total_a": str(ta), "total_b": str(tb),
                          "costos_asignados_a_otros_proyectos": proyecto_incorrecto,
                          "culminados_con_costos_pendientes_de_evaluacion": pendientes,
                          "nota": "La fecha de facturación no es el único criterio para reconocer costos e ingresos (NIIF 15 / NIC 2): los "
                                  "servicios culminados con costos en la 23 quedan pendientes de evaluación."}}


# ------------------------------------------------------------------ origen y destino
DESTINOS = {"94": "Administración", "95": "Ventas", "96": "Operaciones", "97": "Servicios"}


def _od_fuente(agg: dict, pol, destinos: dict, filas_crudas) -> dict:
    nat = sum((x["sf"] for c, x in agg.items() if c.startswith("6")), CERO)
    sujeto = sum((x["sf"] for c, x in agg.items() if c.startswith("6") and d3._empieza(c, pol.destinables)), CERO)
    dist = defaultdict(lambda: CERO)
    for c, x in agg.items():
        if d3._empieza(c, pol.destino):
            k = next((v for p_, v in sorted(destinos.items(), key=lambda t: -len(t[0])) if c.startswith(p_)), f"Otros ({c[:2]})")
            dist[k] += x["sf"]
    total9 = sum(dist.values(), CERO)
    trans = -sum((x["sf"] for c, x in agg.items() if c.startswith(pol.cargas)), CERO)
    c78 = -sum((x["sf"] for c, x in agg.items() if c.startswith("78")), CERO)
    ingresos = -sum((x["sf"] for c, x in agg.items() if c[:1] == "7" and not c.startswith(pol.cargas)), CERO)
    res_naturaleza = ingresos - nat
    # ¿la fuente presentó la clase 9 como gasto adicional (columnas de resultados por naturaleza con saldos de la 9)?
    nueve_como_gasto = any(f.cuenta.startswith("9") and (f.res_perdida or f.res_ganancia) for f in filas_crudas)
    alertas = []
    if sujeto and not total9:
        alertas.append({"tipo": "GASTOS_SIN_DESTINO", "importe": sujeto})
    elif total9 and not sujeto:
        alertas.append({"tipo": "DESTINOS_SIN_ORIGEN", "importe": total9})
    elif sujeto and total9 >= 2 * sujeto:
        alertas.append({"tipo": "DISTRIBUCION_DUPLICADA", "importe": total9 - sujeto})
    elif sujeto and total9 < sujeto:
        alertas.append({"tipo": "DESTINO_INCOMPLETO", "importe": sujeto - total9})
    if total9 != trans:
        alertas.append({"tipo": "OMISION_CUENTA_TRANSFERENCIA" if not trans else "TRANSFERENCIA_DISTINTA_DEL_DESTINO", "importe": total9 - trans})
    if nueve_como_gasto:
        alertas.append({"tipo": "CLASE_9_TRATADA_COMO_GASTO_ADICIONAL", "importe": total9,
                        "detalle": "La clase 9 figura en resultados por naturaleza: se duplicaría el gasto (origen + destino)."})
    return {"gastos_naturaleza": nat, "sujetos_distribucion": sujeto, "distribuidos": dict(dist), "total_destino": total9, "transferencia_79": trans,
            "cuenta_78": c78, "ingresos": ingresos, "resultado_ejercicio_naturaleza": res_naturaleza,
            "gasto_economico": nat, "alertas": alertas}


def origen_destino(db, p, run, vs, op) -> dict:
    pol = d3.politica(db, p.empresa_id)
    destinos = op.get("destinos") or DESTINOS
    bal = _lados(vs, "BALANCE")
    res = {}
    for lado, v in bal:
        filas = fu.saldos_version(db, v)
        agg, _ = mo.agregar(filas)
        res[lado] = _od_fuente(agg, pol, destinos, filas)
    comp = []
    if len(bal) >= 2:
        a, b = res[bal[0][0]], res[bal[1][0]]
        for k in sorted(set(a["distribuidos"]) | set(b["distribuidos"])):
            comp.append({"destino": k, "a": a["distribuidos"].get(k, CERO), "b": b["distribuidos"].get(k, CERO),
                         "diferencia": b["distribuidos"].get(k, CERO) - a["distribuidos"].get(k, CERO)})
        mismo_total = a["total_destino"] == b["total_destino"] and a["gastos_naturaleza"] == b["gastos_naturaleza"]
        param = mismo_total and any(x["diferencia"] for x in comp)
    else:
        param = False
    docs = [{"ambito": "ORIGEN_DESTINO", "categoria": "DESTINO", "tercero": None, "documento": x["destino"], "clave": x["destino"], "importe_a": x["a"],
             "importe_b": x["b"], "diferencia": x["diferencia"], "estado": "COINCIDE" if not x["diferencia"] else
             ("DIFERENCIA_PARAMETRIZACION" if param else "DIFERENCIA"), "detalle": None} for x in comp]
    for lado, r in res.items():
        for al in r["alertas"]:
            docs.append({"ambito": "ORIGEN_DESTINO", "categoria": al["tipo"], "tercero": None, "documento": f"Fuente {lado}", "clave": f"{lado}|{al['tipo']}",
                         "importe_a": al["importe"] if lado == bal[0][0] else CERO, "importe_b": al["importe"] if lado != bal[0][0] else CERO,
                         "diferencia": al["importe"], "estado": al["tipo"], "detalle": al})
    guardar_docs(db, run.id, docs)
    run.indicadores = js({"diferencias_destino": len([d for d in comp if d["diferencia"]]), "alertas": sum(len(r["alertas"]) for r in res.values())})
    run.resumen = js({"origen_destino": {k: {kk: (str(vv) if isinstance(vv, Decimal) else vv) for kk, vv in v.items() if kk != "alertas"} for k, v in res.items()},
                      "diferencia_parametrizacion": param})
    run.validaciones = js([])
    return {"origen_destino": {"fuentes": res, "comparacion_destinos": comp, "diferencia_parametrizacion": param, "estructura": destinos,
                               "nota": "No toda la clase 6 se distribuye a la clase 9 (solo las cuentas destinables de la política) y los códigos de la "
                                       "clase 9 no tienen una función universal: la estructura es configurable. El gasto económico es el de la clase 6; "
                                       "origen y destino no se suman como hechos independientes."}}


# ------------------------------------------------------------------ antes y después de regularizaciones (fase 8)
def ajustes(db, p, vs, filas_cmp) -> dict:
    """Original (A) · ajustes propuestos, aprobados y contabilizados (fase 8) · balance importado después (B).
    Un ajuste cuyo efecto ya está en el balance importado se marca «ya incluido» y no se vuelve a sumar."""
    from app.models import AsientoAjuste, LineaAjuste
    bal = _lados(vs, "BALANCE")
    va = bal[0][1]
    fa, _ = mo.agregar(fu.saldos_version(db, va))
    fb = mo.agregar(fu.saldos_version(db, bal[1][1]))[0] if len(bal) > 1 else None
    pa = lj(va.opciones)
    ej = int(pa.get("ejercicio") or p.ejercicio or 0)
    ents = list(db.scalars(select(AsientoAjuste).where(AsientoAjuste.empresa_id == p.empresa_id, AsientoAjuste.ejercicio == ej,
                                                       AsientoAjuste.vigente.is_(True), AsientoAjuste.estado.notin_(("RECHAZADO", "ANULADO")))))
    efecto = {}
    for e in ents:
        d = defaultdict(lambda: CERO)
        for x in db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == e.id)):
            d[x.cuenta] += x.debe_mn - x.haber_mn
        efecto[e.id] = (e, dict(d))
    grupos = {"propuesto": [], "aprobado": [], "contabilizado": []}
    for eid, (e, d) in efecto.items():
        grupos["propuesto"].append(eid)
        if e.estado in ("APROBADO", "EXPORTADO", "CONTABILIZADO", "REVERTIDO"):
            grupos["aprobado"].append(eid)
        if e.estado == "CONTABILIZADO":
            grupos["contabilizado"].append(eid)
    estado_ent = []
    cambio = {c: (fb[c]["sf"] if fb and c in fb else CERO) - (fa[c]["sf"] if c in fa else CERO) for c in (set(fa) | set(fb or {}))} if fb else {}
    incluidos = set()
    for eid, (e, d) in efecto.items():
        inc = bool(fb) and all(cambio.get(c, CERO) == v for c, v in d.items() if v)
        if inc:
            incluidos.add(eid)
        estado_ent.append({"codigo": e.codigo, "estado": e.estado, "glosa": e.glosa, "total": str(e.total_debe), "ya_incluido_en_importado": inc,
                           "contabilizado_confirmado": e.estado == "CONTABILIZADO"})
    cuentas = sorted(set(fa) | set(fb or {}) | {c for _, d in efecto.values() for c in d})
    filas = []
    for c in cuentas:
        orig = fa[c]["sf"] if c in fa else CERO
        aj = {k: sum((efecto[i][1].get(c, CERO) for i in ids), CERO) for k, ids in grupos.items()}
        pendientes_no_incluidos = sum((efecto[i][1].get(c, CERO) for i in grupos["aprobado"] if i not in incluidos), CERO)
        imp = fb[c]["sf"] if fb and c in fb else None
        filas.append({"cuenta": c, "original": orig, "ajuste_propuesto": aj["propuesto"], "ajuste_aprobado": aj["aprobado"],
                      "ajuste_contabilizado": aj["contabilizado"], "simulado_aprobado": orig + aj["aprobado"], "importado": imp,
                      "diferencia_original": (imp - orig) if imp is not None else None,
                      "proyectado_sin_duplicar": (imp + pendientes_no_incluidos) if imp is not None else orig + aj["aprobado"],
                      "diferencia_residual": (imp - orig - aj["contabilizado"]) if imp is not None else None})
    return {"cuentas": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in f.items()} for f in filas if any(
        v for k, v in f.items() if k != "cuenta" and v not in (None, CERO))], "propuestas": estado_ent,
        "nota": "Los importes simulados (propuestos o aprobados) no son saldos contabilizados; solo el estado CONTABILIZADO tiene confirmación "
                "del ERP. Los ajustes ya incluidos en el balance importado no se vuelven a sumar."}
