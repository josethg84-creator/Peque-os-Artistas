"""Sugerencias de homologación con nivel de confianza.

Señales: coincidencia de código, jerarquía PCGE (misma cuenta o subcuenta), descripción (similitud textual), naturaleza /
elemento contable, clasificación financiera, historial de equivalencias aprobadas de la empresa, dimensiones y patrón de saldos.
Niveles: EXACTA (≥ 90), PROBABLE (≥ 70), PARCIAL (≥ 45), SIN_EQUIVALENCIA. La similitud textual por sí sola nunca supera
PROBABLE y no prueba la equivalencia contable: toda sugerencia se revisa y aprueba antes de aplicarse.

Para planes grandes se usan índices (código, prefijos y palabras) en lugar de comparar todas las parejas."""
import difflib
import re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from app.analisis import pcge
from app.comparador.base import lj
from app.importers.normalizacion import normalizar_texto
from app.models import ConjuntoHomologacion, ReglaHomologacion

VACIAS = {"DE", "DEL", "LA", "LAS", "LOS", "Y", "E", "POR", "A", "EN", "EL", "OTROS", "OTRAS", "CTA", "CUENTA", "CUENTAS"}


def _tokens(t):
    return {w for w in re.findall(r"[A-Z0-9]+", normalizar_texto(t or "")) if w not in VACIAS and len(w) > 2}


def similitud(a, b) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    jac = len(ta & tb) / len(ta | tb)
    # coincidencia parcial de palabras (MOVILIDAD ~ MOVILIDADES, TRANSPORTE ⊂ TRANSPORTES)
    pref = sum(1 for x in ta if any(x[:5] == y[:5] for y in tb)) / max(len(ta), 1)
    seq = difflib.SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(max(jac, (pref + seq) / 2), 3)


def nivel(conf: int) -> str:
    return "EXACTA" if conf >= 90 else "PROBABLE" if conf >= 70 else "PARCIAL" if conf >= 45 else "SIN_EQUIVALENCIA"


def sugerir(db, empresa_id, set_id, cuentas_a: dict, cuentas_b: dict, max_por_cuenta=3) -> dict:
    """cuentas_*: {codigo: {"descripcion", "sf"}}. Devuelve {sugerencias, sin_equivalencia, grupos}."""
    historial = defaultdict(set)
    for x in db.scalars(select(ReglaHomologacion).join(ConjuntoHomologacion, ConjuntoHomologacion.id == ReglaHomologacion.set_id)
                        .where(ConjuntoHomologacion.empresa_id == empresa_id, ReglaHomologacion.estado == "APROBADA")):
        for a in lj(x.cuentas_origen, []):
            historial[a] |= set(lj(x.cuentas_destino, []))
    ya = set()
    if set_id:
        for x in db.scalars(select(ReglaHomologacion).where(ReglaHomologacion.set_id == set_id, ReglaHomologacion.estado.in_(("APROBADA", "PENDIENTE")))):
            ya |= set(lj(x.cuentas_origen, []))
    por_pref = defaultdict(list)
    por_token = defaultdict(set)
    for c, d in cuentas_b.items():
        for n in (2, 3, 4):
            por_pref[c[:n]].append(c)
        for t in _tokens(d.get("descripcion")):
            por_token[t].add(c)
    sug, sin = [], []
    for ca, da in cuentas_a.items():
        if ca in ya:
            continue
        cands = set()
        if ca in cuentas_b:
            cands.add(ca)
        cands |= historial.get(ca, set()) & set(cuentas_b)
        for n in (4, 3):
            cands |= set(por_pref.get(ca[:n], [])[:40])
        for t in _tokens(da.get("descripcion")):
            if len(por_token[t]) <= 60:
                cands |= por_token[t]
        puntuadas = []
        for cb in cands:
            db_ = cuentas_b[cb]
            motivos, conf = [], 0
            sim = similitud(da.get("descripcion"), db_.get("descripcion"))
            if ca == cb:
                conf, motivos = 85, ["Mismo código de cuenta"]
                if sim >= 0.5:
                    conf += 10
                    motivos.append(f"Descripción similar ({sim:.0%})")
            else:
                if cb in historial.get(ca, set()):
                    conf += 55
                    motivos.append("Equivalencia aprobada anteriormente en la empresa")
                comun = len(_prefijo(ca, cb))
                if comun >= 4:
                    conf += 30
                    motivos.append(f"Misma divisionaria PCGE ({ca[:4]})")
                elif comun >= 3:
                    conf += 22
                    motivos.append(f"Misma subcuenta PCGE ({ca[:3]})")
                elif comun >= 2:
                    conf += 12
                    motivos.append(f"Misma cuenta PCGE ({ca[:2]})")
                if sim >= 0.85:
                    conf += 35
                    motivos.append(f"Descripción muy similar ({sim:.0%}) — indicio, no prueba de equivalencia")
                elif sim >= 0.55:
                    conf += 20
                    motivos.append(f"Descripción parecida ({sim:.0%}) — indicio, no prueba de equivalencia")
            if ca[:1] != cb[:1]:
                conf -= 40
                motivos.append("Distinto elemento contable")
            elif pcge.perfil(ca).clave != pcge.perfil(cb).clave:
                conf -= 15
                motivos.append("Distinta clasificación financiera")
            if da.get("naturaleza") and db_.get("naturaleza") and da["naturaleza"] != db_["naturaleza"]:
                conf -= 20
                motivos.append("Distinta naturaleza")
            sa, sb = Decimal(str(da.get("sf") or 0)), Decimal(str(db_.get("sf") or 0))
            if sa and sb and abs(sa - sb) <= abs(sa) / 100:
                conf += 10
                motivos.append("Saldo similar")
            if ca != cb and cb not in historial.get(ca, set()) and comun < 2:
                conf = min(conf, 75)          # la similitud textual sola no llega a EXACTA
            conf = max(0, min(conf, 99))
            if conf >= 45:
                puntuadas.append((conf, cb, motivos))
        puntuadas.sort(key=lambda x: (-x[0], x[1]))
        if not puntuadas:
            sin.append({"cuenta": ca, "descripcion": da.get("descripcion"), "nivel": "SIN_EQUIVALENCIA"})
        for conf, cb, motivos in puntuadas[:max_por_cuenta]:
            sug.append({"a": [ca], "b": [cb], "descripcion_a": da.get("descripcion"), "descripcion_b": cuentas_b[cb].get("descripcion"),
                        "confianza": conf, "nivel": nivel(conf), "motivos": motivos})
    # varias a una: subcuentas de A cuyo grupo corresponde a una sola cuenta de B (p. ej. 631101/631102/631103 → 631100)
    grupos = []
    por_raiz = defaultdict(list)
    for ca in cuentas_a:
        if ca not in cuentas_b and ca not in ya:
            por_raiz[ca[:4]].append(ca)
    for raiz, cs in por_raiz.items():
        if len(cs) < 2:
            continue
        destinos = [cb for cb in por_pref.get(raiz, []) if cb not in cuentas_a]
        if len(destinos) == 1:
            cb = destinos[0]
            sa = sum(Decimal(str(cuentas_a[c].get("sf") or 0)) for c in cs)
            sb = Decimal(str(cuentas_b[cb].get("sf") or 0))
            sims = [similitud(cuentas_a[c].get("descripcion"), cuentas_b[cb].get("descripcion")) for c in cs]
            conf = 60 + (20 if sa == sb else 0) + (10 if max(sims) >= 0.5 else 0)
            grupos.append({"a": sorted(cs), "b": [cb], "tipo": "VARIOS_A_UNO", "confianza": conf, "nivel": nivel(conf),
                           "motivos": [f"Subcuentas {raiz}xx de A y una sola cuenta {cb} en B", "Suma de saldos igual" if sa == sb else
                                       f"Suma de saldos A {sa:,.2f} vs B {sb:,.2f}"]})
    return {"sugerencias": sug, "sin_equivalencia": sin, "grupos": grupos,
            "nota": "Las sugerencias son indicios (código, jerarquía, descripción, saldos, historial); requieren revisión y aprobación."}


def _prefijo(a, b):
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return a[:n]
