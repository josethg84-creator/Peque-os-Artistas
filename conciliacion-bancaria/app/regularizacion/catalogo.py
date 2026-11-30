"""Catálogo de tipos de regularización, cuentas configurables y biblioteca de plantillas contables.

Las cuentas sugeridas son PREFIJOS del PCGE que se resuelven contra el plan de cuentas de la empresa: solo se usan cuentas
que existen en su plan (o, si no se importó el plan, que tienen movimientos). Si ninguna existe, la propuesta se bloquea
pidiendo configurar la cuenta: el sistema nunca inventa códigos. La empresa puede fijar cada cuenta en
«Configuración → cuentas» (adjustment_rules tipo CUENTAS)."""
import json

from sqlalchemy import select

from app.models import LineaPlantilla, PlantillaAjuste, TipoAjuste

# codigo, nombre, motor, clasificación, genera asiento, validación profesional, aprobación especial, descripción
TIPOS = [
    ("MANUAL", "Asiento manual de regularización", "MANUAL", "REQUIERE_ASIENTO", True, False, False, "Elaborado en el editor por el contador."),
    ("AJUSTE_IMPORTE", "Ajuste de importe", "MANUAL", "REQUIERE_AJUSTE_IMPORTE", True, False, False, "Corrige un importe registrado en exceso o en defecto."),
    ("RECLASIFICACION", "Reclasificación contable", "RECLASIFICACION", "REQUIERE_RECLASIFICACION", True, False, False,
     "Traslada un importe entre cuentas o dimensiones con impacto contable."),
    ("CORRECCION_DIMENSION", "Corrección de dimensión analítica en el ERP", "RECLASIFICACION", "REQUIERE_CORRECCION_PARAMETRIZACION",
     False, False, False, "Solo cambia centro de costo, proyecto o unidad: se corrige el registro en el ERP sin asiento."),
    ("EXTORNO", "Extorno o reversión", "EXTORNO", "REQUIERE_EXTORNO", True, False, False,
     "Revierte total o parcialmente un asiento original o una regularización anterior."),
    ("PROVISION_DEVENGO", "Obligación devengada (servicio recibido o beneficio)", "PROVISIONES", "REQUIERE_ASIENTO", True, False, False,
     "Obligación presente con importe fiable (devengo): no es una provisión sujeta a incertidumbre."),
    ("PROVISION_INCIERTA", "Provisión sujeta a incertidumbre", "PROVISIONES", "REQUIERE_ASIENTO", True, True, False,
     "Estimación de una obligación incierta en cuantía o vencimiento: requiere juicio profesional."),
    ("GASTO_ANTICIPADO", "Devengo de gasto pagado por anticipado", "ANTICIPADOS", "REQUIERE_ASIENTO", True, False, False,
     "Reconocimiento periódico del consumo de seguros, alquileres, licencias, suscripciones y servicios."),
    ("DIFERENCIA_CAMBIO", "Diferencia de cambio de partidas monetarias", "DIFERENCIA_CAMBIO", "REQUIERE_AJUSTE_IMPORTE", True, False, False,
     "Actualización al cierre o por liquidación de partidas monetarias en moneda extranjera."),
    ("DEPRECIACION", "Depreciación o amortización", "DEPRECIACION", "REQUIERE_ASIENTO", True, False, False,
     "Depreciación omitida, duplicada o con diferencias; amortización de intangibles."),
    ("BAJA_ACTIVO", "Baja de activo sustentada", "DEPRECIACION", "REQUIERE_ASIENTO", True, True, False, "Requiere documento de baja y evaluación."),
    ("DETERIORO", "Deterioro y estimaciones contables", "DETERIORO", "REQUIERE_AJUSTE_IMPORTE", True, True, False,
     "Pérdidas crediticias esperadas, desvalorización de existencias, deterioro de activos y su reversión."),
    ("SERVICIOS_PROCESO", "Regularización de servicios en proceso", "SERVICIOS", "REQUIERE_ASIENTO", True, True, False,
     "Transferencia y reconocimiento de costos acumulados (NIIF 15 / NIC 2 según corresponda)."),
    ("ORIGEN_DESTINO", "Regularización de origen y destino", "DESTINO", "REQUIERE_ASIENTO", True, False, False,
     "Destino faltante, incompleto, incorrecto o duplicado de gastos por naturaleza (clase 9 / 79)."),
    ("CXC", "Regularización de cuentas por cobrar", "CUENTAS", "REQUIERE_RECLASIFICACION", True, False, False,
     "Anticipos, cobranzas sin aplicación, notas de crédito, reclasificaciones."),
    ("CXP", "Regularización de cuentas por pagar", "CUENTAS", "REQUIERE_RECLASIFICACION", True, False, False,
     "Anticipos a proveedores, pagos sin aplicación, notas de crédito, corriente / no corriente."),
    ("BANCARIA", "Regularización bancaria", "BANCARIA", "REQUIERE_ASIENTO", True, False, False,
     "Comisiones, ITF, intereses y cargos o abonos identificados en la conciliación bancaria."),
    ("PLANILLA", "Regularización de planillas", "PLANILLAS", "REQUIERE_ASIENTO", True, False, False,
     "Diferencias entre la planilla y la contabilidad; no genera pagos ni descuentos al personal."),
    ("TRIBUTARIA", "Ajuste contable de tributos", "TRIBUTARIA", "REQUIERE_ASIENTO", True, True, False,
     "Ajuste o reclasificación contable de cuentas tributarias (no es un reparo ni una rectificación)."),
    ("IMPUESTO_DIFERIDO", "Impuesto a la renta diferido", "TRIBUTARIA", "REQUIERE_ASIENTO", True, True, False,
     "Diferencias temporales con regla tributaria validada (tasa con fuente oficial)."),
    ("PRESTAMO", "Regularización de préstamos", "PRESTAMOS", "REQUIERE_ASIENTO", True, False, False,
     "Intereses devengados, cuotas no registradas, corriente / no corriente, diferencias con el cronograma."),
    ("EJERCICIO_ANTERIOR", "Corrección de error de ejercicios anteriores (NIC 8)", "NIC8", "REQUIERE_ASIENTO", True, True, True,
     "Afecta patrimonio o información comparativa: aprobación especializada."),
    ("CAMBIO_ESTIMACION", "Cambio de estimación contable (prospectivo)", "NIC8", "REQUIERE_ASIENTO", True, True, False,
     "Se reconoce en el periodo del cambio y en los futuros; nunca retroactivo."),
    ("PARAMETRIZACION", "Corrección de parametrización (sin asiento)", "SIN_ASIENTO", "REQUIERE_CORRECCION_PARAMETRIZACION", False, False, False,
     "Errores de presentación de reportes o configuración del ERP: no se generan asientos ficticios."),
    ("DOCUMENTACION", "Documentación adicional (sin asiento)", "SIN_ASIENTO", "REQUIERE_DOCUMENTACION", False, False, False,
     "Se requiere sustento antes de evaluar un ajuste."),
    ("REPARO_TRIBUTARIO", "Reparo o evaluación tributaria (sin asiento)", "SIN_ASIENTO", "REQUIERE_EVALUACION_TRIBUTARIA", False, False, False,
     "Adiciones o deducciones en la declaración jurada: no generan asiento contable automático."),
    ("EVALUACION_LEGAL", "Evaluación legal (sin asiento)", "SIN_ASIENTO", "REQUIERE_EVALUACION_LEGAL", False, False, False,
     "Prescripción, extinción o exigibilidad de obligaciones: evaluación legal previa."),
    ("SIN_ASIENTO", "No requiere asiento contable", "SIN_ASIENTO", "NO_REQUIERE_ASIENTO", False, False, False,
     "Diferencias temporales o hechos que no requieren registro contable."),
]
TIPO = {t[0]: t for t in TIPOS}

# concepto → prefijos PCGE sugeridos (se resuelven contra el plan de la empresa; vacío = debe configurarse)
CUENTAS_DEFECTO = {
    "ganancia_cambio": ["776"], "perdida_cambio": ["676"],
    "gastos_bancarios": ["6391", "639"], "itf": ["6413", "641"], "intereses_ganados": ["7721", "772"],
    "intereses_prestamo": ["6731", "673"], "intereses_por_pagar": ["4551", "455"], "costos_financieros": ["6391", "639"],
    "servicios_por_pagar": ["4699", "469"], "honorarios_por_pagar": ["4241", "424", "4699"],
    "remuneraciones_por_pagar": ["4111", "411"], "gratificaciones_por_pagar": ["4114", "411"], "vacaciones_por_pagar": ["4115", "411"],
    "cts_por_pagar": ["4151", "415"], "participaciones_por_pagar": ["413"], "bonificaciones_por_pagar": ["4119", "411"],
    "provision_incierta": ["48"],
    "gasto_servicios": ["63"], "gasto_honorarios": ["632"], "gasto_alquileres": ["635"], "gasto_servicios_basicos": ["636"],
    "gasto_remuneraciones": ["6211", "621"], "gasto_gratificaciones": ["6214", "621"], "gasto_vacaciones": ["6215", "621"],
    "gasto_cts": ["6291", "629"], "gasto_participaciones": ["622"], "gasto_bonificaciones": ["621"],
    "depreciacion_gasto": ["681"], "depreciacion_acumulada": ["391", "39"], "amortizacion_gasto": ["682"], "amortizacion_acumulada": ["392", "39"],
    "estimacion_cobranza_gasto": ["684"], "estimacion_cobranza": ["19"],
    "desvalorizacion_existencias_gasto": ["685"], "desvalorizacion_existencias": ["29"],
    "deterioro_activo_gasto": ["686", "685"], "deterioro_activo": ["36"], "recuperacion_deterioro": ["756", "75"],
    "baja_activo_gasto": ["655", "65"],
    "cargas_imputables": ["79"], "costo_servicio": ["692", "69"], "productos_terminados": ["21"], "variacion_produccion": ["71"],
    "servicios_proceso": ["23"],
    "resultados_acumulados": [],            # NIC 8: debe configurarse expresamente (no se usa la cuenta 59 de forma automática)
    "impuesto_diferido_gasto": ["882", "88"], "pasivo_diferido": ["491"], "activo_diferido": ["371", "37"],
    "igv": ["40111", "4011"], "anticipados": ["18"],
    "anticipo_clientes": ["122"], "facturas_por_cobrar": ["1212", "121"], "anticipo_proveedores": ["422"], "facturas_por_pagar": ["4212", "421"],
    "prestamo_no_corriente": [], "prestamo_corriente": [], "cxp_no_corriente": [],
    "gasto_essalud": ["6271", "627"], "essalud_por_pagar": ["4031", "403"], "onp_por_pagar": ["4032", "403"],
    "afp_por_pagar": ["4170", "417", "407"], "quinta_por_pagar": ["40174", "4017"], "retenciones_judiciales": [],
    "prestamos_personal": ["1411", "141"],
}

VARIABLES = ["importe", "importe_original", "importe_pendiente", "diferencia", "tipo_cambio", "porcentaje", "importe_devengado",
             "saldo_actualizado", "importe_me", "base", "igv", "dias", "meses"]

# codigo, nombre, categoría (tipo), descripción, condiciones, dimensiones, documentación, glosa, responsable, líneas [(lado, cuenta, fórmula, glosa)]
PLANTILLAS = [
    ("RCL-CUENTA", "Reclasificación entre cuentas", "RECLASIFICACION", "Traslada el importe de la cuenta de origen a la cuenta correcta.",
     "La cuenta de origen tiene saldo suficiente del hecho reclasificado.", [], "Documento original y análisis de la naturaleza del hecho.",
     "Reclasificación de {cuenta_origen} a {cuenta_destino}", "SUPERVISOR",
     [("D", "{cuenta_destino}", "importe", None), ("H", "{cuenta_origen}", "importe", None)]),
    ("PRV-SERVICIO", "Servicio recibido pendiente de facturación", "PROVISION_DEVENGO", "Devengo del servicio recibido en el periodo.",
     "Servicio efectivamente prestado y medido con fiabilidad.", ["centro_costo"], "Conformidad del servicio, contrato u orden de servicio.",
     "Servicio devengado no facturado", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("PRV-HONORARIOS", "Honorarios devengados", "PROVISION_DEVENGO", "Honorarios por servicios prestados pendientes de recibo.", None,
     ["centro_costo"], "Contrato y conformidad.", "Honorarios devengados", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("PRV-ALQUILER", "Alquiler devengado", "PROVISION_DEVENGO", None, None, ["centro_costo"], "Contrato de arrendamiento.", "Alquiler devengado",
     "SUPERVISOR", [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("PRV-BASICOS", "Servicios básicos devengados", "PROVISION_DEVENGO", None, None, ["centro_costo"], "Lecturas o estimación del consumo.",
     "Servicios básicos devengados", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("PRV-INTERESES", "Intereses devengados", "PRESTAMO", "Intereses del periodo transcurrido (no los intereses futuros).", None, [],
     "Cronograma y contrato.", "Intereses devengados", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("PRV-REMUNERACION", "Beneficio al personal devengado", "PROVISION_DEVENGO",
     "Remuneraciones, gratificaciones, CTS, vacaciones, bonificaciones o participación.", None, ["centro_costo"],
     "Planilla o cálculo de beneficios.", "Beneficio al personal devengado", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_pasivo}", "importe_devengado", None)]),
    ("ANT-DEVENGO", "Devengo de gasto pagado por anticipado", "GASTO_ANTICIPADO", "Consumo del periodo según el cronograma.",
     "Cobertura vigente en el periodo.", ["centro_costo"], "Póliza, contrato o factura.", "Devengo de gasto anticipado", "CONTADOR",
     [("D", "{cuenta_gasto}", "importe_devengado", None), ("H", "{cuenta_anticipado}", "importe_devengado", None)]),
    ("DC-GANANCIA", "Diferencia de cambio — ganancia", "DIFERENCIA_CAMBIO", "Actualización de partida monetaria con ganancia.", None, [],
     "Tipo de cambio con fuente y fecha.", "Diferencia de cambio (ganancia)", "CONTADOR",
     [("D", "{cuenta}", "diferencia", None), ("H", "{cuenta_resultado}", "diferencia", None)]),
    ("DC-PERDIDA", "Diferencia de cambio — pérdida", "DIFERENCIA_CAMBIO", "Actualización de partida monetaria con pérdida.", None, [],
     "Tipo de cambio con fuente y fecha.", "Diferencia de cambio (pérdida)", "CONTADOR",
     [("D", "{cuenta_resultado}", "diferencia", None), ("H", "{cuenta}", "diferencia", None)]),
    ("DEP-MENSUAL", "Depreciación del periodo", "DEPRECIACION", "Depreciación según método, vida útil y valor residual.", None,
     ["centro_costo"], "Registro de activos fijos.", "Depreciación", "CONTADOR",
     [("D", "{cuenta_gasto}", "importe", None), ("H", "{cuenta_acumulada}", "importe", None)]),
    ("DET-CXC", "Estimación de pérdidas crediticias", "DETERIORO", "Estimación según metodología documentada (no solo antigüedad).", None, [],
     "Análisis de cobrabilidad y evidencia.", "Estimación de pérdidas crediticias", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "diferencia", None), ("H", "{cuenta_estimacion}", "diferencia", None)]),
    ("BAN-COMISION", "Comisión bancaria no registrada", "BANCARIA", None, "Cargo identificado en el estado de cuenta.", [],
     "Estado de cuenta y nota de cargo.", "Comisión bancaria", "CONTADOR",
     [("D", "{cuenta_gasto}", "importe", None), ("H", "{cuenta_banco}", "importe", None)]),
    ("BAN-INTERES", "Intereses bancarios ganados", "BANCARIA", None, None, [], "Estado de cuenta.", "Intereses bancarios", "CONTADOR",
     [("D", "{cuenta_banco}", "importe", None), ("H", "{cuenta_ingreso}", "importe", None)]),
    ("PRE-RECLASIFICACION", "Reclasificación de deuda no corriente a corriente", "PRESTAMO", "Porción que vence en los próximos 12 meses.",
     None, [], "Cronograma vigente.", "Reclasificación de porción corriente", "SUPERVISOR",
     [("D", "{cuenta_no_corriente}", "importe", None), ("H", "{cuenta_corriente}", "importe", None)]),
    ("SP-RECONOCIMIENTO", "Reconocimiento del costo de servicios culminados", "SERVICIOS_PROCESO",
     "Transferencia del costo acumulado y su reconocimiento en resultados en proporción al ingreso reconocido (4 líneas).",
     "Servicio con ingreso reconocido; costos relacionados con el desempeño ya satisfecho.", ["proyecto"],
     "Acta de conformidad, valorizaciones y análisis de costos.", "Reconocimiento del costo del servicio", "SUPERVISOR",
     [("D", "{cuenta_terminados}", "importe", "Transferencia del costo acumulado del servicio"),
      ("H", "{cuenta_proceso}", "importe", "Salida de servicios en proceso"),
      ("D", "{cuenta_costo}", "importe", "Costo del servicio reconocido en resultados"),
      ("H", "{cuenta_terminados}", "importe", "Salida al costo de ventas")]),
    ("OD-DESTINO", "Destino de gastos por naturaleza", "ORIGEN_DESTINO", "Distribución a la clase 9 con contrapartida en cargas imputables.",
     None, ["centro_costo"], "Política de distribución vigente.", "Destino de gastos", "CONTADOR",
     [("D", "{cuenta_destino}", "importe * porcentaje / 100", None), ("H", "{cuenta_transferencia}", "importe * porcentaje / 100", None)]),
    ("TRI-IGV-GASTO", "IGV no recuperable a gasto", "TRIBUTARIA", "Crédito fiscal que no cumple los requisitos para su uso.",
     "Regla tributaria validada con fuente oficial.", [], "Evaluación tributaria documentada.", "IGV no utilizable como crédito", "SUPERVISOR",
     [("D", "{cuenta_gasto}", "igv", None), ("H", "{cuenta_igv}", "igv", None)]),
]


def sembrar(db) -> None:
    """Idempotente: inserta tipos y plantillas del sistema (empresa_id NULL) que falten."""
    existentes = set(db.scalars(select(TipoAjuste.codigo).where(TipoAjuste.empresa_id.is_(None))))
    for c, n, m, cl, ga, vp, ae, d in TIPOS:
        if c not in existentes:
            db.add(TipoAjuste(empresa_id=None, codigo=c, nombre=n, motor=m, clasificacion=cl, genera_asiento=ga, validacion_profesional=vp,
                              aprobacion_especial=ae, descripcion=d))
    ya = set(db.scalars(select(PlantillaAjuste.codigo).where(PlantillaAjuste.empresa_id.is_(None))))
    for c, n, cat, d, cond, dims, doc, glosa, resp, lineas in PLANTILLAS:
        if c in ya:
            continue
        t = PlantillaAjuste(empresa_id=None, codigo=c, version=1, nombre=n, categoria=cat, descripcion=d, condiciones=cond,
                            variables=json.dumps(VARIABLES), dimensiones_obligatorias=json.dumps(dims), documentacion_requerida=doc,
                            glosa_sugerida=glosa, responsable_aprobacion=resp, usuario="sistema")
        db.add(t)
        db.flush()
        for i, (lado, cta, f, g) in enumerate(lineas, 1):
            db.add(LineaPlantilla(template_id=t.id, orden=i, lado=lado, cuenta=cta, formula=f, glosa=g))
    db.flush()
