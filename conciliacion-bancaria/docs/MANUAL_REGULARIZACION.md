# Fase 8 — Generador inteligente de asientos contables de regularización

> **Aviso.** El centro de regularizaciones es una herramienta complementaria al ERP. Propone, valida, simula, aprueba y exporta
> asientos de regularización con su sustento. **No modifica los registros importados, no contabiliza en sistemas externos y no
> presenta simulaciones como estados financieros definitivos.** Exportar no es contabilizar: una propuesta solo queda
> «contabilizada» cuando se registra la confirmación del ERP y coincide con lo aprobado.

## 1. Resumen

La fase 8 transforma hallazgos y diferencias de las fases anteriores en **propuestas de asiento sustentadas**. Cada propuesta
explica qué problema se detectó, qué información lo sustenta, por qué se requiere la regularización, qué cuentas intervienen, qué
importes se evaluaron, qué efecto tiene, qué documentación se requiere y quién debe aprobarla.

| Origen | Integración |
|---|---|
| Fase 7 — auditoría | Hallazgos **confirmados** con clasificación de regularización → solicitudes (una por hecho económico: los hallazgos superpuestos del mismo grupo de exposición generan una sola solicitud) |
| Fase 6 — conciliaciones | Diferencias → solicitudes clasificadas (p. ej. depósito en tránsito = sin asiento; registro faltante en libros = asiento bancario) |
| Fase 5 — anexos | Observaciones de anexos y registros auxiliares (activos, gastos anticipados, servicios en proceso, préstamos y cuotas) |
| Fase 4 — compensación | Partidas abiertas (anticipos, cobros y pagos sin aplicación) |
| Fase 3 — análisis | Hallazgos confirmados, saldos (`analisis.saldos`), reglas de distribución origen–destino |

## 2. Arquitectura

```
app/regularizacion/
  base.py         permisos y roles, bitácora encadenada, plan de cuentas (nunca inventa cuentas), periodos,
                  tipos de cambio con fuente verificable, estructura Propuesta y efecto por rubro
  catalogo.py     29 tipos de regularización, cuentas configurables (prefijos PCGE sugeridos) y 18 plantillas
  plantillas.py   resolución de cuentas, aplicación de plantillas con fórmulas seguras (motor de expresiones de la fase 5) y versionado
  datos.py        lectura de asientos y saldos originales (solo lectura; saldos cacheados por versión de datos)
  validacion.py   18 controles (V01–V18) y validación en tiempo real del editor
  motores_a.py    manual, reclasificación, extornos, provisiones y devengos, gastos anticipados, diferencia de cambio,
                  depreciación/amortización/bajas, deterioro y estimaciones
  motores_b.py    servicios en proceso, origen y destino, CxC/CxP, bancaria, planillas, tributaria, préstamos, NIC 8
  servicio.py     solicitudes, creación de propuestas, flujo de 13 estados, separación de funciones, versiones, periodos y reglas
  masivo.py       lotes (validación individual y global, duplicados, cancelación, reintentos) e importación de asientos
  simulador.py    escenarios, balance de comprobación ajustado, estados e indicadores, vistas por dimensión, comparador
  exportar.py     plantillas de exportación (Excel, CSV, TXT, JSON, personalizado) y confirmación de contabilización externa
  consultas.py    tablero, bandejas paginadas, detalle, historial y balance ajustado en Excel
app/api/regularizacion.py        API REST /api/regularizacion
app/static/app_regularizacion.js 12 pantallas (dashboard, bandeja, editor, generación, plantillas, masivo, simulador,
                                 comparador, aprobaciones, exportaciones, historial, configuración) y panel de evidencias
migraciones/versions/0008_fase_8_regularizaciones.py
scripts/benchmark_regularizacion.py
```

Flujo de una propuesta: **generador** → `Propuesta` (líneas + sustento + evidencias + cálculo + huella del hecho) →
`servicio.crear` (detección de duplicados, validación V01–V18, evidencias, impacto por rubro) → flujo de estados →
aprobación (versión inmutable con hash) → exportación → confirmación externa.

## 3. Base de datos (migración 0008)

22 tablas nuevas; no se alteran tablas existentes:

`adjustment_types`, `adjustment_templates`, `adjustment_template_lines`, `adjustment_rules`, `adjustment_requests`,
`adjustment_entries`, `adjustment_entry_lines`, `adjustment_evidence`, `adjustment_validations`, `adjustment_batches`,
`adjustment_reviews`, `adjustment_approvals`, `adjustment_reversals`, `adjustment_versions`, `simulation_scenarios`,
`simulation_scenario_entries`, `simulation_results`, `adjustment_export_templates`, `adjustment_export_batches`,
`external_posting_confirmations`, `adjustment_audit_logs` y `adjustment_periods` (cierre de periodos para regularizaciones).

- **Integridad:** claves foráneas, restricciones CHECK de estados, clasificaciones y lados (una línea no tiene debe y haber;
  importes no negativos), únicos por empresa (código de propuesta, huella de solicitud, versión de plantilla, versión de regla,
  identificador de exportación) y `simulation_scenario_entries (scenario_id, entry_id)` único: un ajuste no se incorpora dos
  veces en un escenario.
- **Aislamiento multiempresa:** todas las tablas llevan `empresa_id` y la API filtra por empresa y rol.
- **Concurrencia:** `lock_version` en propuestas, solicitudes y escenarios (409 si otro usuario modificó).
- **Duplicidades:** huella del hecho económico en solicitudes (única) y propuestas (no hay dos vigentes con la misma huella), más
  la firma de líneas (control V14).
- **Historial:** `adjustment_reviews` (cada cambio, comentario y versión) y `adjustment_audit_logs` encadenada por hash con
  triggers que impiden UPDATE y DELETE (SQLite y PostgreSQL).
- **Transacciones:** cada operación se confirma de forma atómica; los lotes usan *savepoints* por elemento.

Verificado: `alembic upgrade head`, `alembic check` (sin diferencias), `downgrade 0007` y nuevo `upgrade`.

## 4. Tipos y clasificaciones

Clasificaciones de solicitudes: requiere asiento, reclasificación, extorno, ajuste de importe, corrección de parametrización,
documentación adicional, evaluación tributaria, evaluación legal, no requiere asiento. Las cinco últimas **no generan asiento**:
la solicitud queda «SIN_ASIENTO» con el motivo y la acción alternativa (p. ej. «corregir la parametrización del ERP»).

29 tipos: manual, ajuste de importe, reclasificación, corrección de dimensión (sin asiento), extorno, obligación devengada,
provisión incierta, gasto anticipado, diferencia de cambio, depreciación, baja de activo, deterioro, servicios en proceso,
origen–destino, CxC, CxP, bancaria, planilla, tributaria, impuesto diferido, préstamo, ejercicio anterior (NIC 8), cambio de
estimación y los cinco tipos sin asiento. Cada tipo indica si requiere **validación profesional** (estimaciones) o
**aprobación especial** (patrimonio, información comparativa).

## 5. Catálogo de plantillas

| Código | Nombre | Categoría | Líneas | Dimensiones | Documentación |
|---|---|---|---|---|---|
| RCL-CUENTA | Reclasificación entre cuentas | RECLASIFICACION | D {cuenta_destino} = importe · H {cuenta_origen} = importe | — | Documento original |
| PRV-SERVICIO | Servicio recibido pendiente de facturación | PROVISION_DEVENGO | D {cuenta_gasto} · H {cuenta_pasivo} = importe_devengado | centro_costo | Conformidad, contrato u OS |
| PRV-HONORARIOS | Honorarios devengados | PROVISION_DEVENGO | ídem | centro_costo | Contrato y conformidad |
| PRV-ALQUILER | Alquiler devengado | PROVISION_DEVENGO | ídem | centro_costo | Contrato de arrendamiento |
| PRV-BASICOS | Servicios básicos devengados | PROVISION_DEVENGO | ídem | centro_costo | Lecturas o estimación |
| PRV-INTERESES | Intereses devengados | PRESTAMO | ídem | — | Cronograma y contrato |
| PRV-REMUNERACION | Beneficio al personal devengado | PROVISION_DEVENGO | ídem | centro_costo | Planilla o cálculo |
| ANT-DEVENGO | Devengo de gasto pagado por anticipado | GASTO_ANTICIPADO | D {cuenta_gasto} · H {cuenta_anticipado} | centro_costo | Póliza, contrato o factura |
| DC-GANANCIA / DC-PERDIDA | Diferencia de cambio | DIFERENCIA_CAMBIO | cuenta monetaria contra {cuenta_resultado} = diferencia | — | TC con fuente y fecha |
| DEP-MENSUAL | Depreciación del periodo | DEPRECIACION | D {cuenta_gasto} · H {cuenta_acumulada} = importe | centro_costo | Registro de activos |
| DET-CXC | Estimación de pérdidas crediticias | DETERIORO | D {cuenta_gasto} · H {cuenta_estimacion} = diferencia | — | Análisis de cobrabilidad |
| BAN-COMISION / BAN-INTERES | Comisión / intereses bancarios | BANCARIA | gasto o ingreso contra {cuenta_banco} | — | Estado de cuenta |
| PRE-RECLASIFICACION | No corriente → corriente | PRESTAMO | D {cuenta_no_corriente} · H {cuenta_corriente} | — | Cronograma |
| SP-RECONOCIMIENTO | Costo de servicios culminados (4 líneas) | SERVICIOS_PROCESO | D {terminados} H {proceso} · D {costo} H {terminados} | proyecto | Acta, valorizaciones |
| OD-DESTINO | Destino de gastos por naturaleza | ORIGEN_DESTINO | D {cuenta_destino} · H {cuenta_transferencia} = importe × porcentaje / 100 | centro_costo | Política de distribución |
| TRI-IGV-GASTO | IGV no recuperable a gasto | TRIBUTARIA | D {cuenta_gasto} · H {cuenta_igv} = igv | — | Evaluación tributaria |

Variables: importe, importe_original, importe_pendiente, diferencia, tipo_cambio, porcentaje, importe_devengado,
saldo_actualizado, importe_me, base, igv, días, meses. Las fórmulas se validan con el motor seguro de expresiones (lista blanca de
nodos AST, sin `eval`, sin atributos ni importaciones); al guardar se comprueba que la plantilla cuadre con valores de prueba y que
las cuentas literales existan en el plan de la empresa. Editar una plantilla del sistema crea una versión de la empresa; las
versiones anteriores se conservan y cada propuesta guarda la versión usada.

**Cuentas configurables.** Las cuentas sugeridas son prefijos del PCGE (p. ej. 776/676 diferencia de cambio, 6391 gastos
bancarios, 4699 servicios por pagar) que se resuelven **solo contra cuentas de movimiento existentes en el plan de la empresa**.
Si ninguna existe, la propuesta se bloquea pidiendo configurarla. La cuenta de resultados acumulados (NIC 8) no tiene sugerencia:
debe configurarse expresamente, porque no se usa la cuenta 59 de forma automática.

## 6. Catálogo de validaciones

| Código | Control | Severidad |
|---|---|---|
| V01 | Igualdad debe = haber en moneda funcional (nunca se completa con cuentas puente) | Bloqueante |
| V02 | Existencia de las cuentas en el plan | Bloqueante |
| V03 | Vigencia (cuenta activa) | Bloqueante |
| V04 | Cuentas autorizadas para movimiento (no títulos ni prefijos sin movimiento) | Bloqueante |
| V05 | Periodo habilitado (cerrado solo con procedimiento excepcional autorizado) | Bloqueante |
| V06 | Fecha contable dentro del periodo | Bloqueante |
| V07 | Moneda registrada | Bloqueante |
| V08 | Tipo de cambio con fuente y fecha verificables (operaciones en ME) | Bloqueante |
| V09 | Documentación obligatoria (documento sustentatorio o adjunto) | Bloqueante → «pendiente de documentación» |
| V10 | Tercero en cuentas de cartera | Bloqueante |
| V11 | Centro de costo obligatorio (plan, regla DIMENSIONES o plantilla) | Bloqueante |
| V12 | Proyecto obligatorio | Bloqueante |
| V13 | Origen y destino: clase 9 = cargas imputables; gasto destinable sin destino | Bloqueante / advertencia |
| V14 | Duplicidad potencial (huella del hecho o mismas líneas en el periodo) | Bloqueante |
| V15 | Evidencia disponible | Bloqueante |
| V16 | Permisos del usuario (y datos personales en planillas) | Bloqueante |
| V17 | Líneas con importe en un solo lado; mínimo dos líneas | Bloqueante |
| V18 | Consistencia moneda extranjera × TC | Advertencia |

Las validaciones se guardan por versión en `adjustment_validations` y se recalculan en cada edición y cambio de estado. El editor
valida en tiempo real (cuadre, cuentas, tercero, centro de costo y periodo cerrado) sin guardar.

## 7. Motores especializados y criterios aplicados

- **Reclasificación**: por líneas originales (total o parcial, con nueva cuenta o dimensión) o por saldo; muestra cuenta
  original y propuesta, saldo anterior y proyectado. Si solo cambia la dimensión → corrección en el ERP **sin asiento** (salvo
  asiento justificado). No asume impacto en resultados: lo calcula (resultado ↔ resultado y balance ↔ balance no lo afectan).
  Gasto ↔ activo requiere validación profesional.
- **Extornos**: total, parcial (con tope acumulado), con reclasificación, de provisiones y programados; recupera el asiento
  original y conserva la referencia a cada línea. Advierte que revertir un pago **no recupera fondos**.
- **Provisiones y devengos**: distingue obligación devengada de provisión incierta (validación profesional); registra
  prestación, estimado, confirmado, método, documento, facturación y reversión prevista; prorratea si la prestación excede el
  corte; **no provisiona si el comprobante ya está contabilizado**; reversión automática como propuesta pendiente de aprobación.
- **Gastos anticipados**: cronograma mensual, diario o personalizado; el acumulado nunca supera el importe del contrato.
- **Diferencia de cambio**: solo partidas monetarias (anticipos 122/422, 18, existencias y activos se excluyen); TC compra
  para activos y venta para pasivos (configurable); TC del maestro con fuente y fecha o regla con fuente oficial; sin TC
  verificable no se calcula. Distingue cierre, liquidación y conversión (esta última no genera asiento).
- **Depreciación**: línea recta desde la fecha de uso, sin superar el importe depreciable; casos omitida, duplicada, exceso o
  diferencia; tributaria informada por separado; cambio de estimación **prospectivo**; baja solo con documento.
- **Deterioro**: CxC (NIIF 9), existencias (NIC 2), activos (NIC 36) y reversiones; exige metodología y evidencia; la pérdida
  esperada no se determina solo por antigüedad; siempre requiere validación profesional.
- **Servicios en proceso (23)**: distingue acumulación, transferencia (23 → 21) y reconocimiento (21 → 69); reconoce el costo en
  proporción al ingreso reconocido; nunca 23 contra 79; advierte servicios culminados sin facturar (evaluar ingreso).
- **Origen y destino**: destino esperado según reglas vigentes de la fase 3, plan o centro de costo; casos sin destino,
  incompleto, incorrecto, duplicado y contrapartida; vista comparativa (gasto, sujeto, esperado, registrado, diferencia, ajuste,
  saldo proyectado). Sin regla → solicitud de parametrización (no se inventa destino). Error de presentación → sin asiento.
- **CxC / CxP**: aplicaciones auxiliares en la misma cuenta = sin asiento; anticipos, NC y reclasificaciones entre cuentas;
  corriente / no corriente; saldos antiguos nunca se eliminan (evaluación legal o de deterioro).
- **Bancaria**: comisiones, ITF, intereses, cargos y abonos identificados; depósitos en tránsito y cheques pendientes sin
  ajuste; movimientos desconocidos sin cuenta definitiva (documentación).
- **Planillas**: agrupado o detallado por trabajador (solo con permiso de datos personales); no genera pagos ni descuentos.
- **Tributaria**: reparo, diferencia permanente, rectificación y pago → sin asiento; ajustes y diferido solo con regla validada
  (norma, fuente oficial, vigencia y validación por otro usuario). La integración con SUNAT corresponde a la fase 12.
- **Préstamos**: interés devengado al corte (prorrata o interés efectivo; nunca intereses futuros), corriente / no corriente,
  diferencias con el cronograma (sin evidencia → documentación).
- **NIC 8**: materialidad (aprobada en la fase 7 o indicada), error material o cambio de política → resultados acumulados
  configurados, información comparativa y aprobación especializada; no material o cambio de estimación → resultados del periodo.

## 8. Flujo, seguridad y trazabilidad

Estados: Borrador, Propuesto, Pendiente de documentación, Pendiente de revisión, Observado, Validado, Pendiente de aprobación,
Aprobado, Rechazado, Exportado, Contabilizado (confirmación externa), Revertido, Anulado.

| Permiso | Roles |
|---|---|
| Elaborar | ADMINISTRADOR, SUPERVISOR, CONTADOR, ANALISTA, TESORERO, PLANILLAS |
| Revisar | ADMINISTRADOR, SUPERVISOR, CONTADOR, AUDITOR |
| Aprobar | ADMINISTRADOR, SUPERVISOR, GERENCIA |
| Aprobación especial (patrimonio, NIC 8, periodo cerrado, reglas tributarias) | ADMINISTRADOR, SUPERVISOR |
| Validación profesional | ADMINISTRADOR, SUPERVISOR, CONTADOR, AUDITOR |
| Exportar / confirmar | ADMINISTRADOR, SUPERVISOR, CONTADOR |
| Datos personales | ADMINISTRADOR, SUPERVISOR, PLANILLAS |

Separación de funciones: quien elabora no revisa ni valida profesionalmente; quien revisa no aprueba; quien exporta no
confirma; quien registra una regla tributaria no la valida. Al aprobarse se guarda una versión inmutable con hash; una propuesta
aprobada no se edita: se versiona (si no fue exportada) o se revierte. Los periodos cerrados bloquean propuestas salvo excepción
autorizada. Todo queda en el historial y en la bitácora encadenada.

## 9. Simulador y balance ajustado

Escenarios: original, seleccionados, aprobados, cierre mensual, cierre anual y personalizado; activar o desactivar propuestas,
versiones, comparación y efecto individual. Nunca se incorporan propuestas rechazadas o anuladas, el escenario «aprobados» no
admite pendientes y un ajuste no entra dos veces. La simulación es incremental (se reutiliza el resultado si no cambian datos ni
ajustes).

Balance de comprobación ajustado: cuenta, descripción, saldo inicial, debe, haber, deudor/acreedor original, ajuste debe/haber,
deudor/acreedor proyectado, variación y referencias; vistas por naturaleza, función (clase 9), centro de costo, proyecto y moneda;
estados simulados (situación financiera y resultados), capital de trabajo, liquidez, endeudamiento y rentabilidad; control de
integridad de totales; advertencias cuando la información no permite un estado completo (sin apertura, balance no conciliado,
clasificación por defecto, saldos de clase 8). Exportable a Excel con fórmulas de totales.

**Ejemplo (pruebas, enero 2026)**: reclasificar la póliza registrada en 6599 (1 200) a 1821 produce en el balance ajustado
1821 deudor proyectado 1 200, 6599 saldo proyectado 0 y una variación del resultado del ejercicio de +1 200; al añadir el devengo
del seguro (6511 / 1821 por 1 000) la variación neta es +200.

## 10. Exportación y confirmación

Plantillas predefinidas **referenciales** para SAP (CSV), Proficont y Starsoft (Excel), CONCAR (TXT con «|») y JSON genérico;
configurables en orden de columnas, formato de fecha, separador decimal, código de empresa, subdiario, numeración, cuenta, centro
de costo, tercero, documento y glosa. Quedan marcadas «formato no validado con el ERP» hasta que un usuario autorizado registre
la prueba de importación: **no se afirma compatibilidad sin validar el formato real**. Cada exportación tiene identificador
(EXP-AAAAMMDD-nnnnn) y hash del archivo; reexportar requiere aprobación especial y motivo.

Archivo real generado en el recorrido de prueba con la plantilla SAP referencial (CSV con «;» y coma decimal):

```
Código de empresa;Fecha contable;Subdiario;Referencia (propuesta);Glosa general;Número de línea;Cuenta;D/H;Importe (con signo);Moneda;Centro de costo;Proyecto;RUC / documento tercero;Glosa detallada
;31.01.2026;;REG-202601-00015;Reclasificación de 6361;1;6311;D;500,00;PEN;ADM;;;Reclasificación de 6361 a 6311
;31.01.2026;;REG-202601-00015;Reclasificación de 6361;2;6361;H;500,00;PEN;ADM;;;Reclasificación de 6361 a 6311
```

La confirmación se registra manualmente o importando la respuesta del ERP (propuesta, asiento ERP, fecha, importe y,
opcionalmente, cuenta/debe/haber). Se compara con lo aprobado (importe, periodo y neto por cuenta): conforme → contabilizado;
con diferencias → sigue exportado y queda pendiente de revisión (aceptar con explicación o rechazar).

## 11. Pruebas

`tests/test_regularizacion.py` — 20 pruebas que cubren los 34 escenarios obligatorios con datos sintéticos:

| Prueba | Escenarios |
|---|---|
| test_01_02 | 1 reclasificación de gasto · 2 reclasificación sin impacto en resultados · corrección solo de dimensión |
| test_03_04 | Integración con hallazgos confirmados (una solicitud por hecho) · 3 extorno de duplicado · 4 extorno parcial y tope |
| test_05_06 | 5 provisión devengada · 6 reversión programada · provisión incierta · no duplicar con comprobante registrado |
| test_07 | 7 seguro anticipado (cronograma, una vez por periodo, tope, método diario) |
| test_08_09 | 8 activo monetario · 9 pasivo monetario · anticipo no monetario · sin TC verificable |
| test_10_11 | 10 depreciación omitida · 11 duplicada · tributaria separada · cambio de estimación |
| test_12 | 12 deterioro con validación profesional obligatoria |
| test_13 | 13 servicios en proceso (4 líneas, nunca 23/79) |
| test_14_15_16 | 14 gasto sin destino · 15 distribución duplicada · 16 parametrización sin asiento |
| test_17_18 | 17 comisión bancaria desde la conciliación · 18 depósito en tránsito sin ajuste |
| test_19 | 19 diferencias de planilla y protección de datos personales |
| test_20 | 20 reclasificación de préstamo |
| test_21 | 21 reparo sin asiento · regla tributaria con fuente oficial y validación por otro usuario |
| test_22 | 22 error material de ejercicio anterior (no usa la 59, aprobación especializada) |
| test_23_24_25_26 | 23 descuadrado · 24 cuenta inexistente (y fórmula con código bloqueada) · 25 periodo cerrado · 26 duplicado |
| test_27_28 | 27 simulación individual · 28 múltiples ajustes, escenarios, incremental, comparación |
| test_29_30_31_32 | 29 aprobación y rechazo · 30 exportación · 31 confirmación externa · 32 reversión de aprobado |
| test_33_34 | 33 seguridad multiempresa y bitácora inmutable · 34 conservación de registros originales |
| test_masivo_importacion_y_plantillas | Lote con errores y duplicados · importación · plantilla multilínea versionada |
| test_volumen_lote_de_propuestas | 1 000 propuestas en un lote |

## 12. Rendimiento (medido, datos sintéticos; 4 núcleos, 16 GB, SQLite)

`python scripts/benchmark_regularizacion.py 10000 500000`

| Medición | Resultado |
|---|---|
| Inserción de 500 000 movimientos | 31,5 s |
| Lote de 10 000 propuestas (generación + validación individual y global) | 160,4 s (16,0 ms por propuesta) |
| Simulación del cierre anual con las 10 000 propuestas | 3,7 s (ajustes cuadran) |
| Re-simulación sin cambios (incremental) | 0,41 s |
| Memoria máxima del proceso | 199 MB |

El lote de 10 000 terminó en «revisión de excepciones» porque las reclasificaciones sintéticas no llevan evidencia (V15): ninguna
se aprueba automáticamente. Optimización aplicada: los saldos por cuenta se calculan una vez por versión de datos (antes,
97 ms por propuesta). La prueba automática de 1 000 propuestas forma parte de la suite.

## 13. Manual de usuario

1. **Configuración** (Regularizaciones → Configuración): cuentas por concepto (solo del plan), periodos cerrados, políticas
   (diferencia de cambio, dimensiones obligatorias, clasificación financiera) y reglas tributarias con fuente oficial.
2. **Solicitudes**: en el dashboard, «Traer hallazgos confirmados de auditoría»; o desde la API para conciliaciones, anexos,
   análisis y compensación. La bandeja de solicitudes muestra la clasificación; las que no requieren asiento indican el motivo.
3. **Generar**: elija el motor, complete los parámetros y genere; si el hecho no requiere asiento, se informa la acción
   alternativa. Desde una solicitud, «Generar» vincula la propuesta al hallazgo.
4. **Editor**: asientos manuales con autocompletado de cuentas y terceros, centros de costo, totales y cuadre permanentes,
   validación en tiempo real, impacto financiero y vista del asiento original. Teclado: Enter, Ctrl+Enter, Ctrl+Supr, Ctrl+S.
5. **Plantillas**: aplicar o versionar plantillas multilínea.
6. **Masivo**: lotes con vista previa, agrupación, cancelación, reintento y revisión de excepciones; importación CSV/XLSX.
7. **Revisión y aprobación**: solicitar revisión (pasa a pendiente de documentación si falta sustento), validar u observar,
   solicitar aprobación y aprobar o rechazar; validación profesional y excepción de periodo cuando correspondan.
8. **Simulador**: seleccione propuestas o escenarios, revise estados, indicadores, efecto individual y balance ajustado; exporte
   a Excel; compare escenarios en el comparador.
9. **Exportar**: seleccione aprobadas y una plantilla; descargue el archivo con su identificador.
10. **Confirmar**: registre o importe la respuesta del ERP; resuelva diferencias en el centro de exportaciones.
11. **Revertir**: desde el detalle de una propuesta aprobada, exportada o contabilizada, «proponer reversión».
12. **Historial**: cambios, aprobaciones, exportaciones y verificación de la bitácora.

## 14. Limitaciones

- Las plantillas de exportación son referenciales: deben validarse con el formato real de importación de cada ERP y versión.
- No hay conexión en línea con el ERP: la confirmación se registra o importa desde un archivo de respuesta.
- La clasificación financiera por defecto sigue el PCGE (p. ej. la cuenta 45 completa como no corriente); para estados
  definitivos configure la clasificación de la empresa.
- Las reglas tributarias se entregan sin normas ni tasas: el usuario carga la norma, fuente y parámetros y otro las valida.
- El interés devengado usa la prorrata del cronograma o el interés efectivo con la TEA indicada; no recalcula cronogramas.
- La pérdida esperada requiere que el usuario indique porcentajes o importes recuperables con su evidencia: el sistema no estima
  la probabilidad de incumplimiento.
- Las reversiones programadas se crean como propuestas en borrador; no hay planificador que las active en la fecha.
- La simulación de anexos muestra saldos por tercero proyectados; no regenera los anexos completos de la fase 5.
