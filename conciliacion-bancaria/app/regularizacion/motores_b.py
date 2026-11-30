"""Generadores especializados (2/2): servicios en proceso, origen y destino, cuentas por cobrar y por pagar, bancaria,
planillas, tributaria, préstamos y corrección de errores de ejercicios anteriores (NIC 8)."""
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from app.analisis import destino as d3
from app.anexos.constructores import _d, _f
from app.models import (CentroCosto, DiferenciaConciliacion, LineaDiario, Materialidad, RegistroAuxiliar, ReglaAjuste)
from app.regularizacion import datos, plantillas as pl
from app.regularizacion.base import (C2, CERO, CIEN, ErrorRegularizacion, Linea, Propuesta, afecta_resultado, dec, huella, lj, puede)
from app.regularizacion.motores_a import Ctx, _ev_linea, _req


def _sin(tipo, motor, glosa, clasif, just, h, **kw) -> Propuesta:
    return Propuesta(tipo=tipo, motor=motor, glosa=glosa, sin_asiento=True, clasificacion=clasif, justificacion=just, huella=h, **kw)


# ------------------------------------------------------------------ servicios en proceso (cuenta 23)
def servicios(c: Ctx, p: dict) -> Propuesta:
    _req(p, "proyecto")
    proy = p["proyecto"]
    reg = c.db.scalar(select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == c.empresa_id, RegistroAuxiliar.tipo == "SERVICIO_PROCESO",
                                                     RegistroAuxiliar.clave == proy, RegistroAuxiliar.vigente.is_(True)))
    d = lj(reg.datos) if reg else {}
    cuenta23 = p.get("cuenta_proceso") or (reg.cuenta if reg else None) or pl.cuenta(c.db, c.empresa_id, c.plan, "servicios_proceso")
    # Costos acumulados del proyecto en la 23 (libro) más el costo acumulado anterior declarado en el auxiliar si no está en el libro
    sal = datos.saldos(c.db, c.empresa_id, c.ejercicio, c.periodo, [cuenta23[:2]], ("cuenta", "proyecto"))
    acumulado = sum((v["mn"] for (cta, pr_), v in sal.items() if pr_ == proy), CERO)
    sin_proy = sum((v["mn"] for (cta, pr_), v in sal.items() if not pr_), CERO)
    if not acumulado and d.get("costo_acumulado_anterior"):
        acumulado = _d(d.get("costo_acumulado_anterior")) or CERO
    estado = (p.get("estado") or d.get("estado_operativo") or "EN_PROCESO").upper()
    pct_ingreso = dec(p.get("porcentaje_ingreso_reconocido") if p.get("porcentaje_ingreso_reconocido") not in (None, "") else
                      (100 if estado == "CULMINADO" else d.get("avance") or 0), None)
    ya = dec(p.get("costo_ya_reconocido"))
    caso = (p.get("caso") or ("RECONOCIMIENTO" if estado == "CULMINADO" or pct_ingreso > 0 else "PENDIENTE")).upper()
    calc = {"proyecto": proy, "cuenta": cuenta23, "estado_operativo": estado, "estado_facturacion": d.get("estado_facturacion"),
            "costo_acumulado": acumulado, "costos_sin_proyecto": sin_proy, "porcentaje_ingreso_reconocido": pct_ingreso,
            "costo_ya_reconocido": ya, "etapas": {"acumulacion": "Costos incurridos registrados en la 23 (vía 71 / destino)",
                                                  "transferencia": "Traslado del costo del servicio terminado (23 → 21)",
                                                  "reconocimiento": "Costo en resultados al reconocer el ingreso (21 → 69)"}}
    evs = [{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": reg.id, "descripcion": f"Servicio en proceso {proy}"}] if reg else []
    if caso == "PENDIENTE":
        return _sin("DOCUMENTACION", "SERVICIOS", f"Servicio {proy} en proceso", "REQUIERE_DOCUMENTACION",
                    "El servicio continúa en proceso y no hay ingreso reconocido: los costos se mantienen como activo solo si se relacionan "
                    "con obligaciones de desempeño futuras y son recuperables. Documente el avance y la recuperabilidad.",
                    huella("SP", proy, c.ejercicio, c.periodo, caso), calculo=calc, evidencias=evs)
    if caso == "SUSPENDIDO":
        return _sin("DETERIORO", "SERVICIOS", f"Servicio {proy} suspendido", "REQUIERE_DOCUMENTACION",
                    "Costos de un servicio suspendido: evalúe su recuperabilidad (deterioro) con metodología y evidencia; no se reconoce "
                    "automáticamente.", huella("SP", proy, c.ejercicio, c.periodo, caso), calculo=calc, evidencias=evs)
    if caso == "EJERCICIO_ANTERIOR":
        return _sin("EJERCICIO_ANTERIOR", "SERVICIOS", f"Costos de ejercicios anteriores en {proy}", "REQUIERE_ASIENTO",
                    "Costos de un servicio culminado en un ejercicio anterior: evalúelos en el módulo de corrección de errores (NIC 8).",
                    huella("SP", proy, c.ejercicio, c.periodo, caso), calculo=calc, evidencias=evs)
    if caso in ("RECLASIFICACION_PROYECTO", "COSTO_DUPLICADO", "COSTO_CAPITALIZADO"):
        return _sin({"RECLASIFICACION_PROYECTO": "RECLASIFICACION", "COSTO_DUPLICADO": "EXTORNO", "COSTO_CAPITALIZADO": "RECLASIFICACION"}[caso],
                    "SERVICIOS", f"{caso.replace('_', ' ').capitalize()} en {proy}",
                    "REQUIERE_RECLASIFICACION" if caso != "COSTO_DUPLICADO" else "REQUIERE_EXTORNO",
                    "Genere la propuesta en el motor de reclasificación o de extornos con las líneas originales identificadas.",
                    huella("SP", proy, c.ejercicio, c.periodo, caso), calculo=calc, evidencias=evs)
    importe = (acumulado * pct_ingreso / CIEN).quantize(C2, ROUND_HALF_UP) - ya
    if importe <= 0:
        return _sin("SIN_ASIENTO", "SERVICIOS", f"Servicio {proy} sin costo pendiente de reconocer", "NO_REQUIERE_ASIENTO",
                    "El costo correspondiente al ingreso reconocido ya está en resultados.", huella("SP", proy, c.ejercicio, c.periodo, caso), calculo=calc)
    t = pl.vigente(c.db, c.empresa_id, "SP-RECONOCIMIENTO", c.corte)
    cuentas = {"cuenta_terminados": c.cuenta("productos_terminados", p.get("cuenta_terminados")), "cuenta_proceso": cuenta23,
               "cuenta_costo": c.cuenta("costo_servicio", p.get("cuenta_costo"))}
    ls, glosa = pl.aplicar(c.db, c.empresa_id, t, {"importe": importe}, cuentas, c.plan, {"proyecto": proy, "centro_costo": d.get("centro_costo")},
                           f"Reconocimiento del costo del servicio {proy}")
    calc.update(importe_reconocer=importe, cuentas=cuentas)
    pr = Propuesta(tipo="SERVICIOS_PROCESO", motor="SERVICIOS", glosa=glosa, lineas=ls, validacion_profesional=True, calculo=calc, evidencias=evs,
                   huella=huella("SP", proy, c.ejercicio, c.periodo, caso),
                   problema=f"Servicio {proy} {'culminado' if estado == 'CULMINADO' else 'con ingreso reconocido'} con {acumulado:,.2f} de costos en la 23.",
                   sustento=f"Costo acumulado {acumulado:,.2f} × {pct_ingreso}% de ingreso reconocido − {ya:,.2f} ya reconocido.",
                   justificacion="El costo se reconoce en resultados cuando se reconoce el ingreso del servicio (NIIF 15; NIC 2 para el costo). "
                                 "No se mantienen costos como activo solo porque el servicio no se ha facturado. No se usa 23 contra 79: la 79 es "
                                 "contrapartida del destino, no del costo de ventas.",
                   documentacion=t.documentacion_requerida or "")
    if estado == "CULMINADO" and "FACTUR" in (d.get("estado_facturacion") or "").upper():
        pr.advertencias.append("Servicio culminado pendiente de facturar: evalúe el reconocimiento del ingreso devengado (activo del contrato o cuenta "
                               "por cobrar no facturada) en una propuesta separada.")
    if sin_proy:
        pr.advertencias.append(f"Hay {sin_proy:,.2f} en la cuenta {cuenta23[:2]} sin proyecto: reclasifíquelos al proyecto correspondiente.")
    return pr


# ------------------------------------------------------------------ origen y destino
def _esperado(c: Ctx, reglas, origen, pol):
    centros = {x.codigo: x for x in c.db.scalars(select(CentroCosto).where(CentroCosto.empresa_id == c.empresa_id))}
    esp, sin = defaultdict(lambda: CERO), CERO
    for x in origen:
        neto = x.debe_mn - x.haber_mn
        unidad = centros[x.centro_costo].unidad_negocio if x.centro_costo in centros else None
        apl = d3._aplicables(reglas, x.cuenta, x.centro_costo, x.proyecto, unidad, x.activo_maquinaria)
        if apl:
            for r in apl:
                if r.cuenta_destino:
                    esp[(r.cuenta_destino, x.centro_costo)] += (neto * r.porcentaje / CIEN).quantize(C2)
        elif x.cuenta in c.plan.cuentas and c.plan.cuentas[x.cuenta].cuenta_destino_debe:
            esp[(c.plan.cuentas[x.cuenta].cuenta_destino_debe, x.centro_costo)] += neto
        elif x.centro_costo in centros and centros[x.centro_costo].cuenta_destino:
            esp[(centros[x.centro_costo].cuenta_destino, x.centro_costo)] += neto
        else:
            sin += neto
    return esp, sin


def destino(c: Ctx, p: dict) -> list[Propuesta]:
    pol = d3.politica(c.db, c.empresa_id)
    if p.get("solo_presentacion") or not pol.usa_destino or pol.modo == "NO_APLICA":
        return [_sin("PARAMETRIZACION", "DESTINO", "Corrección de parametrización de origen y destino", "REQUIERE_CORRECCION_PARAMETRIZACION",
                     "El problema corresponde a la configuración del estado de resultados o de la política de destino (no a un hecho "
                     "económico): se corrige la parametrización; no se genera un asiento ficticio.",
                     huella("OD-PAR", c.ejercicio, c.periodo), accion_alternativa="Revise la política de destino y los rubros del estado de resultados.")]
    reglas = d3.reglas_vigentes(c.db, c.empresa_id, c.corte)
    excl = [r.cuenta_origen for r in reglas if r.excluir]
    q = select(LineaDiario).where(LineaDiario.empresa_id == c.empresa_id, LineaDiario.ejercicio == c.ejercicio, LineaDiario.periodo == c.periodo)
    if p.get("asientos"):
        claves = set(p["asientos"])
    else:
        claves = None
    grupos = defaultdict(list)
    for x in c.db.scalars(q.order_by(LineaDiario.id)):
        k = datos.clave_asiento(x)
        if claves is None or k in claves:
            grupos[k].append(x)
    cargas = pl.cuenta(c.db, c.empresa_id, c.plan, "cargas_imputables", p.get("cuenta_transferencia"))
    out, sin_regla = [], []
    for k, ls in grupos.items():
        origen = [x for x in ls if x.cuenta.startswith("6") and d3._empieza(x.cuenta, pol.destinables) and not d3._empieza(x.cuenta, excl)]
        dest = [x for x in ls if d3._empieza(x.cuenta, pol.destino)]
        trans = [x for x in ls if x.cuenta.startswith(pol.cargas)]
        if not origen and not dest:
            continue
        esp, sin = _esperado(c, reglas, origen, pol)
        if sin:
            sin_regla.append({"asiento": k, "importe": sin})
        reg = defaultdict(lambda: CERO)
        for x in dest:
            reg[(x.cuenta, x.centro_costo)] += x.debe_mn - x.haber_mn
        claves9 = set(esp) | set(reg)
        filas, lineas = [], []
        for k9 in sorted(claves9, key=lambda z: (z[0], z[1] or "")):
            e_, r_ = esp.get(k9, CERO), reg.get(k9, CERO)
            dif = (e_ - r_).quantize(C2)
            filas.append({"cuenta_destino": k9[0], "centro_costo": k9[1], "esperado": e_, "registrado": r_, "diferencia": dif, "ajuste": dif,
                          "saldo_proyectado": r_ + dif})
            if dif:
                lineas.append(Linea(cuenta=k9[0], debe=dif if dif > 0 else CERO, haber=-dif if dif < 0 else CERO, centro_costo=k9[1],
                                    glosa=f"Destino de gastos asiento {ls[0].subdiario or ''}-{ls[0].numero_asiento}"))
        total_ajuste = sum((x.debe - x.haber for x in lineas), CERO)
        t79 = sum((x.haber_mn - x.debe_mn for x in trans), CERO)
        total9 = sum(reg.values(), CERO)
        dif79 = (total9 + total_ajuste) - t79      # la 79 debe igualar la clase 9 resultante
        if dif79:
            lineas.append(Linea(cuenta=trans[0].cuenta if trans else cargas, debe=-dif79 if dif79 < 0 else CERO, haber=dif79 if dif79 > 0 else CERO,
                                glosa="Cargas imputables a cuentas de costos y gastos"))
        if not lineas:
            continue
        o = sum((x.debe_mn - x.haber_mn for x in origen), CERO)
        sumreg = total9
        sumesp = sum(esp.values(), CERO)
        caso = ("SIN_DESTINO" if not dest else "DUPLICADO" if sumreg > sumesp and sumesp and sumreg >= 2 * sumesp - Decimal("0.01")
                else "INCOMPLETO" if 0 < abs(sumreg) < abs(sumesp) else "INCORRECTO" if any(f["diferencia"] for f in filas) else "CONTRAPARTIDA")
        asi = f"{ls[0].subdiario or ''}-{ls[0].numero_asiento}"
        pr = Propuesta(tipo="ORIGEN_DESTINO", motor="DESTINO", glosa=f"Regularización de destino ({caso.lower().replace('_', ' ')}) asiento {asi}",
                       lineas=lineas, huella=huella("OD", k, caso),
                       problema={"SIN_DESTINO": f"Gasto por naturaleza ({o:,.2f}) sin destino registrado en el asiento {asi}.",
                                 "DUPLICADO": f"El destino del asiento {asi} está registrado dos veces ({sumreg:,.2f} frente a {sumesp:,.2f}).",
                                 "INCOMPLETO": f"Destino incompleto en el asiento {asi} ({sumreg:,.2f} de {sumesp:,.2f}).",
                                 "INCORRECTO": f"Destino registrado en cuentas o centros distintos a los esperados en el asiento {asi}.",
                                 "CONTRAPARTIDA": f"La cuenta {pol.cargas} no coincide con la clase 9 en el asiento {asi}."}[caso],
                       sustento="Destino esperado según reglas de distribución vigentes, destino del plan de cuentas o del centro de costo.",
                       justificacion="La clase 9 refleja la distribución por función de los gastos por naturaleza con contrapartida en cargas "
                                     "imputables (79); no es un gasto adicional y no afecta el resultado por naturaleza.",
                       documentacion="Política de distribución de gastos vigente.",
                       evidencias=[_ev_linea(x) for x in origen + dest + trans],
                       calculo={"asiento": k, "caso": caso, "gasto_origen": o, "sujeto": o, "filas": filas, "cuenta_transferencia": cargas,
                                "transferencia_registrada": t79, "sin_regla": sin})
        pr.efecto = "No afecta el resultado por naturaleza: corrige la distribución analítica (clase 9 / 79)."
        out.append(pr)
    if sin_regla and not out:
        return [_sin("PARAMETRIZACION", "DESTINO", "Gastos sin regla de distribución", "REQUIERE_CORRECCION_PARAMETRIZACION",
                     "Hay gastos destinables sin regla de distribución, destino en el plan ni en el centro de costo: no se inventa un destino. "
                     "Configure la regla de distribución y vuelva a generar.", huella("OD-SR", c.ejercicio, c.periodo),
                     calculo={"sin_regla": sin_regla})]
    if sin_regla:
        for pr in out:
            pr.advertencias.append(f"{len(sin_regla)} asientos tienen gastos sin regla de distribución: requieren configurar la regla.")
    return out


# ------------------------------------------------------------------ cuentas por cobrar y por pagar
def cuentas(c: Ctx, p: dict) -> Propuesta:
    _req(p, "lado", "caso")
    lado, caso = p["lado"].upper(), p["caso"].upper()
    if lado not in ("CXC", "CXP"):
        raise ErrorRegularizacion("Lado no válido: CXC o CXP.")
    ter = p.get("tercero")
    h = huella(lado, caso, ter, p.get("documento") or "", c.ejercicio, c.periodo)
    if caso == "SALDO_ANTIGUO":
        return _sin("EVALUACION_LEGAL" if lado == "CXP" else "DOCUMENTACION", "CUENTAS", f"Saldo antiguo {lado} {ter or ''}",
                    "REQUIERE_EVALUACION_LEGAL" if lado == "CXP" else "REQUIERE_DOCUMENTACION",
                    ("Un pasivo no se elimina por su antigüedad: requiere evaluación contable y legal de su exigibilidad (prescripción, "
                     "condonación o extinción) antes de cualquier ajuste." if lado == "CXP" else
                     "Un saldo antiguo por cobrar no se elimina automáticamente: evalúe el deterioro con metodología y evidencia, o el "
                     "castigo con sustento legal y tributario."), h)
    if caso in ("COBRANZA_SIN_APLICACION", "PAGO_SIN_APLICACION", "NOTA_CREDITO_PENDIENTE") and not p.get("cuenta_destino"):
        return _sin("SIN_ASIENTO", "CUENTAS", f"Aplicación auxiliar {lado} {ter or ''}", "NO_REQUIERE_ASIENTO",
                    "El cobro, pago o nota de crédito y el documento están en la misma cuenta: corresponde una APLICACIÓN AUXILIAR de "
                    "documentos (fase 4 / ERP), no un asiento contable.", h,
                    accion_alternativa="Aplicar el documento en el auxiliar (compensación de partidas) sin asiento.")
    if caso == "DIFERENCIA_AUXILIAR" and not p.get("cuenta_contrapartida"):
        return _sin("DOCUMENTACION", "CUENTAS", f"Diferencia auxiliar vs contabilidad {lado}", "REQUIERE_DOCUMENTACION",
                    "La diferencia entre el auxiliar y la contabilidad debe explicarse con documentos antes de ajustar; no se ajusta contra "
                    "una cuenta puente.", h)
    if caso in ("PROVISION_DUPLICADA", "DIFERENCIA_CAMBIO", "DETERIORO"):
        destino_m = {"PROVISION_DUPLICADA": ("EXTORNO", "REQUIERE_EXTORNO"), "DIFERENCIA_CAMBIO": ("DIFERENCIA_CAMBIO", "REQUIERE_AJUSTE_IMPORTE"),
                     "DETERIORO": ("DETERIORO", "REQUIERE_AJUSTE_IMPORTE")}[caso]
        return _sin(destino_m[0], "CUENTAS", f"{caso.replace('_', ' ').capitalize()} {lado}", destino_m[1],
                    f"Utilice el motor especializado de {destino_m[0].lower().replace('_', ' ')}.", h)
    _req(p, "importe")
    imp = dec(p["importe"])
    base = dict(tercero=ter, razon_social=p.get("razon_social"), tipo_documento=p.get("tipo_documento"), serie=p.get("serie"), numero=p.get("numero"))
    adv = []
    if caso in ("ANTICIPO_APLICACION", "COBRANZA_SIN_APLICACION", "PAGO_SIN_APLICACION", "NOTA_CREDITO_PENDIENTE", "RECLASIFICACION"):
        if lado == "CXC":
            ca = pl.cuenta(c.db, c.empresa_id, c.plan, "anticipo_clientes", p.get("cuenta_origen"))
            cd = pl.cuenta(c.db, c.empresa_id, c.plan, "facturas_por_cobrar", p.get("cuenta_destino"))
            ls = [Linea(cuenta=ca, debe=imp, glosa="Aplicación de anticipo / cobranza", **base), Linea(cuenta=cd, haber=imp, glosa="Documento por cobrar", **base)]
        else:
            ca = pl.cuenta(c.db, c.empresa_id, c.plan, "anticipo_proveedores", p.get("cuenta_origen"))
            cd = pl.cuenta(c.db, c.empresa_id, c.plan, "facturas_por_pagar", p.get("cuenta_destino"))
            ls = [Linea(cuenta=cd, debe=imp, glosa="Documento por pagar", **base), Linea(cuenta=ca, haber=imp, glosa="Aplicación de anticipo / pago", **base)]
            adv.append("La compensación contable de saldos no equivale a la extinción jurídica de la obligación: verifique el sustento.")
        if ca == cd:
            return _sin("SIN_ASIENTO", "CUENTAS", "Aplicación auxiliar", "NO_REQUIERE_ASIENTO",
                        "Origen y destino en la misma cuenta: corresponde una aplicación auxiliar, no un asiento.", h)
        just = "El anticipo, cobro o pago está registrado en una cuenta distinta al documento que cancela: se reclasifica para presentar el saldo neto real."
    elif caso == "CORRIENTE_NO_CORRIENTE" and lado == "CXP":
        cnc = pl.cuenta(c.db, c.empresa_id, c.plan, "cxp_no_corriente", p.get("cuenta_no_corriente"))
        cc_ = p.get("cuenta_corriente") or pl.cuenta(c.db, c.empresa_id, c.plan, "facturas_por_pagar")
        ls = [Linea(cuenta=cc_, debe=imp, glosa="Porción no corriente", **base), Linea(cuenta=cnc, haber=imp, glosa="Porción no corriente", **base)]
        just = "Las obligaciones con vencimiento mayor a doce meses desde el cierre se presentan como no corrientes (NIC 1)."
    elif caso == "OBLIGACION_OMITIDA" and lado == "CXP":
        _req(p, "cuenta_gasto", "documento")
        cd = pl.cuenta(c.db, c.empresa_id, c.plan, "facturas_por_pagar", p.get("cuenta_destino"))
        ls = [Linea(cuenta=p["cuenta_gasto"], debe=imp, glosa="Obligación omitida", centro_costo=p.get("centro_costo")),
              Linea(cuenta=cd, haber=imp, glosa="Obligación omitida", **base)]
        just = "Obligación presente con documento recibido no registrada en el periodo (integridad del pasivo)."
    elif caso == "DIFERENCIA_AUXILIAR":
        cta = p.get("cuenta") or pl.cuenta(c.db, c.empresa_id, c.plan, "facturas_por_cobrar" if lado == "CXC" else "facturas_por_pagar")
        if len((p.get("justificacion") or "").strip()) < 20:
            raise ErrorRegularizacion("Explique el origen documentado de la diferencia (mínimo 20 caracteres).")
        signo = imp if lado == "CXC" else -imp
        ls = [Linea(cuenta=cta, debe=signo if signo > 0 else CERO, haber=-signo if signo < 0 else CERO, **base),
              Linea(cuenta=p["cuenta_contrapartida"], debe=-signo if signo < 0 else CERO, haber=signo if signo > 0 else CERO, glosa="Diferencia documentada")]
        just = p["justificacion"]
    else:
        raise ErrorRegularizacion("Caso no válido para cuentas por cobrar / pagar.")
    pr = Propuesta(tipo=lado, motor="CUENTAS", glosa=(p.get("glosa") or f"{caso.replace('_', ' ').capitalize()} {lado} {ter or ''}")[:255], lineas=ls,
                   huella=h, advertencias=adv, problema=p.get("problema") or f"{caso.replace('_', ' ').capitalize()} del tercero {ter or ''}.",
                   sustento="Partidas pendientes de las fases 3, 4 y 5 y documentos del tercero.", justificacion=just,
                   documentacion="Documentos del tercero (comprobante, nota de crédito, constancia de pago).",
                   documento_sustento=p.get("documento"))
    if p.get("partida_id"):
        pr.evidencias.append({"tipo": "PARTIDA", "tabla": "open_items", "registro_id": int(p["partida_id"]), "descripcion": "Partida abierta (fase 4)"})
    pr.efecto = "Afecta el resultado del ejercicio." if afecta_resultado(ls) else "Reclasificación de balance: no afecta el resultado."
    return pr


# ------------------------------------------------------------------ bancaria
CONCEPTOS_BANCO = ("COMISION", "ITF", "INTERES", "CARGO", "ABONO_IDENTIFICADO", "TRANSFERENCIA_INCOMPLETA", "ERROR_CONTABLE",
                   "DEPOSITO_TRANSITO", "CHEQUE_PENDIENTE", "DESCONOCIDO")
_PALABRAS = [("ITF", "ITF"), ("COMIS", "COMISION"), ("PORTES", "COMISION"), ("MANTEN", "COMISION"), ("INTERES", "INTERES")]


def clasificar_banco(texto: str) -> str:
    t = (texto or "").upper()
    return next((c for k, c in _PALABRAS if k in t), "DESCONOCIDO")


def _cuenta_conciliacion(c: Ctx, dif) -> str | None:
    """Cuenta contable de la cuenta bancaria conciliada (ámbito de la conciliación de la fase 6)."""
    from app.models import Conciliacion, CuentaBancaria
    run = c.db.get(Conciliacion, dif.run_id)
    cb_id = lj(run.ambito).get("cuenta_bancaria_id") if run else None
    cb = c.db.get(CuentaBancaria, int(cb_id)) if cb_id else None
    return cb.cuenta_contable if cb else None


def bancaria(c: Ctx, p: dict) -> Propuesta:
    dif = None
    if p.get("diferencia_id"):
        dif = c.db.get(DiferenciaConciliacion, int(p["diferencia_id"]))
        if not dif or dif.empresa_id != c.empresa_id:
            raise ErrorRegularizacion("Diferencia de conciliación no encontrada.")
    concepto = (p.get("concepto") or (clasificar_banco(f"{dif.explicacion} {dif.documento or ''} {lj(dif.evidencia) if dif.evidencia else ''}")
                                     if dif else "DESCONOCIDO")).upper()
    if dif and dif.clasificacion == "DIFERENCIA_TEMPORAL":
        concepto = "DEPOSITO_TRANSITO" if concepto == "DESCONOCIDO" else concepto
    if concepto not in CONCEPTOS_BANCO:
        raise ErrorRegularizacion("Concepto bancario no válido.")
    imp = dec(p.get("importe") or (abs(dif.importe) if dif else 0))
    cuenta_banco = p.get("cuenta_banco") or (dif.cuenta if dif else None) or (_cuenta_conciliacion(c, dif) if dif else None)
    h = huella("BAN", dif.id if dif else "", cuenta_banco, p.get("fecha") or (dif.fecha if dif else ""), imp, concepto)
    evs = [{"tipo": "CONCILIACION", "tabla": "reconciliation_differences", "registro_id": dif.id, "descripcion": f"Diferencia {dif.codigo}: {dif.explicacion}"}] if dif else []
    if concepto in ("DEPOSITO_TRANSITO", "CHEQUE_PENDIENTE"):
        return _sin("SIN_ASIENTO", "BANCARIA", f"{concepto.replace('_', ' ').capitalize()} — sin ajuste", "NO_REQUIERE_ASIENTO",
                    "Diferencia temporal: el movimiento ya está en libros y se reflejará en el banco en un periodo posterior. No se ajusta.",
                    h, evidencias=evs)
    if concepto == "DESCONOCIDO":
        return _sin("DOCUMENTACION", "BANCARIA", "Movimiento bancario por identificar", "REQUIERE_DOCUMENTACION",
                    "No se asignan cuentas definitivas a movimientos de naturaleza desconocida: identifique el origen (nota de cargo/abono, "
                    "tercero) y clasifíquelo antes de proponer un asiento.", h, evidencias=evs)
    if not cuenta_banco or not cuenta_banco.startswith("10"):
        raise ErrorRegularizacion("Indique la cuenta bancaria (10x).")
    if imp <= 0:
        raise ErrorRegularizacion("Indique el importe.")
    contra = {"COMISION": "gastos_bancarios", "ITF": "itf", "INTERES": "intereses_ganados"}.get(concepto)
    cp = c.cuenta(contra, p.get("cuenta_contrapartida")) if contra else p.get("cuenta_contrapartida")
    if not cp:
        raise ErrorRegularizacion(f"Para «{concepto.lower().replace('_', ' ')}» indique la cuenta de contrapartida identificada con su evidencia.")
    if not c.plan.existe(cp):
        raise ErrorRegularizacion(f"La cuenta {cp} no existe en el plan.")
    abono = concepto in ("INTERES", "ABONO_IDENTIFICADO") or (concepto in ("TRANSFERENCIA_INCOMPLETA", "ERROR_CONTABLE") and p.get("sentido") == "ABONO")
    if dif and concepto not in ("INTERES", "ABONO_IDENTIFICADO") and not p.get("sentido"):
        abono = dif.importe > 0 and concepto in ("TRANSFERENCIA_INCOMPLETA", "ERROR_CONTABLE")
    me = dec(p.get("importe_me")) if p.get("importe_me") else CERO
    tc = dec(p.get("tipo_cambio"), Decimal("0.000001")) if p.get("tipo_cambio") else None
    ter = p.get("tercero")
    banco = Linea(cuenta=cuenta_banco, debe=imp if abono else CERO, haber=CERO if abono else imp, debe_me=me if abono else CERO,
                  haber_me=CERO if abono else me, glosa=f"{concepto.replace('_', ' ').capitalize()} según estado de cuenta")
    otra = Linea(cuenta=cp, debe=CERO if abono else imp, haber=imp if abono else CERO, debe_me=CERO if abono else me, haber_me=me if abono else CERO,
                 glosa=banco.glosa, tercero=ter, centro_costo=p.get("centro_costo"))
    pr = Propuesta(tipo="BANCARIA", motor="BANCARIA", glosa=f"{concepto.replace('_', ' ').capitalize()} {cuenta_banco} {p.get('fecha') or (dif.fecha if dif else '')}",
                   lineas=[banco, otra] if abono else [otra, banco], evidencias=evs, huella=h, moneda="USD" if me else "PEN",
                   tipo_cambio=tc, fuente_tc=p.get("fuente_tipo_cambio"),
                   problema=f"Movimiento del estado de cuenta ({concepto.lower().replace('_', ' ')}) no registrado en libros.",
                   sustento="Conciliación bancaria (fase 6) y estado de cuenta.",
                   justificacion="El banco registró una operación real de la empresa que no figura en libros; se registra con la clasificación "
                                 "identificada y su evidencia.", documentacion="Estado de cuenta y nota de cargo/abono.")
    pr.efecto = "Afecta el resultado del ejercicio." if afecta_resultado(pr.lineas) else "No afecta el resultado."
    return pr


# ------------------------------------------------------------------ planillas
CONCEPTOS_PLANILLA = {
    "REMUNERACION": ("gasto_remuneraciones", "remuneraciones_por_pagar"), "GRATIFICACION": ("gasto_gratificaciones", "gratificaciones_por_pagar"),
    "CTS": ("gasto_cts", "cts_por_pagar"), "VACACIONES": ("gasto_vacaciones", "vacaciones_por_pagar"),
    "BONIFICACION": ("gasto_bonificaciones", "bonificaciones_por_pagar"), "LIQUIDACION": ("gasto_remuneraciones", "remuneraciones_por_pagar"),
    "ESSALUD": ("gasto_essalud", "essalud_por_pagar"),
    "AFP": ("remuneraciones_por_pagar", "afp_por_pagar"), "ONP": ("remuneraciones_por_pagar", "onp_por_pagar"),
    "QUINTA": ("remuneraciones_por_pagar", "quinta_por_pagar"), "RETENCION_JUDICIAL": ("remuneraciones_por_pagar", "retenciones_judiciales"),
    "PRESTAMO_PERSONAL": ("remuneraciones_por_pagar", "prestamos_personal"), "ADELANTO": ("remuneraciones_por_pagar", "prestamos_personal"),
}


def planillas(c: Ctx, p: dict) -> Propuesta:
    items = p.get("diferencias") or []
    if not items:
        raise ErrorRegularizacion("Indique las diferencias entre planilla y contabilidad por concepto.")
    detallado = (p.get("modo") or "AGRUPADO").upper() == "DETALLADO"
    if detallado and not puede(c.db, c.empresa_id, c.usuario, "datos_personales"):
        raise ErrorRegularizacion("El detalle por trabajador requiere permiso de acceso a datos personales; use el modo agrupado.")
    grupos = defaultdict(lambda: CERO)
    filas = []
    for it in items:
        con = (it.get("concepto") or "").upper()
        if con not in CONCEPTOS_PLANILLA:
            raise ErrorRegularizacion(f"Concepto de planilla no válido: {con}.")
        dif = dec(it.get("importe_planilla")) - dec(it.get("importe_libro"))
        if not dif:
            continue
        k = (con, it.get("centro_costo"), it.get("trabajador") if detallado else None)
        grupos[k] += dif
        filas.append({"concepto": con, "centro_costo": it.get("centro_costo"), "trabajador": it.get("trabajador") if detallado else "(agrupado)",
                      "planilla": dec(it.get("importe_planilla")), "libro": dec(it.get("importe_libro")), "diferencia": dif})
    ls = []
    for (con, cc, trab), dif in sorted(grupos.items(), key=lambda x: (x[0][0], x[0][1] or "", x[0][2] or "")):
        cd, ch = CONCEPTOS_PLANILLA[con]
        a, b = c.cuenta(cd), c.cuenta(ch)
        imp = abs(dif)
        g = f"Diferencia de planilla {con.lower().replace('_', ' ')}"
        x1 = Linea(cuenta=a, debe=imp if dif > 0 else CERO, haber=imp if dif < 0 else CERO, glosa=g, centro_costo=cc if a[:1] == "6" else None,
                   tercero=trab if a.startswith("41") else None)
        x2 = Linea(cuenta=b, debe=imp if dif < 0 else CERO, haber=imp if dif > 0 else CERO, glosa=g, tercero=trab if b.startswith(("41", "14")) else None)
        ls += [x1, x2]
    if not ls:
        return _sin("SIN_ASIENTO", "PLANILLAS", "Planilla conciliada", "NO_REQUIERE_ASIENTO", "No hay diferencias entre planilla y contabilidad.",
                    huella("PLA", c.ejercicio, c.periodo))
    pr = Propuesta(tipo="PLANILLA", motor="PLANILLAS", glosa=f"Regularización de planilla {c.periodo:02d}/{c.ejercicio}", lineas=ls,
                   huella=huella("PLA", c.ejercicio, c.periodo, *sorted(f"{k[0]}|{k[1]}|{k[2]}" for k in grupos)),
                   problema="Diferencias entre la planilla del periodo y su registro contable.",
                   sustento="Conciliación de planillas (fase 6) / auditoría de planillas (fase 7).",
                   justificacion="Se registra contablemente lo que la planilla determina. No se generan pagos, descuentos ni devoluciones al personal.",
                   documentacion="Planilla del periodo y resumen por concepto.",
                   calculo={"modo": "DETALLADO" if detallado else "AGRUPADO", "filas": filas})
    pr.advertencias.append("Las retenciones, préstamos y adelantos se registran como movimientos entre cuentas del personal; no generan pagos.")
    if p.get("diferencia_id"):
        pr.evidencias.append({"tipo": "CONCILIACION", "tabla": "reconciliation_differences", "registro_id": int(p["diferencia_id"]),
                              "descripcion": "Diferencia de conciliación de planillas"})
    return pr


# ------------------------------------------------------------------ tributaria
TRATAMIENTOS = ("AJUSTE_CONTABLE", "RECLASIFICACION", "REPARO", "DIFERENCIA_TEMPORAL", "DIFERENCIA_PERMANENTE", "RECTIFICACION", "PAGO")


def _regla_validada(c: Ctx, regla_id):
    r = c.db.get(ReglaAjuste, int(regla_id)) if regla_id else None
    if not r or r.empresa_id != c.empresa_id or r.tipo != "TRIBUTARIA":
        return None, "No se indicó una regla tributaria de la empresa."
    if not r.fuente_oficial or not r.norma_referencia:
        return None, "La regla tributaria no tiene norma ni fuente oficial."
    if r.estado_validacion != "VALIDADA":
        return None, f"La regla tributaria {r.clave} está pendiente de validación profesional."
    if (r.vigente_desde and r.vigente_desde > c.corte) or (r.vigente_hasta and r.vigente_hasta < c.corte):
        return None, f"La regla tributaria {r.clave} no está vigente al {c.corte:%d/%m/%Y}."
    return r, None


def tributaria(c: Ctx, p: dict) -> Propuesta:
    _req(p, "tratamiento", "impuesto")
    tr = p["tratamiento"].upper()
    if tr not in TRATAMIENTOS:
        raise ErrorRegularizacion(f"Tratamiento no válido: {', '.join(TRATAMIENTOS)}.")
    h = huella("TRI", p["impuesto"], tr, p.get("referencia") or "", c.ejercicio, c.periodo)
    textos = {"REPARO": "Un reparo tributario se refleja como adición o deducción en la declaración jurada; NO genera automáticamente un "
                        "asiento contable. Si además existe un error contable, evalúelo por separado.",
              "DIFERENCIA_PERMANENTE": "Una diferencia permanente afecta solo la determinación del impuesto del periodo y no genera "
                                       "impuesto diferido ni asiento de ajuste.",
              "RECTIFICACION": "La rectificación de una declaración es un trámite tributario (integración con SUNAT en la fase 12); no se "
                               "presenta desde este módulo.",
              "PAGO": "El pago de tributos es una operación de tesorería; no se efectúa desde este módulo."}
    if tr in textos:
        return _sin("REPARO_TRIBUTARIO", "TRIBUTARIA", f"{tr.replace('_', ' ').capitalize()} — {p['impuesto']}", "REQUIERE_EVALUACION_TRIBUTARIA",
                    textos[tr], h, calculo={"tratamiento": tr, "impuesto": p["impuesto"], "importe": p.get("importe")})
    regla, motivo = _regla_validada(c, p.get("regla_id"))
    if not regla:
        return _sin("REPARO_TRIBUTARIO", "TRIBUTARIA", f"Evaluación tributaria pendiente — {p['impuesto']}", "REQUIERE_EVALUACION_TRIBUTARIA",
                    f"Pendiente de evaluación: {motivo} No se generan asientos tributarios sin una regla con fuente oficial, vigencia y "
                    "validación profesional.", h)
    rp = lj(regla.parametros)
    _req(p, "importe")
    imp = dec(p["importe"])
    if tr == "DIFERENCIA_TEMPORAL":
        tasa = rp.get("tasa")
        if tasa in (None, ""):
            raise ErrorRegularizacion("La regla validada no define la tasa aplicable.")
        ir = (imp * dec(tasa, None) / CIEN).quantize(C2, ROUND_HALF_UP)
        deducible = (p.get("sentido") or "DEDUCIBLE").upper() == "DEDUCIBLE"
        g = c.cuenta("impuesto_diferido_gasto", p.get("cuenta_gasto"))
        if deducible:
            ls = [Linea(cuenta=c.cuenta("activo_diferido", p.get("cuenta_diferido")), debe=ir), Linea(cuenta=g, haber=ir)]
        else:
            ls = [Linea(cuenta=g, debe=ir), Linea(cuenta=c.cuenta("pasivo_diferido", p.get("cuenta_diferido")), haber=ir)]
        for x in ls:
            x.glosa = f"Impuesto a la renta diferido ({'deducible' if deducible else 'imponible'})"
        pr = Propuesta(tipo="IMPUESTO_DIFERIDO", motor="TRIBUTARIA", glosa=ls[0].glosa, lineas=ls, validacion_profesional=True, huella=h,
                       problema=f"Diferencia temporal de {imp:,.2f} entre la base contable y tributaria.",
                       sustento=f"{imp:,.2f} × tasa {tasa}% según {regla.norma_referencia} ({regla.fuente_oficial}).",
                       justificacion="Las diferencias temporales generan activos o pasivos por impuesto diferido (NIC 12).",
                       documentacion="Cálculo de diferencias temporales y regla tributaria validada.",
                       calculo={"diferencia_temporal": imp, "tasa": tasa, "impuesto_diferido": ir, "regla": regla.clave, "version_regla": regla.version})
        return pr
    _req(p, "cuenta_debe", "cuenta_haber")
    for cta in (p["cuenta_debe"], p["cuenta_haber"]):
        if not c.plan.existe(cta):
            raise ErrorRegularizacion(f"La cuenta {cta} no existe en el plan.")
    ls = [Linea(cuenta=p["cuenta_debe"], debe=imp, glosa=p.get("glosa")), Linea(cuenta=p["cuenta_haber"], haber=imp, glosa=p.get("glosa"))]
    pr = Propuesta(tipo="TRIBUTARIA", motor="TRIBUTARIA", glosa=(p.get("glosa") or f"{tr.replace('_', ' ').capitalize()} {p['impuesto']}")[:255],
                   lineas=ls, validacion_profesional=True, huella=h,
                   problema=p.get("problema") or f"Registro contable de {p['impuesto']} por corregir.",
                   sustento=f"Regla {regla.clave} v{regla.version}: {regla.norma_referencia} ({regla.fuente_oficial}).",
                   justificacion=p.get("justificacion") or "Ajuste contable de la cuenta tributaria (distinto de un reparo o rectificación).",
                   documentacion="Evaluación tributaria documentada.", calculo={"tratamiento": tr, "regla": regla.clave})
    return pr


# ------------------------------------------------------------------ préstamos
def prestamos(c: Ctx, p: dict) -> Propuesta:
    _req(p, "contrato", "caso")
    caso = p["caso"].upper()
    con = c.db.scalar(select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == c.empresa_id, RegistroAuxiliar.tipo == "CONTRATO_FINANCIERO",
                                                     RegistroAuxiliar.clave == p["contrato"], RegistroAuxiliar.vigente.is_(True)))
    if not con:
        raise ErrorRegularizacion("Contrato financiero no encontrado en los registros auxiliares (fase 5).")
    dc = lj(con.datos)
    cuotas = []
    for r in c.db.scalars(select(RegistroAuxiliar).where(RegistroAuxiliar.empresa_id == c.empresa_id, RegistroAuxiliar.tipo == "CUOTA_FINANCIERA",
                                                         RegistroAuxiliar.vigente.is_(True))):
        d = lj(r.datos)
        if str(d.get("contrato")) == con.clave:
            cuotas.append({"numero": int(d.get("numero") or 0), "vencimiento": _f(d.get("fecha_vencimiento")), "capital": _d(d.get("capital")) or CERO,
                           "interes": _d(d.get("interes")) or CERO, "pagada": str(d.get("pagada") or "").upper() in ("S", "SI", "1", "TRUE"), "id": r.id})
    cuotas.sort(key=lambda x: x["numero"])
    if not cuotas:
        raise ErrorRegularizacion("El contrato no tiene cronograma de cuotas importado.")
    corte = c.corte
    evs = [{"tipo": "REGISTRO", "tabla": "annex_support_records", "registro_id": con.id, "descripcion": f"Contrato {con.clave} ({dc.get('entidad') or ''})"}]
    h = huella("PRE", con.clave, c.ejercicio, c.periodo, caso)
    cuenta = con.cuenta
    if caso == "INTERES_DEVENGADO":
        sig = next((q for q in cuotas if q["vencimiento"] and q["vencimiento"] > corte), None)
        if not sig:
            return _sin("SIN_ASIENTO", "PRESTAMOS", "Sin intereses por devengar", "NO_REQUIERE_ASIENTO", "No quedan cuotas posteriores al corte.", h)
        prev = next((q for q in reversed(cuotas) if q["vencimiento"] and q["vencimiento"] <= corte), None)
        ini = prev["vencimiento"] if prev else _f(dc.get("fecha_desembolso"))
        if not ini:
            raise ErrorRegularizacion("No se puede determinar el inicio del periodo de intereses (fecha de desembolso).")
        dias_t = (sig["vencimiento"] - ini).days
        dias = (corte - ini).days
        metodo = (p.get("metodo") or "PRORRATA").upper()
        if metodo == "INTERES_EFECTIVO":
            _req(p, "tasa_efectiva_anual")
            capital_pend = sum((q["capital"] for q in cuotas if q["vencimiento"] and q["vencimiento"] > ini), CERO)
            tea = dec(p["tasa_efectiva_anual"], None) / CIEN
            factor = Decimal(str((1 + float(tea)) ** (dias / 360) - 1))
            interes = (capital_pend * factor).quantize(C2, ROUND_HALF_UP)
            sust = f"Capital pendiente {capital_pend:,.2f} × ((1 + {p['tasa_efectiva_anual']}%)^({dias}/360) − 1) — método del interés efectivo."
        else:
            interes = (sig["interes"] * dias / dias_t).quantize(C2, ROUND_HALF_UP)
            sust = f"Interés de la cuota {sig['numero']} ({sig['interes']:,.2f}) × {dias}/{dias_t} días transcurridos al corte."
        interes -= dec(p.get("interes_ya_registrado"))
        if interes <= 0:
            return _sin("SIN_ASIENTO", "PRESTAMOS", "Intereses ya registrados", "NO_REQUIERE_ASIENTO", "Los intereses devengados ya están registrados.", h)
        t = pl.vigente(c.db, c.empresa_id, "PRV-INTERESES", corte)
        ls, glosa = pl.aplicar(c.db, c.empresa_id, t, {"importe_devengado": interes},
                               {"cuenta_gasto": c.cuenta("intereses_prestamo", p.get("cuenta_gasto")),
                                "cuenta_pasivo": c.cuenta("intereses_por_pagar", p.get("cuenta_pasivo"))}, c.plan,
                               {"tercero": dc.get("ruc_entidad")}, f"Intereses devengados {con.clave} al {corte:%d/%m/%Y}")
        pr = Propuesta(tipo="PRESTAMO", motor="PRESTAMOS", glosa=glosa, lineas=ls, huella=h, evidencias=evs,
                       problema=f"Intereses del préstamo {con.clave} devengados al corte y no registrados.", sustento=sust,
                       justificacion="Se reconoce solo el interés del tiempo transcurrido hasta el corte; los intereses futuros no son gasto del periodo.",
                       documentacion="Cronograma vigente del préstamo.",
                       calculo={"contrato": con.clave, "metodo": metodo, "desde": ini, "corte": corte, "dias": dias, "dias_cuota": dias_t,
                                "cuota": sig["numero"], "interes": interes})
        return pr
    capital_pend = sum((q["capital"] for q in cuotas if not q["pagada"] and (q["vencimiento"] is None or q["vencimiento"] > corte)), CERO)
    vencidas_impagas = [q for q in cuotas if not q["pagada"] and q["vencimiento"] and q["vencimiento"] <= corte]
    saldo = -datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, cuenta) if cuenta else CERO
    if caso == "RECLASIFICACION":
        lim = date(corte.year + 1, corte.month, min(corte.day, 28))
        corriente = sum((q["capital"] for q in cuotas if not q["pagada"] and q["vencimiento"] and corte < q["vencimiento"] <= lim), CERO)
        no_corriente = capital_pend - corriente
        cnc = pl.cuenta(c.db, c.empresa_id, c.plan, "prestamo_no_corriente", p.get("cuenta_no_corriente") or dc.get("cuenta_no_corriente"))
        cc_ = pl.cuenta(c.db, c.empresa_id, c.plan, "prestamo_corriente", p.get("cuenta_corriente") or dc.get("cuenta_corriente") or cuenta)
        saldo_nc = -datos.saldo_cuenta(c.db, c.empresa_id, c.ejercicio, c.periodo, cnc)
        ajuste = (no_corriente - saldo_nc).quantize(C2)
        if not ajuste:
            return _sin("SIN_ASIENTO", "PRESTAMOS", "Clasificación corriente correcta", "NO_REQUIERE_ASIENTO",
                        "La porción no corriente registrada coincide con el cronograma.", h)
        if ajuste > 0:   # falta pasar a no corriente
            ls = [Linea(cuenta=cc_, debe=ajuste), Linea(cuenta=cnc, haber=ajuste)]
        else:            # pasar porción que vence en 12 meses a corriente
            ls = [Linea(cuenta=cnc, debe=-ajuste), Linea(cuenta=cc_, haber=-ajuste)]
        for x in ls:
            x.glosa, x.tercero = f"Clasificación corriente / no corriente {con.clave}", dc.get("ruc_entidad")
        return Propuesta(tipo="PRESTAMO", motor="PRESTAMOS", glosa=f"Reclasificación corriente / no corriente {con.clave}", lineas=ls, huella=h, evidencias=evs,
                         problema=f"La porción no corriente registrada ({saldo_nc:,.2f}) difiere de la del cronograma ({no_corriente:,.2f}).",
                         sustento=f"Capital pendiente {capital_pend:,.2f}: corriente (vence hasta {lim:%d/%m/%Y}) {corriente:,.2f}, no corriente {no_corriente:,.2f}.",
                         justificacion="Las obligaciones que vencen dentro de los doce meses siguientes al cierre se presentan como corrientes (NIC 1).",
                         documentacion="Cronograma vigente.", calculo={"capital_pendiente": capital_pend, "corriente": corriente,
                                                                     "no_corriente": no_corriente, "registrado_no_corriente": saldo_nc})
    if caso in ("CUOTAS_NO_REGISTRADAS", "DIFERENCIA_CRONOGRAMA"):
        esperado = capital_pend + sum((q["capital"] for q in vencidas_impagas), CERO)
        dif = (saldo - esperado).quantize(C2)
        calc = {"saldo_contable": saldo, "capital_segun_cronograma": esperado, "diferencia": dif,
                "cuotas_vencidas_impagas": [q["numero"] for q in vencidas_impagas]}
        if not dif:
            return _sin("SIN_ASIENTO", "PRESTAMOS", "Préstamo conciliado con el cronograma", "NO_REQUIERE_ASIENTO", "El saldo coincide con el cronograma.", h,
                        calculo=calc)
        if not p.get("cuenta_contrapartida"):
            return _sin("DOCUMENTACION", "PRESTAMOS", f"Diferencia con el cronograma {con.clave}", "REQUIERE_DOCUMENTACION",
                        f"El saldo contable ({saldo:,.2f}) difiere del cronograma ({esperado:,.2f}) en {dif:,.2f}: identifique las cuotas no "
                        "registradas con el estado de cuenta antes de proponer el asiento.", h, calculo=calc, evidencias=evs)
        cp = p["cuenta_contrapartida"]
        if not c.plan.existe(cp):
            raise ErrorRegularizacion(f"La cuenta {cp} no existe en el plan.")
        ls = [Linea(cuenta=cuenta, debe=dif, tercero=dc.get("ruc_entidad")), Linea(cuenta=cp, haber=dif)] if dif > 0 else \
             [Linea(cuenta=cp, debe=-dif), Linea(cuenta=cuenta, haber=-dif, tercero=dc.get("ruc_entidad"))]
        for x in ls:
            x.glosa = f"Cuotas no registradas {con.clave}"
        return Propuesta(tipo="PRESTAMO", motor="PRESTAMOS", glosa=f"Cuotas no registradas {con.clave}", lineas=ls, huella=h, evidencias=evs, calculo=calc,
                         problema=f"El saldo del préstamo difiere del cronograma en {dif:,.2f}.", sustento="Cronograma y estado de cuenta bancario.",
                         justificacion="El saldo del préstamo debe corresponder al capital pendiente según el cronograma vigente.",
                         documentacion="Estado de cuenta de la entidad financiera.")
    raise ErrorRegularizacion("Caso no válido: INTERES_DEVENGADO, RECLASIFICACION, CUOTAS_NO_REGISTRADAS o DIFERENCIA_CRONOGRAMA.")


# ------------------------------------------------------------------ errores de ejercicios anteriores (NIC 8)
NATURALEZAS_NIC8 = ("ERROR", "OMISION", "DUPLICIDAD", "CLASIFICACION", "RECONOCIMIENTO", "CAMBIO_POLITICA", "CAMBIO_ESTIMACION")


def nic8(c: Ctx, p: dict) -> Propuesta:
    _req(p, "naturaleza", "ejercicio_afectado", "importe", "cuenta_afectada", "lado_cuenta_afectada")
    nat = p["naturaleza"].upper()
    if nat not in NATURALEZAS_NIC8:
        raise ErrorRegularizacion(f"Naturaleza no válida: {', '.join(NATURALEZAS_NIC8)}.")
    imp = dec(p["importe"])
    afectado = int(p["ejercicio_afectado"])
    cta = p["cuenta_afectada"]
    if not c.plan.existe(cta):
        raise ErrorRegularizacion(f"La cuenta {cta} no existe en el plan.")
    lado = p["lado_cuenta_afectada"].upper()
    mat = c.db.scalar(select(Materialidad).where(Materialidad.empresa_id == c.empresa_id, Materialidad.ejercicio == afectado,
                                                 Materialidad.estado == "APROBADA").order_by(Materialidad.id.desc()).limit(1))
    if p.get("material") is not None:
        material, base_mat = bool(p["material"]), "evaluación profesional indicada"
    elif mat:
        material, base_mat = imp >= mat.materialidad_global, f"materialidad global aprobada {mat.materialidad_global:,.2f} (fase 7)"
    else:
        raise ErrorRegularizacion("Evalúe la materialidad: no hay materialidad aprobada para el ejercicio afectado; indíquela expresamente.")
    calc = {"naturaleza": nat, "ejercicio_afectado": afectado, "importe": imp, "material": material, "base_materialidad": base_mat,
            "efecto_acumulado": imp, "informacion_comparativa": "Reexpresar comparativos" if material and nat != "CAMBIO_ESTIMACION" else "No aplica",
            "impuestos_asociados": p.get("impuestos_asociados") or "Pendiente de evaluación tributaria (no se calcula automáticamente)"}
    h = huella("NIC8", nat, afectado, cta, imp, p.get("referencia") or "")
    if nat == "CAMBIO_ESTIMACION" or (not material and nat != "CAMBIO_POLITICA"):
        _req(p, "cuenta_resultado")
        cr = p["cuenta_resultado"]
        if not c.plan.existe(cr):
            raise ErrorRegularizacion(f"La cuenta {cr} no existe en el plan.")
        tipo = "CAMBIO_ESTIMACION" if nat == "CAMBIO_ESTIMACION" else "EJERCICIO_ANTERIOR"
        just = ("Un cambio de estimación se reconoce de forma prospectiva en el resultado del periodo del cambio y de los futuros (NIC 8)."
                if nat == "CAMBIO_ESTIMACION" else
                "Error no material de un ejercicio anterior: se corrige en el resultado del periodo actual, revelando su naturaleza.")
        contra = cr
        especial = False
    else:
        contra = pl.cuenta(c.db, c.empresa_id, c.plan, "resultados_acumulados", p.get("cuenta_patrimonio"))
        tipo = "EJERCICIO_ANTERIOR"
        just = ("Error material de un ejercicio anterior o cambio de política: corrección retroactiva contra resultados acumulados del "
                "periodo más antiguo presentado y reexpresión de la información comparativa (NIC 8). No se usa automáticamente la cuenta 59: "
                "se utiliza la cuenta configurada por la empresa.")
        especial = True
    ls = [Linea(cuenta=cta, debe=imp if lado == "D" else CERO, haber=imp if lado == "H" else CERO, glosa=f"Corrección {nat.lower()} {afectado}",
                tercero=p.get("tercero"), centro_costo=p.get("centro_costo")),
          Linea(cuenta=contra, debe=imp if lado == "H" else CERO, haber=imp if lado == "D" else CERO, glosa=f"Corrección {nat.lower()} {afectado}")]
    pr = Propuesta(tipo=tipo, motor="NIC8", glosa=f"Corrección de {nat.lower().replace('_', ' ')} del ejercicio {afectado}", lineas=ls, huella=h,
                   validacion_profesional=True, aprobacion_especial=especial, calculo=calc,
                   problema=p.get("problema") or f"{nat.capitalize()} del ejercicio {afectado} por {imp:,.2f} en la cuenta {cta}.",
                   sustento=p.get("sustento") or f"Materialidad: {base_mat}.", justificacion=just,
                   documentacion="Análisis del error, cálculo del efecto acumulado y su efecto en comparativos e impuestos.")
    if especial:
        pr.advertencias.append("Afecta patrimonio e información comparativa: requiere aprobación especializada.")
    pr.advertencias.append("Los impuestos asociados se evalúan por separado; la propuesta no los calcula.")
    return pr
