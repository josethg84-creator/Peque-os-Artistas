"""Proyectos de comparación (asistente de 7 pasos retomable), plantillas de configuración reutilizables, configuraciones
predefinidas (p. ej. SAP vs Proficont, referencial) y tolerancias / materialidad."""
from datetime import date

from sqlalchemy import func, select

from app.comparador.base import ErrorComparador, dec, evento, exigir, js, lj, proyecto
from app.models import ConfiguracionComparacion, ProyectoComparacion, ToleranciaComparacion
from app.models.comparador import TIPOS_COMPARACION

PASOS = {1: "Tipo de comparación", 2: "Fuente A", 3: "Fuente B", 4: "Validación y normalización", 5: "Homologación de cuentas y dimensiones",
         6: "Reglas y tolerancias", 7: "Ejecución y resultados"}
PREDEFINIDAS = [
    ("SAP vs Proficont (referencial)", "ERP", {
        "sistema_a": "SAP", "sistema_b": "PROFICONT", "opciones": {"identidad": False, "quitar_separadores": True},
        "fuentes": [{"lado": "A", "contenido": "BALANCE", "sistema": "SAP"}, {"lado": "B", "contenido": "BALANCE", "sistema": "PROFICONT"},
                    {"lado": "A", "contenido": "PLAN", "sistema": "SAP"}, {"lado": "B", "contenido": "PLAN", "sistema": "PROFICONT"}],
        "columnas_referenciales": {"SAP": ["Cuenta", "Texto explicativo", "Saldo arrastre", "Período informe Debe", "Período informe Haber", "Saldo acumulado"],
                                   "PROFICONT": ["Cuenta", "Descripción", "Saldo inicial", "Debe", "Haber", "Saldo final"]},
        "identificar": ["Cuentas sin equivalencia", "Cuentas omitidas", "Cuentas duplicadas", "Diferencias de saldos", "Diferencias de clasificación",
                        "Diferencias de centros de costo", "Diferencias de origen y destino", "Diferencias de presentación financiera",
                        "Cambios de parametrización", "Diferencias respecto a acuerdos aprobados"],
        "nota": "Plantilla REFERENCIAL: las columnas son las habituales de los reportes exportados; no implica integración nativa con SAP ni "
                "Proficont. Valide el mapeo con los archivos reales de cada sistema."}),
    ("Comparación mensual (mismo sistema)", "PERIODOS", {"opciones": {"identidad": True, "medida": "MOVIMIENTO"}}),
    ("Saldos iniciales: cierre vs apertura", "SALDOS_INICIALES", {"opciones": {"identidad": True, "cuentas_resultado": ["6", "7", "8", "9"]}}),
]


def sembrar(db):
    ya = set(db.scalars(select(ConfiguracionComparacion.nombre).where(ConfiguracionComparacion.empresa_id.is_(None))))
    for nombre, tipo, conf in PREDEFINIDAS:
        if nombre not in ya:
            db.add(ConfiguracionComparacion(empresa_id=None, nombre=nombre, tipo=tipo, configuracion=js(conf), referencial="SAP" in nombre, usuario="sistema"))
    db.flush()


def crear(db, empresa_id, usuario, d: dict) -> ProyectoComparacion:
    r = exigir(db, empresa_id, usuario, "comparar")
    plantilla = None
    if d.get("settings_id"):
        plantilla = db.get(ConfiguracionComparacion, int(d["settings_id"]))
        if not plantilla or plantilla.empresa_id not in (None, empresa_id):
            raise ErrorComparador("Plantilla de comparación no encontrada.")
    conf = lj(plantilla.configuracion) if plantilla else {}
    tipo = d.get("tipo") or (plantilla.tipo if plantilla else None)
    if tipo not in TIPOS_COMPARACION:
        raise ErrorComparador("Tipo de comparación no válido.")
    n = db.scalar(select(func.count()).select_from(ProyectoComparacion).where(ProyectoComparacion.empresa_id == empresa_id)) or 0
    p = ProyectoComparacion(empresa_id=empresa_id, codigo=f"CMP-{n + 1:05d}", nombre=d.get("nombre") or (plantilla.nombre if plantilla else f"Comparación {tipo.lower()}"),
                            tipo=tipo, sistema_a=d.get("sistema_a") or conf.get("sistema_a"), sistema_b=d.get("sistema_b") or conf.get("sistema_b"),
                            ejercicio=d.get("ejercicio"), periodo=d.get("periodo"), fecha_corte=_f(d.get("fecha_corte")), moneda=d.get("moneda") or "PEN",
                            nivel_cuenta=d.get("nivel_cuenta"), filtros=js(d.get("filtros") or conf.get("filtros") or {}),
                            tolerancia_monto=dec(d.get("tolerancia_monto") or conf.get("tolerancia_monto") or 0),
                            tolerancia_pct=dec(d.get("tolerancia_pct") or conf.get("tolerancia_pct") or 0, None),
                            opciones=js({**(conf.get("opciones") or {}), **(d.get("opciones") or {})}), mapping_set_id=d.get("mapping_set_id"),
                            settings_id=plantilla.id if plantilla else None, migration_id=d.get("migration_id"), paso=2, usuario=usuario)
    db.add(p)
    db.flush()
    evento(db, empresa_id, usuario, "CREAR_COMPARACION", "proyecto", p.id, {"codigo": p.codigo, "tipo": tipo, "plantilla": plantilla.nombre if plantilla else None}, r)
    return p


def _f(v):
    return date.fromisoformat(v) if isinstance(v, str) and v else (v or None)


def actualizar(db, empresa_id, usuario, pid, d: dict) -> ProyectoComparacion:
    r = exigir(db, empresa_id, usuario, "comparar")
    p = proyecto(db, empresa_id, pid)
    if d.get("lock_version") is not None and int(d["lock_version"]) != p.lock_version:
        from app.comparador.base import Conflicto
        raise Conflicto("La comparación fue modificada por otro usuario.")
    for k in ("nombre", "sistema_a", "sistema_b", "ejercicio", "periodo", "moneda", "nivel_cuenta", "mapping_set_id", "migration_id"):
        if k in d:
            setattr(p, k, d[k])
    if "fecha_corte" in d:
        p.fecha_corte = _f(d["fecha_corte"])
    if "filtros" in d:
        p.filtros = js(d["filtros"] or {})
    if "opciones" in d:
        p.opciones = js({**lj(p.opciones), **(d["opciones"] or {})})
    if "tolerancia_monto" in d:
        p.tolerancia_monto = dec(d["tolerancia_monto"])
    if "tolerancia_pct" in d:
        p.tolerancia_pct = dec(d["tolerancia_pct"], None)
    if d.get("paso"):
        if not 1 <= int(d["paso"]) <= 7:
            raise ErrorComparador("Paso no válido.")
        p.paso = int(d["paso"])
    p.lock_version += 1
    evento(db, empresa_id, usuario, "ACTUALIZAR_COMPARACION", "proyecto", p.id, {k: d[k] for k in d if k != "lock_version"}, r)
    return p


def guardar_plantilla(db, empresa_id, usuario, pid, nombre) -> ConfiguracionComparacion:
    r = exigir(db, empresa_id, usuario, "comparar")
    p = proyecto(db, empresa_id, pid)
    from app.comparador.motor import fuentes_de
    conf = {"sistema_a": p.sistema_a, "sistema_b": p.sistema_b, "opciones": lj(p.opciones), "filtros": lj(p.filtros), "tolerancia_monto": str(p.tolerancia_monto),
            "tolerancia_pct": str(p.tolerancia_pct), "nivel_cuenta": p.nivel_cuenta, "mapping_set_id": p.mapping_set_id,
            "fuentes": [{"lado": f.lado, "contenido": f.contenido, "origen": f.origen, "sistema": f.sistema, "parametros": lj(f.parametros)} for f in fuentes_de(db, p)]}
    x = db.scalar(select(ConfiguracionComparacion).where(ConfiguracionComparacion.empresa_id == empresa_id, ConfiguracionComparacion.nombre == nombre))
    x = x or ConfiguracionComparacion(empresa_id=empresa_id, nombre=nombre, tipo=p.tipo, usuario=usuario)
    x.configuracion, x.tipo = js(conf), p.tipo
    db.add(x)
    db.flush()
    evento(db, empresa_id, usuario, "GUARDAR_PLANTILLA_COMPARACION", "plantilla", x.id, {"nombre": nombre}, r)
    return x


def guardar_tolerancia(db, empresa_id, usuario, d: dict) -> ToleranciaComparacion:
    r = exigir(db, empresa_id, usuario, "configurar")
    amb = d.get("ambito")
    if amb not in ("GLOBAL", "CUENTA", "MONEDA", "TIPO", "MATERIALIDAD_GLOBAL", "MATERIALIDAD_ESPECIFICA"):
        raise ErrorComparador("Ámbito de tolerancia no válido.")
    clave = d.get("clave") or "*"
    for x in db.scalars(select(ToleranciaComparacion).where(ToleranciaComparacion.empresa_id == empresa_id, ToleranciaComparacion.ambito == amb,
                                                            ToleranciaComparacion.clave == clave, ToleranciaComparacion.vigente.is_(True))):
        x.vigente = False
    t = ToleranciaComparacion(empresa_id=empresa_id, ambito=amb, clave=clave, monto=dec(d["monto"]) if d.get("monto") not in (None, "") else None,
                              porcentaje=dec(d["porcentaje"], None) if d.get("porcentaje") not in (None, "") else None, usuario=usuario)
    db.add(t)
    db.flush()
    evento(db, empresa_id, usuario, "TOLERANCIA", "tolerancia", t.id, d, r)
    return t
