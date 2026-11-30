"""Generadores especializados (1/2): manual, reclasificación, extornos, provisiones y devengos, gastos pagados por
anticipado, diferencias de cambio, depreciación y deterioro.

Cada generador devuelve una `Propuesta` con sustento o una conclusión sin asiento. Ninguno escribe en la base: la
persistencia, validación y flujo de aprobación están en `servicio`."""
import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select

from app.anexos.constructores import _costo_final, _d, _f
from app.models import (AsientoAjuste, LineaAjuste, LineaDiario, RegistroAuxiliar, ReversionAjuste)
from app.regularizacion import datos, plantillas as pl
from app.regularizacion.base import (C2, CERO, CIEN, ErrorRegularizacion, Linea, Plan, Propuesta, afecta_resultado, dec, fin_mes,
                                     huella, lj, parametro, tipo_cambio)


@dataclass
class Ctx:
    db: object
    empresa_id: int
    usuario: str
    plan: Plan
    ejercicio: int
    periodo: int

    @property
    def corte(self) -> date:
        return fin_mes(self.ejercicio, min(self.periodo, 12))

    def cuenta(self, concepto, preferida=None):
        return pl.cuenta(self.db, self.empresa_id, self.plan, concepto, preferida)


def _req(p, *campos):
    falt = [c for c in campos if p.get(c) in (None, "", [])]
    if falt:
        raise ErrorRegularizacion(f"Faltan datos obligatorios: {', '.join(falt)}.")


def _ev_linea(x: LineaDiario, texto=None) -> dict:
    return {"tipo": "LINEA", "tabla": "lineas_diario", "registro_id": x.id,
            "descripcion": texto or f"Asiento {x.subdiario or ''}-{x.numero_asiento} · {x.cuenta} · D {x.debe_mn} / H {x.haber_mn} · {x.glosa or ''}"}


def _dims(x) -> dict:
    return {"tercero": x.documento_tercero, "razon_social": x.razon_social, "tipo_documento": x.tipo_documento, "serie": x.serie,
            "numero": x.numero_documento, "centro_costo": x.centro_costo, "proyecto": x.proyecto, "maquinaria": x.activo_maquinaria}


def _linea_de(x: LineaDiario, debe=CERO, haber=CERO, cuenta=None, **cambios) -> Linea:
    ln = Linea(cuenta=cuenta or x.cuenta, debe=debe, haber=haber, glosa=x.glosa, tercero=x.documento_tercero, razon_social=x.razon_social,
               tipo_documento=x.tipo_documento, serie=x.serie, numero=x.numero_documento, fecha_emision=x.fecha_emision,
               fecha_vencimiento=x.fecha_vencimiento, centro_costo=x.centro_costo, proyecto=x.proyecto, maquinaria=x.activo_maquinaria,
               linea_original_id=x.id, referencia_original=f"{x.subdiario or ''}-{x.numero_asiento or ''} L{x.numero_linea or ''}")
    for k, v in cambios.items():
        setattr(ln, k, v)
    return ln


# ------------------------------------------------------------------ manual
def manual(c: Ctx, p: dict) -> Propuesta:
    _req(p, "glosa", "lineas")
    ls = [Linea.de_dict(x) for x in p["lineas"] if (x.get("cuenta") or "").strip()]
    pr = Propuesta(tipo=p.get("tipo") or "MANUAL", motor="MANUAL", glosa=p["glosa"], lineas=ls,
                   problema=p.get("problema") or "", sustento=p.get("sustento") or "", justificacion=p.get("justificacion") or "",
                   documentacion=p.get("documentacion_requerida") or "", documento_sustento=p.get("documento_sustento"),
                   moneda=p.get("moneda") or "PEN", huella=p.get("huella"))
    if p.get("tipo_cambio"):
        pr.tipo_cambio = dec(p["tipo_cambio"], Decimal("0.000001"))
        pr.fuente_tc = p.get("fuente_tipo_cambio")
    pr.efecto = "Afecta el resultado del ejercicio." if afecta_resultado(ls) else "No afecta el resultado del ejercicio."
    return pr


# ------------------------------------------------------------------ reclasificación
def reclasificacion(c: Ctx, p: dict) -> Propuesta:
    """Individual. Modo «lineas»: líneas originales a otra cuenta y/o dimensión. Modo «saldo»: importe entre cuentas."""
    destino = (p.get("cuenta_destino") or "").strip() or None
    nuevas = {k: p.get(k) for k in ("centro_costo", "proyecto", "unidad_negocio", "maquinaria") if p.get(k)}
    ls, evs, filas = [], [], []
    if p.get("lineas_ids"):
        orig = [c.db.get(LineaDiario, int(i)) for i in p["lineas_ids"]]
        if any(x is None or x.empresa_id != c.empresa_id for x in orig):
            raise ErrorRegularizacion("Línea original no encontrada.")
        if not destino and not nuevas:
            raise ErrorRegularizacion("Indique la cuenta destino o la dimensión correcta.")
        solo_dim = all((destino or x.cuenta) == x.cuenta for x in orig)
        if solo_dim and not p.get("forzar_asiento"):
            return Propuesta(tipo="CORRECCION_DIMENSION", motor="RECLASIFICACION", glosa="Corrección de dimensión analítica", sin_asiento=True,
                             clasificacion="REQUIERE_CORRECCION_PARAMETRIZACION",
                             problema=f"{len(orig)} líneas con dimensión analítica incorrecta ({', '.join(nuevas)}).",
                             justificacion="El cambio solo afecta la dimensión analítica (no la cuenta ni el importe): corresponde corregir "
                                           "la dimensión del registro en el ERP, sin asiento contable. Si la empresa exige un asiento (p. ej. "
                                           "porque la dimensión define el destino), use «forzar asiento» con justificación.",
                             accion_alternativa="Corregir en el ERP: " + "; ".join(f"línea {x.id} ({x.cuenta}) → {nuevas}" for x in orig),
                             evidencias=[_ev_linea(x) for x in orig], huella=huella("DIM", *sorted(p["lineas_ids"]), *sorted(nuevas.items())))
        if solo_dim and len((p.get("justificacion") or "").strip()) < 15:
            raise ErrorRegularizacion("Para registrar un asiento por un cambio solo de dimensión, justifique por qué no basta corregir el ERP.")
        imp_total = dec(p.get("importe")) if p.get("importe") else None
        total_orig = sum((abs(x.debe_mn - x.haber_mn) for x in orig), CERO)
        if imp_total and imp_total > total_orig:
            raise ErrorRegularizacion(f"El importe a reclasificar ({imp_total}) supera el de las líneas originales ({total_orig}).")
        for x in orig:
            neto = x.debe_mn - x.haber_mn
            imp = abs(neto) if imp_total is None else (abs(neto) * imp_total / total_orig).quantize(C2)
            nueva = _linea_de(x, cuenta=destino or x.cuenta, **nuevas)
            vieja = _linea_de(x)
            if neto > 0:
                nueva.debe, vieja.haber = imp, imp
            else:
                nueva.haber, vieja.debe = imp, imp
            nueva.glosa = vieja.glosa = (p.get("glosa") or f"Reclasificación de {x.cuenta}")[:255]
            ls += [nueva, vieja]
            evs.append(_ev_linea(x))
        if imp_total is not None:
            _cuadrar_redondeo(ls, imp_total)
        cuentas = sorted({x.cuenta for x in orig})
        h = huella("RCL", *sorted(int(i) for i in p["lineas_ids"]), destino, *sorted(nuevas.items()))
    else:
        _req(p, "cuenta_origen", "cuenta_destino", "importe")
        o, d_ = p["cuenta_origen"].strip(), destino
        if o == d_:
            raise ErrorRegularizacion("La cuenta origen y destino son iguales.")
        imp = dec(p["importe"])
        if imp <= 0:
            raise ErrorRegularizacion("El importe debe ser positivo.")
        saldo_o = datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, o)
        deudor = saldo_o >= 0 if p.get("naturaleza") not in ("D", "A") else p["naturaleza"] == "D"
        if abs(saldo_o) < imp and not p.get("permitir_exceso"):
            raise ErrorRegularizacion(f"El saldo de {o} ({saldo_o:,.2f}) es menor que el importe a reclasificar ({imp:,.2f}).")
        base = dict(tercero=p.get("tercero"), razon_social=p.get("razon_social"), centro_costo=p.get("centro_costo"), proyecto=p.get("proyecto"),
                    glosa=(p.get("glosa") or f"Reclasificación de {o} a {d_}")[:255], tipo_documento=p.get("tipo_documento"),
                    serie=p.get("serie"), numero=p.get("numero"))
        if deudor:
            ls = [Linea(cuenta=d_, debe=imp, **base), Linea(cuenta=o, haber=imp, **base)]
        else:
            ls = [Linea(cuenta=o, debe=imp, **base), Linea(cuenta=d_, haber=imp, **base)]
        cuentas = [o]
        h = huella("RCL", o, d_, imp, p.get("tercero"), c.ejercicio, c.periodo)
    # saldos anterior y proyectado por cuenta afectada
    for cta in sorted({x.cuenta for x in ls}):
        ant = datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, cta)
        aj = sum((x.debe - x.haber for x in ls if x.cuenta == cta), CERO)
        filas.append({"cuenta": cta, "descripcion": c.plan.descripcion(cta), "saldo_anterior": ant, "ajuste": aj, "saldo_proyectado": ant + aj})
    origen_c = sorted({x.cuenta for x in ls if x.haber > 0} if True else [])
    clases = {x.cuenta[:1] for x in ls}
    pr = Propuesta(tipo="RECLASIFICACION", motor="RECLASIFICACION", glosa=(p.get("glosa") or f"Reclasificación de {', '.join(cuentas)}")[:255],
                   lineas=ls, evidencias=evs, huella=h,
                   problema=p.get("problema") or f"Importe registrado en {', '.join(cuentas)} que corresponde a {destino or 'otra dimensión'}.",
                   sustento=p.get("sustento") or "Líneas originales y análisis de la naturaleza del hecho.",
                   justificacion=p.get("justificacion") or "La naturaleza del hecho no corresponde a la cuenta o dimensión registrada.",
                   documentacion="Documento original del hecho reclasificado.",
                   calculo={"cuentas": filas, "origen": origen_c})
    afecta = afecta_resultado(ls)
    pr.efecto = ("Afecta el resultado del ejercicio: cambia la medición del resultado." if afecta else
                 "No afecta el resultado del ejercicio: traslada importes entre cuentas de la misma naturaleza (resultado ↔ resultado o "
                 "balance ↔ balance).")
    if ("6" in clases and "3" in clases) or ("6" in clases and "2" in clases):
        pr.validacion_profesional = True
        pr.advertencias.append("Reclasificación entre gasto y activo: requiere evaluar los criterios de reconocimiento (NIC 16 / NIC 38 / NIC 2) "
                               "antes de aprobar.")
    return pr


def _cuadrar_redondeo(ls: list[Linea], objetivo: Decimal):
    td = sum((x.debe for x in ls), CERO)
    th = sum((x.haber for x in ls), CERO)
    if td != th and ls:
        dif = td - th
        ult = next(x for x in reversed(ls) if x.haber > 0)
        ult.haber += dif


# ------------------------------------------------------------------ extornos y reversiones
def extorno(c: Ctx, p: dict) -> Propuesta:
    """Fuente: asiento original del ERP (`asiento` clave o `linea_id`) o propuesta aprobada (`entry_id`).
    Tipos: TOTAL, PARCIAL (importe o factor), CON_RECLASIFICACION (cuenta_nueva), PROVISION, PROGRAMADA (fecha)."""
    tipo = (p.get("tipo_reversion") or "TOTAL").upper()
    if tipo not in ("TOTAL", "PARCIAL", "CON_RECLASIFICACION", "PROVISION", "PROGRAMADA"):
        raise ErrorRegularizacion("Tipo de reversión no válido.")
    evs, clave, prop_id = [], None, None
    if p.get("entry_id"):
        e = c.db.get(AsientoAjuste, int(p["entry_id"]))
        if not e or e.empresa_id != c.empresa_id:
            raise ErrorRegularizacion("Propuesta a revertir no encontrada.")
        if e.estado not in ("APROBADO", "EXPORTADO", "CONTABILIZADO"):
            raise ErrorRegularizacion("Solo se revierten propuestas aprobadas, exportadas o contabilizadas; las demás se anulan o editan.")
        fuente = [Linea(cuenta=x.cuenta, debe=x.debe_mn, haber=x.haber_mn, debe_me=x.debe_me, haber_me=x.haber_me, glosa=x.glosa,
                        tercero=x.documento_tercero, razon_social=x.razon_social, tipo_documento=x.tipo_documento, serie=x.serie,
                        numero=x.numero_documento, fecha_emision=x.fecha_emision, fecha_vencimiento=x.fecha_vencimiento,
                        centro_costo=x.centro_costo, proyecto=x.proyecto, maquinaria=x.maquinaria, unidad_negocio=x.unidad_negocio,
                        linea_original_id=x.linea_original_id, referencia_original=f"{e.codigo} L{x.numero_linea}")
                  for x in c.db.scalars(select(LineaAjuste).where(LineaAjuste.entry_id == e.id).order_by(LineaAjuste.numero_linea))]
        prop_id, desc = e.id, f"propuesta {e.codigo} v{e.version}"
        evs.append({"tipo": "PROPUESTA", "tabla": "adjustment_entries", "registro_id": e.id, "descripcion": f"Regularización revertida: {e.codigo}"})
        h_base = f"P{e.id}"
        moneda, tc = e.moneda, e.tipo_cambio
    else:
        if p.get("linea_id"):
            orig = datos.asiento_de_linea(c.db, c.empresa_id, int(p["linea_id"]))
        else:
            _req(p, "asiento")
            orig = datos.asiento(c.db, c.empresa_id, p["asiento"])
        clave = datos.clave_asiento(orig[0])
        fuente = [_linea_de(x, debe=x.debe_mn, haber=x.haber_mn, debe_me=x.debe_me, haber_me=x.haber_me) for x in orig]
        desc = f"asiento {orig[0].subdiario or ''}-{orig[0].numero_asiento} ({orig[0].periodo:02d}/{orig[0].ejercicio})"
        evs += [_ev_linea(x) for x in orig]
        h_base = clave
        moneda, tc = orig[0].moneda or "PEN", orig[0].tipo_cambio
    total = sum((x.debe for x in fuente), CERO)
    if not total:
        raise ErrorRegularizacion("El asiento de origen no tiene importes.")
    factor = Decimal(1)
    if tipo == "PARCIAL":
        if p.get("importe"):
            imp = dec(p["importe"])
            if imp <= 0 or imp > total:
                raise ErrorRegularizacion(f"El importe parcial debe estar entre 0 y {total:,.2f}.")
            factor = imp / total
        elif p.get("porcentaje"):
            factor = dec(p["porcentaje"], None) / CIEN
        else:
            raise ErrorRegularizacion("Indique el importe o porcentaje del extorno parcial.")
        ya = sum((r.importe for r in c.db.scalars(select(ReversionAjuste).join(AsientoAjuste, AsientoAjuste.id == ReversionAjuste.reversal_entry_id)
                                                  .where(ReversionAjuste.empresa_id == c.empresa_id,
                                                         (ReversionAjuste.asiento_original == clave) if clave else (ReversionAjuste.original_entry_id == prop_id),
                                                         AsientoAjuste.estado.notin_(("RECHAZADO", "ANULADO"))))), CERO)
        if ya + (total * factor).quantize(C2) > total:
            raise ErrorRegularizacion(f"Los extornos parciales ({ya:,.2f} ya propuestos) superarían el importe del asiento ({total:,.2f}).")
    ls = []
    for x in fuente:
        r = Linea(**{k: getattr(x, k) for k in x.__dataclass_fields__})
        r.debe, r.haber = (x.haber * factor).quantize(C2), (x.debe * factor).quantize(C2)
        r.debe_me, r.haber_me = (x.haber_me * factor).quantize(C2), (x.debe_me * factor).quantize(C2)
        r.glosa = (f"Extorno {'parcial ' if tipo == 'PARCIAL' else ''}de {desc}")[:255]
        ls.append(r)
    if factor != 1:
        _cuadrar_redondeo(ls, None)
    if tipo == "CON_RECLASIFICACION":
        _req(p, "cuenta_reclasificar", "cuenta_nueva")
        if not c.plan.existe(p["cuenta_nueva"]):
            raise ErrorRegularizacion(f"La cuenta {p['cuenta_nueva']} no existe en el plan.")
        for x in fuente:
            r = Linea(**{k: getattr(x, k) for k in x.__dataclass_fields__})
            if r.cuenta == p["cuenta_reclasificar"]:
                r.cuenta = p["cuenta_nueva"]
            r.glosa = f"Registro correcto tras extorno de {desc}"[:255]
            ls.append(r)
    importe = (total * factor).quantize(C2)
    fecha_prog = _f(p.get("fecha_programada")) if tipo in ("PROGRAMADA", "PROVISION") else None
    if tipo == "PROGRAMADA" and not fecha_prog:
        raise ErrorRegularizacion("Indique la fecha programada de la reversión.")
    pr = Propuesta(tipo="EXTORNO", motor="EXTORNO", glosa=(p.get("glosa") or f"Extorno {tipo.lower().replace('_', ' ')} de {desc}")[:255],
                   lineas=ls, evidencias=evs, reversion_de_id=prop_id, asiento_original=clave, fecha=fecha_prog,
                   huella=huella("EXT", h_base, tipo, importe if tipo == "PARCIAL" else "", p.get("cuenta_nueva") or ""),
                   problema=p.get("problema") or f"Se requiere revertir el {desc}.",
                   sustento=f"Se recupera el {desc} y se invierten sus líneas manteniendo la referencia a cada línea original.",
                   justificacion=p.get("justificacion") or {"TOTAL": "El registro original es improcedente o está duplicado.",
                                                             "PARCIAL": "Solo una parte del registro original es improcedente.",
                                                             "CON_RECLASIFICACION": "Se revierte y se registra en la cuenta correcta.",
                                                             "PROVISION": "La provisión se revierte al registrarse el comprobante definitivo.",
                                                             "PROGRAMADA": "Reversión programada del devengo del periodo anterior."}[tipo],
                   documentacion="Documento que sustenta la improcedencia del registro original.", moneda=moneda or "PEN",
                   reversion={"tipo": tipo, "importe": importe, "motivo": p.get("justificacion") or p.get("glosa") or tipo, "fecha_programada": fecha_prog})
    if moneda and moneda != "PEN" and tc:
        pr.tipo_cambio, pr.fuente_tc = tc, f"TC del asiento original ({desc})"
    if any(x.cuenta.startswith("10") for x in fuente):
        pr.advertencias.append("La reversión contable de un pago o cobranza NO recupera ni devuelve fondos: la devolución efectiva debe "
                               "gestionarse y registrarse por separado (p. ej. cuenta por cobrar al tercero) cuando ocurra.")
    pr.efecto = "Revierte el efecto del registro original" + (" en el resultado del ejercicio." if afecta_resultado(ls) else " sin afectar el resultado.")
    return pr


# ------------------------------------------------------------------ provisiones y devengos
CONCEPTOS_PROV = {
    "SERVICIO": ("gasto_servicios", "servicios_por_pagar", "PRV-SERVICIO"), "HONORARIOS": ("gasto_honorarios", "honorarios_por_pagar", "PRV-HONORARIOS"),
    "ALQUILER": ("gasto_alquileres", "servicios_por_pagar", "PRV-ALQUILER"), "SERVICIOS_BASICOS": ("gasto_servicios_basicos", "servicios_por_pagar", "PRV-BASICOS"),
    "INTERESES": ("intereses_prestamo", "intereses_por_pagar", "PRV-INTERESES"),
    "REMUNERACIONES": ("gasto_remuneraciones", "remuneraciones_por_pagar", "PRV-REMUNERACION"),
    "GRATIFICACION": ("gasto_gratificaciones", "gratificaciones_por_pagar", "PRV-REMUNERACION"),
    "CTS": ("gasto_cts", "cts_por_pagar", "PRV-REMUNERACION"), "VACACIONES": ("gasto_vacaciones", "vacaciones_por_pagar", "PRV-REMUNERACION"),
    "BONIFICACION": ("gasto_bonificaciones", "bonificaciones_por_pagar", "PRV-REMUNERACION"),
    "PARTICIPACION": ("gasto_participaciones", "participaciones_por_pagar", "PRV-REMUNERACION"),
    "OTRO": ("gasto_servicios", "servicios_por_pagar", "PRV-SERVICIO"),
}


def provision(c: Ctx, p: dict) -> Propuesta:
    _req(p, "concepto", "metodo_calculo")
    con = p["concepto"].upper()
    if con not in CONCEPTOS_PROV:
        raise ErrorRegularizacion("Concepto de provisión no válido.")
    incierta = (p.get("naturaleza") or "DEVENGADA").upper() == "INCIERTA"
    imp = dec(p.get("importe_confirmado") or p.get("importe_estimado"))
    if imp <= 0:
        raise ErrorRegularizacion("Indique el importe estimado o confirmado.")
    desde, hasta = _f(p.get("prestacion_desde")), _f(p.get("prestacion_hasta"))
    if not desde or not hasta or hasta < desde:
        raise ErrorRegularizacion("Indique el periodo de prestación (desde / hasta).")
    if desde > c.corte:
        raise ErrorRegularizacion("El servicio aún no se ha prestado al cierre del periodo: no hay devengo.")
    cg, cp, tpl = CONCEPTOS_PROV[con]
    cuenta_gasto = c.cuenta(cg, p.get("cuenta_gasto"))
    cuenta_pasivo = c.cuenta("provision_incierta" if incierta else cp, p.get("cuenta_pasivo"))
    # Prorrata si la prestación excede el corte
    devengado = imp
    if hasta > c.corte and p.get("prorratear", True):
        dias_t = (hasta - desde).days + 1
        dias_d = (c.corte - desde).days + 1
        devengado = (imp * dias_d / dias_t).quantize(C2, ROUND_HALF_UP)
    # Evitar duplicar el gasto: ¿ya se registró el comprobante del tercero en el periodo?
    if p.get("tercero"):
        ya = c.db.execute(select(LineaDiario.id, LineaDiario.serie, LineaDiario.numero_documento, LineaDiario.debe_mn, LineaDiario.periodo).where(
            LineaDiario.empresa_id == c.empresa_id, LineaDiario.ejercicio == c.ejercicio, LineaDiario.periodo <= c.periodo,
            LineaDiario.documento_tercero == p["tercero"], LineaDiario.cuenta.like(cuenta_gasto[:2] + "%"),
            func.coalesce(LineaDiario.fecha_emision, LineaDiario.fecha_contable) >= desde,
            func.coalesce(LineaDiario.fecha_emision, LineaDiario.fecha_contable) <= max(hasta, c.corte))).all()
        reg = sum((x.debe_mn for x in ya), CERO)
        if reg >= devengado:
            return Propuesta(tipo="SIN_ASIENTO", motor="PROVISIONES", glosa=f"Devengo de {con.lower()} ya registrado", sin_asiento=True,
                             clasificacion="NO_REQUIERE_ASIENTO",
                             problema=f"Se evaluó el devengo de {con.lower()} del tercero {p['tercero']}.",
                             justificacion=f"El comprobante ya está contabilizado ({', '.join(f'{x.serie}-{x.numero_documento}' for x in ya)} por "
                                           f"{reg:,.2f}): provisionar duplicaría el gasto.",
                             evidencias=[{"tipo": "LINEA", "tabla": "lineas_diario", "registro_id": x.id, "descripcion": f"Comprobante {x.serie}-{x.numero_documento}"} for x in ya],
                             huella=huella("PRV", con, p.get("tercero"), desde, hasta, p.get("centro_costo")))
        devengado -= reg
    t = pl.vigente(c.db, c.empresa_id, tpl, c.corte)
    dims = {k: p.get(k) for k in ("centro_costo", "proyecto", "tercero", "razon_social")}
    ls, glosa = pl.aplicar(c.db, c.empresa_id, t, {"importe_devengado": devengado}, {"cuenta_gasto": cuenta_gasto, "cuenta_pasivo": cuenta_pasivo},
                           c.plan, dims, p.get("glosa"))
    rev = _f(p.get("fecha_prevista_reversion"))
    pr = Propuesta(tipo="PROVISION_INCIERTA" if incierta else "PROVISION_DEVENGO", motor="PROVISIONES", glosa=glosa, lineas=ls,
                   validacion_profesional=incierta, documento_sustento=p.get("documento"),
                   huella=huella("PRV", con, p.get("tercero"), desde, hasta, p.get("centro_costo")),
                   problema=p.get("problema") or f"{con.capitalize()} devengado al {c.corte:%d/%m/%Y} sin registro contable.",
                   sustento=f"Prestación del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}; método: {p['metodo_calculo']}.",
                   justificacion=("Provisión sujeta a incertidumbre en cuantía o vencimiento (NIC 37): requiere juicio profesional." if incierta else
                                  "Obligación presente devengada (base de devengo, Marco Conceptual): el servicio o beneficio ya se recibió."),
                   documentacion=t.documentacion_requerida or "", fecha_reversion=rev if p.get("reversion_automatica") else None,
                   calculo={"concepto": con, "naturaleza": "INCIERTA" if incierta else "DEVENGADA", "importe_estimado": p.get("importe_estimado"),
                            "importe_confirmado": p.get("importe_confirmado"), "importe_devengado": devengado, "prestacion": [desde, hasta],
                            "metodo_calculo": p["metodo_calculo"], "fecha_prevista_facturacion": p.get("fecha_prevista_facturacion"),
                            "fecha_prevista_reversion": rev, "responsable": p.get("responsable"), "cuenta_gasto": cuenta_gasto,
                            "cuenta_pasivo": cuenta_pasivo})
    pr.efecto = f"Reconoce {devengado:,.2f} de gasto del periodo y la obligación correspondiente."
    if p.get("reversion_automatica") and rev:
        pr.advertencias.append(f"Se genera una propuesta de reversión programada al {rev:%d/%m/%Y}, pendiente de aprobación; al registrarse el "
                               "comprobante definitivo evita duplicar el gasto.")
    return pr


# ------------------------------------------------------------------ gastos pagados por anticipado
def _meses_lista(desde: date, hasta: date) -> list[tuple[int, int]]:
    out, y, m = [], desde.year, desde.month
    while (y, m) <= (hasta.year, hasta.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def cronograma(importe: Decimal, desde: date, hasta: date, metodo="MENSUAL", porcentajes=None) -> list[dict]:
    meses = _meses_lista(desde, hasta)
    if metodo == "PERSONALIZADO":
        if not porcentajes or len(porcentajes) != len(meses) or dec(sum(Decimal(str(x)) for x in porcentajes), None) != CIEN:
            raise ErrorRegularizacion(f"El método personalizado requiere {len(meses)} porcentajes que sumen 100.")
        pesos = [Decimal(str(x)) for x in porcentajes]
        base = CIEN
    elif metodo == "DIARIO":
        pesos = []
        for (y, m) in meses:
            ini = max(desde, date(y, m, 1))
            fin = min(hasta, date(y, m, calendar.monthrange(y, m)[1]))
            pesos.append(Decimal((fin - ini).days + 1))
        base = Decimal((hasta - desde).days + 1)
    else:
        pesos = [Decimal(1)] * len(meses)
        base = Decimal(len(meses))
    out, acum = [], CERO
    for i, ((y, m), w) in enumerate(zip(meses, pesos)):
        v = (importe - acum) if i == len(meses) - 1 else (importe * w / base).quantize(C2, ROUND_HALF_UP)
        acum += v
        out.append({"periodo": y * 100 + m, "importe": v, "acumulado": acum, "pendiente": importe - acum})
    return out


def anticipado(c: Ctx, p: dict) -> Propuesta:
    reg = None
    if p.get("registro_id") or (p.get("codigo") and not p.get("importe_original")):
        q = select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == c.empresa_id, RegistroAuxiliar.tipo == "GASTO_ANTICIPADO",
                                           RegistroAuxiliar.vigente.is_(True))
        q = q.where(RegistroAuxiliar.id == int(p["registro_id"])) if p.get("registro_id") else q.where(RegistroAuxiliar.clave == p["codigo"])
        reg = c.db.scalar(q)
        if not reg:
            raise ErrorRegularizacion("Registro de gasto anticipado no encontrado.")
        d = lj(reg.datos)
        codigo, cuenta_ant = reg.clave, p.get("cuenta_anticipado") or reg.cuenta
        imp, desde, hasta = _d(d.get("importe")), _f(d.get("fecha_inicio")), _f(d.get("fecha_fin"))
        concepto = d.get("concepto") or d.get("tipo") or codigo
        tercero = d.get("ruc")
    else:
        _req(p, "codigo", "importe_original", "fecha_inicio", "fecha_fin", "cuenta_anticipado")
        codigo, cuenta_ant = p["codigo"], p["cuenta_anticipado"]
        imp, desde, hasta = dec(p["importe_original"]), _f(p["fecha_inicio"]), _f(p["fecha_fin"])
        concepto, tercero = p.get("concepto") or codigo, p.get("tercero")
    if not imp or not desde or not hasta or hasta < desde:
        raise ErrorRegularizacion("El contrato requiere importe y periodo de cobertura válidos.")
    cuenta_ant = pl.cuenta(c.db, c.empresa_id, c.plan, "anticipados", cuenta_ant)
    cuenta_gasto = c.cuenta("gasto_servicios", p.get("cuenta_gasto"))
    metodo = (p.get("metodo") or "MENSUAL").upper()
    crono = cronograma(imp, desde, hasta, metodo, p.get("porcentajes"))
    per = c.ejercicio * 100 + c.periodo
    del_periodo = next((x["importe"] for x in crono if x["periodo"] == per), CERO)
    # Reconocido: propuestas vigentes de otros periodos + lo reconocido directamente en libros (dato del usuario)
    previas = [e for e in c.db.scalars(select(AsientoAjuste).where(AsientoAjuste.empresa_id == c.empresa_id, AsientoAjuste.motor == "ANTICIPADOS",
                                                                     AsientoAjuste.vigente.is_(True),
                                                                     AsientoAjuste.estado.notin_(("RECHAZADO", "ANULADO", "REVERTIDO"))))
               if lj(e.calculo).get("codigo") == codigo and lj(e.calculo).get("periodo") != per]
    reconocido = sum((e.total_debe for e in previas), CERO) + dec(p.get("reconocido_libros"))
    esperado_acum = next((x["acumulado"] for x in crono if x["periodo"] == per), crono[-1]["acumulado"] if per > crono[-1]["periodo"] else CERO)
    importe = min(del_periodo if not p.get("ponerse_al_dia") else esperado_acum - reconocido, imp - reconocido)
    if importe <= 0:
        return Propuesta(tipo="SIN_ASIENTO", motor="ANTICIPADOS", glosa=f"Gasto anticipado {codigo} sin devengo pendiente", sin_asiento=True,
                         clasificacion="NO_REQUIERE_ASIENTO", huella=huella("ANT", codigo, per),
                         problema=f"Devengo de {concepto} en {per}.",
                         justificacion=f"Reconocido acumulado {reconocido:,.2f} de {imp:,.2f}: no hay importe pendiente para el periodo "
                                       "(el reconocimiento no puede superar el importe del contrato).",
                         calculo={"cronograma": crono, "reconocido": reconocido})
    t = pl.vigente(c.db, c.empresa_id, "ANT-DEVENGO", c.corte)
    dims = {"centro_costo": p.get("centro_costo"), "tercero": tercero}
    ls, glosa = pl.aplicar(c.db, c.empresa_id, t, {"importe_devengado": importe}, {"cuenta_gasto": cuenta_gasto, "cuenta_anticipado": cuenta_ant},
                           c.plan, dims, f"Devengo {concepto} {per % 100:02d}/{per // 100}")
    for x in ls:
        if x.cuenta == cuenta_ant:
            x.tercero = None if not x.cuenta.startswith(("12", "14", "16", "42", "46")) else x.tercero
    if p.get("cuenta_destino"):
        dest = pl.cuenta(c.db, c.empresa_id, c.plan, "cargas_imputables", p["cuenta_destino"])
        ls += [Linea(cuenta=dest, debe=importe, glosa=glosa, centro_costo=p.get("centro_costo")),
               Linea(cuenta=c.cuenta("cargas_imputables"), haber=importe, glosa=glosa)]
    pr = Propuesta(tipo="GASTO_ANTICIPADO", motor="ANTICIPADOS", glosa=glosa, lineas=ls, huella=huella("ANT", codigo, per),
                   problema=f"Consumo de {concepto} correspondiente a {per % 100:02d}/{per // 100} sin reconocer en resultados.",
                   sustento=f"Cobertura del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y} por {imp:,.2f}; método {metodo.lower()}.",
                   justificacion="Los gastos pagados por anticipado se reconocen en resultados a medida que se consume el servicio.",
                   documentacion=t.documentacion_requerida or "",
                   evidencias=[{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": reg.id,
                                "descripcion": f"Registro auxiliar de gasto anticipado {codigo}"}] if reg else [],
                   calculo={"codigo": codigo, "periodo": per, "importe_original": imp, "cobertura": [desde, hasta], "metodo": metodo,
                            "cronograma": crono, "reconocido_previo": reconocido, "importe_periodo": importe,
                            "pendiente_despues": imp - reconocido - importe, "cuenta_gasto": cuenta_gasto, "cuenta_anticipado": cuenta_ant})
    pr.efecto = f"Reconoce {importe:,.2f} de gasto y reduce el activo diferido a {imp - reconocido - importe:,.2f}."
    return pr


# ------------------------------------------------------------------ diferencias de cambio
MONETARIAS = ["10", "12", "13", "14", "16", "17", "40", "41", "42", "43", "44", "45", "46", "47"]
NO_MONETARIAS = ["122", "18", "2", "3", "422"]   # anticipos que se liquidan con bienes o servicios, existencias, activos


def diferencia_cambio(c: Ctx, p: dict) -> Propuesta:
    modo = (p.get("modo") or "CIERRE").upper()
    moneda = p.get("moneda") or "USD"
    if modo == "CONVERSION":
        return Propuesta(tipo="SIN_ASIENTO", motor="DIFERENCIA_CAMBIO", glosa="Diferencias de conversión de estados financieros", sin_asiento=True,
                         clasificacion="NO_REQUIERE_ASIENTO", huella=huella("DC-CONV", c.ejercicio, c.periodo, moneda),
                         justificacion="La conversión de estados financieros a una moneda de presentación distinta de la funcional (NIC 21) "
                                       "no genera asientos en los libros de la entidad: se presenta en otro resultado integral al convertir.")
    pol = parametro(c.db, c.empresa_id, "DIFERENCIA_CAMBIO", defecto={})
    monetarias = pol.get("monetarias") or MONETARIAS
    excluir = pol.get("no_monetarias") or NO_MONETARIAS
    clase_act, clase_pas = pol.get("tc_activos", "compra"), pol.get("tc_pasivos", "venta")
    ganancia = c.cuenta("ganancia_cambio", p.get("cuenta_ganancia"))
    perdida = c.cuenta("perdida_cambio", p.get("cuenta_perdida"))
    if modo == "LIQUIDACION":
        _req(p, "cuenta", "importe_me", "tc_registro", "tc_liquidacion")
        me = dec(p["importe_me"])
        dif = (me * (dec(p["tc_liquidacion"], None) - dec(p["tc_registro"], None))).quantize(C2, ROUND_HALF_UP)
        lado_activo = p.get("naturaleza", "ACTIVO").upper() == "ACTIVO"
        valor = dif if lado_activo else -dif
        filas = [{"cuenta": p["cuenta"], "tercero": p.get("tercero"), "saldo_me": me, "tc_registro": p["tc_registro"], "tc": p["tc_liquidacion"],
                  "diferencia": valor}]
        fuente = p.get("fuente_tipo_cambio") or "TC de la liquidación (comprobante bancario)"
        tc = dec(p["tc_liquidacion"], Decimal("0.000001"))
        if not p.get("fuente_tipo_cambio"):
            raise ErrorRegularizacion("Indique la fuente del tipo de cambio de la liquidación (no se usan TC sin fuente verificable).")
    else:
        tc_a, f_a = tipo_cambio(c.db, c.empresa_id, moneda, c.corte, clase_act)
        tc_p, f_p = tipo_cambio(c.db, c.empresa_id, moneda, c.corte, clase_pas)
        if tc_a is None or tc_p is None:
            raise ErrorRegularizacion(f_a if tc_a is None else f_p)
        filtro = LineaDiario.moneda == moneda
        sal = datos.saldos(c.db, c.empresa_id, c.ejercicio, c.periodo, None, ("cuenta", "documento_tercero", "moneda"), filtro)
        filas, excluidas = [], []
        for (cta, ter, mon), v in sorted(sal.items(), key=lambda x: (x[0][0], x[0][1] or "")):
            if mon != moneda or not v["me"]:
                continue
            if p.get("cuentas") and not any(cta.startswith(x) for x in p["cuentas"]):
                continue
            if any(cta.startswith(x) for x in excluir) or not any(cta.startswith(x) for x in monetarias):
                excluidas.append({"cuenta": cta, "tercero": ter, "saldo_me": v["me"], "motivo": "Partida no monetaria: se mantiene al TC histórico"})
                continue
            activo = v["mn"] >= 0 if cta[:1] != "4" else v["mn"] > 0
            t = tc_a if activo else tc_p
            act = (v["me"] * t).quantize(C2, ROUND_HALF_UP)
            dif = act - v["mn"]
            if abs(dif) < dec(pol.get("minimo", "0.01")):
                continue
            filas.append({"cuenta": cta, "tercero": ter, "naturaleza": "ACTIVO" if activo else "PASIVO", "saldo_me": v["me"], "valor_contable": v["mn"],
                          "tc": t, "valor_actualizado": act, "diferencia": dif, "resultado": "GANANCIA" if dif > 0 else "PERDIDA"})
        fuente = f"Activos: {f_a} ({clase_act}) · Pasivos: {f_p} ({clase_pas})"
        tc = tc_p
        if not filas:
            return Propuesta(tipo="SIN_ASIENTO", motor="DIFERENCIA_CAMBIO", glosa=f"Diferencia de cambio {moneda} {c.periodo:02d}/{c.ejercicio}",
                             sin_asiento=True, clasificacion="NO_REQUIERE_ASIENTO", huella=huella("DC", c.ejercicio, c.periodo, moneda, modo),
                             justificacion="Las partidas monetarias en moneda extranjera ya están expresadas al tipo de cambio de cierre.",
                             calculo={"excluidas": excluidas, "fuente_tc": fuente})
    ls = []
    g = p_ = CERO
    for f in filas:
        d = dec(f["diferencia"])
        if d > 0:
            ls.append(Linea(cuenta=f["cuenta"], debe=d, tercero=f.get("tercero"), glosa=f"Dif. cambio {moneda} {f['cuenta']}"))
            g += d
        else:
            ls.append(Linea(cuenta=f["cuenta"], haber=-d, tercero=f.get("tercero"), glosa=f"Dif. cambio {moneda} {f['cuenta']}"))
            p_ += -d
    if g:
        ls.append(Linea(cuenta=ganancia, haber=g, glosa=f"Ganancia por diferencia de cambio {moneda}"))
    if p_:
        ls.append(Linea(cuenta=perdida, debe=p_, glosa=f"Pérdida por diferencia de cambio {moneda}"))
    pr = Propuesta(tipo="DIFERENCIA_CAMBIO", motor="DIFERENCIA_CAMBIO", glosa=f"Diferencia de cambio {moneda} {modo.lower()} {c.periodo:02d}/{c.ejercicio}",
                   lineas=ls, moneda="PEN", tipo_cambio=tc, fuente_tc=fuente,
                   huella=huella("DC", c.ejercicio, c.periodo, moneda, modo, p.get("cuenta") or "", p.get("tercero") or ""),
                   problema=f"Partidas monetarias en {moneda} expresadas a un tipo de cambio distinto al de {'cierre' if modo == 'CIERRE' else 'liquidación'}.",
                   sustento=f"Saldo en moneda extranjera × TC ({fuente}).",
                   justificacion="Las partidas monetarias en moneda extranjera se convierten al tipo de cambio de cierre; la diferencia se "
                                 "reconoce en resultados (NIC 21). Las partidas no monetarias se mantienen al tipo de cambio histórico.",
                   documentacion="Publicación del tipo de cambio utilizado (fuente y fecha).",
                   calculo={"modo": modo, "moneda": moneda, "filas": filas, "excluidas": excluidas if modo != "LIQUIDACION" else [],
                            "ganancia": g, "perdida": p_, "neto": g - p_, "fuente_tc": fuente,
                            "politica": {"tc_activos": clase_act, "tc_pasivos": clase_pas}})
    pr.evidencias.append({"tipo": "CALCULO", "descripcion": f"Cálculo de diferencia de cambio: {len(filas)} partidas · {fuente}"})
    pr.efecto = f"Ganancia {g:,.2f} y pérdida {p_:,.2f}: efecto neto en resultados {g - p_:,.2f}."
    return pr


# ------------------------------------------------------------------ depreciación y amortización
def _meses_entre(desde: date, hasta: date) -> int:
    if hasta < desde:
        return 0
    return (hasta.year - desde.year) * 12 + hasta.month - desde.month + 1


def depreciacion(c: Ctx, p: dict) -> list[Propuesta]:
    q = select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == c.empresa_id, RegistroAuxiliar.tipo == "ACTIVO_FIJO", RegistroAuxiliar.vigente.is_(True))
    if p.get("codigos"):
        q = q.where(RegistroAuxiliar.clave.in_(p["codigos"]))
    regs = list(c.db.scalars(q.order_by(RegistroAuxiliar.clave)))
    if not regs:
        raise ErrorRegularizacion("No hay registro auxiliar de activos fijos (fase 5) para calcular la depreciación.")
    out = []
    inicio = date(c.ejercicio, 1, 1)
    for r in regs:
        d = lj(r.datos)
        if p.get("baja"):
            out.append(_baja(c, r, d, p))
            continue
        cf = _costo_final(d)
        residual = _d(d.get("valor_residual")) or CERO
        vida = int(d["vida_util_meses"]) if str(d.get("vida_util_meses") or "").strip().isdigit() else None
        uso = _f(d.get("fecha_uso"))
        cuenta_acum = d.get("cuenta_depreciacion") or None
        intangible = r.cuenta and r.cuenta.startswith("34")
        if not vida or not uso:
            out.append(Propuesta(tipo="DOCUMENTACION", motor="DEPRECIACION", glosa=f"Activo {r.clave} sin vida útil o fecha de uso", sin_asiento=True,
                                 clasificacion="REQUIERE_DOCUMENTACION", huella=huella("DEP-DOC", r.clave),
                                 justificacion="Sin vida útil financiera o fecha de disponibilidad para uso no se calcula la depreciación. "
                                               "Las tasas tributarias no reemplazan la vida útil financiera (NIC 16).",
                                 evidencias=[{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": r.id, "descripcion": f"Activo {r.clave}"}]))
            continue
        dep_ini = _d(d.get("depreciacion_acumulada_inicial")) or CERO
        depreciable = cf - residual
        # Cambio de estimación: prospectivo desde la fecha del cambio
        cambio = _f(p.get("fecha_cambio")) if p.get("nueva_vida_util_meses") else None
        desde = max(uso.replace(day=1), inicio)
        meses = _meses_entre(desde, c.corte) if uso <= c.corte else 0
        if cambio and cambio <= c.corte:
            m_antes = _meses_entre(desde, cambio.replace(day=1)) - 1 if cambio.replace(day=1) > desde else 0
            mensual_ant = depreciable / vida
            acum_cambio = dep_ini + (mensual_ant * m_antes)
            usados = _meses_entre(uso.replace(day=1), cambio.replace(day=1)) - 1
            restantes = max(int(p["nueva_vida_util_meses"]) - usados, 1)
            mensual_nueva = (depreciable - acum_cambio) / restantes
            esperado_periodo = (mensual_ant * m_antes + mensual_nueva * (meses - m_antes)).quantize(C2, ROUND_HALF_UP)
            nota_cambio = (f"Cambio de estimación al {cambio:%d/%m/%Y}: vida útil total {p['nueva_vida_util_meses']} meses; se aplica de forma "
                           "PROSPECTIVA (NIC 8): no se recalculan periodos anteriores al cambio.")
        else:
            esperado_periodo = (depreciable / vida * meses).quantize(C2, ROUND_HALF_UP)
            nota_cambio = None
        esperado_periodo = min(esperado_periodo, max(depreciable - dep_ini, CERO))
        # registrado en libros en el ejercicio (cuenta 39 con el código del activo como maquinaria/activo)
        reg_l = c.db.execute(select(LineaDiario.id, LineaDiario.periodo, LineaDiario.haber_mn - LineaDiario.debe_mn, LineaDiario.cuenta).where(
            LineaDiario.empresa_id == c.empresa_id, LineaDiario.ejercicio == c.ejercicio, LineaDiario.periodo >= 1, LineaDiario.periodo <= c.periodo,
            LineaDiario.cuenta.like("39%"), LineaDiario.activo_maquinaria == r.clave)).all()
        registrado = sum((dec(x[2]) for x in reg_l), CERO)
        del_mes = [x for x in reg_l if x[1] == c.periodo]
        mensual = (depreciable / vida).quantize(C2, ROUND_HALF_UP)
        dif = (esperado_periodo - registrado).quantize(C2)
        trib = None
        tasa = _d(d.get("tasa_tributaria"))
        if tasa is not None:
            trib = (cf * tasa / 100 / 12 * meses).quantize(C2, ROUND_HALF_UP)
        caso = "OMITIDA" if registrado == 0 and dif > 0 else ("DUPLICADA" if len(del_mes) > 1 and dif < 0 else ("EXCESO" if dif < 0 else "DIFERENCIA"))
        calc = {"activo": r.clave, "costo": cf, "valor_residual": residual, "vida_util_meses": vida, "metodo": d.get("metodo") or "LINEA_RECTA",
                "fecha_uso": uso, "depreciacion_acumulada_inicial": dep_ini, "importe_depreciable_pendiente": depreciable - dep_ini - registrado,
                "mensual": mensual, "meses_ejercicio": meses, "esperado_ejercicio": esperado_periodo, "registrado_ejercicio": registrado,
                "diferencia": dif, "caso": caso, "depreciacion_tributaria": trib,
                "diferencia_temporal": (esperado_periodo - trib) if trib is not None else None, "cambio_estimacion": nota_cambio,
                "centro_costo": d.get("centro_costo"), "proyecto": d.get("proyecto")}
        if not dif:
            continue
        cg = c.cuenta("amortizacion_gasto" if intangible else "depreciacion_gasto", p.get("cuenta_gasto") or d.get("cuenta_gasto"))
        ca = c.cuenta("amortizacion_acumulada" if intangible else "depreciacion_acumulada", cuenta_acum or p.get("cuenta_acumulada"))
        dims = {"centro_costo": d.get("centro_costo"), "proyecto": d.get("proyecto"), "maquinaria": r.clave}
        t = pl.vigente(c.db, c.empresa_id, "DEP-MENSUAL", c.corte)
        ls, glosa = pl.aplicar(c.db, c.empresa_id, t, {"importe": dif}, {"cuenta_gasto": cg, "cuenta_acumulada": ca}, c.plan, dims,
                               f"{'Amortización' if intangible else 'Depreciación'} {caso.lower()} {r.clave} {c.periodo:02d}/{c.ejercicio}")
        pr = Propuesta(tipo="DEPRECIACION", motor="DEPRECIACION", glosa=glosa, lineas=ls, calculo=calc,
                       huella=huella("DEP", r.clave, c.ejercicio, c.periodo, caso),
                       problema={"OMITIDA": f"No se registró la depreciación del activo {r.clave} en el ejercicio.",
                                 "DUPLICADA": f"La depreciación del activo {r.clave} se registró más de una vez en el periodo.",
                                 "EXCESO": f"La depreciación registrada del activo {r.clave} excede la calculada.",
                                 "DIFERENCIA": f"La depreciación registrada del activo {r.clave} difiere de la calculada."}[caso],
                       sustento=f"Costo {cf:,.2f} − residual {residual:,.2f} = {depreciable:,.2f} en {vida} meses ({mensual:,.2f}/mes) desde "
                                f"{uso:%d/%m/%Y}; esperado {esperado_periodo:,.2f}, registrado {registrado:,.2f}.",
                       justificacion="Depreciación financiera en línea recta desde la fecha de disponibilidad para su uso, sin superar el "
                                     "importe depreciable (NIC 16 / NIC 38). La depreciación tributaria se informa por separado y no se registra.",
                       documentacion="Registro de activos fijos y política de depreciación.",
                       evidencias=[{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": r.id, "descripcion": f"Activo {r.clave} ({d.get('descripcion') or ''})"}]
                       + [{"tipo": "LINEA", "tabla": "lineas_diario", "registro_id": x[0], "descripcion": f"Depreciación registrada {x[3]} periodo {x[1]:02d}: {x[2]}"} for x in reg_l])
        if nota_cambio:
            pr.tipo = "CAMBIO_ESTIMACION"
            pr.advertencias.append(nota_cambio)
        if trib is not None and trib != esperado_periodo:
            pr.advertencias.append(f"Depreciación tributaria {trib:,.2f} ≠ financiera {esperado_periodo:,.2f}: diferencia temporal a evaluar en la "
                                   "determinación del impuesto (no se registra como asiento de depreciación).")
        out.append(pr)
    return out


def _baja(c: Ctx, r, d, p) -> Propuesta:
    if not p.get("documento_baja"):
        raise ErrorRegularizacion("La baja de un activo requiere el documento que la sustenta (acta, informe técnico, venta o siniestro).")
    cf = _costo_final(d)
    acum = dec(p.get("depreciacion_acumulada_baja"))
    if acum <= 0 or acum > cf:
        raise ErrorRegularizacion("Indique la depreciación acumulada a la fecha de baja (entre 0 y el costo).")
    ca = c.cuenta("depreciacion_acumulada", d.get("cuenta_depreciacion"))
    cg = c.cuenta("baja_activo_gasto", p.get("cuenta_gasto"))
    neto = cf - acum
    ls = [Linea(cuenta=ca, debe=acum, maquinaria=r.clave), Linea(cuenta=cg, debe=neto, maquinaria=r.clave) if neto else None,
          Linea(cuenta=r.cuenta, haber=cf, maquinaria=r.clave)]
    ls = [x for x in ls if x]
    return Propuesta(tipo="BAJA_ACTIVO", motor="DEPRECIACION", glosa=f"Baja del activo {r.clave}", lineas=ls, validacion_profesional=True,
                     documento_sustento=p["documento_baja"], huella=huella("BAJA", r.clave),
                     problema=f"Activo {r.clave} retirado del uso sin baja contable.", sustento=f"Documento de baja: {p['documento_baja']}.",
                     justificacion="Un activo se da de baja cuando se dispone de él o no se esperan beneficios económicos futuros (NIC 16).",
                     documentacion="Acta o informe técnico de baja aprobado.", calculo={"costo": cf, "depreciacion_acumulada": acum, "valor_neto": neto},
                     evidencias=[{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": r.id, "descripcion": f"Activo {r.clave}"}])


# ------------------------------------------------------------------ deterioro y estimaciones
CLASES_DET = {"CXC": ("estimacion_cobranza_gasto", "estimacion_cobranza", ["12", "13", "14", "16"]),
              "EXISTENCIAS": ("desvalorizacion_existencias_gasto", "desvalorizacion_existencias", ["20", "21", "22", "23", "24", "25", "26"]),
              "ACTIVO": ("deterioro_activo_gasto", "deterioro_activo", ["33", "34"])}
METODOLOGIAS = ("INDIVIDUAL", "PERDIDA_ESPERADA", "VALOR_NETO_REALIZABLE", "VALOR_RECUPERABLE")


def deterioro(c: Ctx, p: dict) -> Propuesta:
    _req(p, "clase", "metodologia", "evidencia")
    clase = p["clase"].upper()
    if clase not in CLASES_DET:
        raise ErrorRegularizacion("Clase de deterioro no válida (CXC, EXISTENCIAS, ACTIVO).")
    if p["metodologia"] not in METODOLOGIAS:
        raise ErrorRegularizacion(f"Metodología no válida: {', '.join(METODOLOGIAS)}.")
    if p["metodologia"] == "PERDIDA_ESPERADA" and not (p.get("factores_prospectivos") or "").strip():
        raise ErrorRegularizacion("La pérdida crediticia esperada no se determina solo por antigüedad: documente la información prospectiva "
                                  "(condiciones económicas, comportamiento del cliente, garantías).")
    cg_k, ce_k, pref = CLASES_DET[clase]
    items = p.get("items") or []
    if not items:
        raise ErrorRegularizacion("Indique las partidas evaluadas (cuenta, tercero, importe contable y estimado recuperable o pérdida).")
    filas = []
    for it in items:
        cta = it.get("cuenta")
        if not cta or not any(cta.startswith(x) for x in pref):
            raise ErrorRegularizacion(f"La cuenta {cta} no corresponde a la clase {clase}.")
        contable = dec(it.get("importe_contable")) if it.get("importe_contable") not in (None, "") else datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, cta)
        if it.get("importe_recuperable") not in (None, ""):
            rec = dec(it["importe_recuperable"])
            perdida = max(contable - rec, CERO)
        elif it.get("porcentaje") not in (None, ""):
            perdida = (contable * dec(it["porcentaje"], None) / CIEN).quantize(C2, ROUND_HALF_UP)
            rec = contable - perdida
        else:
            raise ErrorRegularizacion(f"Partida {cta} {it.get('tercero') or ''}: indique el importe recuperable o el porcentaje de pérdida.")
        filas.append({"cuenta": cta, "tercero": it.get("tercero"), "importe_contable": contable, "importe_recuperable": rec, "estimacion_propuesta": perdida,
                      "justificacion": it.get("justificacion")})
    propuesta = sum((f["estimacion_propuesta"] for f in filas), CERO)
    ce = c.cuenta(ce_k, p.get("cuenta_estimacion"))
    existente = -dec(p["estimacion_existente"]) if p.get("estimacion_existente") not in (None, "") else datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, ce)
    existente = abs(existente)
    dif = (propuesta - existente).quantize(C2)
    if not dif:
        return Propuesta(tipo="SIN_ASIENTO", motor="DETERIORO", glosa="Estimación sin cambios", sin_asiento=True, clasificacion="NO_REQUIERE_ASIENTO",
                         huella=huella("DET", clase, c.ejercicio, c.periodo), justificacion="La estimación existente coincide con la evaluada.",
                         calculo={"filas": filas, "existente": existente, "propuesta": propuesta})
    if dif > 0:
        cg = c.cuenta(cg_k, p.get("cuenta_gasto"))
        ls = [Linea(cuenta=cg, debe=dif, glosa=f"Deterioro {clase.lower()} {c.periodo:02d}/{c.ejercicio}"),
              Linea(cuenta=ce, haber=dif, glosa=f"Estimación {clase.lower()}")]
        tipo_txt = "Reconoce deterioro adicional"
    else:
        cr = c.cuenta("recuperacion_deterioro", p.get("cuenta_recuperacion"))
        ls = [Linea(cuenta=ce, debe=-dif, glosa=f"Reversión de estimación {clase.lower()}"), Linea(cuenta=cr, haber=-dif, glosa="Recuperación de valor")]
        tipo_txt = "Revierte deterioro reconocido en exceso"
    pr = Propuesta(tipo="DETERIORO", motor="DETERIORO", glosa=f"{tipo_txt} — {clase.lower()}", lineas=ls, validacion_profesional=True,
                   huella=huella("DET", clase, c.ejercicio, c.periodo, ce),
                   problema=f"La estimación registrada ({existente:,.2f}) difiere de la evaluada ({propuesta:,.2f}).",
                   sustento=f"Metodología {p['metodologia'].replace('_', ' ').lower()}; evidencia: {p['evidencia']}.",
                   justificacion={"CXC": "Pérdidas crediticias esperadas (NIIF 9) con información prospectiva, no solo antigüedad.",
                                  "EXISTENCIAS": "Existencias al menor entre costo y valor neto realizable (NIC 2).",
                                  "ACTIVO": "Importe en libros superior al importe recuperable (NIC 36)."}[clase],
                   documentacion="Informe de evaluación de la estimación con la evidencia utilizada.",
                   calculo={"clase": clase, "metodologia": p["metodologia"], "factores_prospectivos": p.get("factores_prospectivos"), "filas": filas,
                            "estimacion_existente": existente, "estimacion_propuesta": propuesta, "diferencia": dif},
                   evidencias=[{"tipo": "CALCULO", "descripcion": f"Evaluación de {len(filas)} partidas · {p['evidencia']}"}])
    pr.advertencias.append("Propuesta basada en una estimación contable: requiere validación profesional antes de su aprobación.")
    pr.efecto = f"{tipo_txt}: efecto en resultados {-dif:,.2f}."
    return pr
