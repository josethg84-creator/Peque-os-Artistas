"""Homologación de planes de cuentas y dimensiones entre sistemas.

Reglas uno a uno, uno a varios, varios a uno y varios a varios (esta última con justificación obligatoria). Solo las reglas
APROBADAS y vigentes se aplican; las sugerencias deben revisarse. Cada aprobación genera una versión inmutable del conjunto.

Sin duplicar importes: las cuentas conectadas por reglas forman una CATEGORÍA HOMOLOGADA (componente conexo); cada cuenta
pertenece a una sola categoría, de modo que su saldo se cuenta una vez. Una misma cuenta no puede estar en dos reglas
aprobadas del mismo lado. La distribución porcentual (uno a varios) solo se usa para el detalle por cuenta de destino; sin
información suficiente la porción queda «pendiente de asignación» y la comparación se hace a nivel de la categoría."""
import hashlib
from datetime import date

from sqlalchemy import select

from app.comparador.base import CIEN, Conflicto, ErrorComparador, SinPermiso, dec, evento, exigir, hist, js, lj
from app.models import (AprobacionHomologacion, ConjuntoHomologacion, ReglaDimension, ReglaHomologacion, VersionHomologacion)


def tipo_de(a: list, b: list) -> str:
    return {(True, True): "UNO_A_UNO", (True, False): "UNO_A_VARIOS", (False, True): "VARIOS_A_UNO"}.get((len(a) == 1, len(b) == 1), "VARIOS_A_VARIOS")


def crear_conjunto(db, empresa_id, usuario, d: dict) -> ConjuntoHomologacion:
    r = exigir(db, empresa_id, usuario, "homologar")
    if not (d.get("nombre") or "").strip():
        raise ErrorComparador("Indique el nombre del conjunto de homologación.")
    s = ConjuntoHomologacion(empresa_id=empresa_id, nombre=d["nombre"].strip(), sistema_a=d.get("sistema_a"), sistema_b=d.get("sistema_b"), usuario=usuario)
    db.add(s)
    db.flush()
    evento(db, empresa_id, usuario, "CREAR_HOMOLOGACION", "homologacion", s.id, {"nombre": s.nombre}, r)
    return s


def cargar_conjunto(db, empresa_id, sid) -> ConjuntoHomologacion:
    s = db.get(ConjuntoHomologacion, sid)
    if not s or s.empresa_id != empresa_id:
        raise LookupError("Conjunto de homologación no encontrado")
    return s


def _conflictos(db, set_id, a, b, excluir_id=None):
    """Una cuenta solo puede estar en una regla aprobada por lado (evita contar dos veces su saldo)."""
    out = []
    for x in db.scalars(select(ReglaHomologacion).where(ReglaHomologacion.set_id == set_id, ReglaHomologacion.estado == "APROBADA")):
        if x.id == excluir_id:
            continue
        ca = set(lj(x.cuentas_origen, []))
        if ca & set(a):
            out.append(f"origen {', '.join(sorted(ca & set(a)))} ya está en la regla #{x.id}")
    return out


def crear_regla(db, empresa_id, usuario, set_id, d: dict, conocidas: tuple[set, set] | None = None, estado="PENDIENTE") -> ReglaHomologacion:
    r = exigir(db, empresa_id, usuario, "homologar")
    s = cargar_conjunto(db, empresa_id, set_id)
    a = [str(x).strip() for x in d.get("cuentas_origen") or [] if str(x).strip()]
    b = [str(x).strip() for x in d.get("cuentas_destino") or [] if str(x).strip()]
    if not a or not b:
        raise ErrorComparador("Indique al menos una cuenta de origen y una de destino.")
    if len(set(a)) != len(a) or len(set(b)) != len(b):
        raise ErrorComparador("Cuentas repetidas en la regla.")
    if conocidas:   # no se inventan cuentas: deben existir en las fuentes
        fa = [x for x in a if x not in conocidas[0]]
        fb = [x for x in b if x not in conocidas[1]]
        if fa or fb:
            raise ErrorComparador("Cuentas que no existen en las fuentes: " + ", ".join([f"A:{x}" for x in fa] + [f"B:{x}" for x in fb]) + ".")
    tipo = tipo_de(a, b)
    just = (d.get("justificacion") or "").strip()
    if tipo == "VARIOS_A_VARIOS" and len(just) < 20:
        raise ErrorComparador("Una relación de varias cuentas a varias requiere una regla justificada (mínimo 20 caracteres).")
    dist = (d.get("regla_distribucion") or "AGRUPADA").upper()
    if dist not in ("AGRUPADA", "PORCENTAJE", "PENDIENTE"):
        raise ErrorComparador("Regla de distribución no válida.")
    pcts = None
    if dist == "PORCENTAJE":
        if tipo != "UNO_A_VARIOS":
            raise ErrorComparador("La distribución porcentual aplica a relaciones de una cuenta a varias.")
        pcts = {k: str(dec(v, None)) for k, v in (d.get("porcentajes") or {}).items()}
        if set(pcts) != set(b) or sum(dec(v, None) for v in pcts.values()) != CIEN:
            raise ErrorComparador("Los porcentajes deben cubrir todas las cuentas de destino y sumar 100.")
    x = ReglaHomologacion(set_id=s.id, cuentas_origen=js(a), cuentas_destino=js(b), descripcion=d.get("descripcion"), tipo=tipo,
                          regla_distribucion=dist, porcentajes=js(pcts) if pcts else None,
                          vigente_desde=_f(d.get("vigente_desde")), vigente_hasta=_f(d.get("vigente_hasta")), justificacion=just or None,
                          responsable=d.get("responsable") or usuario, estado=estado, confianza=d.get("confianza"),
                          nivel_sugerencia=d.get("nivel_sugerencia"), motivos=js(d.get("motivos")) if d.get("motivos") else None, usuario=usuario)
    db.add(x)
    db.flush()
    hist(db, empresa_id, "MAPEO", x.id, usuario, r, None, estado, just or None)
    evento(db, empresa_id, usuario, "CREAR_EQUIVALENCIA", "homologacion", x.id, {"set": s.id, "a": a, "b": b, "tipo": tipo, "estado": estado}, r)
    return x


def _f(v):
    return date.fromisoformat(v) if isinstance(v, str) and v else (v or None)


def decidir(db, empresa_id, usuario, rule_id, decision: str, comentario: str | None = None) -> ReglaHomologacion:
    """Aprobar, rechazar o retirar una equivalencia. Quien la propone no la aprueba. Cada aprobación versiona el conjunto."""
    r = exigir(db, empresa_id, usuario, "aprobar_homologacion")
    x = db.get(ReglaHomologacion, rule_id)
    if not x:
        raise LookupError("Equivalencia no encontrada")
    s = cargar_conjunto(db, empresa_id, x.set_id)
    if decision not in ("APROBADA", "RECHAZADA", "RETIRADA"):
        raise ErrorComparador("Decisión no válida.")
    if decision == "APROBADA":
        if x.estado not in ("PENDIENTE", "SUGERIDA"):
            raise ErrorComparador(f"La equivalencia está {x.estado.lower()}.")
        if usuario.lower() == x.usuario.lower():
            raise SinPermiso("Quien propone la equivalencia no puede aprobarla (separación de funciones).")
        if x.estado == "SUGERIDA" and not (comentario or x.justificacion):
            raise ErrorComparador("Una sugerencia automática se aprueba solo con la revisión documentada (comentario).")
        c = _conflictos(db, s.id, lj(x.cuentas_origen), lj(x.cuentas_destino))
        if c:
            raise Conflicto("La equivalencia duplicaría importes: " + "; ".join(c) + ".")
    if decision == "RETIRADA" and x.estado != "APROBADA":
        raise ErrorComparador("Solo se retiran equivalencias aprobadas.")
    if decision in ("RECHAZADA", "RETIRADA") and len((comentario or "").strip()) < 10:
        raise ErrorComparador("Indique el motivo (mínimo 10 caracteres).")
    de = x.estado
    x.estado = decision
    x.lock_version += 1
    db.add(AprobacionHomologacion(rule_id=x.id, decision=decision, comentario=comentario, usuario=usuario))
    hist(db, empresa_id, "MAPEO", x.id, usuario, r, de, decision, comentario)
    db.flush()
    if decision in ("APROBADA", "RETIRADA"):
        versionar(db, s, usuario, f"{decision.lower()} #{x.id}")
    evento(db, empresa_id, usuario, f"EQUIVALENCIA_{decision}", "homologacion", x.id, {"set": s.id, "version": s.version_actual}, r)
    return x


def versionar(db, s: ConjuntoHomologacion, usuario, motivo) -> VersionHomologacion:
    reglas = [regla_dict(x) for x in db.scalars(select(ReglaHomologacion).where(ReglaHomologacion.set_id == s.id, ReglaHomologacion.estado == "APROBADA")
                                                 .order_by(ReglaHomologacion.id))]
    dims = [{"dimension": x.dimension, "a": x.valor_a, "b": x.valor_b} for x in db.scalars(
        select(ReglaDimension).where(ReglaDimension.set_id == s.id, ReglaDimension.estado == "APROBADA"))]
    cont = js({"reglas": reglas, "dimensiones": dims})
    s.version_actual += 1
    v = VersionHomologacion(set_id=s.id, version=s.version_actual, contenido=cont, hash=hashlib.sha256(cont.encode()).hexdigest(), motivo=motivo,
                            usuario=usuario)
    db.add(v)
    db.flush()
    return v


def regla_dict(x: ReglaHomologacion) -> dict:
    return {"id": x.id, "a": lj(x.cuentas_origen, []), "b": lj(x.cuentas_destino, []), "tipo": x.tipo, "distribucion": x.regla_distribucion,
            "porcentajes": lj(x.porcentajes) if x.porcentajes else None, "vigente_desde": x.vigente_desde, "vigente_hasta": x.vigente_hasta,
            "descripcion": x.descripcion, "justificacion": x.justificacion}


def reglas_vigentes(db, set_id, version: int | None, fecha: date | None) -> list[dict]:
    """Reglas aprobadas de una versión (por defecto la vigente), filtradas por vigencia a la fecha de corte."""
    if not set_id:
        return []
    s = db.get(ConjuntoHomologacion, set_id)
    v = db.scalar(select(VersionHomologacion).where(VersionHomologacion.set_id == set_id, VersionHomologacion.version == (version or s.version_actual)))
    reglas = lj(v.contenido)["reglas"] if v else []
    out = []
    for x in reglas:
        d0 = _f(x.get("vigente_desde"))
        d1 = _f(x.get("vigente_hasta"))
        if fecha and ((d0 and d0 > fecha) or (d1 and d1 < fecha)):
            continue
        out.append(x)
    return out


def dimensiones_vigentes(db, set_id, version=None) -> dict:
    if not set_id:
        return {}
    s = db.get(ConjuntoHomologacion, set_id)
    v = db.scalar(select(VersionHomologacion).where(VersionHomologacion.set_id == set_id, VersionHomologacion.version == (version or s.version_actual)))
    out: dict = {}
    for x in (lj(v.contenido).get("dimensiones", []) if v else []):
        out.setdefault(x["dimension"], {})[x["a"]] = x["b"]
    return out


class Categorias:
    """Agrupa cuentas A y B en categorías homologadas (componentes conexos de las reglas aprobadas)."""

    def __init__(self, reglas: list[dict], codigos_a: set, codigos_b: set, identidad: bool):
        self.padre: dict = {}
        self.regla_de: dict = {}
        for r in reglas:
            nodos = [f"A:{c}" for c in r["a"]] + [f"B:{c}" for c in r["b"]]
            for n in nodos:
                self.padre.setdefault(n, n)
                self.regla_de.setdefault(n, r)
            for n in nodos[1:]:
                self._unir(nodos[0], n)
        if identidad:   # misma estructura de plan (p. ej. periodos del mismo sistema): el mismo código es la misma cuenta
            for c in codigos_a & codigos_b:
                if f"A:{c}" not in self.padre and f"B:{c}" not in self.padre:
                    self.padre[f"A:{c}"] = f"A:{c}"
                    self.padre[f"B:{c}"] = f"A:{c}"
        self.miembros: dict = {}
        for n in list(self.padre):
            self.miembros.setdefault(self._raiz(n), []).append(n)
        self.clave: dict = {}
        for raiz, ms in self.miembros.items():
            a = sorted(m[2:] for m in ms if m.startswith("A:"))
            b = sorted(m[2:] for m in ms if m.startswith("B:"))
            k = a[0] if len(a) == 1 and (b == a or len(b) == 1 and b[0] == a[0]) else (" + ".join(a) + " ⇄ " + " + ".join(b))
            for m in ms:
                self.clave[m] = k[:120]

    def _raiz(self, n):
        while self.padre[n] != n:
            self.padre[n] = self.padre[self.padre[n]]
            n = self.padre[n]
        return n

    def _unir(self, x, y):
        rx, ry = self._raiz(x), self._raiz(y)
        if rx != ry:
            self.padre[ry] = rx

    def de(self, lado: str, cuenta: str) -> str | None:
        return self.clave.get(f"{lado}:{cuenta}")

    def regla(self, lado: str, cuenta: str) -> dict | None:
        return self.regla_de.get(f"{lado}:{cuenta}")


# ------------------------------------------------------------------ dimensiones (centros de costo, proyectos…)
def regla_dimension(db, empresa_id, usuario, set_id, d: dict) -> ReglaDimension:
    r = exigir(db, empresa_id, usuario, "homologar")
    cargar_conjunto(db, empresa_id, set_id)
    if not d.get("valor_a") or not d.get("valor_b"):
        raise ErrorComparador("Indique el valor de origen y de destino.")
    x = db.scalar(select(ReglaDimension).where(ReglaDimension.set_id == set_id, ReglaDimension.dimension == d["dimension"],
                                               ReglaDimension.valor_a == d["valor_a"]))
    x = x or ReglaDimension(set_id=set_id, dimension=d["dimension"], valor_a=d["valor_a"], usuario=usuario)
    x.valor_b, x.justificacion, x.estado, x.aprobado_por = d["valor_b"], d.get("justificacion"), "PENDIENTE", None
    db.add(x)
    db.flush()
    evento(db, empresa_id, usuario, "EQUIVALENCIA_DIMENSION", "dimension", x.id, d, r)
    return x


def aprobar_dimension(db, empresa_id, usuario, did) -> ReglaDimension:
    r = exigir(db, empresa_id, usuario, "aprobar_homologacion")
    x = db.get(ReglaDimension, did)
    if not x:
        raise LookupError("Equivalencia de dimensión no encontrada")
    s = cargar_conjunto(db, empresa_id, x.set_id)
    if usuario.lower() == x.usuario.lower():
        raise SinPermiso("Quien propone la equivalencia no puede aprobarla.")
    x.estado, x.aprobado_por = "APROBADA", usuario
    db.flush()
    versionar(db, s, usuario, f"dimensión {x.dimension} {x.valor_a}")
    evento(db, empresa_id, usuario, "APROBAR_DIMENSION", "dimension", x.id, {"set": s.id}, r)
    return x
