# Fase 9 — Comparador inteligente de balances contables y migraciones ERP

> **Aviso.** El comparador es un documento de apoyo elaborado con la información importada y reglas automatizadas. **No
> constituye un dictamen de auditoría independiente ni garantiza la integridad de una migración.** Toda diferencia se muestra con
> una clasificación **sugerida** y su evidencia; la causa solo queda confirmada cuando un usuario autorizado la registra con su
> justificación. El comparador no modifica los balances originales, no inventa cuentas ni equivalencias, no compensa diferencias
> y no genera asientos (las correcciones se solicitan al centro de regularizaciones de la fase 8).

## 1. Resumen ejecutivo

La fase 9 compara información contable de dos o más fuentes y explica cada diferencia:

| Comparación | Qué compara |
|---|---|
| ERP vs ERP | Balances de dos sistemas (p. ej. SAP y Proficont) a través de una homologación de cuentas aprobada |
| Balances | Dos balances de la misma empresa (original vs reprocesado, versión anterior vs actual) |
| Periodos / ejercicios | Mes, trimestre, semestre, ejercicio o acumulado con análisis horizontal y vertical y avisos de duración |
| Planes de cuentas | Cuentas nuevas, eliminadas y atributos (naturaleza, tipo, destino) distintos |
| Anexos | Composición por tercero y documento: mismo total con distinta composición, antigüedad |
| Movimientos | Diario contra diario: documentos omitidos, duplicados, divididos y consolidados |
| Parametrizaciones | Versiones aprobada, anterior, actual y propuesta de la configuración |
| Origen y destino | Clase 6 contra destinos (94–97 configurables), 79 y 78 |
| Ajustes | Balance original, propuesto, aprobado, contabilizado e importado (fase 8) |
| Saldos iniciales | Cierre del ejercicio anterior contra apertura del siguiente |
| Centros de costo | Costo por centro y grupo de costo, sin duplicar |
| Servicios en proceso | Cuenta 23 por servicio, no solo por fecha de facturación |
| Auditoría de migración | Controles de cantidades, totales y saldos sobre un proyecto de migración registrado |

Cada diferencia recibe una de 13 clasificaciones, nunca automáticamente «error»: sin diferencia, dentro de tolerancia, redondeo,
temporal, moneda, homologación, alcance, parametrización, movimiento omitido, duplicado potencial, reclasificación, error
confirmado (solo por un usuario) y pendiente de investigación.

## 2. Funcionalidades

- **Centro de comparaciones** con selectores de empresa, sistemas, ejercicio, periodo, corte, moneda, nivel de cuenta, centro de
  costo, proyecto, unidad de negocio y tolerancias monetaria y porcentual.
- **Asistente de 7 pasos** (tipo → fuente A → fuente B → validación y normalización → homologación → reglas y tolerancias →
  ejecución) que guarda el paso alcanzado: las comparaciones en borrador se retoman desde el centro. Las configuraciones se guardan
  como **plantillas reutilizables**.
- **Importación** de XLSX, XLS, CSV, TXT y JSON con vista previa, detección del encabezado, mapeo sugerido con confianza, plantillas
  por sistema (SAP, Proficont, Starsoft, CONCAR, SISCONT, Odoo, Dynamics, Oracle u otro) y conservación del archivo original con su
  hash. Fuentes del sistema: datos de las fases 2–3 (balance o diario), un lote concreto, el balance ajustado simulado de la fase 8
  o un presupuesto.
- **Normalización**: códigos con ceros a la izquierda, importes `Decimal`, saldo inicial separado de los movimientos del periodo
  (detección de movimientos acumulados que ya incluyen el saldo inicial: nunca se suma dos veces), cuentas título excluidas,
  duplicados y alcance (completo / parcial).
- **Homologación** de cuentas (1:1, 1:N, N:1, N:M con justificación) y de dimensiones, con vigencia, responsable, aprobación por
  otro usuario y versiones; **sugerencias** con nivel de confianza que no se aplican sin revisión.
- **Comparador de balances** agrupado por elemento con columnas SI, debe, haber y SF de A y B, diferencias y variación,
  expansión por elemento, filtros, ocultar coincidencias, orden por materialidad o variación, búsqueda, paginación y detalle.
- **Balance de ocho columnas**, validaciones y resultado del ejercicio por inventario y por naturaleza.
- **Comparador de movimientos** con vinculación por identificador de migración, referencia, documento + RUC + cuenta homologada y
  asiento + fecha + importe; uno a varios y varios a uno; nunca solo por importe.
- **Explorador de diferencias**: balance → elemento → cuenta → subcuenta → tercero → documento → asiento → línea → archivo y fila.
- **Parametrizaciones** y **simulador de presentación** (estado de resultados con distintas configuraciones, sin asientos).
- **Auditoría de migraciones**, **centro de incidencias** con flujo de 11 estados, **informes** (23 secciones, 7 versiones, PDF)
  y **Excel** de 18 hojas.
- **Dashboard ejecutivo** con KPI y gráficos.

## 3. Arquitectura

```
app/comparador/
  base.py           permisos por rol, excepciones, Decimal, bitácora encadenada por hash, historial de revisiones, pct()
  fuentes.py        tipo COMP_BALANCE, lectura (fase 2 + JSON), vista previa, plantillas, normalización de balances,
                    movimientos y planes/anexos/centros, importación (original intacto + versión), carga desde el sistema
  homologacion.py   conjuntos, reglas (validación de cuentas, N:M justificada, porcentajes), aprobación, versiones,
                    reglas vigentes al corte, Categorias (componentes conexos: cada cuenta en una sola categoría)
  sugerencias.py    candidatos indexados, puntaje y nivel de confianza, grupos varios a uno
  clasificar.py     tolerancias y materialidad, clasificación ordenada, reclasificaciones, diferencias temporales
  motor.py          ejecución (asíncrona, cancelable, reintentable, incremental), agregación, comparación de balances,
                    ocho columnas, validaciones, indicadores con fórmula
  movimientos.py    comparación de diarios y documentos
  analisis.py       horizontal, vertical, rangos de periodos, duración y estacionalidad
  especializados.py despacho por tipo: balances, movimientos, saldos iniciales (y auxiliares), planes, anexos, centros,
                    servicios en proceso, origen y destino, ajustes, migración
  parametrizacion.py fotografías de configuración, diferencias, simulador de presentación
  migracion.py      proyectos de migración y controles
  incidencias.py    generación sin duplicar (huella), vínculo con hallazgos de la fase 7, flujo de 11 estados, planes,
                    evidencias, solicitudes a la fase 8
  informes.py       contenido de 23 secciones, PDF y Excel de 18 hojas
  proyectos.py      asistente, plantillas predefinidas (SAP vs Proficont referencial), tolerancias
  consultas.py      vistas paginadas, rastreo y tablero
app/api/comparador.py          API REST /api/comparador (54 operaciones)
app/static/app_comparador.js   11 pantallas
migraciones/versions/0009_fase_9_comparador.py
scripts/benchmark_comparador.py
```

**Flujo de una comparación**: proyecto → fuentes → versiones (archivo original + datos normalizados congelados) → ejecución
(huella de entrada = tipo + versiones + versión de homologación + configuración; si coincide con una anterior completada se
reutiliza) → resultados por cuenta, movimiento y documento → incidencias → revisión, subsanación y verificación con una nueva
ejecución → informes y exportaciones.

**Base de datos (migración 0009, 26 tablas)**: `comparison_projects`, `comparison_sources`, `comparison_source_versions`,
`comparison_settings`, `comparison_balance_snapshots`, `comparison_runs`, `comparison_account_results`,
`comparison_movement_results`, `comparison_document_results`, `account_mapping_sets`, `account_mapping_rules`,
`account_mapping_versions`, `account_mapping_approvals`, `dimension_mapping_rules`, `migration_projects`, `migration_validations`,
`migration_validation_results`, `configuration_snapshots`, `configuration_differences`, `comparison_tolerances`,
`comparison_findings`, `comparison_evidences`, `comparison_action_plans`, `comparison_reviews`, `comparison_reports` y
`comparison_audit_logs` (protegida contra UPDATE/DELETE con disparadores en SQLite y PostgreSQL). La migración añade el rol
`CONSULTOR_ERP` y el origen `COMPARACION` en las solicitudes de la fase 8. Los movimientos normalizados se guardan comprimidos
(`jsonl.gz`) en `DATA_DIR/comparador/<empresa>/`; los saldos, en `comparison_balance_snapshots`.

**Roles**: Administrador, Contador, Analista, Auditor, Supervisor, Consultor ERP autorizado, Gerencia y Consulta. Permisos:
consultar, exportar, comparar, homologar, aprobar homologación, clasificar, gestionar, revisar, cerrar, configurar,
parametrización y migración. Quien propone una equivalencia no la aprueba; quien subsana una incidencia no la verifica; quien
verifica no la cierra.

## 4. Catálogo de reglas de homologación

| Regla | Comportamiento |
|---|---|
| Uno a uno | La cuenta A y la cuenta B forman una categoría |
| Uno a varios | Una cuenta A y varias B: se compara a nivel de categoría. Con `PORCENTAJE` (suma 100) se muestra el importe esperado por cuenta B; con `PENDIENTE` el saldo queda «pendiente de asignación» sin repartirse |
| Varios a uno | Varias cuentas A y una B (consolidación) |
| Varios a varios | Exige justificación (≥ 20 caracteres) |
| Identidad de código | Opcional (por defecto sin conjunto de homologación o mismo sistema): el mismo código es la misma cuenta |
| Cuentas existentes | Solo cuentas presentes en las fuentes del proyecto: no se inventan cuentas |
| Sin duplicar | Una cuenta A no puede estar en dos reglas aprobadas (409); las categorías son componentes conexos y cada cuenta pertenece a una sola, así que ningún importe se cuenta dos veces |
| Aprobación | Las reglas nacen pendientes (o sugeridas); las aprueba otro usuario con permiso; aprobar o retirar crea una nueva versión del conjunto; la ejecución registra la versión usada |
| Vigencia | Se aplican las reglas vigentes a la fecha de corte del proyecto |
| Sin equivalencia | Las cuentas sin regla aprobada se muestran como «sin equivalencia» (diferencia de homologación); nunca se ocultan |
| Dimensiones | Reglas de centro de costo, proyecto, unidad de negocio o tercero, con aprobación |

**Sugerencias** (nunca se aplican solas): coincidencia de código, prefijo PCGE, similitud de descripción (limitada a 75 puntos
cuando el texto es la única señal: la similitud textual no prueba la equivalencia), elemento, naturaleza, saldos similares e
historial de reglas aprobadas. Niveles: **exacta** (≥ 90), **probable** (≥ 70), **parcial** (≥ 45) y sin equivalencia. Se
detectan grupos varios a uno (subcuentas que suman una cuenta destino).

## 5. Catálogo de validaciones

**Por balance** (fuente A y cada fuente comparada):

| Control | Criterio |
|---|---|
| Igualdad de sumas debe y haber | Σ debe = Σ haber |
| Igualdad de saldos deudores y acreedores | Σ saldos deudores = Σ saldos acreedores |
| Integridad de saldos | SI + debe − haber = SF en cada fila |
| Resultado del ejercicio | Inventario (elementos 1–5) vs resultados por naturaleza (6 y 7 sin 79); en balances parciales: no aplica |
| Cuentas duplicadas | Cuenta repetida en la fuente |
| Agrupaciones | Cuentas título con subcuentas (se excluyen para no sumar dos veces) |
| Alcance | Completo si cuadra y tiene elementos 1, 4 y 5 con Σ SF = 0; en otro caso parcial. Un balance que no cuadra no se fuerza |

**Clasificación** (en este orden): sin equivalencia → homologación · todo cero → sin diferencia · cuenta omitida → movimiento
omitido · ≤ umbral de redondeo (0,10) → redondeo · dentro de tolerancia (se mantiene visible) · signo invertido → pendiente ·
cuenta repetida o saldo duplicado → duplicado potencial · mismo saldo en moneda extranjera → moneda (tipo de cambio) · fuera del
alcance declarado → alcance · diferencia solo en saldo inicial → pendiente (saldo inicial) · resto → pendiente con causa sugerida
(debe / haber). Después: pares iguales y opuestos del mismo elemento → reclasificación sugerida (no se compensan) y diferencias
explicadas por movimientos de otro periodo → temporal.

**Auditoría de migración**: cantidad de cuentas con saldo, saldos iniciales y finales (diferencia **bruta** por cuenta: una
diferencia neta de cero no valida la migración), cuentas sin equivalencia, monedas, cantidad de asientos y documentos (o «no
disponible» si solo hay balances), movimientos por periodo, centros de costo y proyectos usados, documentos pendientes y saldos
auxiliares. Resultados: OK, diferencia, explicada (transformación documentada en el proyecto de migración, p. ej. consolidación
diaria) y no disponible.

**Indicadores** (cada uno con su fórmula; ninguno es un porcentaje único de éxito): cobertura de homologación, coincidencia de
cuentas, coincidencia monetaria, coincidencia de documentos, diferencia bruta y neta, cuentas sin equivalencia, documentos
omitidos y pendientes de revisión.

## 6. Ejemplos de comparación (de las pruebas, datos sintéticos)

- **SAP vs Proficont**: `631101 + 631102 + 631103` (SAP) ⇄ `631100` (Proficont), varios a uno: 1 000 = 1 000, sin diferencia y
  sin duplicar. `636100` ⇄ `63611 + 63612` con 60 % / 40 %: esperado 600 / 400. `659900` sin regla aprobada: «sin
  equivalencia», visible con su saldo.
- **Diferencias compensadas**: 6311 +100 y 6361 −100. Diferencia neta 0, bruta 200; ambas cuentas se clasifican como
  reclasificación sugerida y la auditoría de migración marca «Saldos finales» como diferencia.
- **Saldos iniciales**: el resultado del ejercicio (2 000) aparece transferido a 5911; 1212 abre con 1 500 en vez de 2 000
  (migrada parcialmente); 4212 abre con el doble (importe duplicado).
- **Diferencia temporal**: la factura F001-9 está en enero en A y en febrero en B; con los diarios se clasifica como temporal y
  el rastreo llega a la línea y fila del archivo.
- **Origen y destino**: B presenta la clase 9 como pérdida por naturaleza y no tiene 79 → alertas «clase 9 tratada como gasto
  adicional» y «omisión de la cuenta de transferencia»; el gasto económico se toma del origen (no se suman origen y destino).
- **Parametrización sin error de diario**: el destino de 6361 cambió de 9411 a 9511 (documentado) y la línea de presentación de
  94 cambió (no documentado → incidencia de parametrización). Los balances son idénticos y el simulador muestra la misma utilidad
  con distinta presentación.

## 7. Ejemplos de informe y de Excel

- **Informe** (`POST /ejecuciones/{id}/informes`): 23 secciones (portada, resumen ejecutivo, antecedentes, objetivo, alcance,
  sistemas —con la nota de que no se afirma integración nativa—, fuentes, metodología, limitaciones, homologación, balances,
  saldos iniciales, movimientos, anexos, parametrizaciones, origen y destino, principales diferencias, impacto financiero, matriz de
  incidencias, recomendaciones, plan de acción, conclusiones —que no constituyen una opinión de auditoría— y anexos técnicos).
  Siete versiones con distinto nivel de detalle: gerencia general, gerencia financiera, contabilidad, auditoría interna, sistemas,
  proveedor del ERP y comité de migración. Cada informe se versiona (v1, v2…) con hash; no atribuye responsabilidades personales.
- **Excel** (`GET /ejecuciones/{id}/excel`): 18 hojas (resumen ejecutivo, balance de origen, de destino y homologado, saldos
  iniciales, movimientos, saldos finales, diferencias por cuenta y por documento, cuentas sin equivalencia, homologación, origen y
  destino, centros de costo, análisis horizontal y vertical, matriz de incidencias, plan de acción y evidencias). Cada hoja indica
  fuentes (nombre de archivo), corte y versión, el aviso de que no es un dictamen, encabezados congelados, filtros, formatos
  numéricos, totales con `SUBTOTAL` y formato condicional en diferencias.

## 8. Pruebas

`tests/test_comparador.py` — 20 pruebas que cubren los 35 escenarios obligatorios con datos sintéticos:

| Prueba | Escenarios |
|---|---|
| test_01 | 1 balances idénticos (validaciones, ocho columnas, indicadores con fórmula, segunda ejecución reutilizada) |
| test_02_a_07 | 2 cuenta omitida · 3 cuenta duplicada · 4 signo invertido · 5 saldo inicial · 6 debe · 7 haber |
| test_08_a_12 | 8 uno a uno · 9 uno a varios con porcentajes · 10 varios a uno · 11 sin información para distribuir · 12 sin equivalencia; sugerencias, cuentas inexistentes, N:M sin justificación, aprobación por otro usuario, regla duplicada, versiones |
| test_13_14 | 13 redondeo · 14 moneda (tipo de cambio) |
| test_15 | 15 diferencia temporal y rastreo hasta la fila del archivo |
| test_16_a_19 | 16 documento omitido · 17 duplicado · 18 asiento dividido · 19 consolidado por identificador de migración; no vincular solo por importe |
| test_20 | 20 centros de costo |
| test_21_22 | 21 clase 9 como gasto adicional · 22 omisión de la transferencia |
| test_23 | 23 parametrización sin error en el diario y simulador de presentación |
| test_24 | 24 comparación mensual con datos del sistema (datos originales intactos), duración y estacionalidad |
| test_25_26 | 25 comparación anual horizontal y vertical · 26 base cero |
| test_27 | 27 anexo con mismo total y distinta composición, antigüedad |
| test_28 | 28 diferencias compensadas (neto cero) y auditoría de migración |
| test_saldos_iniciales | Cierre vs apertura, transferencia del resultado, migración parcial y duplicada |
| test_29_30 | 29 balance ajustado simulado (fase 8) · 30 ajuste ya incluido en el balance importado |
| test_31 | 31 subsanación: confirmación con causa, solicitud a la fase 8, separación de funciones, verificación con nueva ejecución, cierre y reapertura sin duplicar |
| test_32_33 | 32 Excel de 18 hojas · 33 informe de 23 secciones y PDF versionados |
| test_34 | 34 procesamiento masivo (10 000 cuentas) |
| test_35 | 35 seguridad multiempresa, roles, archivo original intacto y bitácora inmutable |
| test_asistente_plantillas_y_formatos | Plantilla SAP vs Proficont referencial, asistente retomable, saldo acumulado SAP, JSON, ceros a la izquierda, plantilla guardada, tolerancias visibles, reclasificación documentada |

## 9. Rendimiento (medido, datos sintéticos; 4 núcleos, 16 GB, SQLite)

`python scripts/benchmark_comparador.py CUENTAS MOVIMIENTOS` — dos fuentes por corrida; los tiempos incluyen leer, mapear y
normalizar cada archivo y ejecutar la comparación completa (clasificación, validaciones, indicadores e incidencias).

| Volumen por fuente | Importación A | Importación B | Comparación | Re-ejecución sin cambios | Memoria máxima |
|---|---|---|---|---|---|
| 1 000 cuentas (balance) | 0,4 s | 0,4 s | 0,2 s | 0,01 s (reutilizada) | 103 MB |
| 10 000 cuentas (balance) | 7,0 s | 6,8 s | 1,8 s | 0,01 s (reutilizada) | 174 MB |
| 100 000 líneas de diario | 12,8 s | 13,5 s | 12,9 s | 0,01 s (reutilizada) | 1,1 GB |
| 500 000 líneas de diario | 65,3 s | 63,7 s | 71,1 s | 0,01 s (reutilizada) | 5,1 GB |
| 1 000 000 líneas de diario | 133,0 s | 132,3 s | 135,3 s | 0,02 s (reutilizada) | 10,1 GB |

Resultados detectados correctamente en todas las corridas: 1 % de cuentas con diferencias en los balances (10 y 100); en los
diarios, 0,5 % de documentos omitidos (250 / 1 250 / 2 500) además de los importes distintos. El tiempo crece de forma lineal
(≈ 0,13 ms por línea importada y por línea comparada). Observaciones: la memoria también crece de forma lineal (≈ 10 KB por línea
de las dos fuentes): con 1 000 000 de líneas por fuente se requieren ≈ 10 GB, por lo que en servidores pequeños conviene comparar
por periodo. Las incidencias de documentos se generan para las 2 000 diferencias más materiales por ejecución (el resto sigue
visible en los resultados de documentos). La prueba automática de 10 000 cuentas (escenario 34) forma parte de la suite.

## 10. Manual de usuario

1. **Nueva comparación** (Comparador contable 360 → Nueva comparación): elija una plantilla (p. ej. «SAP vs Proficont
   (referencial)») o el tipo, y complete los selectores. Se crea la comparación en el paso 2.
2. **Fuentes A y B** (pasos 2 y 3): agregue cada fuente indicando contenido (balance, diario, plan, anexo, centros) y origen.
   Para archivos, «Importar archivo» abre el asistente: vista previa, mapeo sugerido con su confianza, modo de movimientos
   (detectar, del periodo o acumulados con saldo inicial) y opción de guardar el mapeo como plantilla. Para el sistema, indique
   ejercicio y periodos; para el balance ajustado, el escenario de la fase 8 (queda marcado como simulado).
3. **Validación y normalización** (paso 4): revise alcance, avisos, duplicados y cuentas título; «Ver normalizado» muestra los
   saldos con la fila del archivo.
4. **Homologación** (paso 5): asigne un conjunto o use la identidad de códigos. En el **editor de homologaciones** registre
   equivalencias, proponga las sugerencias revisadas y pida la aprobación a otro usuario.
5. **Reglas y tolerancias** (paso 6): tolerancias del proyecto, medida (saldo o movimiento), días de corte, cuenta de resultados
   acumulados y destinos de la clase 9.
6. **Ejecución** (paso 7): ejecute (o fuerce una nueva ejecución); puede cancelar y reintentar. Los resultados se abren al terminar.
7. **Resultados**: balance comparado (agrupe, filtre, oculte coincidencias, ordene por materialidad), ocho columnas,
   movimientos, documentos y anexos, validaciones y análisis especializados. Al pulsar una fila se ve el detalle y, con permiso,
   se reclasifica con justificación.
8. **Explorador de diferencias**: navegue desde el balance hasta la línea y el archivo de origen. Si solo hay balances
   resumidos, el sistema lo indica y no inventa movimientos.
9. **Incidencias**: confirme la causa (obligatoria), justifique o descarte, asigne, registre planes de acción y evidencias,
   solicite la regularización o el cambio de parametrización (fase 8), marque como subsanada y pida la verificación a otro
   usuario después de una nueva ejecución; luego, el cierre lo hace un tercero.
10. **Parametrizaciones y simulador**: registre versiones (del sistema, JSON o CSV), apruébelas, compárelas y simule la
    presentación del estado de resultados.
11. **Migraciones**: registre el proyecto de migración con módulos y transformaciones documentadas y asócielo a una comparación
    de tipo migración.
12. **Informes**: genere la versión adecuada al destinatario y descargue el PDF o el Excel.

## 11. Limitaciones

- La plantilla «SAP vs Proficont» es **referencial**: sus columnas son las habituales de los reportes exportados; no hay
  integración nativa con SAP, Proficont ni otro ERP. Valide el mapeo con archivos reales de cada sistema y versión.
- Con solo balances resumidos no es posible identificar asientos ni documentos; el rastreo se detiene en la cuenta y lo indica.
- La vinculación sugerida por fecha cercana requiere RUC o glosa similar y queda «sugerida»; no se confirma automáticamente.
- El análisis vertical usa rubros PCGE por prefijo; para estados definitivos configure la clasificación de la empresa.
- El simulador de presentación usa estructuras de líneas predefinidas o un mapeo por prefijo; no reemplaza los estados
  financieros de la fase 10.
- Los trabajos corren en hilos del mismo proceso (un solo servidor).
- La fase 10 no se inicia sin autorización expresa.

## 12. Verificación de criterios de aceptación

| Criterio | Verificación |
|---|---|
| No modificar balances originales | Archivo original con hash, versiones congeladas; prueba 24 compara la huella de `lineas_diario` y `saldos_cuenta` antes y después; prueba 35 descarga el original y verifica el hash |
| No inventar cuentas ni equivalencias | Reglas solo con cuentas de las fuentes (422); sugerencias no se aplican sin aprobación (pruebas 8–12) |
| No duplicar importes | Categorías por componentes conexos; regla duplicada rechazada (409); 1:N y N:1 suman una sola vez (pruebas 8–12, 30) |
| No ocultar cuentas sin equivalencia ni diferencias en tolerancia | Estado «sin equivalencia» y clasificación «dentro de tolerancia» visibles (pruebas 8–12 y asistente) |
| No compensar diferencias | Diferencia bruta y neta separadas; reclasificación sugerida sin compensar (prueba 28) |
| No generar asientos ficticios | Simulador con `sin_asiento`; las correcciones se solicitan a la fase 8 (pruebas 23, 31) |
| Presentación ≠ error de contabilización | Parametrización con balances idénticos (prueba 23); origen y destino (21–22) |
| Migración no correcta solo porque cuadra | Control de diferencia bruta por cuenta (prueba 28) |
| Sugerencias ≠ conclusiones | `causa_sugerida` vs `causa_confirmada`; confirmar exige causa (pruebas 2–7, 31) |
| No afirmar compatibilidad ERP | Plantilla referencial con nota; informe «No se afirma integración nativa» (pruebas 32–33 y asistente) |
| No eliminar historial | Bitácora encadenada protegida por disparadores; incidencias reabiertas sin duplicar (pruebas 31, 35) |
| Datos sintéticos | Todas las pruebas y el benchmark generan sus datos |
| No avanzar a la fase 10 | Sin cambios fuera del alcance de la fase 9 |
