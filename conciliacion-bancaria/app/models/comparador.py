"""Fase 9 — Comparador contable inteligente 360 y auditoría de migraciones ERP.

Un PROYECTO de comparación (comparison_project) reúne dos o más FUENTES (balances, diarios, planes, anexos, centros de costo o
configuraciones) de uno o varios sistemas. Cada fuente conserva sus VERSIONES con el archivo original intacto (hash) y la
información normalizada (comparison_balance_snapshots; los movimientos normalizados se guardan en un archivo comprimido con
hash). Las EJECUCIONES (comparison_runs) registran las versiones de datos, la versión de homologación y la configuración
utilizadas; sus resultados por cuenta homologada, movimiento y documento conservan la evidencia y una clasificación SUGERIDA
de la diferencia (nunca confirmada automáticamente). La homologación de planes (account_mapping_*) es versionada y requiere
aprobación. Las INCIDENCIAS siguen un flujo con separación de funciones y se verifican con una nueva comparación.
Nada modifica las fuentes originales ni los registros importados del sistema."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

Importe = Numeric(18, 2)
Pct = Numeric(12, 4)

TIPOS_COMPARACION = ("ERP", "BALANCES", "PERIODOS", "EJERCICIOS", "PLANES", "ANEXOS", "MOVIMIENTOS", "PARAMETRIZACIONES",
                     "ORIGEN_DESTINO", "AJUSTES", "SALDOS_INICIALES", "CENTROS_COSTO", "SERVICIOS_PROCESO", "MIGRACION")
CONTENIDOS = ("BALANCE", "DIARIO", "PLAN", "ANEXO", "CENTROS", "CONFIG")
ORIGENES_FUENTE = ("ARCHIVO", "SISTEMA", "LOTE", "AJUSTADO", "PRESUPUESTO")
CLASIFICACIONES = ("SIN_DIFERENCIA", "DENTRO_TOLERANCIA", "DIFERENCIA_REDONDEO", "DIFERENCIA_TEMPORAL", "DIFERENCIA_MONEDA",
                   "DIFERENCIA_HOMOLOGACION", "DIFERENCIA_ALCANCE", "DIFERENCIA_PARAMETRIZACION", "MOVIMIENTO_OMITIDO",
                   "MOVIMIENTO_DUPLICADO_POTENCIAL", "RECLASIFICACION", "ERROR_CONFIRMADO", "PENDIENTE_INVESTIGACION")
ESTADOS_INCIDENCIA = ("DETECTADO", "PENDIENTE_REVISION", "EN_INVESTIGACION", "JUSTIFICADO", "CONFIRMADO", "PENDIENTE_CORRECCION",
                      "EN_CORRECCION", "SUBSANADO", "VERIFICADO", "CERRADO", "REABIERTO")
ESTADOS_PROCESO = ("PENDIENTE", "EN_COLA", "PROCESANDO", "COMPLETADO", "CANCELADO", "ERROR", "REUTILIZADA")
TIPOS_EQUIVALENCIA = ("UNO_A_UNO", "UNO_A_VARIOS", "VARIOS_A_UNO", "VARIOS_A_VARIOS")
ESTADOS_EQUIVALENCIA = ("SUGERIDA", "PENDIENTE", "APROBADA", "RECHAZADA", "RETIRADA")
RIESGOS = ("CRITICO", "ALTO", "MEDIO", "BAJO", "INFORMATIVO")


def _l(v):
    return ", ".join(f"'{x}'" for x in v)


class ProyectoComparacion(Base):
    __tablename__ = "comparison_projects"
    __table_args__ = (CheckConstraint(f"tipo IN ({_l(TIPOS_COMPARACION)})", name="ck_cmp_proj_tipo"),
                      CheckConstraint("paso BETWEEN 1 AND 7", name="ck_cmp_proj_paso"),
                      UniqueConstraint("empresa_id", "codigo", name="uq_cmp_proj_codigo"),
                      Index("ix_cmp_proj_empresa", "empresa_id", "tipo", "estado"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    codigo: Mapped[str] = mapped_column(String(30))
    nombre: Mapped[str] = mapped_column(String(200))
    tipo: Mapped[str] = mapped_column(String(20))
    sistema_a: Mapped[str | None] = mapped_column(String(30))
    sistema_b: Mapped[str | None] = mapped_column(String(30))
    ejercicio: Mapped[int | None] = mapped_column(Integer)
    periodo: Mapped[int | None] = mapped_column(Integer)
    fecha_corte: Mapped[date | None] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3), default="PEN")
    nivel_cuenta: Mapped[int | None] = mapped_column(Integer)               # agrupar a N dígitos (None = detalle)
    filtros: Mapped[str] = mapped_column(Text, default="{}")                 # centro de costo, proyecto, unidad de negocio
    tolerancia_monto: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    tolerancia_pct: Mapped[Decimal] = mapped_column(Pct, default=Decimal("0"))
    opciones: Mapped[str] = mapped_column(Text, default="{}")                # identidad de códigos, estructura, reglas…
    mapping_set_id: Mapped[int | None] = mapped_column(ForeignKey("account_mapping_sets.id"))
    settings_id: Mapped[int | None] = mapped_column(ForeignKey("comparison_settings.id"))
    migration_id: Mapped[int | None] = mapped_column(ForeignKey("migration_projects.id"))
    paso: Mapped[int] = mapped_column(Integer, default=1)                    # asistente de 7 pasos (retomable)
    estado: Mapped[str] = mapped_column(String(14), default="BORRADOR")      # BORRADOR | EJECUTADO | CERRADO
    usuario: Mapped[str] = mapped_column(String(80))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class FuenteComparacion(Base):
    __tablename__ = "comparison_sources"
    __table_args__ = (CheckConstraint(f"contenido IN ({_l(CONTENIDOS)})", name="ck_cmp_src_contenido"),
                      CheckConstraint(f"origen IN ({_l(ORIGENES_FUENTE)})", name="ck_cmp_src_origen"),
                      UniqueConstraint("project_id", "lado", "contenido", name="uq_cmp_src_lado"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("comparison_projects.id"), index=True)
    lado: Mapped[str] = mapped_column(String(2))                             # A (base), B, C…
    contenido: Mapped[str] = mapped_column(String(10))
    origen: Mapped[str] = mapped_column(String(12))
    nombre: Mapped[str] = mapped_column(String(200))
    sistema: Mapped[str | None] = mapped_column(String(30))
    parametros: Mapped[str] = mapped_column(Text, default="{}")              # ejercicio, rango, lote, escenario…
    version_actual: Mapped[int] = mapped_column(Integer, default=0)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class VersionFuente(Base):
    __tablename__ = "comparison_source_versions"
    __table_args__ = (UniqueConstraint("source_id", "version", name="uq_cmp_srcv"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("comparison_sources.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    nombre_archivo: Mapped[str | None] = mapped_column(String(255))
    ruta: Mapped[str | None] = mapped_column(String(400))                    # archivo original intacto
    hash: Mapped[str] = mapped_column(String(64))                            # del archivo o de los datos del sistema
    formato: Mapped[str | None] = mapped_column(String(10))
    mapeo: Mapped[str | None] = mapped_column(Text)                          # columnas reconocidas (mapeo validado)
    opciones: Mapped[str | None] = mapped_column(Text)
    plantilla_id: Mapped[int | None] = mapped_column(ForeignKey("plantillas_importacion.id"))
    filas: Mapped[int] = mapped_column(Integer, default=0)
    registros: Mapped[int] = mapped_column(Integer, default=0)
    normalizacion: Mapped[str | None] = mapped_column(Text)                  # JSON: estructura detectada y advertencias
    ruta_normalizado: Mapped[str | None] = mapped_column(String(400))       # movimientos normalizados (jsonl.gz)
    hash_normalizado: Mapped[str | None] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ConfiguracionComparacion(Base):
    """Plantilla reutilizable de comparación (tipo, mapeos de importación, tolerancias, reglas, estructura)."""
    __tablename__ = "comparison_settings"
    __table_args__ = (UniqueConstraint("empresa_id", "nombre", name="uq_cmp_settings"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int | None] = mapped_column(ForeignKey("empresas.id"), index=True)   # None = predefinida
    nombre: Mapped[str] = mapped_column(String(160))
    tipo: Mapped[str] = mapped_column(String(20))
    configuracion: Mapped[str] = mapped_column(Text)
    referencial: Mapped[bool] = mapped_column(Boolean, default=False)       # formato no validado con el ERP real
    usuario: Mapped[str] = mapped_column(String(80))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class SaldoFuente(Base):
    """Fila normalizada de un balance (o de un anexo / plan) de una versión de fuente. Importes con signo (+ deudor)."""
    __tablename__ = "comparison_balance_snapshots"
    __table_args__ = (Index("ix_cmp_snap_version", "version_id", "cuenta"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("comparison_source_versions.id"))
    cuenta: Mapped[str] = mapped_column(String(30))
    descripcion: Mapped[str | None] = mapped_column(String(255))
    es_agregado: Mapped[bool] = mapped_column(Boolean, default=False)       # cuenta título con detalle: no se suma
    naturaleza: Mapped[str | None] = mapped_column(String(1))
    tipo_cuenta: Mapped[str | None] = mapped_column(String(30))
    si: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    debe: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    haber: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    sf: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    inv_activo: Mapped[Decimal | None] = mapped_column(Importe)
    inv_pasivo: Mapped[Decimal | None] = mapped_column(Importe)
    res_perdida: Mapped[Decimal | None] = mapped_column(Importe)
    res_ganancia: Mapped[Decimal | None] = mapped_column(Importe)
    fun_perdida: Mapped[Decimal | None] = mapped_column(Importe)
    fun_ganancia: Mapped[Decimal | None] = mapped_column(Importe)
    saldo_me: Mapped[Decimal | None] = mapped_column(Importe)
    moneda: Mapped[str | None] = mapped_column(String(3))
    centro_costo: Mapped[str | None] = mapped_column(String(30))
    proyecto: Mapped[str | None] = mapped_column(String(40))
    documento_tercero: Mapped[str | None] = mapped_column(String(20))
    documento: Mapped[str | None] = mapped_column(String(60))
    fecha_vencimiento: Mapped[date | None] = mapped_column(Date)
    periodo: Mapped[int | None] = mapped_column(Integer)
    destino_debe: Mapped[str | None] = mapped_column(String(20))            # planes de cuentas: destino configurado
    fila: Mapped[int | None] = mapped_column(Integer)
    original: Mapped[str | None] = mapped_column(Text)                       # valores tal como venían en el archivo


class EjecucionComparacion(Base):
    __tablename__ = "comparison_runs"
    __table_args__ = (CheckConstraint(f"estado_proceso IN ({_l(ESTADOS_PROCESO)})", name="ck_cmp_run_estado"),
                      UniqueConstraint("project_id", "numero", name="uq_cmp_run_numero"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("comparison_projects.id"), index=True)
    numero: Mapped[int] = mapped_column(Integer)
    estado_proceso: Mapped[str] = mapped_column(String(12), default="PENDIENTE")
    versiones: Mapped[str] = mapped_column(Text)                             # {lado/contenido: version_id}
    mapping_version: Mapped[int | None] = mapped_column(Integer)
    configuracion: Mapped[str] = mapped_column(Text)                         # tolerancias y opciones aplicadas
    huella_entrada: Mapped[str] = mapped_column(String(64))
    resumen: Mapped[str | None] = mapped_column(Text)
    indicadores: Mapped[str | None] = mapped_column(Text)
    validaciones: Mapped[str | None] = mapped_column(Text)
    resultados_extra: Mapped[str | None] = mapped_column(Text)              # análisis especializados (JSON)
    progreso: Mapped[int] = mapped_column(Integer, default=0)
    etapa: Mapped[str | None] = mapped_column(String(120))
    cancelar: Mapped[bool] = mapped_column(Boolean, default=False)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    duracion_ms: Mapped[int | None] = mapped_column(Integer)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ResultadoCuenta(Base):
    __tablename__ = "comparison_account_results"
    __table_args__ = (CheckConstraint(f"clasificacion IN ({_l(CLASIFICACIONES)})", name="ck_cmp_acc_clas"),
                      Index("ix_cmp_acc_run", "run_id", "par", "estado"), Index("ix_cmp_acc_cat", "run_id", "categoria"))

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("comparison_runs.id"))
    par: Mapped[str] = mapped_column(String(6), default="A-B")
    categoria: Mapped[str] = mapped_column(String(120))                      # cuenta homologada
    elemento: Mapped[str | None] = mapped_column(String(2))
    cuentas_a: Mapped[str | None] = mapped_column(Text)
    cuentas_b: Mapped[str | None] = mapped_column(Text)
    descripcion: Mapped[str | None] = mapped_column(String(255))
    si_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    si_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    debe_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    debe_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    haber_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    haber_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    sf_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    sf_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    dif_si: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    dif_debe: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    dif_haber: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    dif_sf: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    var_pct: Mapped[Decimal | None] = mapped_column(Pct)
    estado: Mapped[str] = mapped_column(String(18))                          # COINCIDE | DIFERENCIA | SIN_EQUIVALENCIA | SOLO_A | SOLO_B
    clasificacion: Mapped[str] = mapped_column(String(32))
    patron: Mapped[str | None] = mapped_column(String(40))                   # SIGNO_INVERTIDO, CUENTA_DUPLICADA, OMITIDA…
    causa_sugerida: Mapped[str | None] = mapped_column(Text)
    causa_confirmada: Mapped[str | None] = mapped_column(Text)
    clasificado_por: Mapped[str | None] = mapped_column(String(80))
    justificacion: Mapped[str | None] = mapped_column(Text)
    responsable: Mapped[str | None] = mapped_column(String(80))
    dentro_tolerancia: Mapped[bool] = mapped_column(Boolean, default=False)
    material: Mapped[bool] = mapped_column(Boolean, default=False)
    regla: Mapped[str | None] = mapped_column(String(120))                   # regla de homologación aplicada
    columnas8: Mapped[str | None] = mapped_column(Text)
    detalle: Mapped[str | None] = mapped_column(Text)


class ResultadoMovimiento(Base):
    __tablename__ = "comparison_transaction_results"
    __table_args__ = (Index("ix_cmp_tx_run", "run_id", "tipo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("comparison_runs.id"))
    tipo: Mapped[str] = mapped_column(String(20))      # EXACTA | SUGERIDA | UNO_A_VARIOS | VARIOS_A_UNO | SOLO_A | SOLO_B | DUPLICADO
    criterio: Mapped[str | None] = mapped_column(String(120))
    confianza: Mapped[int] = mapped_column(Integer, default=100)
    categoria: Mapped[str | None] = mapped_column(String(120))
    documento: Mapped[str | None] = mapped_column(String(80))
    tercero: Mapped[str | None] = mapped_column(String(20))
    lineas_a: Mapped[str | None] = mapped_column(Text)
    lineas_b: Mapped[str | None] = mapped_column(Text)
    importe_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    importe_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    diferencia: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    periodo_a: Mapped[int | None] = mapped_column(Integer)
    periodo_b: Mapped[int | None] = mapped_column(Integer)
    clasificacion: Mapped[str | None] = mapped_column(String(32))


class ResultadoDocumento(Base):
    __tablename__ = "comparison_document_results"
    __table_args__ = (Index("ix_cmp_doc_run", "run_id", "estado"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("comparison_runs.id"))
    ambito: Mapped[str] = mapped_column(String(20), default="MOVIMIENTOS")   # MOVIMIENTOS | ANEXOS | CENTROS | PROYECTOS
    categoria: Mapped[str | None] = mapped_column(String(120))
    tercero: Mapped[str | None] = mapped_column(String(20))
    documento: Mapped[str | None] = mapped_column(String(80))
    clave: Mapped[str | None] = mapped_column(String(160))
    importe_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    importe_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    diferencia: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    estado: Mapped[str] = mapped_column(String(26))
    detalle: Mapped[str | None] = mapped_column(Text)


class ConjuntoHomologacion(Base):
    __tablename__ = "account_mapping_sets"
    __table_args__ = (UniqueConstraint("empresa_id", "nombre", name="uq_map_set"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sistema_a: Mapped[str | None] = mapped_column(String(30))
    sistema_b: Mapped[str | None] = mapped_column(String(30))
    version_actual: Mapped[int] = mapped_column(Integer, default=0)          # versión aprobada vigente
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ReglaHomologacion(Base):
    __tablename__ = "account_mapping_rules"
    __table_args__ = (CheckConstraint(f"tipo IN ({_l(TIPOS_EQUIVALENCIA)})", name="ck_map_rule_tipo"),
                      CheckConstraint(f"estado IN ({_l(ESTADOS_EQUIVALENCIA)})", name="ck_map_rule_estado"),
                      Index("ix_map_rule_set", "set_id", "estado"))

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("account_mapping_sets.id"))
    cuentas_origen: Mapped[str] = mapped_column(Text)                        # JSON [códigos A]
    cuentas_destino: Mapped[str] = mapped_column(Text)                       # JSON [códigos B]
    descripcion: Mapped[str | None] = mapped_column(String(255))
    tipo: Mapped[str] = mapped_column(String(16))
    regla_distribucion: Mapped[str] = mapped_column(String(16), default="AGRUPADA")   # AGRUPADA | PORCENTAJE | PENDIENTE
    porcentajes: Mapped[str | None] = mapped_column(Text)                    # JSON {cuenta_destino: %}
    vigente_desde: Mapped[date | None] = mapped_column(Date)
    vigente_hasta: Mapped[date | None] = mapped_column(Date)
    justificacion: Mapped[str | None] = mapped_column(Text)
    responsable: Mapped[str | None] = mapped_column(String(80))
    estado: Mapped[str] = mapped_column(String(10), default="PENDIENTE")
    confianza: Mapped[int | None] = mapped_column(Integer)
    nivel_sugerencia: Mapped[str | None] = mapped_column(String(10))         # EXACTA | PROBABLE | PARCIAL
    motivos: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    usuario: Mapped[str] = mapped_column(String(80))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class VersionHomologacion(Base):
    __tablename__ = "account_mapping_versions"
    __table_args__ = (UniqueConstraint("set_id", "version", name="uq_map_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("account_mapping_sets.id"))
    version: Mapped[int] = mapped_column(Integer)
    contenido: Mapped[str] = mapped_column(Text)                             # reglas aprobadas vigentes
    hash: Mapped[str] = mapped_column(String(64))
    motivo: Mapped[str | None] = mapped_column(String(255))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AprobacionHomologacion(Base):
    __tablename__ = "account_mapping_approvals"
    __table_args__ = (CheckConstraint("decision IN ('APROBADA','RECHAZADA','RETIRADA')", name="ck_map_appr"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("account_mapping_rules.id"), index=True)
    decision: Mapped[str] = mapped_column(String(10))
    comentario: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ReglaDimension(Base):
    __tablename__ = "dimension_mapping_rules"
    __table_args__ = (CheckConstraint("dimension IN ('CENTRO_COSTO','PROYECTO','UNIDAD_NEGOCIO','MAQUINARIA','TERCERO')", name="ck_dim_map"),
                      UniqueConstraint("set_id", "dimension", "valor_a", name="uq_dim_map"))

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("account_mapping_sets.id"))
    dimension: Mapped[str] = mapped_column(String(16))
    valor_a: Mapped[str] = mapped_column(String(60))
    valor_b: Mapped[str] = mapped_column(String(60))
    justificacion: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(10), default="PENDIENTE")
    aprobado_por: Mapped[str | None] = mapped_column(String(80))
    usuario: Mapped[str] = mapped_column(String(80))


class ProyectoMigracion(Base):
    __tablename__ = "migration_projects"
    __table_args__ = (UniqueConstraint("empresa_id", "codigo", name="uq_mig_codigo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    codigo: Mapped[str] = mapped_column(String(30))
    nombre: Mapped[str] = mapped_column(String(200))
    sistema_origen: Mapped[str] = mapped_column(String(30))
    sistema_destino: Mapped[str] = mapped_column(String(30))
    fecha_migracion: Mapped[date | None] = mapped_column(Date)
    ejercicio: Mapped[int | None] = mapped_column(Integer)
    periodo_desde: Mapped[int | None] = mapped_column(Integer)
    periodo_hasta: Mapped[int | None] = mapped_column(Integer)
    alcance: Mapped[str] = mapped_column(Text, default="{}")                 # módulos incluidos
    responsable: Mapped[str | None] = mapped_column(String(80))
    archivos: Mapped[str] = mapped_column(Text, default="[]")                # versiones de archivos
    mapping_set_id: Mapped[int | None] = mapped_column(ForeignKey("account_mapping_sets.id"))
    reglas_transformacion: Mapped[str | None] = mapped_column(Text)
    configuraciones_aprobadas: Mapped[str] = mapped_column(Text, default="[]")
    transformaciones_documentadas: Mapped[str] = mapped_column(Text, default="{}")   # consolidaciones / divisiones
    estado: Mapped[str] = mapped_column(String(14), default="EN_CURSO")
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ValidacionMigracion(Base):
    __tablename__ = "migration_validation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    migration_id: Mapped[int] = mapped_column(ForeignKey("migration_projects.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("comparison_projects.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("comparison_runs.id"))
    resumen: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ResultadoValidacionMigracion(Base):
    __tablename__ = "migration_validation_results"
    __table_args__ = (CheckConstraint("resultado IN ('OK','DIFERENCIA','EXPLICADA','NO_DISPONIBLE')", name="ck_mig_res"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    validation_id: Mapped[int] = mapped_column(ForeignKey("migration_validation_runs.id"), index=True)
    control: Mapped[str] = mapped_column(String(60))
    valor_a: Mapped[str | None] = mapped_column(String(60))
    valor_b: Mapped[str | None] = mapped_column(String(60))
    diferencia: Mapped[str | None] = mapped_column(String(60))
    resultado: Mapped[str] = mapped_column(String(14))
    explicacion: Mapped[str | None] = mapped_column(Text)


class SnapshotConfiguracion(Base):
    __tablename__ = "configuration_snapshots"
    __table_args__ = (CheckConstraint("tipo IN ('APROBADA','ANTERIOR','ACTUAL','PROPUESTA','OTRA')", name="ck_cfg_snap_tipo"),
                      Index("ix_cfg_snap", "empresa_id", "tipo"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    nombre: Mapped[str] = mapped_column(String(160))
    tipo: Mapped[str] = mapped_column(String(10))
    sistema: Mapped[str | None] = mapped_column(String(30))
    origen: Mapped[str] = mapped_column(String(10), default="SISTEMA")      # SISTEMA | ARCHIVO
    contenido: Mapped[str] = mapped_column(Text)
    hash: Mapped[str] = mapped_column(String(64))
    fecha: Mapped[date | None] = mapped_column(Date)
    aprobado_por: Mapped[str | None] = mapped_column(String(80))
    cambios_documentados: Mapped[str] = mapped_column(Text, default="[]")   # claves cuyo cambio está aprobado
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DiferenciaConfiguracion(Base):
    __tablename__ = "configuration_differences"
    __table_args__ = (Index("ix_cfg_diff", "snapshot_a_id", "snapshot_b_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("comparison_runs.id"))
    snapshot_a_id: Mapped[int] = mapped_column(ForeignKey("configuration_snapshots.id"))
    snapshot_b_id: Mapped[int] = mapped_column(ForeignKey("configuration_snapshots.id"))
    componente: Mapped[str] = mapped_column(String(30))
    clave: Mapped[str] = mapped_column(String(120))
    atributo: Mapped[str | None] = mapped_column(String(60))
    valor_a: Mapped[str | None] = mapped_column(Text)
    valor_b: Mapped[str | None] = mapped_column(Text)
    cambio: Mapped[str] = mapped_column(String(12))                          # AGREGADO | ELIMINADO | MODIFICADO
    fecha_cambio: Mapped[date | None] = mapped_column(Date)
    impacto: Mapped[str | None] = mapped_column(Text)
    evidencia: Mapped[str | None] = mapped_column(Text)
    documentado: Mapped[bool] = mapped_column(Boolean, default=False)
    responsable_revision: Mapped[str | None] = mapped_column(String(80))
    recomendacion: Mapped[str | None] = mapped_column(Text)


class ToleranciaComparacion(Base):
    __tablename__ = "comparison_tolerances"
    __table_args__ = (CheckConstraint("ambito IN ('GLOBAL','CUENTA','MONEDA','TIPO','MATERIALIDAD_GLOBAL','MATERIALIDAD_ESPECIFICA')",
                                      name="ck_cmp_tol"), Index("ix_cmp_tol", "empresa_id", "ambito", "vigente"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    ambito: Mapped[str] = mapped_column(String(24))
    clave: Mapped[str] = mapped_column(String(60), default="*")
    monto: Mapped[Decimal | None] = mapped_column(Importe)
    porcentaje: Mapped[Decimal | None] = mapped_column(Pct)
    vigente: Mapped[bool] = mapped_column(Boolean, default=True)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class IncidenciaComparacion(Base):
    __tablename__ = "comparison_findings"
    __table_args__ = (CheckConstraint(f"estado IN ({_l(ESTADOS_INCIDENCIA)})", name="ck_cmp_f_estado"),
                      CheckConstraint(f"categoria IN ({_l(CLASIFICACIONES)})", name="ck_cmp_f_cat"),
                      CheckConstraint(f"riesgo IN ({_l(RIESGOS)})", name="ck_cmp_f_riesgo"),
                      UniqueConstraint("empresa_id", "huella", name="uq_cmp_f_huella"),
                      UniqueConstraint("empresa_id", "codigo", name="uq_cmp_f_codigo"),
                      Index("ix_cmp_f_estado", "empresa_id", "estado", "riesgo"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    codigo: Mapped[str] = mapped_column(String(30))
    project_id: Mapped[int] = mapped_column(ForeignKey("comparison_projects.id"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("comparison_runs.id"))
    ultima_run_id: Mapped[int] = mapped_column(Integer)
    sistema_origen: Mapped[str | None] = mapped_column(String(30))
    sistema_destino: Mapped[str | None] = mapped_column(String(30))
    ambito: Mapped[str] = mapped_column(String(20), default="CUENTA")
    cuenta: Mapped[str | None] = mapped_column(String(120))
    tercero: Mapped[str | None] = mapped_column(String(20))
    documento: Mapped[str | None] = mapped_column(String(80))
    importe_a: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    importe_b: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    diferencia: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    categoria: Mapped[str] = mapped_column(String(32))
    riesgo: Mapped[str] = mapped_column(String(12))
    titulo: Mapped[str] = mapped_column(String(255))
    evidencia: Mapped[str | None] = mapped_column(Text)
    causa_sugerida: Mapped[str | None] = mapped_column(Text)
    causa_confirmada: Mapped[str | None] = mapped_column(Text)
    responsable: Mapped[str | None] = mapped_column(String(80))
    recomendacion: Mapped[str | None] = mapped_column(Text)
    fecha_limite: Mapped[date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(22), default="DETECTADO")
    vigente: Mapped[bool] = mapped_column(Boolean, default=True)            # se reproduce en la última ejecución
    huella: Mapped[str] = mapped_column(String(64))
    hallazgo_auditoria_id: Mapped[int | None] = mapped_column(Integer)      # hallazgo existente de la fase 7 (no se duplica)
    solicitud_ajuste_id: Mapped[int | None] = mapped_column(Integer)        # solicitud de regularización de la fase 8
    subsanado_por: Mapped[str | None] = mapped_column(String(80))
    verificado_por: Mapped[str | None] = mapped_column(String(80))
    verificado_run_id: Mapped[int | None] = mapped_column(Integer)
    usuario: Mapped[str] = mapped_column(String(80))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class EvidenciaComparacion(Base):
    __tablename__ = "comparison_evidence"
    __table_args__ = (CheckConstraint("origen IN ('SISTEMA','USUARIO')", name="ck_cmp_ev"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("comparison_findings.id"), index=True)
    result_id: Mapped[int | None] = mapped_column(Integer)
    origen: Mapped[str] = mapped_column(String(8), default="SISTEMA")
    tipo: Mapped[str] = mapped_column(String(20))
    descripcion: Mapped[str] = mapped_column(Text)
    datos: Mapped[str | None] = mapped_column(Text)
    nombre_archivo: Mapped[str | None] = mapped_column(String(255))
    ruta: Mapped[str | None] = mapped_column(String(400))
    hash: Mapped[str | None] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80), default="sistema")
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PlanAccionComparacion(Base):
    __tablename__ = "comparison_action_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("comparison_findings.id"), index=True)
    descripcion: Mapped[str] = mapped_column(Text)
    tipo: Mapped[str] = mapped_column(String(24), default="CORRECCION")      # CORRECCION | REGULARIZACION | PARAMETRIZACION | NUEVA_COMPARACION
    responsable: Mapped[str] = mapped_column(String(80))
    fecha_compromiso: Mapped[date] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(12), default="PENDIENTE")
    referencia: Mapped[str | None] = mapped_column(String(80))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RevisionComparacion(Base):
    """Historial de estados, comentarios, reclasificaciones y cambios (no se elimina)."""
    __tablename__ = "comparison_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    entidad: Mapped[str] = mapped_column(String(20))
    entidad_id: Mapped[int] = mapped_column(Integer, index=True)
    de_estado: Mapped[str | None] = mapped_column(String(32))
    a_estado: Mapped[str | None] = mapped_column(String(32))
    comentario: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    rol: Mapped[str | None] = mapped_column(String(20))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class InformeComparacion(Base):
    __tablename__ = "comparison_reports"
    __table_args__ = (UniqueConstraint("project_id", "tipo", "version", name="uq_cmp_report"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("comparison_projects.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("comparison_runs.id"))
    tipo: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    contenido: Mapped[str] = mapped_column(Text)
    hash: Mapped[str] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class EventoComparacion(Base):
    """Bitácora encadenada por hash; la migración impide UPDATE y DELETE."""
    __tablename__ = "comparison_audit_logs"
    __table_args__ = (Index("ix_cmp_log", "empresa_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    usuario: Mapped[str] = mapped_column(String(80))
    rol: Mapped[str | None] = mapped_column(String(20))
    accion: Mapped[str] = mapped_column(String(40))
    entidad: Mapped[str] = mapped_column(String(30))
    entidad_id: Mapped[int | None] = mapped_column(Integer)
    detalle: Mapped[str | None] = mapped_column(Text)
    hash_anterior: Mapped[str | None] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    fecha: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
