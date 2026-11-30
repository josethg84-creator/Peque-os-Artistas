"""Biblioteca de plantillas: resolución de cuentas configurables, aplicación con fórmulas seguras y versionado.

Las fórmulas usan el motor de expresiones de la fase 5 (lista blanca de nodos AST, aritmética Decimal): no se ejecuta
código introducido por usuarios. Las cuentas de una plantilla son códigos del plan o variables `{nombre}` que se
resuelven con los datos del hecho o con la configuración de cuentas de la empresa."""
import json
import re
from datetime import date
from decimal import Decimal

from sqlalchemy import select, update

from app.anexos import expresiones as ex
from app.models import LineaPlantilla, PlantillaAjuste, ReglaAjuste
from app.regularizacion import catalogo
from app.regularizacion.base import CERO, ErrorRegularizacion, Linea, Plan, dec, evento, exigir, lj

VAR = re.compile(r"^\{([a-z_]+)\}$")


def cuentas_config(db, empresa_id) -> dict:
    r = db.scalar(select(ReglaAjuste).where(ReglaAjuste.empresa_id == empresa_id, ReglaAjuste.tipo == "CUENTAS", ReglaAjuste.vigente.is_(True))
                  .order_by(ReglaAjuste.version.desc()).limit(1))
    return lj(r.parametros) if r else {}


def cuenta(db, empresa_id, plan: Plan, concepto: str, preferida: str | None = None) -> str:
    """Cuenta para un concepto: la indicada por el usuario, la configurada por la empresa o el primer prefijo PCGE sugerido
    que exista en su plan. Si ninguna existe, se bloquea: no se inventan cuentas."""
    if preferida:
        if not plan.existe(preferida):
            raise ErrorRegularizacion(f"La cuenta {preferida} no existe en el plan de cuentas de la empresa.")
        return preferida
    conf = cuentas_config(db, empresa_id).get(concepto)
    if conf:
        if not plan.existe(conf):
            raise ErrorRegularizacion(f"La cuenta configurada para «{concepto}» ({conf}) no existe en el plan de cuentas.")
        return conf
    c = plan.primera(*catalogo.CUENTAS_DEFECTO.get(concepto, []))
    if not c:
        sug = ", ".join(catalogo.CUENTAS_DEFECTO.get(concepto, [])) or "sin sugerencia"
        if concepto == "resultados_acumulados":
            sug = "debe configurarse expresamente; no se usa la cuenta 59 de forma automática"
        raise ErrorRegularizacion(f"Configure la cuenta para «{concepto.replace('_', ' ')}»: no hay una cuenta de movimiento en el plan de la "
                                  f"empresa (sugerencia PCGE: {sug}).")
    return c


def vigente(db, empresa_id, codigo, fecha: date | None = None) -> PlantillaAjuste:
    """Versión vigente: la copia de la empresa si existe; si no, la del sistema."""
    for emp in (empresa_id, None):
        t = db.scalar(select(PlantillaAjuste).where(PlantillaAjuste.codigo == codigo, PlantillaAjuste.vigente.is_(True),
                                                    PlantillaAjuste.empresa_id == emp if emp else PlantillaAjuste.empresa_id.is_(None)))
        if t:
            if not t.activa:
                raise ErrorRegularizacion(f"La plantilla {codigo} está inactiva.")
            if fecha and ((t.vigente_desde and t.vigente_desde > fecha) or (t.vigente_hasta and t.vigente_hasta < fecha)):
                raise ErrorRegularizacion(f"La plantilla {codigo} no está vigente al {fecha.isoformat()}.")
            return t
    raise LookupError(f"Plantilla {codigo} no encontrada")


def lineas_de(db, t: PlantillaAjuste) -> list[LineaPlantilla]:
    return list(db.scalars(select(LineaPlantilla).where(LineaPlantilla.template_id == t.id).order_by(LineaPlantilla.orden)))


def aplicar(db, empresa_id, t: PlantillaAjuste, variables: dict, cuentas: dict, plan: Plan, dims: dict | None = None,
            glosa: str | None = None) -> tuple[list[Linea], str]:
    vars_ = {k: dec(v, None) if v not in (None, "") else CERO for k, v in variables.items()}
    for v in catalogo.VARIABLES:
        vars_.setdefault(v, CERO)
    out = []
    for lt in lineas_de(db, t):
        m = VAR.match(lt.cuenta)
        if m:
            c = cuentas.get(m.group(1))
            if not c:
                raise ErrorRegularizacion(f"Falta la cuenta «{m.group(1)}» para aplicar la plantilla {t.codigo}.")
        else:
            c = lt.cuenta
        if not plan.existe(c):
            raise ErrorRegularizacion(f"La cuenta {c} de la plantilla {t.codigo} no existe en el plan de cuentas de la empresa.")
        try:
            imp = dec(ex.evaluar(ex.compilar(lt.formula, set(catalogo.VARIABLES)), vars_))
        except ex.ErrorExpresion as e:
            raise ErrorRegularizacion(f"Fórmula de la línea {lt.orden}: {e}")
        if imp == CERO:
            continue
        if imp < 0:   # importe negativo: se invierte el lado (no se registran importes negativos)
            lado, imp = ("H" if lt.lado == "D" else "D"), -imp
        else:
            lado = lt.lado
        ln = Linea(cuenta=c, debe=imp if lado == "D" else CERO, haber=imp if lado == "H" else CERO,
                   glosa=(lt.glosa or glosa or t.glosa_sugerida or t.nombre).format_map(_Fmt(cuentas))[:255])
        if lt.copiar_dimensiones and dims:
            for k in ("centro_costo", "proyecto", "maquinaria", "unidad_negocio", "tercero", "razon_social", "tipo_documento", "serie", "numero"):
                if dims.get(k):
                    setattr(ln, k, dims[k])
        out.append(ln)
    texto = (glosa or t.glosa_sugerida or t.nombre).format_map(_Fmt(cuentas))
    return out, texto[:255]


class _Fmt(dict):
    def __missing__(self, k):
        return "{" + k + "}"


# ------------------------------------------------------------------ edición de la biblioteca (versionada)
def guardar(db, empresa_id, usuario, d: dict, codigo: str | None = None) -> PlantillaAjuste:
    """Crea o versiona una plantilla de la empresa. Editar una plantilla del sistema crea la copia de la empresa."""
    rol_ = exigir(db, empresa_id, usuario, "plantillas")
    plan = Plan(db, empresa_id)
    lineas = d.get("lineas") or []
    if not lineas:
        raise ErrorRegularizacion("La plantilla debe tener al menos dos líneas.")
    if len(lineas) < 2 or not {x.get("lado") for x in lineas} >= {"D", "H"}:
        raise ErrorRegularizacion("La plantilla debe tener líneas al debe y al haber.")
    if d.get("categoria") and d["categoria"] not in catalogo.TIPO:
        raise ErrorRegularizacion("Categoría (tipo de regularización) no válida.")
    prueba = {v: Decimal("100") for v in catalogo.VARIABLES}
    td = th = CERO
    for i, x in enumerate(lineas, 1):
        c = (x.get("cuenta") or "").strip()
        if not c:
            raise ErrorRegularizacion(f"Línea {i}: indique la cuenta o una variable {{cuenta_...}}.")
        if not VAR.match(c) and not plan.existe(c):
            raise ErrorRegularizacion(f"Línea {i}: la cuenta {c} no existe en el plan de cuentas de la empresa.")
        try:
            v = dec(ex.evaluar(ex.compilar(x.get("formula") or "", set(catalogo.VARIABLES)), prueba))
        except ex.ErrorExpresion as e:
            raise ErrorRegularizacion(f"Línea {i}: {e}")
        if x.get("lado") == "D":
            td += v
        elif x.get("lado") == "H":
            th += v
        else:
            raise ErrorRegularizacion(f"Línea {i}: el lado debe ser D o H.")
    if td != th:
        raise ErrorRegularizacion(f"La plantilla no cuadra con valores de prueba (debe {td} ≠ haber {th}).")
    codigo = (codigo or d.get("codigo") or "").strip().upper()
    if not codigo:
        raise ErrorRegularizacion("Indique el código de la plantilla.")
    previa = db.scalar(select(PlantillaAjuste).where(PlantillaAjuste.empresa_id == empresa_id, PlantillaAjuste.codigo == codigo,
                                                     PlantillaAjuste.vigente.is_(True)))
    base = previa or db.scalar(select(PlantillaAjuste).where(PlantillaAjuste.empresa_id.is_(None), PlantillaAjuste.codigo == codigo))
    version = (previa.version + 1) if previa else 1
    if previa:
        db.execute(update(PlantillaAjuste).where(PlantillaAjuste.id == previa.id).values(vigente=False))
    g = lambda k, dflt=None: d.get(k) if d.get(k) is not None else (getattr(base, k) if base else dflt)
    t = PlantillaAjuste(empresa_id=empresa_id, codigo=codigo, version=version, nombre=g("nombre") or codigo, categoria=g("categoria") or "MANUAL",
                        descripcion=g("descripcion"), condiciones=g("condiciones"), variables=json.dumps(catalogo.VARIABLES),
                        dimensiones_obligatorias=json.dumps(d.get("dimensiones_obligatorias") if d.get("dimensiones_obligatorias") is not None
                                                            else (json.loads(base.dimensiones_obligatorias) if base else [])),
                        documentacion_requerida=g("documentacion_requerida"), glosa_sugerida=g("glosa_sugerida"),
                        vigente_desde=_f(d.get("vigente_desde")) or (base.vigente_desde if base else None),
                        vigente_hasta=_f(d.get("vigente_hasta")) or (base.vigente_hasta if base else None),
                        responsable_aprobacion=g("responsable_aprobacion", "SUPERVISOR"), activa=d.get("activa", True), usuario=usuario,
                        motivo=d.get("motivo"))
    db.add(t)
    db.flush()
    for i, x in enumerate(lineas, 1):
        db.add(LineaPlantilla(template_id=t.id, orden=i, lado=x["lado"], cuenta=x["cuenta"].strip(), formula=x["formula"], glosa=x.get("glosa"),
                              copiar_dimensiones=x.get("copiar_dimensiones", True)))
    evento(db, empresa_id, usuario, "GUARDAR_PLANTILLA", "plantilla", t.id, {"codigo": codigo, "version": version}, rol_)
    return t


def _f(v):
    return date.fromisoformat(v) if isinstance(v, str) and v else v
