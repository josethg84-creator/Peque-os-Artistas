"""Fase 8 — Generador inteligente de asientos contables de regularización.

Una SOLICITUD (adjustment_request) nace de un hallazgo confirmado (fase 7), de una diferencia de conciliación (fase 6), de una
observación de anexo (fase 5), de una partida de compensación (fase 4) o de un análisis (fase 3) y se clasifica: requiere
asiento, reclasificación, extorno, ajuste de importe, corrección de parametrización, documentación, evaluación tributaria,
evaluación legal o no requiere asiento. Una huella por hecho económico impide propuestas repetidas.

Una PROPUESTA (adjustment_entry) es un asiento sugerido con su sustento (problema, evidencia, justificación, cuentas, efecto,
documentación requerida y responsable de aprobación). Nunca modifica `lineas_diario` ni los registros importados: se
exporta al ERP y solo se marca como contabilizada cuando se confirma la contabilización externa. Al aprobarse se congela una
versión inmutable (hash); cualquier cambio posterior exige nueva versión o una propuesta de reversión. La bitácora
(adjustment_audit_logs) es encadenada por hash y no admite UPDATE ni DELETE."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

Importe = Numeric(18, 2)
Tasa = Numeric(12, 6)

CLASIFICACIONES = ("REQUIERE_ASIENTO", "REQUIERE_RECLASIFICACION", "REQUIERE_EXTORNO", "REQUIERE_AJUSTE_IMPORTE",
                   "REQUIERE_CORRECCION_PARAMETRIZACION", "REQUIERE_DOCUMENTACION", "REQUIERE_EVALUACION_TRIBUTARIA",
                   "REQUIERE_EVALUACION_LEGAL", "NO_REQUIERE_ASIENTO")
ORIGENES = ("AUDITORIA", "CONCILIACION", "ANEXOS", "COMPENSACION", "ANALISIS", "MANUAL", "IMPORTACION", "MOTOR", "COMPARACION")
ESTADOS_SOLICITUD = ("PENDIENTE", "EN_PROPUESTA", "ATENDIDA", "SIN_ASIENTO", "DESCARTADA")
ESTADOS = ("BORRADOR", "PROPUESTO", "PENDIENTE_DOCUMENTACION", "PENDIENTE_REVISION", "OBSERVADO", "VALIDADO",
           "PENDIENTE_APROBACION", "APROBADO", "RECHAZADO", "EXPORTADO", "CONTABILIZADO", "REVERTIDO", "ANULADO")
ESTADOS_PROCESO = ("PENDIENTE", "EN_COLA", "PROCESANDO", "REVISION_EXCEPCIONES", "COMPLETADO", "CANCELADO", "ERROR")
TIPOS_ESCENARIO = ("ORIGINAL", "SELECCIONADOS", "APROBADOS", "CIERRE_MENSUAL", "CIERRE_ANUAL", "PERSONALIZADO")
TIPOS_REVERSION = ("TOTAL", "PARCIAL", "CON_RECLASIFICACION", "PROVISION", "PROGRAMADA")
FORMATOS = ("XLSX", "CSV", "TXT", "JSON", "PERSONALIZADO")
SISTEMAS = ("SAP", "PROFICONT", "STARSOFT", "CONCAR", "OTRO")


def _l(v):
    return ", ".join(f"'{x}'" for x in v)


class TipoAjuste(Base):
    """Catálogo de tipos de regularización (global o por empresa)."""
    __tablename__ = "adjustment_types"
    __table_args__ = (UniqueConstraint("empresa_id", "codigo", name="uq_adj_type_codigo"),
                      CheckConstraint(f"clasificacion IN ({_l(CLASIFICACIONES)})", name="ck_adj_type_clas"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int | None] = mapped_column(ForeignKey("empresas.id"), index=True)   # None = catálogo del sistema
    codigo: Mapped[str] = mapped_column(String(40))
    nombre: Mapped[str] = mapped_column(String(160))
    motor: Mapped[str] = mapped_column(String(30))                 # generador especializado que lo produce
    clasificacion: Mapped[str] = mapped_column(String(40))
    descripcion: Mapped[str | None] = mapped_column(Text)
    genera_asiento: Mapped[bool] = mapped_column(Boolean, default=True)
    validacion_profesional: Mapped[bool] = mapped_column(Boolean, default=False)   # estimaciones: juicio profesional previo
    aprobacion_especial: Mapped[bool] = mapped_column(Boolean, default=False)      # patrimonio / información comparativa
    activo: Mapped[bool] = mapped_column(Boolean, default=True)


class PlantillaAjuste(Base):
    __tablename__ = "adjustment_templates"
    __table_args__ = (UniqueConstraint("empresa_id", "codigo", "version", name="uq_adj_tpl_version"),
                      Index("ix_adj_tpl_empresa", "empresa_id", "codigo", "vigente"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int | None] = mapped_column(ForeignKey("empresas.id"))   # None = biblioteca del sistema
    codigo: Mapped[str] = mapped_column(String(40))
    version: Mapped[int] = mapped_column(Integer, default=1)
    vigente: Mapped[bool] = mapped_column(Boolean, default=True)                # última versión
    nombre: Mapped[str] = mapped_column(String(200))
    categoria: Mapped[str] = mapped_column(String(40))                          # código de adjustment_types
    descripcion: Mapped[str | None] = mapped_column(Text)
    condiciones: Mapped[str | None] = mapped_column(Text)
    variables: Mapped[str] = mapped_column(Text, default="[]")                  # JSON: variables de entrada
    dimensiones_obligatorias: Mapped[str] = mapped_column(Text, default="[]")   # JSON: centro_costo, proyecto…
    documentacion_requerida: Mapped[str | None] = mapped_column(Text)
    glosa_sugerida: Mapped[str | None] = mapped_column(String(255))
    vigente_desde: Mapped[date | None] = mapped_column(Date)
    vigente_hasta: Mapped[date | None] = mapped_column(Date)
    responsable_aprobacion: Mapped[str] = mapped_column(String(20), default="SUPERVISOR")
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    usuario: Mapped[str] = mapped_column(String(80), default="sistema")
    motivo: Mapped[str | None] = mapped_column(String(255))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class LineaPlantilla(Base):
    __tablename__ = "adjustment_template_lines"
    __table_args__ = (CheckConstraint("lado IN ('D','H')", name="ck_adj_tpl_lado"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("adjustment_templates.id"), index=True)
    orden: Mapped[int] = mapped_column(Integer)
    lado: Mapped[str] = mapped_column(String(1))
    cuenta: Mapped[str] = mapped_column(String(40))          # código o variable {cuenta_gasto}
    formula: Mapped[str] = mapped_column(String(500))        # expresión segura (sin código arbitrario)
    glosa: Mapped[str | None] = mapped_column(String(255))
    copiar_dimensiones: Mapped[bool] = mapped_column(Boolean, default=True)


class ReglaAjuste(Base):
    """Parámetros configurables por empresa: cuentas de diferencia de cambio, gastos bancarios, provisiones, dimensiones
    obligatorias, políticas (monetarias, corriente/no corriente), reglas tributarias con fuente oficial y validación…"""
    __tablename__ = "adjustment_rules"
    __table_args__ = (UniqueConstraint("empresa_id", "tipo", "clave", "version", name="uq_adj_rule_version"),
                      Index("ix_adj_rule_tipo", "empresa_id", "tipo", "vigente"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    tipo: Mapped[str] = mapped_column(String(40))
    clave: Mapped[str] = mapped_column(String(80), default="*")
    version: Mapped[int] = mapped_column(Integer, default=1)
    vigente: Mapped[bool] = mapped_column(Boolean, default=True)
    parametros: Mapped[str] = mapped_column(Text, default="{}")
    prioridad: Mapped[int] = mapped_column(Integer, default=100)
    vigente_desde: Mapped[date | None] = mapped_column(Date)
    vigente_hasta: Mapped[date | None] = mapped_column(Date)
    normativa: Mapped[bool] = mapped_column(Boolean, default=False)
    norma_referencia: Mapped[str | None] = mapped_column(String(255))
    fuente_oficial: Mapped[str | None] = mapped_column(String(255))
    estado_validacion: Mapped[str] = mapped_column(String(12), default="NO_REQUIERE")   # NO_REQUIERE | PENDIENTE | VALIDADA
    validada_por: Mapped[str | None] = mapped_column(String(80))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PeriodoAjuste(Base):
    """Estado de los periodos para regularizaciones (cierre del aplicativo; no altera el ERP)."""
    __tablename__ = "adjustment_periods"
    __table_args__ = (UniqueConstraint("empresa_id", "ejercicio", "periodo", name="uq_adj_period"),
                      CheckConstraint("estado IN ('ABIERTO','CERRADO')", name="ck_adj_period_estado"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    ejercicio: Mapped[int] = mapped_column(Integer)
    periodo: Mapped[int] = mapped_column(Integer)
    estado: Mapped[str] = mapped_column(String(8), default="ABIERTO")
    usuario: Mapped[str] = mapped_column(String(80))
    motivo: Mapped[str | None] = mapped_column(String(255))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class SolicitudAjuste(Base):
    __tablename__ = "adjustment_requests"
    __table_args__ = (CheckConstraint(f"clasificacion IN ({_l(CLASIFICACIONES)})", name="ck_adj_req_clas"),
                      CheckConstraint(f"origen IN ({_l(ORIGENES)})", name="ck_adj_req_origen"),
                      CheckConstraint(f"estado IN ({_l(ESTADOS_SOLICITUD)})", name="ck_adj_req_estado"),
                      UniqueConstraint("empresa_id", "huella", name="uq_adj_req_huella"),
                      UniqueConstraint("empresa_id", "codigo", name="uq_adj_req_codigo"),
                      Index("ix_adj_req_estado", "empresa_id", "estado", "clasificacion"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    codigo: Mapped[str] = mapped_column(String(30))
    origen: Mapped[str] = mapped_column(String(14))
    origen_tabla: Mapped[str | None] = mapped_column(String(60))
    origen_id: Mapped[int | None] = mapped_column(Integer)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("audit_findings.id"), index=True)
    clasificacion: Mapped[str] = mapped_column(String(40))
    tipo_sugerido: Mapped[str | None] = mapped_column(String(40))        # código de adjustment_types
    titulo: Mapped[str] = mapped_column(String(255))
    descripcion: Mapped[str | None] = mapped_column(Text)
    cuenta: Mapped[str | None] = mapped_column(String(20))
    tercero: Mapped[str | None] = mapped_column(String(20))
    documento: Mapped[str | None] = mapped_column(String(80))
    asiento: Mapped[str | None] = mapped_column(String(80))
    linea_id: Mapped[int | None] = mapped_column(Integer)
    importe: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    ejercicio: Mapped[int | None] = mapped_column(Integer)
    periodo: Mapped[int | None] = mapped_column(Integer)
    estado: Mapped[str] = mapped_column(String(14), default="PENDIENTE")
    motivo_sin_asiento: Mapped[str | None] = mapped_column(Text)
    accion_alternativa: Mapped[str | None] = mapped_column(Text)        # p. ej. corregir parametrización en el ERP
    responsable: Mapped[str | None] = mapped_column(String(80))
    huella: Mapped[str] = mapped_column(String(64))                      # hecho económico (sin duplicar propuestas)
    datos: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AsientoAjuste(Base):
    __tablename__ = "adjustment_entries"
    __table_args__ = (CheckConstraint(f"estado IN ({_l(ESTADOS)})", name="ck_adj_entry_estado"),
                      UniqueConstraint("empresa_id", "codigo", name="uq_adj_entry_codigo"),
                      Index("ix_adj_entry_estado", "empresa_id", "estado", "tipo"),
                      Index("ix_adj_entry_periodo", "empresa_id", "ejercicio", "periodo"),
                      Index("ix_adj_entry_hecho", "empresa_id", "huella_hecho"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    codigo: Mapped[str] = mapped_column(String(30))                      # identificador único (REG-AAAAMM-00001)
    ejercicio: Mapped[int] = mapped_column(Integer)
    periodo: Mapped[int] = mapped_column(Integer)
    fecha_contable: Mapped[date] = mapped_column(Date)
    subdiario: Mapped[str | None] = mapped_column(String(20))
    numero_asiento: Mapped[str | None] = mapped_column(String(40))
    tipo: Mapped[str] = mapped_column(String(40))                        # adjustment_types.codigo
    motor: Mapped[str] = mapped_column(String(30), default="MANUAL")
    glosa: Mapped[str] = mapped_column(String(255))
    moneda: Mapped[str] = mapped_column(String(3), default="PEN")
    tipo_cambio: Mapped[Decimal | None] = mapped_column(Tasa)
    fuente_tipo_cambio: Mapped[str | None] = mapped_column(String(120))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_requests.id"), index=True)
    finding_id: Mapped[int | None] = mapped_column(Integer)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_templates.id"))
    template_version: Mapped[int | None] = mapped_column(Integer)
    regla: Mapped[str | None] = mapped_column(String(80))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_batches.id"), index=True)
    documento_sustento: Mapped[str | None] = mapped_column(String(120))
    # sustento profesional
    problema: Mapped[str | None] = mapped_column(Text)
    sustento: Mapped[str | None] = mapped_column(Text)
    justificacion: Mapped[str | None] = mapped_column(Text)
    efecto: Mapped[str | None] = mapped_column(Text)
    documentacion_requerida: Mapped[str | None] = mapped_column(Text)
    responsable_aprobacion: Mapped[str | None] = mapped_column(String(20))
    advertencias: Mapped[str | None] = mapped_column(Text)               # JSON
    calculo: Mapped[str | None] = mapped_column(Text)                    # JSON: parámetros y resultado del motor
    impacto: Mapped[str | None] = mapped_column(Text)                    # JSON: efecto por rubro (no suma debe + haber)
    total_debe: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    total_haber: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    afecta_resultados: Mapped[bool] = mapped_column(Boolean, default=False)
    afecta_patrimonio: Mapped[bool] = mapped_column(Boolean, default=False)
    validacion_profesional: Mapped[bool] = mapped_column(Boolean, default=False)
    validado_profesional_por: Mapped[str | None] = mapped_column(String(80))
    aprobacion_especial: Mapped[bool] = mapped_column(Boolean, default=False)
    excepcion_periodo: Mapped[bool] = mapped_column(Boolean, default=False)
    excepcion_autorizada_por: Mapped[str | None] = mapped_column(String(80))
    huella_hecho: Mapped[str | None] = mapped_column(String(64))         # hecho económico (detección de duplicados)
    reversion_de_id: Mapped[int | None] = mapped_column(Integer)         # propuesta revertida
    asiento_original: Mapped[str | None] = mapped_column(String(120))    # asiento del ERP extornado (clave)
    fecha_reversion_prevista: Mapped[date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(26), default="BORRADOR")
    version: Mapped[int] = mapped_column(Integer, default=1)
    anterior_id: Mapped[int | None] = mapped_column(Integer)             # versión que reemplaza
    vigente: Mapped[bool] = mapped_column(Boolean, default=True)         # falso si fue reemplazada por una nueva versión
    usuario: Mapped[str] = mapped_column(String(80))
    revisado_por: Mapped[str | None] = mapped_column(String(80))
    aprobado_por: Mapped[str | None] = mapped_column(String(80))
    aprobado_en: Mapped[datetime | None] = mapped_column(DateTime)
    exportado_por: Mapped[str | None] = mapped_column(String(80))
    hash_aprobado: Mapped[str | None] = mapped_column(String(64))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class LineaAjuste(Base):
    __tablename__ = "adjustment_entry_lines"
    __table_args__ = (CheckConstraint("debe_mn >= 0 AND haber_mn >= 0 AND debe_me >= 0 AND haber_me >= 0", name="ck_adj_line_pos"),
                      CheckConstraint("NOT (debe_mn > 0 AND haber_mn > 0)", name="ck_adj_line_lado"),
                      UniqueConstraint("entry_id", "numero_linea", name="uq_adj_line_numero"),
                      Index("ix_adj_line_cuenta", "empresa_id", "cuenta"))

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"), index=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    numero_linea: Mapped[int] = mapped_column(Integer)
    cuenta: Mapped[str] = mapped_column(String(20))
    descripcion_cuenta: Mapped[str | None] = mapped_column(String(255))
    debe_mn: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    haber_mn: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    debe_me: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    haber_me: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    tipo_documento_identidad: Mapped[str | None] = mapped_column(String(2))
    documento_tercero: Mapped[str | None] = mapped_column(String(20))
    razon_social: Mapped[str | None] = mapped_column(String(255))
    tipo_documento: Mapped[str | None] = mapped_column(String(4))
    serie: Mapped[str | None] = mapped_column(String(20))
    numero_documento: Mapped[str | None] = mapped_column(String(30))
    fecha_emision: Mapped[date | None] = mapped_column(Date)
    fecha_vencimiento: Mapped[date | None] = mapped_column(Date)
    centro_costo: Mapped[str | None] = mapped_column(String(30))
    proyecto: Mapped[str | None] = mapped_column(String(40))
    maquinaria: Mapped[str | None] = mapped_column(String(40))
    unidad_negocio: Mapped[str | None] = mapped_column(String(60))
    glosa: Mapped[str | None] = mapped_column(String(255))
    linea_original_id: Mapped[int | None] = mapped_column(Integer)      # lineas_diario.id (referencia, no se modifica)
    referencia_original: Mapped[str | None] = mapped_column(String(120))


class EvidenciaAjuste(Base):
    __tablename__ = "adjustment_evidence"
    __table_args__ = (CheckConstraint("origen IN ('SISTEMA','USUARIO')", name="ck_adj_ev_origen"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_entries.id"), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_requests.id"), index=True)
    origen: Mapped[str] = mapped_column(String(8), default="SISTEMA")
    tipo: Mapped[str] = mapped_column(String(20))
    tabla: Mapped[str | None] = mapped_column(String(60))
    registro_id: Mapped[int | None] = mapped_column(Integer)
    descripcion: Mapped[str] = mapped_column(Text)
    datos: Mapped[str | None] = mapped_column(Text)
    nombre_archivo: Mapped[str | None] = mapped_column(String(255))
    ruta: Mapped[str | None] = mapped_column(String(400))
    hash: Mapped[str | None] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80), default="sistema")
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ValidacionAjuste(Base):
    __tablename__ = "adjustment_validations"
    __table_args__ = (CheckConstraint("severidad IN ('BLOQUEANTE','ADVERTENCIA','INFORMATIVA')", name="ck_adj_val_sev"),
                      Index("ix_adj_val_entry", "entry_id", "version"))

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"))
    version: Mapped[int] = mapped_column(Integer)
    codigo: Mapped[str] = mapped_column(String(12))
    control: Mapped[str] = mapped_column(String(80))
    severidad: Mapped[str] = mapped_column(String(12))
    resultado: Mapped[str] = mapped_column(String(6))                   # OK | FALLA
    mensaje: Mapped[str] = mapped_column(Text)
    linea: Mapped[int | None] = mapped_column(Integer)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class LoteAjustes(Base):
    __tablename__ = "adjustment_batches"
    __table_args__ = (CheckConstraint(f"estado IN ({_l(ESTADOS_PROCESO)})", name="ck_adj_batch_estado"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    codigo: Mapped[str] = mapped_column(String(30))
    motor: Mapped[str] = mapped_column(String(30))
    agrupacion: Mapped[str] = mapped_column(String(30), default="INDIVIDUAL")
    parametros: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(22), default="PENDIENTE")
    total: Mapped[int] = mapped_column(Integer, default=0)
    procesadas: Mapped[int] = mapped_column(Integer, default=0)
    generadas: Mapped[int] = mapped_column(Integer, default=0)
    con_errores: Mapped[int] = mapped_column(Integer, default=0)
    duplicadas: Mapped[int] = mapped_column(Integer, default=0)
    con_bloqueos: Mapped[int] = mapped_column(Integer, default=0)
    errores: Mapped[str | None] = mapped_column(Text)                  # JSON: reporte de errores por elemento
    validacion_global: Mapped[str | None] = mapped_column(Text)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    cancelar: Mapped[bool] = mapped_column(Boolean, default=False)
    duracion_ms: Mapped[int | None] = mapped_column(Integer)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RevisionAjuste(Base):
    """Historial de estados, comentarios y cambios (no se elimina)."""
    __tablename__ = "adjustment_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    entidad: Mapped[str] = mapped_column(String(20))                    # ENTRY | REQUEST | BATCH
    entidad_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int | None] = mapped_column(Integer)
    de_estado: Mapped[str | None] = mapped_column(String(26))
    a_estado: Mapped[str | None] = mapped_column(String(26))
    comentario: Mapped[str | None] = mapped_column(Text)
    cambios: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    rol: Mapped[str | None] = mapped_column(String(20))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AprobacionAjuste(Base):
    __tablename__ = "adjustment_approvals"
    __table_args__ = (CheckConstraint("decision IN ('APROBADO','RECHAZADO','VALIDADO','OBSERVADO')", name="ck_adj_appr_dec"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    nivel: Mapped[str] = mapped_column(String(20))      # REVISION | APROBACION | ESPECIAL | PROFESIONAL | EXCEPCION_PERIODO
    decision: Mapped[str] = mapped_column(String(10))
    comentario: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    rol: Mapped[str | None] = mapped_column(String(20))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ReversionAjuste(Base):
    __tablename__ = "adjustment_reversals"
    __table_args__ = (CheckConstraint(f"tipo IN ({_l(TIPOS_REVERSION)})", name="ck_adj_rev_tipo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(20))
    original_entry_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_entries.id"))   # propuesta revertida
    asiento_original: Mapped[str | None] = mapped_column(String(120))                            # asiento del ERP
    reversal_entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"))
    importe: Mapped[Decimal] = mapped_column(Importe)
    fecha_programada: Mapped[date | None] = mapped_column(Date)
    motivo: Mapped[str] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class VersionAjuste(Base):
    """Instantánea inmutable de la propuesta al aprobarse (y de cada versión reemplazada)."""
    __tablename__ = "adjustment_versions"
    __table_args__ = (UniqueConstraint("entry_id", "version", "motivo", name="uq_adj_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    motivo: Mapped[str] = mapped_column(String(20))                    # APROBACION | REEMPLAZO
    contenido: Mapped[str] = mapped_column(Text)
    hash: Mapped[str] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Escenario(Base):
    __tablename__ = "simulation_scenarios"
    __table_args__ = (CheckConstraint(f"tipo IN ({_l(TIPOS_ESCENARIO)})", name="ck_sim_tipo"),
                      Index("ix_sim_empresa", "empresa_id", "ejercicio"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    nombre: Mapped[str] = mapped_column(String(160))
    tipo: Mapped[str] = mapped_column(String(14))
    ejercicio: Mapped[int] = mapped_column(Integer)
    desde: Mapped[int] = mapped_column(Integer, default=1)
    hasta: Mapped[int] = mapped_column(Integer, default=12)
    version: Mapped[int] = mapped_column(Integer, default=1)
    descripcion: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class EscenarioAsiento(Base):
    __tablename__ = "simulation_scenario_entries"
    __table_args__ = (UniqueConstraint("scenario_id", "entry_id", name="uq_sim_entry"),)   # un ajuste no se incorpora dos veces

    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("simulation_scenarios.id"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    usuario: Mapped[str] = mapped_column(String(80))


class ResultadoSimulacion(Base):
    __tablename__ = "simulation_results"
    __table_args__ = (Index("ix_sim_res", "scenario_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("simulation_scenarios.id"))
    version: Mapped[int] = mapped_column(Integer)
    huella: Mapped[str] = mapped_column(String(64))                     # datos + asientos incluidos (simulación incremental)
    asientos: Mapped[str] = mapped_column(Text)                         # JSON: id → versión incluidos
    resumen: Mapped[str] = mapped_column(Text)                          # JSON: totales, estados financieros, indicadores
    advertencias: Mapped[str | None] = mapped_column(Text)
    duracion_ms: Mapped[int] = mapped_column(Integer, default=0)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PlantillaExportacion(Base):
    __tablename__ = "adjustment_export_templates"
    __table_args__ = (CheckConstraint(f"formato IN ({_l(FORMATOS)})", name="ck_adj_exp_formato"),
                      CheckConstraint(f"sistema IN ({_l(SISTEMAS)})", name="ck_adj_exp_sistema"),
                      UniqueConstraint("empresa_id", "nombre", name="uq_adj_exp_nombre"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"))
    nombre: Mapped[str] = mapped_column(String(120))
    sistema: Mapped[str] = mapped_column(String(10))
    formato: Mapped[str] = mapped_column(String(14))
    columnas: Mapped[str] = mapped_column(Text)                         # JSON [{campo, encabezado, ancho, valor}]
    formato_fecha: Mapped[str] = mapped_column(String(20), default="%d/%m/%Y")
    separador_decimal: Mapped[str] = mapped_column(String(1), default=".")
    separador_campos: Mapped[str] = mapped_column(String(3), default=",")
    decimales: Mapped[int] = mapped_column(Integer, default=2)
    encabezados: Mapped[bool] = mapped_column(Boolean, default=True)
    codigo_empresa: Mapped[str | None] = mapped_column(String(20))
    subdiario: Mapped[str | None] = mapped_column(String(20))
    numeracion: Mapped[str] = mapped_column(String(40), default="{correlativo:05d}")
    formato_validado: Mapped[bool] = mapped_column(Boolean, default=False)   # validado con el formato real del ERP
    validado_por: Mapped[str | None] = mapped_column(String(80))
    nota_validacion: Mapped[str | None] = mapped_column(Text)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    usuario: Mapped[str] = mapped_column(String(80))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class LoteExportacion(Base):
    __tablename__ = "adjustment_export_batches"
    __table_args__ = (UniqueConstraint("empresa_id", "identificador", name="uq_adj_exp_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    identificador: Mapped[str] = mapped_column(String(40))
    template_id: Mapped[int] = mapped_column(ForeignKey("adjustment_export_templates.id"))
    formato: Mapped[str] = mapped_column(String(14))
    asientos: Mapped[str] = mapped_column(Text)                          # JSON [{id, version, numero}]
    cantidad: Mapped[int] = mapped_column(Integer, default=0)
    total_debe: Mapped[Decimal] = mapped_column(Importe, default=Decimal("0"))
    nombre_archivo: Mapped[str] = mapped_column(String(255))
    ruta: Mapped[str] = mapped_column(String(400))
    hash: Mapped[str] = mapped_column(String(64))
    reexportacion: Mapped[bool] = mapped_column(Boolean, default=False)
    autorizado_por: Mapped[str | None] = mapped_column(String(80))
    motivo: Mapped[str | None] = mapped_column(Text)
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ConfirmacionExterna(Base):
    __tablename__ = "external_posting_confirmations"
    __table_args__ = (CheckConstraint("resultado IN ('CONFORME','CON_DIFERENCIAS','RECHAZADA')", name="ck_adj_conf_res"),
                      Index("ix_adj_conf_entry", "entry_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("adjustment_entries.id"))
    export_batch_id: Mapped[int | None] = mapped_column(ForeignKey("adjustment_export_batches.id"))
    numero_asiento_erp: Mapped[str] = mapped_column(String(60))
    fecha_contabilizacion: Mapped[date] = mapped_column(Date)
    usuario_erp: Mapped[str | None] = mapped_column(String(80))
    importe_contabilizado: Mapped[Decimal] = mapped_column(Importe)
    lineas: Mapped[str | None] = mapped_column(Text)                      # JSON: líneas registradas en el ERP (si se importan)
    resultado: Mapped[str] = mapped_column(String(16))
    diferencias: Mapped[str | None] = mapped_column(Text)                 # JSON
    revisado: Mapped[bool] = mapped_column(Boolean, default=False)
    revisado_por: Mapped[str | None] = mapped_column(String(80))
    nombre_archivo: Mapped[str | None] = mapped_column(String(255))
    ruta: Mapped[str | None] = mapped_column(String(400))
    hash_documento: Mapped[str | None] = mapped_column(String(64))
    usuario: Mapped[str] = mapped_column(String(80))
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class EventoAjuste(Base):
    """Bitácora encadenada por hash; la migración impide UPDATE y DELETE."""
    __tablename__ = "adjustment_audit_logs"
    __table_args__ = (Index("ix_adj_log_empresa", "empresa_id", "id"),)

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
