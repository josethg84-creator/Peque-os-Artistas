"""Lectura (solo lectura) de la información original: asientos, saldos por cuenta, tercero, moneda y dimensión.

Reutiliza las fuentes de la fase 3 (`analisis.saldos.fuentes`) para no duplicar diario y mayor ni la apertura."""
import threading
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import and_, func, select

from app.analisis import saldos as s3
from app.models import LineaDiario, SaldoCuenta
from app.regularizacion.base import CERO, C2

CIEN = Decimal("100")


def clave_asiento(x: LineaDiario) -> str:
    return f"{x.lote_id}:{x.periodo}:{x.subdiario or ''}:{x.numero_asiento or ''}"


def asiento_de_linea(db, empresa_id, linea_id) -> list[LineaDiario]:
    x = db.get(LineaDiario, linea_id)
    if not x or x.empresa_id != empresa_id:
        raise LookupError("Línea original no encontrada")
    return asiento(db, empresa_id, clave_asiento(x))


def asiento(db, empresa_id, clave: str) -> list[LineaDiario]:
    lote, periodo, sub, num = clave.split(":", 3)
    q = select(LineaDiario).where(LineaDiario.empresa_id == empresa_id, LineaDiario.lote_id == int(lote),
                                  LineaDiario.numero_asiento == (num or None))
    q = q.where(LineaDiario.periodo == int(periodo)) if periodo not in ("", "None") else q.where(LineaDiario.periodo.is_(None))
    q = q.where(LineaDiario.subdiario == sub) if sub else q.where(LineaDiario.subdiario.is_(None))
    ls = list(db.scalars(q.order_by(LineaDiario.numero_linea, LineaDiario.id)))
    if not ls:
        raise LookupError("Asiento original no encontrado")
    return ls


def saldos(db, empresa_id, ejercicio, hasta, prefijos=None, por=("cuenta",), filtro=None) -> dict[tuple, dict]:
    """Saldo acumulado al cierre del periodo `hasta`, agrupado por las columnas `por` de LineaDiario
    (cuenta, documento_tercero, moneda, centro_costo, proyecto…). Devuelve {clave: {mn, me, n}} con mn/me con signo
    (positivo deudor). Incluye la apertura del ejercicio (saldos iniciales o periodo 00)."""
    f = s3.fuentes(db, empresa_id, ejercicio)
    cond = f.filtro_lineas(0 if f.apertura == "DIARIO_00" else 1, hasta, incluir_apertura_diario=f.apertura == "DIARIO_00")
    cols = [getattr(LineaDiario, c) for c in por]
    q = select(*cols, s3.cent(LineaDiario.debe_mn) - s3.cent(LineaDiario.haber_mn), s3.cent(LineaDiario.debe_me) - s3.cent(LineaDiario.haber_me),
               func.count()).where(cond)
    if prefijos:
        from sqlalchemy import or_
        q = q.where(or_(*[LineaDiario.cuenta.like(p + "%") for p in prefijos]))
    if filtro is not None:
        q = q.where(filtro)
    out: dict[tuple, dict] = defaultdict(lambda: {"mn": CERO, "me": CERO, "n": 0})
    for r in db.execute(q.group_by(*cols)):
        k = tuple(r[:len(por)])
        out[k]["mn"] += s3.dec(r[-3])
        out[k]["me"] += s3.dec(r[-2])
        out[k]["n"] += r[-1]
    if f.apertura == "SALDOS_INICIALES" and f.lotes_apertura:
        mapa = {"cuenta": SaldoCuenta.cuenta, "documento_tercero": SaldoCuenta.documento_tercero, "moneda": SaldoCuenta.moneda}
        if all(c in mapa for c in por):
            qa = select(*[mapa[c] for c in por], s3.cent(SaldoCuenta.saldo_inicial_debe) - s3.cent(SaldoCuenta.saldo_inicial_haber),
                        s3.cent(func.coalesce(SaldoCuenta.saldo_me_debe, 0)) - s3.cent(func.coalesce(SaldoCuenta.saldo_me_haber, 0))) \
                .where(SaldoCuenta.lote_id.in_(f.lotes_apertura))
            if prefijos:
                from sqlalchemy import or_
                qa = qa.where(or_(*[SaldoCuenta.cuenta.like(p + "%") for p in prefijos]))
            for r in db.execute(qa.group_by(*[mapa[c] for c in por])):
                k = tuple(r[:len(por)])
                out[k]["mn"] += s3.dec(r[-2])
                out[k]["me"] += s3.dec(r[-1])
    return {k: v for k, v in out.items() if v["mn"] or v["me"] or v["n"]}


_CACHE: dict = {}
_LOCK = threading.Lock()


def saldos_por_cuenta(db, empresa_id, ejercicio, hasta) -> dict[str, Decimal]:
    """Saldo de todas las cuentas al cierre del periodo, cacheado por versión de datos (importar o anular un lote lo invalida).
    Evita recalcular el balance en cada propuesta de un lote masivo."""
    k = (empresa_id, ejercicio, hasta, s3.version_datos(db, empresa_id))
    with _LOCK:
        if k in _CACHE:
            return _CACHE[k]
    r = {key[0]: v["mn"] for key, v in saldos(db, empresa_id, ejercicio, hasta).items()}
    with _LOCK:
        if len(_CACHE) > 64:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[k] = r
    return r


def saldo_cuenta(db, empresa_id, ejercicio, hasta, cuenta) -> Decimal:
    return saldos_por_cuenta(db, empresa_id, ejercicio, hasta).get(cuenta, CERO).quantize(C2)


def lineas(db, empresa_id, ejercicio, desde, hasta, condicion=None, limite=None) -> list[LineaDiario]:
    f = s3.fuentes(db, empresa_id, ejercicio)
    q = select(LineaDiario).where(f.filtro_lineas(desde, hasta))
    if condicion is not None:
        q = q.where(condicion)
    q = q.order_by(LineaDiario.id)
    if limite:
        q = q.limit(limite)
    return list(db.scalars(q))


def movimiento(db, empresa_id, ejercicio, desde, hasta, prefijos, extra=None) -> Decimal:
    f = s3.fuentes(db, empresa_id, ejercicio)
    from sqlalchemy import or_
    q = select(s3.cent(LineaDiario.debe_mn) - s3.cent(LineaDiario.haber_mn)).where(
        and_(f.filtro_lineas(desde, hasta), or_(*[LineaDiario.cuenta.like(p + "%") for p in prefijos])))
    if extra is not None:
        q = q.where(extra)
    return s3.dec(db.scalar(q))
