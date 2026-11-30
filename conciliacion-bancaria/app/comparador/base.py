"""Utilidades comunes del comparador: permisos por rol, bitácora encadenada, decimales, carga de proyectos."""
import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select

from app.compensacion.servicio import rol_de
from app.models import EventoComparacion, ProyectoComparacion, RevisionComparacion

CERO = Decimal("0")
C2 = Decimal("0.01")
CIEN = Decimal("100")

TODOS = {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "AUDITOR", "AUDITOR_EXTERNO", "GERENCIA", "CONSULTA", "TESORERO", "PLANILLAS",
         "CONSULTOR_ERP"}
PERMISOS = {
    "consultar": TODOS,
    "exportar": TODOS - {"CONSULTA", "TESORERO", "PLANILLAS"},
    "comparar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "AUDITOR", "CONSULTOR_ERP"},
    "homologar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "CONSULTOR_ERP"},
    "aprobar_homologacion": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR"},
    "clasificar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "AUDITOR"},
    "gestionar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "CONSULTOR_ERP"},
    "revisar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "AUDITOR"},
    "cerrar": {"ADMINISTRADOR", "SUPERVISOR"},
    "configurar": {"ADMINISTRADOR", "SUPERVISOR"},
    "parametrizacion": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "CONSULTOR_ERP"},
    "migracion": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "CONSULTOR_ERP"},
}


class SinPermiso(Exception):
    status = 403


class ErrorComparador(Exception):
    status = 422


class Conflicto(Exception):
    status = 409


def rol(db, empresa_id, usuario):
    return rol_de(db, empresa_id, usuario)[0]


def puede(db, empresa_id, usuario, accion) -> bool:
    return rol(db, empresa_id, usuario) in PERMISOS[accion]


def exigir(db, empresa_id, usuario, accion) -> str:
    r = rol(db, empresa_id, usuario)
    if r not in PERMISOS[accion]:
        raise SinPermiso(f"El usuario «{usuario}» ({r or 'sin rol en la empresa'}) no tiene permiso para: {accion.replace('_', ' ')}.")
    return r


def dec(v, q=C2) -> Decimal:
    if v is None or v == "":
        return CERO
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        raise ErrorComparador(f"Importe no válido: {v}")
    return d.quantize(q, rounding=ROUND_HALF_UP) if q else d


def js(v) -> str:
    return json.dumps(v, default=str, ensure_ascii=False, sort_keys=True)


def lj(t, defecto=None):
    if not t:
        return defecto if defecto is not None else {}
    return json.loads(t)


def h(*partes) -> str:
    return hashlib.sha256("|".join(str(p) for p in partes).encode()).hexdigest()


def evento(db, empresa_id, usuario, accion, entidad, entidad_id=None, detalle=None, rol_=None) -> None:
    previo = db.scalar(select(EventoComparacion.hash).where(EventoComparacion.empresa_id == empresa_id)
                       .order_by(EventoComparacion.id.desc()).limit(1))
    det = js(detalle) if detalle is not None else None
    base = f"{previo}|{empresa_id}|{usuario}|{rol_}|{accion}|{entidad}|{entidad_id}|{det}"
    db.add(EventoComparacion(empresa_id=empresa_id, usuario=usuario or "sistema", rol=rol_, accion=accion, entidad=entidad,
                             entidad_id=entidad_id, detalle=det, hash_anterior=previo, hash=hashlib.sha256(base.encode()).hexdigest()))
    db.flush()


def verificar_bitacora(db, empresa_id) -> dict:
    previo, n = None, 0
    for e in db.scalars(select(EventoComparacion).where(EventoComparacion.empresa_id == empresa_id).order_by(EventoComparacion.id)):
        base = f"{previo}|{e.empresa_id}|{e.usuario}|{e.rol}|{e.accion}|{e.entidad}|{e.entidad_id}|{e.detalle}"
        if e.hash_anterior != previo or hashlib.sha256(base.encode()).hexdigest() != e.hash:
            return {"integra": False, "eventos": n, "primer_evento_alterado": e.id}
        previo, n = e.hash, n + 1
    return {"integra": True, "eventos": n, "ultimo_hash": previo}


def hist(db, empresa_id, entidad, eid, usuario, rol_, de=None, a=None, comentario=None):
    db.add(RevisionComparacion(empresa_id=empresa_id, entidad=entidad, entidad_id=eid, de_estado=de, a_estado=a, comentario=comentario,
                               usuario=usuario, rol=rol_))


def proyecto(db, empresa_id, pid) -> ProyectoComparacion:
    p = db.get(ProyectoComparacion, pid)
    if not p or p.empresa_id != empresa_id:
        raise LookupError("Comparación no encontrada")
    return p


def pct(a: Decimal, base: Decimal):
    """Variación porcentual = (a − base) / |base| × 100. Base cero → no aplicable (None).
    Convención para saldos negativos: se divide entre el valor absoluto de la base, de modo que el signo del porcentaje
    indica la dirección del cambio del importe con signo (un pasivo −100 → −150 es una variación de −50 %)."""
    if not base:
        return None
    return ((a - base) / abs(base) * CIEN).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
