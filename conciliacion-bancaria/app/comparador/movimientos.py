"""Comparación de movimientos contables entre dos fuentes (diario, mayor, subdiarios, documentos, terceros, CC, proyectos).

Criterios, en orden: identificador de migración / referencia, documento (tipo, serie, número, RUC) + cuenta homologada,
número de asiento + fecha + cuenta homologada, y coincidencia SUGERIDA por fecha cercana + cuenta + importe + (RUC o glosa).
Nunca se vinculan movimientos solo porque tienen el mismo importe. Se admiten relaciones de uno a varios (asiento dividido
durante la migración) y de varios a uno (movimientos consolidados) cuando la suma coincide y la clave lo respalda."""
import difflib
from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.comparador.base import CERO, js
from app.comparador.fuentes import num_cotejo


def _neto(m):
    return m["debe"] - m["haber"]


def _fecha(v):
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _doc(m):
    if not m.get("numero"):
        return None
    return (m.get("ruc") or "", (m.get("td") or "").lstrip("0"), (m.get("serie") or "").upper(), num_cotejo(m["numero"]))


def _ref(m):
    r = (m.get("referencia") or "").strip()
    return r.upper() if r else None


def _resumen(m):
    return {"id": m["id"], "cuenta": m["cuenta"], "fecha": m.get("fecha"), "periodo": m.get("periodo"), "asiento": m.get("asiento"),
            "documento": "-".join(x for x in (m.get("td"), m.get("serie"), m.get("numero")) if x), "ruc": m.get("ruc"),
            "debe": str(m["debe"]), "haber": str(m["haber"]), "glosa": m.get("glosa"), "linea_id": m.get("linea_id"), "fila": m.get("fila"),
            "centro_costo": m.get("centro_costo"), "proyecto": m.get("proyecto")}


def comparar(ma: list[dict], mb: list[dict], cat_a, cat_b, opciones: dict | None = None) -> dict:
    """cat_a / cat_b: función cuenta → categoría homologada (o None). Devuelve coincidencias, documentos y diferencias."""
    op = opciones or {}
    dias = int(op.get("dias_sugeridas", 3))
    for m in ma:
        m["_cat"] = cat_a(m["cuenta"]) or f"A:{m['cuenta']}"
    for m in mb:
        m["_cat"] = cat_b(m["cuenta"]) or f"B:{m['cuenta']}"
    usados_a, usados_b = set(), set()
    matches = []

    def registrar(tipo, criterio, la, lb, conf=100):
        ia = sum((_neto(x) for x in la), CERO)
        ib = sum((_neto(x) for x in lb), CERO)
        pa = {x.get("periodo") for x in la}
        pb = {x.get("periodo") for x in lb}
        clas = None
        if ia != ib:
            clas = "PENDIENTE_INVESTIGACION"
        elif pa != pb:
            clas = "DIFERENCIA_TEMPORAL"
        matches.append({"tipo": tipo, "criterio": criterio, "confianza": conf, "categoria": la[0]["_cat"] if la else lb[0]["_cat"],
                        "documento": "-".join(x for x in ((la or lb)[0].get("serie"), (la or lb)[0].get("numero")) if x) or None,
                        "tercero": (la or lb)[0].get("ruc"), "lineas_a": [_resumen(x) for x in la], "lineas_b": [_resumen(x) for x in lb],
                        "importe_a": ia, "importe_b": ib, "diferencia": ib - ia, "periodo_a": min(pa - {None}, default=None),
                        "periodo_b": min(pb - {None}, default=None), "clasificacion": clas})
        usados_a.update(x["id"] for x in la)
        usados_b.update(x["id"] for x in lb)

    # 1 · identificador de migración / referencia explícita (B lista las líneas A que consolida: «MIG:A1,A2»)
    ida = {m["id"]: m for m in ma}
    for m in mb:
        r = _ref(m)
        if r and r.startswith("MIG:"):
            ids = [x.strip() for x in r[4:].split(",") if x.strip()]
            la = [ida[i] for i in ids if i in ida and i not in usados_a]
            if la:
                registrar("VARIOS_A_UNO" if len(la) > 1 else "EXACTA", "Identificador de migración", la, [m])
    por_ref_a = defaultdict(list)
    for m in ma:
        if m["id"] not in usados_a and _ref(m):
            por_ref_a[(_ref(m), m["_cat"])].append(m)
    for m in mb:
        if m["id"] in usados_b or not _ref(m):
            continue
        la = [x for x in por_ref_a.get((_ref(m), m["_cat"]), []) if x["id"] not in usados_a]
        if len(la) == 1 and _neto(la[0]) == _neto(m):
            registrar("EXACTA", "Referencia", la, [m])

    # 2 · documento + cuenta homologada (incluye uno a varios y varios a uno)
    grupos_a, grupos_b = defaultdict(list), defaultdict(list)
    for m in ma:
        if m["id"] not in usados_a and _doc(m):
            grupos_a[(_doc(m), m["_cat"])].append(m)
    for m in mb:
        if m["id"] not in usados_b and _doc(m):
            grupos_b[(_doc(m), m["_cat"])].append(m)
    for k in set(grupos_a) & set(grupos_b):
        la, lb = grupos_a[k], grupos_b[k]
        if len(la) == len(lb) == 1:
            registrar("EXACTA", "Documento + cuenta homologada", la, lb)
        elif len(la) == 1 and len(lb) > 1 and sum((_neto(x) for x in lb), CERO) == _neto(la[0]):
            registrar("UNO_A_VARIOS", "Documento + cuenta: asiento dividido en la migración", la, lb)
        elif len(lb) == 1 and len(la) > 1 and sum((_neto(x) for x in la), CERO) == _neto(lb[0]):
            registrar("VARIOS_A_UNO", "Documento + cuenta: movimientos consolidados", la, lb)
        else:
            # duplicidades: emparejar uno a uno por importe dentro del mismo documento y cuenta; el exceso de B es duplicado potencial
            pend_b = list(lb)
            for a in la:
                y = next((b for b in pend_b if _neto(b) == _neto(a)), None)
                if y:
                    pend_b.remove(y)
                    registrar("EXACTA", "Documento + cuenta + importe", [a], [y])
            for b in pend_b:
                if any(_neto(b) == _neto(a) for a in la):
                    matches.append({"tipo": "DUPLICADO", "criterio": "Mismo documento, cuenta e importe ya vinculado", "confianza": 90,
                                    "categoria": b["_cat"], "documento": "-".join(x for x in (b.get("serie"), b.get("numero")) if x), "tercero": b.get("ruc"),
                                    "lineas_a": [], "lineas_b": [_resumen(b)], "importe_a": CERO, "importe_b": _neto(b), "diferencia": _neto(b),
                                    "periodo_a": None, "periodo_b": b.get("periodo"), "clasificacion": "MOVIMIENTO_DUPLICADO_POTENCIAL"})
                    usados_b.add(b["id"])
    # duplicados en B sin contraparte múltiple en A (misma clave repetida)
    # 3 · asiento + fecha + cuenta homologada + importe
    por_asi = defaultdict(list)
    for m in ma:
        if m["id"] not in usados_a and m.get("asiento"):
            por_asi[(m["asiento"], str(_fecha(m.get("fecha"))), m["_cat"], _neto(m))].append(m)
    for m in mb:
        if m["id"] in usados_b or not m.get("asiento"):
            continue
        cand = [x for x in por_asi.get((m["asiento"], str(_fecha(m.get("fecha"))), m["_cat"], _neto(m)), []) if x["id"] not in usados_a]
        if cand:
            registrar("EXACTA", "Asiento + fecha + cuenta + importe", [cand[0]], [m])
    # 4 · sugeridas: fecha cercana + cuenta + importe + (RUC igual o glosa similar); nunca solo el importe
    resto_a = defaultdict(list)
    for m in ma:
        if m["id"] not in usados_a:
            resto_a[(m["_cat"], _neto(m))].append(m)
    for m in mb:
        if m["id"] in usados_b:
            continue
        fb = _fecha(m.get("fecha"))
        mejor, conf = None, 0
        for a in resto_a.get((m["_cat"], _neto(m)), []):
            if a["id"] in usados_a:
                continue
            fa = _fecha(a.get("fecha"))
            if not fa or not fb or abs((fa - fb).days) > dias:
                continue
            c = 0
            if a.get("ruc") and a.get("ruc") == m.get("ruc"):
                c = 75
            else:
                sim = difflib.SequenceMatcher(None, (a.get("glosa") or "").upper(), (m.get("glosa") or "").upper()).ratio()
                c = int(50 + 30 * sim) if sim >= 0.6 else 0
            if c > conf:
                mejor, conf = a, c
        if mejor:
            registrar("SUGERIDA", "Fecha cercana + cuenta + importe + RUC/glosa (requiere revisión)", [mejor], [m], conf)
    solo_a = [m for m in ma if m["id"] not in usados_a]
    solo_b = [m for m in mb if m["id"] not in usados_b]
    for m in solo_a:
        matches.append({"tipo": "SOLO_A", "criterio": "Sin contraparte en B", "confianza": 100, "categoria": m["_cat"],
                        "documento": "-".join(x for x in (m.get("serie"), m.get("numero")) if x) or None, "tercero": m.get("ruc"),
                        "lineas_a": [_resumen(m)], "lineas_b": [], "importe_a": _neto(m), "importe_b": CERO, "diferencia": -_neto(m),
                        "periodo_a": m.get("periodo"), "periodo_b": None, "clasificacion": "MOVIMIENTO_OMITIDO"})
    for m in solo_b:
        matches.append({"tipo": "SOLO_B", "criterio": "Sin contraparte en A", "confianza": 100, "categoria": m["_cat"],
                        "documento": "-".join(x for x in (m.get("serie"), m.get("numero")) if x) or None, "tercero": m.get("ruc"),
                        "lineas_a": [], "lineas_b": [_resumen(m)], "importe_a": CERO, "importe_b": _neto(m), "diferencia": _neto(m),
                        "periodo_a": None, "periodo_b": m.get("periodo"), "clasificacion": "PENDIENTE_INVESTIGACION"})
    # documentos
    docs = defaultdict(lambda: {"a": CERO, "b": CERO, "na": 0, "nb": 0, "periodos_a": set(), "periodos_b": set(), "tercero": None, "cat": None})
    for m in ma:
        if _doc(m):
            d = docs[(_doc(m), m["_cat"])]
            d["a"] += _neto(m)
            d["na"] += 1
            d["periodos_a"].add(m.get("periodo"))
            d["tercero"], d["cat"] = m.get("ruc"), m["_cat"]
    for m in mb:
        if _doc(m):
            d = docs[(_doc(m), m["_cat"])]
            d["b"] += _neto(m)
            d["nb"] += 1
            d["periodos_b"].add(m.get("periodo"))
            d["tercero"], d["cat"] = m.get("ruc"), m["_cat"]
    dups_b = {(x["tercero"], x["documento"]) for x in matches if x["tipo"] == "DUPLICADO"}
    resultados_doc = []
    for (k, cat), d in docs.items():
        doc = "-".join(x for x in (k[1].zfill(2) if k[1] else "", k[2], k[3]) if x)   # tipo SUNAT con dos dígitos
        if not d["na"]:
            est = "OMITIDO_EN_A"
        elif not d["nb"]:
            est = "OMITIDO_EN_B"
        elif (d["tercero"], f"{k[2]}-{k[3]}") in dups_b or d["b"] == 2 * d["a"] and d["nb"] > d["na"]:
            est = "DUPLICADO_EN_B"
        elif d["a"] != d["b"]:
            est = "DIFERENCIA"
        elif d["periodos_a"] != d["periodos_b"]:
            est = "DIFERENCIA_TEMPORAL"
        else:
            est = "COINCIDE"
        resultados_doc.append({"ambito": "MOVIMIENTOS", "categoria": cat, "tercero": k[0] or None, "documento": doc, "clave": js(k)[:160],
                               "importe_a": d["a"], "importe_b": d["b"], "diferencia": d["b"] - d["a"], "estado": est,
                               "detalle": {"lineas_a": d["na"], "lineas_b": d["nb"], "periodos_a": sorted(x for x in d["periodos_a"] if x is not None),
                                           "periodos_b": sorted(x for x in d["periodos_b"] if x is not None)}})
    comparables = [x for x in resultados_doc if x["estado"] not in ("OMITIDO_EN_A", "OMITIDO_EN_B")]
    estad = {"comparados": len(resultados_doc), "comparables": len(comparables), "coinciden": sum(1 for x in comparables if x["estado"] == "COINCIDE"),
             "omitidos": sum(1 for x in resultados_doc if x["estado"].startswith("OMITIDO")),
             "sugeridos": sum(1 for x in matches if x["tipo"] == "SUGERIDA"), "lineas_a": len(ma), "lineas_b": len(mb),
             "por_tipo": {t: sum(1 for x in matches if x["tipo"] == t) for t in ("EXACTA", "SUGERIDA", "UNO_A_VARIOS", "VARIOS_A_UNO", "SOLO_A", "SOLO_B", "DUPLICADO")}}
    temporal = defaultdict(lambda: CERO)
    hasta = op.get("hasta")
    if hasta:
        for x in matches:
            if x["clasificacion"] != "DIFERENCIA_TEMPORAL" or x["periodo_a"] is None or x["periodo_b"] is None:
                continue
            if x["periodo_a"] <= hasta < x["periodo_b"]:
                temporal[x["categoria"]] -= x["importe_a"]
            elif x["periodo_b"] <= hasta < x["periodo_a"]:
                temporal[x["categoria"]] += x["importe_b"]
    return {"coincidencias": matches, "documentos": resultados_doc, "estadisticas": estad, "temporal": dict(temporal)}


def saldos_desde_movimientos(movs: list[dict], hasta_periodo: int | None = None) -> list:
    """Filas de balance (por cuenta) a partir de movimientos, para comparar saldos cuando solo hay diarios."""
    from types import SimpleNamespace
    agg = defaultdict(lambda: [CERO, CERO, None])
    for m in movs:
        if hasta_periodo is not None and m.get("periodo") and m["periodo"] > hasta_periodo:
            continue
        a = agg[m["cuenta"]]
        a[0] += m["debe"]
        a[1] += m["haber"]
    return [SimpleNamespace(id=None, cuenta=c, descripcion=None, es_agregado=False, si=CERO, debe=d, haber=h, sf=d - h, saldo_me=None, moneda=None,
                            centro_costo=None, proyecto=None, documento_tercero=None, inv_activo=None, inv_pasivo=None, res_perdida=None,
                            res_ganancia=None, fun_perdida=None, fun_ganancia=None) for c, (d, h, _) in sorted(agg.items())]


def decimalizar(x: dict) -> dict:
    for k in ("importe_a", "importe_b", "diferencia"):
        x[k] = Decimal(str(x[k]))
    return x
