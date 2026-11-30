"""Clasificación SUGERIDA de diferencias y tolerancias.

Las causas son sugerencias basadas en patrones verificables (signo invertido, importe duplicado, cuenta omitida, pares de
diferencias opuestas dentro del mismo elemento, saldos en moneda extranjera iguales…); nunca se presentan como causas
confirmadas. «Error confirmado» solo lo asigna un usuario con justificación documentada. Las diferencias dentro de tolerancia
se clasifican como tales y SIGUEN VISIBLES; no se compensan diferencias de cuentas distintas."""
from decimal import Decimal

from sqlalchemy import select

from app.comparador.base import CERO, lj
from app.models import ToleranciaComparacion

REDONDEO = Decimal("0.10")


class Tolerancias:
    def __init__(self, db, empresa_id, proyecto):
        filas = list(db.scalars(select(ToleranciaComparacion).where(ToleranciaComparacion.empresa_id == empresa_id,
                                                                     ToleranciaComparacion.vigente.is_(True))))
        g = next((x for x in filas if x.ambito == "GLOBAL"), None)
        self.monto = proyecto.tolerancia_monto if proyecto.tolerancia_monto else (g.monto if g and g.monto else CERO)
        self.pct = proyecto.tolerancia_pct if proyecto.tolerancia_pct else (g.porcentaje if g and g.porcentaje else CERO)
        self.cuentas = sorted([(x.clave, x) for x in filas if x.ambito == "CUENTA"], key=lambda t: -len(t[0]))
        self.monedas = {x.clave: x for x in filas if x.ambito == "MONEDA"}
        self.tipos = {x.clave: x for x in filas if x.ambito == "TIPO"}
        mg = next((x for x in filas if x.ambito == "MATERIALIDAD_GLOBAL"), None)
        self.materialidad = mg.monto if mg and mg.monto else None
        self.mat_esp = sorted([(x.clave, x.monto) for x in filas if x.ambito == "MATERIALIDAD_ESPECIFICA" and x.monto], key=lambda t: -len(t[0]))
        self.redondeo = Decimal(str(lj(proyecto.opciones).get("umbral_redondeo", REDONDEO)))

    def de(self, cuenta: str, moneda: str | None = None, tipo: str | None = None) -> tuple[Decimal, Decimal]:
        for pref, x in self.cuentas:
            if cuenta and cuenta.startswith(pref):
                return x.monto or CERO, x.porcentaje or CERO
        if moneda and moneda in self.monedas:
            x = self.monedas[moneda]
            return x.monto or CERO, x.porcentaje or CERO
        if tipo and tipo in self.tipos:
            x = self.tipos[tipo]
            return x.monto or CERO, x.porcentaje or CERO
        return self.monto, self.pct

    def dentro(self, dif: Decimal, base: Decimal, cuenta: str, moneda=None, tipo=None) -> bool:
        m, p = self.de(cuenta, moneda, tipo)
        if dif == 0:
            return True
        if m and abs(dif) <= m:
            return True
        return bool(p and base and abs(dif) / abs(base) * 100 <= p)

    def material(self, dif: Decimal, cuenta: str) -> bool:
        for pref, m in self.mat_esp:
            if cuenta and cuenta.startswith(pref):
                return abs(dif) >= m
        return bool(self.materialidad and abs(dif) >= self.materialidad)


def clasificar(r: dict, tol: Tolerancias) -> None:
    """r: resultado de una categoría (importes A/B y diferencias). Completa estado, clasificación, patrón y causa sugerida."""
    d = r["dif_sf"]
    difs = [r["dif_si"], r["dif_debe"], r["dif_haber"], d]
    base = r["sf_a"] if r["sf_a"] else r["sf_b"]
    r["material"] = tol.material(d, r["categoria"])
    if r["estado"] == "SIN_EQUIVALENCIA":
        r["clasificacion"], r["causa_sugerida"] = "DIFERENCIA_HOMOLOGACION", "Cuenta sin equivalencia aprobada: su saldo no se compara hasta homologarla."
        return
    if all(x == 0 for x in difs):
        r["estado"], r["clasificacion"] = "COINCIDE", "SIN_DIFERENCIA"
        return
    if r["estado"] not in ("SOLO_A", "SOLO_B"):
        r["estado"] = "DIFERENCIA"
    if r.get("patron") == "OMITIDA":
        r["clasificacion"], r["causa_sugerida"] = "MOVIMIENTO_OMITIDO", "La cuenta tiene saldo en la fuente A y no figura en la fuente B (cuenta omitida)."
        return
    if r.get("patron") == "SOLO_B":
        r["clasificacion"], r["causa_sugerida"] = "PENDIENTE_INVESTIGACION", "La cuenta figura solo en la fuente B."
        return
    max_dif = max(abs(x) for x in difs)
    if max_dif <= tol.redondeo:
        r["clasificacion"], r["dentro_tolerancia"] = "DIFERENCIA_REDONDEO", True
        r["causa_sugerida"] = f"Diferencia menor o igual a {tol.redondeo} (redondeo)."
        return
    if all(tol.dentro(x, base, r["categoria"], r.get("moneda")) for x in difs):
        r["clasificacion"], r["dentro_tolerancia"] = "DENTRO_TOLERANCIA", True
        r["causa_sugerida"] = "Diferencia dentro de la tolerancia configurada (se mantiene visible)."
        return
    if r["sf_a"] and r["sf_b"] == -r["sf_a"]:
        r["patron"], r["clasificacion"] = "SIGNO_INVERTIDO", "PENDIENTE_INVESTIGACION"
        r["causa_sugerida"] = "El saldo de B es el de A con signo invertido (posible inversión debe/haber en la migración)."
        return
    if r.get("duplicada_b") or (r["sf_a"] and r["sf_b"] == 2 * r["sf_a"]):
        r["patron"] = r.get("patron") or "IMPORTE_DUPLICADO"
        r["clasificacion"] = "MOVIMIENTO_DUPLICADO_POTENCIAL"
        r["causa_sugerida"] = ("La cuenta aparece repetida en la fuente B." if r.get("duplicada_b")
                               else "El saldo de B duplica al de A (posible registro duplicado).")
        return
    if r.get("me_a") is not None and r.get("me_b") is not None and r["me_a"] == r["me_b"] and r["me_a"] != 0:
        r["clasificacion"], r["patron"] = "DIFERENCIA_MONEDA", "TIPO_CAMBIO"
        r["causa_sugerida"] = "El saldo en moneda extranjera coincide; difiere su conversión (tipo de cambio distinto)."
        return
    if r.get("alcance_b") is False:
        r["clasificacion"] = "DIFERENCIA_ALCANCE"
        r["causa_sugerida"] = "El elemento contable no forma parte del alcance de la fuente B (balance parcial)."
        return
    if r["dif_si"] and r["dif_si"] == d and not r["dif_debe"] and not r["dif_haber"]:
        r["patron"] = "SALDO_INICIAL"
        r["clasificacion"] = "PENDIENTE_INVESTIGACION"
        r["causa_sugerida"] = "La diferencia proviene íntegramente del saldo inicial."
        return
    r["clasificacion"] = "PENDIENTE_INVESTIGACION"
    if r["dif_debe"] and not r["dif_haber"]:
        r["causa_sugerida"] = "Diferencia en los movimientos del debe."
    elif r["dif_haber"] and not r["dif_debe"]:
        r["causa_sugerida"] = "Diferencia en los movimientos del haber."


def reclasificaciones(resultados: list[dict]) -> None:
    """Pares de diferencias opuestas e iguales dentro del mismo elemento sugieren una reclasificación (no se compensan:
    cada cuenta conserva su diferencia; solo se sugiere la causa)."""
    pend = [r for r in resultados if r["clasificacion"] == "PENDIENTE_INVESTIGACION" and not r.get("patron") and r["dif_sf"]]
    usados = set()
    for i, r in enumerate(pend):
        if i in usados:
            continue
        for j in range(i + 1, len(pend)):
            s = pend[j]
            if j in usados or s["elemento"] != r["elemento"]:
                continue
            if s["dif_sf"] == -r["dif_sf"]:
                for x, y in ((r, s), (s, r)):
                    x["clasificacion"], x["patron"] = "RECLASIFICACION", "PAR_OPUESTO"
                    x["causa_sugerida"] = (f"Diferencia opuesta e igual en {y['categoria']} (mismo elemento): posible reclasificación entre "
                                           "cuentas. Sugerencia, no causa confirmada.")
                usados |= {i, j}
                break


def temporales(resultados: list[dict], temporal_por_categoria: dict) -> None:
    """Si la diferencia de la cuenta se explica por documentos registrados en otro periodo (comparación de movimientos)."""
    for r in resultados:
        t = temporal_por_categoria.get(r["categoria"])
        if t and r["clasificacion"] == "PENDIENTE_INVESTIGACION" and t == r["dif_sf"]:
            r["clasificacion"], r["patron"] = "DIFERENCIA_TEMPORAL", "CORTE"
            r["causa_sugerida"] = "La diferencia coincide con documentos registrados en un periodo distinto en cada sistema (corte)."
