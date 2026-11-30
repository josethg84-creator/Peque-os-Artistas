"""Motor de comparación: ejecuciones (asíncronas, cancelables, sin duplicar ejecuciones en curso, incrementales) y comparación
de balances por cuenta homologada con el balance de ocho columnas, validaciones e indicadores de calidad.

Fórmula de saldo firmado: saldo final = saldo inicial + debe − haber (positivo = deudor). La presentación deudora / acreedora
se deriva del signo. Las diferencias se informan por cuenta (brutas) y en neto, sin compensar cuentas distintas."""
import hashlib
import time
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, insert, select

from app.comparador import clasificar as cl, fuentes as fu, homologacion as hm
from app.comparador.base import CERO, CIEN, Conflicto, ErrorComparador, evento, exigir, js, lj, pct, proyecto as cargar_proyecto
from app.models import EjecucionComparacion, FuenteComparacion, ResultadoCuenta, VersionFuente

ESTRUCTURA = {"inventario": ["1", "2", "3", "4", "5"], "naturaleza": ["6", "7"], "excluir_naturaleza": ["79"], "funcion": ["69", "9", "70", "71", "72",
              "73", "74", "75", "76", "77"]}


def fuentes_de(db, p) -> list[FuenteComparacion]:
    return list(db.scalars(select(FuenteComparacion).where(FuenteComparacion.project_id == p.id).order_by(FuenteComparacion.lado, FuenteComparacion.id)))


def crear_ejecucion(db, empresa_id, usuario, pid, forzar=False) -> EjecucionComparacion:
    r = exigir(db, empresa_id, usuario, "comparar")
    p = cargar_proyecto(db, empresa_id, pid)
    if db.scalar(select(EjecucionComparacion.id).where(EjecucionComparacion.project_id == p.id,
                                                       EjecucionComparacion.estado_proceso.in_(("EN_COLA", "PROCESANDO")))):
        raise Conflicto("Ya hay una comparación en curso para este proyecto.")
    fs = fuentes_de(db, p)
    versiones = {}
    for f in fs:
        v = fu.version_actual(db, f)
        if not v:
            raise ErrorComparador(f"La fuente {f.lado} ({f.contenido}) no tiene datos cargados.")
        versiones[f"{f.lado}:{f.contenido}"] = v.id
    if p.tipo != "PARAMETRIZACIONES" and len({k.split(':')[0] for k in versiones}) < 2:
        raise ErrorComparador("Se necesitan al menos dos fuentes (A y B) para comparar.")
    from app.models import ConjuntoHomologacion
    mv = db.get(ConjuntoHomologacion, p.mapping_set_id).version_actual if p.mapping_set_id else None
    tol = cl.Tolerancias(db, empresa_id, p)
    conf = {"tolerancia_monto": tol.monto, "tolerancia_pct": tol.pct, "materialidad": tol.materialidad, "opciones": lj(p.opciones),
            "nivel": p.nivel_cuenta, "filtros": lj(p.filtros), "fecha_corte": p.fecha_corte}
    huella = hashlib.sha256(js([p.tipo, versiones, mv, conf]).encode()).hexdigest()
    n = (db.scalar(select(func.max(EjecucionComparacion.numero)).where(EjecucionComparacion.project_id == p.id)) or 0) + 1
    run = EjecucionComparacion(empresa_id=empresa_id, project_id=p.id, numero=n, versiones=js(versiones), mapping_version=mv, configuracion=js(conf),
                               huella_entrada=huella, usuario=usuario, estado_proceso="EN_COLA")
    previo = None if forzar else db.scalar(select(EjecucionComparacion).where(EjecucionComparacion.project_id == p.id,
                                                                             EjecucionComparacion.huella_entrada == huella,
                                                                             EjecucionComparacion.estado_proceso == "COMPLETADO")
                                           .order_by(EjecucionComparacion.id.desc()).limit(1))
    if previo:   # procesamiento incremental: mismas versiones de datos, reglas y configuración
        run.estado_proceso, run.resumen, run.indicadores, run.validaciones = "REUTILIZADA", previo.resumen, previo.indicadores, previo.validaciones
        run.resultados_extra = js({**lj(previo.resultados_extra), "base_run_id": previo.id})
        run.progreso, run.etapa, run.duracion_ms = 100, f"Reutiliza la ejecución #{previo.numero}", 0
    db.add(run)
    db.flush()
    evento(db, empresa_id, usuario, "CREAR_EJECUCION", "ejecucion", run.id, {"proyecto": p.codigo, "numero": n, "reutilizada": bool(previo)}, r)
    return run


def base_resultados(run: EjecucionComparacion) -> int:
    return lj(run.resultados_extra).get("base_run_id") or run.id


class Cancelado(Exception):
    pass


def ejecutar(db, run_id: int, avance=None) -> dict:
    run = db.get(EjecucionComparacion, run_id)
    if run.estado_proceso == "REUTILIZADA":
        return {"run_id": run.id, "reutilizada": True}
    t0 = time.perf_counter()
    run.estado_proceso, run.intentos = "PROCESANDO", run.intentos + 1
    db.commit()

    def paso(pct_, etapa):
        db.flush()   # no se refresca el objeto: se perderían los cambios aún no confirmados
        if db.scalar(select(EjecucionComparacion.cancelar).where(EjecucionComparacion.id == run.id).execution_options(populate_existing=False)):
            raise Cancelado()
        run.progreso, run.etapa = pct_, etapa
        db.commit()
        if avance:
            avance(pct_, etapa)
    try:
        p = cargar_proyecto(db, run.empresa_id, run.project_id)
        from app.comparador import especializados as es, incidencias as inc
        res = es.ejecutar_tipo(db, p, run, paso)
        paso(92, "Registrando incidencias")
        inc.generar(db, p, run)
        run.estado_proceso, run.progreso, run.etapa = "COMPLETADO", 100, "Completado"
        p.estado = "EJECUTADO"
        p.paso = 7
    except Cancelado:
        db.rollback()
        run = db.get(EjecucionComparacion, run_id)
        run.estado_proceso, run.etapa = "CANCELADO", "Cancelada por el usuario"
        res = {}
    except Exception as e:  # el error queda registrado en la ejecución y se puede reintentar
        db.rollback()
        run = db.get(EjecucionComparacion, run_id)
        run.estado_proceso, run.error = "ERROR", f"{type(e).__name__}: {e}"
        res = {}
    run.duracion_ms = int((time.perf_counter() - t0) * 1000)
    db.commit()
    if run.estado_proceso == "ERROR":
        raise ErrorComparador(run.error)
    return {"run_id": run.id, "estado": run.estado_proceso, **(res or {})}


# ------------------------------------------------------------------ comparación de balances
def agregar(filas, nivel=None, filtros=None, columna="sf"):
    """Suma las filas de una versión por cuenta (sin cuentas título). Cuenta repeticiones para detectar duplicados."""
    out: dict = {}
    rep = Counter()
    for f in filas:
        if f.es_agregado:
            continue
        if filtros:
            if filtros.get("centro_costo") and f.centro_costo and f.centro_costo != filtros["centro_costo"]:
                continue
            if filtros.get("proyecto") and f.proyecto and f.proyecto != filtros["proyecto"]:
                continue
        c = f.cuenta[:nivel] if nivel and len(f.cuenta) > nivel else f.cuenta
        x = out.setdefault(c, {"si": CERO, "debe": CERO, "haber": CERO, "sf": CERO, "descripcion": f.descripcion, "me": None, "monedas": set(),
                               "inv_activo": None, "inv_pasivo": None, "res_perdida": None, "res_ganancia": None, "fun_perdida": None,
                               "fun_ganancia": None, "filas": []})
        x["si"] += f.si
        x["debe"] += f.debe
        x["haber"] += f.haber
        x["sf"] += f.sf
        if f.saldo_me is not None:
            x["me"] = (x["me"] or CERO) + f.saldo_me
        if f.moneda:
            x["monedas"].add(f.moneda)
        for k in ("inv_activo", "inv_pasivo", "res_perdida", "res_ganancia", "fun_perdida", "fun_ganancia"):
            v = getattr(f, k)
            if v is not None:
                x[k] = (x[k] or CERO) + v
        x["filas"].append(f.id)
        rep[(f.cuenta, f.centro_costo, f.proyecto, f.documento_tercero, f.moneda)] += 1
    duplicadas = {k[0] for k, n in rep.items() if n > 1}
    return out, duplicadas


def ocho_columnas(si, debe, haber, sf, cuenta, est=ESTRUCTURA) -> dict:
    """Sumas (incluye apertura), saldos, inventario, resultados por naturaleza y por función (estructura configurable)."""
    sd = (si if si > 0 else CERO) + debe
    sh = (-si if si < 0 else CERO) + haber
    deu, acr = (sf, CERO) if sf >= 0 else (CERO, -sf)
    o = {"sumas_debe": sd, "sumas_haber": sh, "saldo_deudor": deu, "saldo_acreedor": acr, "inv_activo": CERO, "inv_pasivo": CERO,
         "nat_perdida": CERO, "nat_ganancia": CERO, "fun_perdida": CERO, "fun_ganancia": CERO}
    if any(cuenta.startswith(p) for p in est["inventario"]):
        o["inv_activo"], o["inv_pasivo"] = deu, acr
    if any(cuenta.startswith(p) for p in est["naturaleza"]) and not any(cuenta.startswith(p) for p in est.get("excluir_naturaleza", [])):
        o["nat_perdida"], o["nat_ganancia"] = deu, acr
    if any(cuenta.startswith(p) for p in est.get("funcion", [])):
        o["fun_perdida"], o["fun_ganancia"] = deu, acr
    return o


def validar_balance(nombre: str, agg: dict, informe: dict, est=ESTRUCTURA) -> list[dict]:
    """Validaciones del balance de 8 columnas de una fuente (sin forzar el cuadre)."""
    tot = defaultdict(lambda: CERO)
    incons = []
    for c, x in agg.items():
        o = ocho_columnas(x["si"], x["debe"], x["haber"], x["sf"], c, est)
        for k, v in o.items():
            tot[k] += v
        if x["sf"] != x["si"] + x["debe"] - x["haber"]:
            incons.append(c)
        if x["inv_activo"] is not None and (x["inv_activo"] - (x["inv_pasivo"] or CERO)) != o["inv_activo"] - o["inv_pasivo"]:
            incons.append(f"{c} (inventario)")
    completo = informe.get("alcance") == "COMPLETO"
    res_inv = tot["inv_activo"] - tot["inv_pasivo"]
    res_nat = tot["nat_ganancia"] - tot["nat_perdida"]
    v = [
        {"fuente": nombre, "control": "Igualdad de sumas debe y haber", "resultado": "OK" if tot["sumas_debe"] == tot["sumas_haber"] else
         ("DIFERENCIA" if completo else "NO_APLICA"), "detalle": f"Debe {tot['sumas_debe']:,.2f} · Haber {tot['sumas_haber']:,.2f}"
                                                                + ("" if completo else " · balance parcial: no se exige igualdad")},
        {"fuente": nombre, "control": "Igualdad de saldos deudores y acreedores", "resultado": "OK" if tot["saldo_deudor"] == tot["saldo_acreedor"] else
         ("DIFERENCIA" if completo else "NO_APLICA"), "detalle": f"Deudor {tot['saldo_deudor']:,.2f} · Acreedor {tot['saldo_acreedor']:,.2f}"},
        {"fuente": nombre, "control": "Integridad de saldos (SI + debe − haber = SF)", "resultado": "OK" if not incons else "DIFERENCIA",
         "detalle": ", ".join(incons[:15]) or "Todas las cuentas"},
        {"fuente": nombre, "control": "Resultado del ejercicio: inventario vs resultados por naturaleza",
         "resultado": "OK" if res_inv == res_nat else ("DIFERENCIA" if completo else "NO_APLICA"),
         "detalle": f"Inventario (activo − pasivo) {res_inv:,.2f} · Naturaleza (ganancias − pérdidas) {res_nat:,.2f}"},
        {"fuente": nombre, "control": "Cuentas duplicadas", "resultado": "OK" if not informe.get("duplicadas") else "DIFERENCIA",
         "detalle": ", ".join(informe.get("duplicadas") or []) or "Sin duplicados"},
        {"fuente": nombre, "control": "Agrupaciones (cuentas título vs subcuentas)", "resultado": "OK" if not informe.get("agregados") else "INFORMATIVO",
         "detalle": f"{len(informe.get('agregados') or [])} cuentas título excluidas de las sumas"},
        {"fuente": nombre, "control": "Alcance", "resultado": "INFORMATIVO", "detalle": informe.get("alcance") or "—"},
    ]
    return v, dict(tot), {"resultado_inventario": res_inv, "resultado_naturaleza": res_nat}


def comparar_balances(db, p, va: VersionFuente, vb: VersionFuente, par: str, tol, reglas, identidad: bool, est=ESTRUCTURA,
                      columna_b: str = "sf", filtros=None, filas_a=None, filas_b=None) -> tuple[list[dict], dict]:
    fa, dup_a = agregar(filas_a if filas_a is not None else fu.saldos_version(db, va), p.nivel_cuenta if identidad else None, filtros)
    fb, dup_b = agregar(filas_b if filas_b is not None else fu.saldos_version(db, vb), p.nivel_cuenta if identidad else None, filtros)
    cats = hm.Categorias(reglas, set(fa), set(fb), identidad)
    inf_b = lj(vb.normalizacion)
    # el alcance solo se aplica cuando la fuente lo declara (p. ej. un balance que solo trae los elementos 1 a 5); sin declaración,
    # una cuenta ausente se trata como omitida y no se presume fuera de alcance
    elementos_b = {str(x) for x in (lj(vb.opciones).get("elementos_alcance") or [])} or None
    grupos: dict = {}

    def g(k):
        return grupos.setdefault(k, {"cuentas_a": [], "cuentas_b": [], "reglas": set()})
    for c in fa:
        k = cats.de("A", c) or f"A:{c}"
        g(k)["cuentas_a"].append(c)
        rg = cats.regla("A", c)
        if rg:
            g(k)["reglas"].add(rg["id"])
            for cb in rg["b"]:
                if cb not in fb:
                    g(k).setdefault("faltan_b", set()).add(cb)
    for c in fb:
        k = cats.de("B", c) or f"B:{c}"
        g(k)["cuentas_b"].append(c)
        rg = cats.regla("B", c)
        if rg:
            g(k)["reglas"].add(rg["id"])
    out = []
    for k, x in grupos.items():
        A = [fa[c] for c in x["cuentas_a"]]
        B = [fb[c] for c in x["cuentas_b"]]
        s = lambda L, f: sum((y[f] for y in L), CERO)
        r = {"par": par, "categoria": k[2:] if k[:2] in ("A:", "B:") else k, "cuentas_a": x["cuentas_a"], "cuentas_b": x["cuentas_b"],
             "descripcion": (A[0]["descripcion"] if A else (B[0]["descripcion"] if B else None)),
             "si_a": s(A, "si"), "si_b": s(B, "si"), "debe_a": s(A, "debe"), "debe_b": s(B, "debe"), "haber_a": s(A, "haber"), "haber_b": s(B, "haber"),
             "sf_a": s(A, "sf"), "sf_b": s(B, "sf"), "patron": None, "dentro_tolerancia": False, "causa_sugerida": None,
             "regla": ", ".join(f"#{i}" for i in sorted(x["reglas"])) or ("identidad de código" if A and B else None)}
        if columna_b == "si":     # saldos iniciales: la columna comparable de B es su saldo inicial
            r["sf_b"] = r["si_b"]
        r["elemento"] = (x["cuentas_a"] or x["cuentas_b"])[0][:1]
        for f_ in ("si", "debe", "haber", "sf"):
            r[f"dif_{f_}"] = r[f"{f_}_b"] - r[f"{f_}_a"]
        r["var_pct"] = pct(r["sf_b"], r["sf_a"])
        mes = [y["me"] for y in A if y["me"] is not None]
        r["me_a"] = sum(mes, CERO) if mes else None
        mes = [y["me"] for y in B if y["me"] is not None]
        r["me_b"] = sum(mes, CERO) if mes else None
        r["moneda"] = next(iter(set().union(*[y["monedas"] for y in A + B]) - {"PEN"}), None) if A + B else None
        mapeada = bool(x["reglas"]) or (identidad and A and B)
        if not mapeada:
            r["estado"] = "SIN_EQUIVALENCIA"
        elif A and not B:
            r["estado"], r["patron"] = "SOLO_A", "OMITIDA"
        elif B and not A:
            r["estado"], r["patron"] = "SOLO_B", "SOLO_B"
        else:
            r["estado"] = "DIFERENCIA"
        if not B and identidad and A and elementos_b is not None and r["elemento"] not in elementos_b:
            r["alcance_b"] = False
            r["estado"], r["patron"] = "DIFERENCIA", None
        if identidad and A and not B and (elementos_b is None or r["elemento"] in elementos_b):
            r["estado"], r["patron"] = "SOLO_A", "OMITIDA"
        if x.get("faltan_b") and not B:
            r["patron"] = "OMITIDA"
        r["duplicada_b"] = bool(set(x["cuentas_b"]) & dup_b)
        if r["duplicada_b"]:
            r["patron"] = "CUENTA_DUPLICADA"
        cl.clasificar(r, tol)
        # detalle por cuenta de destino en relaciones uno a varios con porcentajes (sin duplicar importes)
        det = {}
        for rid in x["reglas"]:
            rg = next((y for y in reglas if y["id"] == rid), None)
            if rg and rg["tipo"] == "UNO_A_VARIOS":
                if rg["distribucion"] == "PORCENTAJE":
                    det["distribucion"] = [{"cuenta_b": cb, "porcentaje": pc, "esperado": str((r["sf_a"] * Decimal(pc) / CIEN).quantize(Decimal("0.01"))),
                                            "registrado": str(fb[cb]["sf"]) if cb in fb else "0"} for cb, pc in rg["porcentajes"].items()]
                elif rg["distribucion"] == "PENDIENTE":
                    det["pendiente_asignacion"] = ("Sin información suficiente para distribuir el saldo entre " + ", ".join(rg["b"])
                                                   + ": se compara a nivel de la categoría y el detalle queda pendiente de asignación.")
        r["columnas8"] = {"a": ocho_columnas(r["si_a"], r["debe_a"], r["haber_a"], r["sf_a"], (x["cuentas_a"] or x["cuentas_b"])[0], est),
                          "b": ocho_columnas(r["si_b"], r["debe_b"], r["haber_b"], r["sf_b"], (x["cuentas_b"] or x["cuentas_a"])[0], est)}
        r["detalle"] = {**det, "filas_a": [i for y in A for i in y["filas"]][:50], "filas_b": [i for y in B for i in y["filas"]][:50],
                        "faltan_en_b": sorted(x.get("faltan_b", []))}
        out.append(r)
    cl.reclasificaciones(out)
    va_, tot_a, resa = validar_balance("A", fa, lj(va.normalizacion), est)
    vb_, tot_b, resb = validar_balance(par.split("-")[1], fb, inf_b, est)
    comp8 = {k: {"a": tot_a.get(k, CERO), "b": tot_b.get(k, CERO), "diferencia": tot_b.get(k, CERO) - tot_a.get(k, CERO)} for k in tot_a}
    extra = {"validaciones": va_ + vb_, "ocho_columnas": comp8, "resultado": {"a": resa, "b": resb},
             "duplicadas_a": sorted(dup_a), "duplicadas_b": sorted(dup_b),
             "alcance": {"a": lj(va.normalizacion).get("alcance"), "b": inf_b.get("alcance")}}
    return out, extra


def guardar_resultados(db, run_id, filas: list[dict]):
    lote = []
    for r in filas:
        lote.append({"run_id": run_id, "par": r["par"], "categoria": r["categoria"][:120], "elemento": r["elemento"],
                     "cuentas_a": ",".join(r["cuentas_a"]), "cuentas_b": ",".join(r["cuentas_b"]), "descripcion": (r["descripcion"] or "")[:255] or None,
                     **{k: r[k] for k in ("si_a", "si_b", "debe_a", "debe_b", "haber_a", "haber_b", "sf_a", "sf_b", "dif_si", "dif_debe", "dif_haber",
                                          "dif_sf", "var_pct", "estado", "clasificacion", "patron", "causa_sugerida", "dentro_tolerancia", "material",
                                          "regla")},
                     "columnas8": js(r.get("columnas8")) if r.get("columnas8") else None, "detalle": js(r.get("detalle")) if r.get("detalle") else None})
        if len(lote) >= 2000:
            db.execute(insert(ResultadoCuenta), lote)
            lote = []
    if lote:
        db.execute(insert(ResultadoCuenta), lote)


def indicadores(filas: list[dict], docs: dict | None = None, hallazgos: dict | None = None) -> dict:
    """Indicadores de calidad, cada uno con su fórmula; ninguno es una garantía de integridad por sí solo."""
    comparables = [r for r in filas if r["estado"] != "SIN_EQUIVALENCIA" and r["cuentas_a"] and r["cuentas_b"]]
    coinciden = [r for r in comparables if r["clasificacion"] in ("SIN_DIFERENCIA", "DIFERENCIA_REDONDEO", "DENTRO_TOLERANCIA")]
    con_saldo_a = {c for r in filas for c in r["cuentas_a"]}
    homologadas_a = {c for r in filas if r["estado"] != "SIN_EQUIVALENCIA" for c in r["cuentas_a"]}
    bruta = sum((abs(r["dif_sf"]) for r in filas), CERO)
    neta = sum((r["dif_sf"] for r in filas), CERO)
    base = sum((max(abs(r["sf_a"]), abs(r["sf_b"])) for r in comparables), CERO)
    dif_comp = sum((abs(r["dif_sf"]) for r in comparables), CERO)
    pct_ = lambda a, b: round(float(Decimal(a) / Decimal(b) * 100), 2) if b else None
    ind = {
        "cuentas_comparadas": len(filas), "cuentas_homologadas": len(homologadas_a), "cuentas_sin_equivalencia": sum(1 for r in filas if r["estado"] == "SIN_EQUIVALENCIA"),
        "cuentas_coincidentes": len(coinciden), "cuentas_con_diferencias": sum(1 for r in filas if r["clasificacion"] not in ("SIN_DIFERENCIA",)),
        "diferencia_bruta": bruta, "diferencia_neta": neta,
        "cobertura_homologacion": {"valor": pct_(len(homologadas_a), len(con_saldo_a)), "formula": "cuentas de A con equivalencia aprobada / cuentas de A"},
        "coincidencia_cuentas": {"valor": pct_(len(coinciden), len(comparables)), "formula": "categorías sin diferencia, redondeo o dentro de tolerancia / categorías comparables"},
        "coincidencia_monetaria": {"valor": round(100 - float(dif_comp / base * 100), 2) if base else None,
                                   "formula": "100 − Σ|diferencia de saldo| / Σ max(|saldo A|, |saldo B|) × 100 (categorías comparables)"},
        "nota": "Ningún indicador por sí solo garantiza la integridad de la migración; una diferencia neta de cero puede ocultar diferencias "
                "individuales que se compensan.",
    }
    if docs:
        ind["documentos_comparados"] = docs.get("comparados", 0)
        ind["documentos_omitidos"] = docs.get("omitidos", 0)
        ind["documentos_pendientes_revision"] = docs.get("sugeridos", 0)
        ind["coincidencia_documentos"] = {"valor": pct_(docs.get("coinciden", 0), docs.get("comparables", 0)),
                                          "formula": "documentos que coinciden / documentos presentes en ambas fuentes"}
    if hallazgos:
        ind.update(hallazgos)
    return ind


def finalizar_balances(db, p, run, pares: list[tuple], tol, reglas, identidad, est, paso, columna_b="sf") -> dict:
    todas, extras = [], {}
    for i, (va, vb, par) in enumerate(pares):
        paso(20 + int(50 * i / max(len(pares), 1)), f"Comparando {par}")
        filas, extra = comparar_balances(db, p, va, vb, par, tol, reglas, identidad, est, columna_b, lj(p.filtros) or None)
        todas += filas
        extras[par] = extra
    paso(75, "Guardando resultados")
    guardar_resultados(db, run.id, todas)
    run.indicadores = js(indicadores(todas))
    run.validaciones = js([v for e in extras.values() for v in e["validaciones"]])
    resumen = {"pares": list(extras), "por_clasificacion": dict(Counter(r["clasificacion"] for r in todas)),
               "por_elemento": {el: {"bruta": str(sum((abs(r["dif_sf"]) for r in todas if r["elemento"] == el), CERO)),
                                     "neta": str(sum((r["dif_sf"] for r in todas if r["elemento"] == el), CERO))} for el in sorted({r["elemento"] for r in todas})},
               "ocho_columnas": {par: e["ocho_columnas"] for par, e in extras.items()}, "resultado": {par: e["resultado"] for par, e in extras.items()},
               "alcance": {par: e["alcance"] for par, e in extras.items()}}
    run.resumen = js(resumen)
    return {"filas": todas, "extras": extras}


def fecha_ahora():
    return datetime.now()
