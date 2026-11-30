"""Utilidades comunes del motor de regularización: permisos, bitácora encadenada, plan de cuentas, numeración, tipos de
cambio con fuente verificable, reglas configurables y la estructura `Propuesta` que devuelven los generadores.

Ningún componente escribe en `lineas_diario`, `saldos_cuenta` ni en los registros importados: solo los lee."""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select

from app.analisis import pcge
from app.compensacion.servicio import rol_de
from app.models import (CuentaContable, EventoAjuste, LineaDiario, LoteContable, PeriodoAjuste, ReglaAjuste, TipoCambio)

CERO = Decimal("0")
C2 = Decimal("0.01")
CIEN = Decimal("100")

TODOS = {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "AUDITOR", "AUDITOR_EXTERNO", "GERENCIA", "CONSULTA", "TESORERO", "PLANILLAS"}
PERMISOS = {
    "consultar": TODOS,
    "elaborar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "ANALISTA", "TESORERO", "PLANILLAS"},
    "revisar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "AUDITOR"},
    "aprobar": {"ADMINISTRADOR", "SUPERVISOR", "GERENCIA"},
    "aprobar_especial": {"ADMINISTRADOR", "SUPERVISOR"},            # patrimonio, ejercicios anteriores, periodos cerrados
    "validar_profesional": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR", "AUDITOR"},   # estimaciones contables
    "exportar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR"},
    "confirmar": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR"},
    "plantillas": {"ADMINISTRADOR", "SUPERVISOR", "CONTADOR"},
    "configurar": {"ADMINISTRADOR", "SUPERVISOR"},
    "datos_personales": {"ADMINISTRADOR", "SUPERVISOR", "PLANILLAS"},
    "simular": TODOS - {"CONSULTA"},
}


class SinPermiso(Exception):
    status = 403


class ErrorRegularizacion(Exception):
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
        raise ErrorRegularizacion(f"Importe no válido: {v}")
    return d.quantize(q, rounding=ROUND_HALF_UP) if q else d


def js(v) -> str:
    return json.dumps(v, default=str, ensure_ascii=False, sort_keys=True)


def lj(t, defecto=None):
    if not t:
        return defecto if defecto is not None else {}
    return json.loads(t)


# ------------------------------------------------------------------ bitácora encadenada
def evento(db, empresa_id, usuario, accion, entidad, entidad_id=None, detalle=None, rol_=None) -> None:
    previo = db.scalar(select(EventoAjuste.hash).where(EventoAjuste.empresa_id == empresa_id).order_by(EventoAjuste.id.desc()).limit(1))
    det = js(detalle) if detalle is not None else None
    base = f"{previo}|{empresa_id}|{usuario}|{rol_}|{accion}|{entidad}|{entidad_id}|{det}"
    db.add(EventoAjuste(empresa_id=empresa_id, usuario=usuario or "sistema", rol=rol_, accion=accion, entidad=entidad, entidad_id=entidad_id,
                        detalle=det, hash_anterior=previo, hash=hashlib.sha256(base.encode()).hexdigest()))
    db.flush()


def verificar_bitacora(db, empresa_id) -> dict:
    previo, n = None, 0
    for e in db.scalars(select(EventoAjuste).where(EventoAjuste.empresa_id == empresa_id).order_by(EventoAjuste.id)):
        base = f"{previo}|{e.empresa_id}|{e.usuario}|{e.rol}|{e.accion}|{e.entidad}|{e.entidad_id}|{e.detalle}"
        if e.hash_anterior != previo or hashlib.sha256(base.encode()).hexdigest() != e.hash:
            return {"integra": False, "eventos": n, "primer_evento_alterado": e.id}
        previo, n = e.hash, n + 1
    return {"integra": True, "eventos": n, "ultimo_hash": previo}


# ------------------------------------------------------------------ plan de cuentas y periodos
class Plan:
    """Plan de cuentas de la empresa (nunca se inventan cuentas: si no existe, la validación lo bloquea)."""

    def __init__(self, db, empresa_id):
        self.cuentas = {c.codigo: c for c in db.scalars(select(CuentaContable).where(CuentaContable.empresa_id == empresa_id))}
        # Cuentas usadas en el libro (si el plan no se importó, se aceptan solo las que tienen movimientos reales).
        self.usadas = set(db.scalars(select(LineaDiario.cuenta).where(LineaDiario.empresa_id == empresa_id).distinct())) if not self.cuentas else set()

    def existe(self, c) -> bool:
        return bool(c) and (c in self.cuentas or c in self.usadas)

    def descripcion(self, c):
        x = self.cuentas.get(c)
        return (x.descripcion if x else None) or pcge.nombre_pcge(c or "")

    def primera(self, *prefijos) -> str | None:
        """Primera cuenta de movimiento existente que empieza con alguno de los prefijos (en el orden dado)."""
        for p in prefijos:
            if not p:
                continue
            if p in self.cuentas and self.cuentas[p].admite_movimiento:
                return p
            cands = sorted(c for c, x in self.cuentas.items() if c.startswith(p) and x.admite_movimiento and x.activa) or \
                sorted(c for c in self.usadas if c.startswith(p))
            if cands:
                return cands[0]
        return None


def periodo_cerrado(db, empresa_id, ejercicio, periodo) -> bool:
    p = db.scalar(select(PeriodoAjuste).where(PeriodoAjuste.empresa_id == empresa_id, PeriodoAjuste.ejercicio == ejercicio,
                                              PeriodoAjuste.periodo == periodo))
    return bool(p and p.estado == "CERRADO")


def fin_mes(ej, p) -> date:
    import calendar
    p = max(1, min(int(p), 12))
    return date(ej, p, calendar.monthrange(ej, p)[1])


# ------------------------------------------------------------------ reglas configurables
def reglas(db, empresa_id, tipo, fecha: date | None = None) -> list[ReglaAjuste]:
    out = []
    for r in db.scalars(select(ReglaAjuste).where(ReglaAjuste.empresa_id == empresa_id, ReglaAjuste.tipo == tipo, ReglaAjuste.vigente.is_(True))
                        .order_by(ReglaAjuste.prioridad, ReglaAjuste.id)):
        if fecha and ((r.vigente_desde and r.vigente_desde > fecha) or (r.vigente_hasta and r.vigente_hasta < fecha)):
            continue
        out.append(r)
    return out


def parametro(db, empresa_id, tipo, clave="*", defecto=None, fecha=None) -> dict:
    for r in reglas(db, empresa_id, tipo, fecha):
        if r.clave in (clave, "*"):
            return lj(r.parametros)
    return defecto or {}


# ------------------------------------------------------------------ tipo de cambio con fuente verificable
def tipo_cambio(db, empresa_id, moneda: str, fecha: date, clase="venta") -> tuple[Decimal | None, str | None]:
    """TC de la fecha (o el último publicado hasta la fecha) del maestro importado, con su fuente (lote) y fecha.
    Sin un TC verificable devuelve (None, motivo): nunca se inventa."""
    tc = db.scalar(select(TipoCambio).where(TipoCambio.empresa_id == empresa_id, TipoCambio.moneda == moneda, TipoCambio.fecha <= fecha)
                   .order_by(TipoCambio.fecha.desc()).limit(1))
    if tc:
        lote = db.get(LoteContable, tc.lote_id) if tc.lote_id else None
        fuente = f"Maestro de tipos de cambio · {tc.fecha.isoformat()}" + (f" · lote {lote.id} ({lote.nombre_archivo})" if lote else " · registro manual")
        return Decimal(tc.compra if clase == "compra" else tc.venta), fuente
    for r in reglas(db, empresa_id, "TIPO_CAMBIO", fecha):
        p = lj(r.parametros)
        if p.get("moneda") == moneda and p.get("fecha") and date.fromisoformat(p["fecha"]) <= fecha and r.fuente_oficial:
            return Decimal(str(p.get(clase) or p.get("venta"))), f"{r.fuente_oficial} · {p['fecha']}"
    return None, f"No hay tipo de cambio {moneda} con fuente y fecha verificables al {fecha.isoformat()}."


# ------------------------------------------------------------------ estructura de la propuesta
@dataclass
class Linea:
    cuenta: str
    debe: Decimal = CERO
    haber: Decimal = CERO
    debe_me: Decimal = CERO
    haber_me: Decimal = CERO
    glosa: str | None = None
    tercero: str | None = None
    razon_social: str | None = None
    tipo_documento: str | None = None
    serie: str | None = None
    numero: str | None = None
    fecha_emision: date | None = None
    fecha_vencimiento: date | None = None
    centro_costo: str | None = None
    proyecto: str | None = None
    maquinaria: str | None = None
    unidad_negocio: str | None = None
    linea_original_id: int | None = None
    referencia_original: str | None = None

    @classmethod
    def de_dict(cls, d: dict) -> "Linea":
        g = lambda k, *alt: next((d.get(x) for x in (k, *alt) if d.get(x) not in (None, "")), None)
        fe = g("fecha_emision")
        fv = g("fecha_vencimiento")
        return cls(cuenta=str(g("cuenta") or "").strip(), debe=dec(g("debe", "debe_mn")), haber=dec(g("haber", "haber_mn")),
                   debe_me=dec(g("debe_me")), haber_me=dec(g("haber_me")), glosa=g("glosa"), tercero=g("tercero", "documento_tercero"),
                   razon_social=g("razon_social"), tipo_documento=g("tipo_documento"), serie=g("serie"), numero=g("numero", "numero_documento"),
                   fecha_emision=date.fromisoformat(fe) if isinstance(fe, str) else fe,
                   fecha_vencimiento=date.fromisoformat(fv) if isinstance(fv, str) else fv,
                   centro_costo=g("centro_costo"), proyecto=g("proyecto"), maquinaria=g("maquinaria"), unidad_negocio=g("unidad_negocio"),
                   linea_original_id=int(g("linea_original_id")) if g("linea_original_id") else None, referencia_original=g("referencia_original"))


@dataclass
class Propuesta:
    """Resultado de un generador: un asiento sugerido con su sustento, o una conclusión sin asiento."""
    tipo: str
    motor: str
    glosa: str
    lineas: list[Linea] = field(default_factory=list)
    problema: str = ""
    sustento: str = ""
    justificacion: str = ""
    efecto: str = ""
    documentacion: str = ""
    responsable: str = "SUPERVISOR"
    calculo: dict = field(default_factory=dict)
    advertencias: list[str] = field(default_factory=list)
    evidencias: list[dict] = field(default_factory=list)     # {tipo, tabla, registro_id, descripcion, datos}
    huella: str | None = None                                # hecho económico
    moneda: str = "PEN"
    tipo_cambio: Decimal | None = None
    fuente_tc: str | None = None
    documento_sustento: str | None = None
    sin_asiento: bool = False                                # el hecho no requiere asiento
    clasificacion: str | None = None                         # clasificación de la solicitud cuando no hay asiento
    accion_alternativa: str | None = None
    validacion_profesional: bool = False
    aprobacion_especial: bool = False
    reversion_de_id: int | None = None
    asiento_original: str | None = None
    fecha_reversion: date | None = None
    reversion: dict | None = None                            # {tipo, importe, motivo, fecha_programada}
    fecha: date | None = None

    def total(self) -> tuple[Decimal, Decimal]:
        return sum((x.debe for x in self.lineas), CERO), sum((x.haber for x in self.lineas), CERO)


def huella(*partes) -> str:
    return hashlib.sha256("|".join(str(p) for p in partes).encode()).hexdigest()


def efecto_rubros(lineas) -> dict:
    """Efecto neto por rubro (activo, pasivo, patrimonio, resultados). Debe y haber NO se suman como dos impactos: cada
    línea aumenta o disminuye un rubro según su naturaleza; el resultado se mide como ingresos − gastos."""
    ef = {"activo": CERO, "pasivo": CERO, "patrimonio": CERO, "resultado": CERO, "analitica": CERO, "orden": CERO}
    for x in lineas:
        c = x["cuenta"] if isinstance(x, dict) else x.cuenta
        neto = (dec(x["debe_mn"]) - dec(x["haber_mn"])) if isinstance(x, dict) else (x.debe - x.haber)
        r = rubro(c)
        if r == "activo":
            ef["activo"] += neto
        elif r == "pasivo":
            ef["pasivo"] -= neto
        elif r == "patrimonio":
            ef["patrimonio"] -= neto
        elif r == "resultado":
            ef["resultado"] -= neto
        elif r == "analitica":
            ef["analitica"] += neto
        else:
            ef["orden"] += neto
    return {k: str(v.quantize(C2)) for k, v in ef.items()}


def rubro(c: str) -> str:
    if not c:
        return "orden"
    d = c[0]
    if d in "123":
        return "activo"
    if d == "4":
        return "pasivo"
    if c[:2] == "79":
        return "analitica"      # cargas imputables: contrapartida de la clase 9, no es ingreso económico
    if d == "5":
        return "patrimonio"
    if d in "678":
        return "resultado"
    if d == "9":
        return "analitica"
    return "orden"


def afecta_resultado(lineas) -> bool:
    """Una reclasificación entre cuentas de resultados (p. ej. 6x → 6x) o entre cuentas de balance no afecta el resultado;
    la clase 9 (destino) y las transferencias 79/78 no son gastos ni ingresos adicionales."""
    neto = CERO
    for x in lineas:
        if x.cuenta[:1] in "678" and x.cuenta[:2] != "79":
            neto += x.debe - x.haber
    return neto.quantize(C2) != CERO
