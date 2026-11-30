"""Informe profesional de migración / comparación contable (23 secciones, 7 versiones, PDF versionado con hash) y exportación a
Excel de 18 hojas con filtros, encabezados fijos, formatos, fórmulas de totales, formato condicional, fuentes, fecha de corte y
versión de la comparación.

El informe no es un dictamen independiente de auditoría ni atribuye responsabilidades personales: los responsables que figuran son
los asignados para el seguimiento de cada incidencia."""
import hashlib
import io
import json
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.anexos.exportar import _documento, _estilos_pdf, _fmt, ruta_logo
from app.comparador.base import CERO, ErrorComparador, evento, exigir, js, lj
from app.comparador.motor import base_resultados
from app.models import (DiferenciaConfiguracion, Empresa, EvidenciaComparacion, FuenteComparacion, IncidenciaComparacion,
                        InformeComparacion, PlanAccionComparacion, ResultadoCuenta, ResultadoDocumento, ResultadoMovimiento, VersionFuente)

AVISO = ("Documento de apoyo elaborado con la información importada y reglas automatizadas. No constituye un dictamen de auditoría "
         "independiente ni garantiza la integridad de la migración; las causas sugeridas requieren confirmación profesional.")
TIPOS = {"GERENCIA_GENERAL": "Informe para la gerencia general", "GERENCIA_FINANCIERA": "Informe para la gerencia financiera",
         "CONTABILIDAD": "Informe para contabilidad", "AUDITORIA_INTERNA": "Informe para auditoría interna", "SISTEMAS": "Informe para el área de sistemas",
         "PROVEEDOR_ERP": "Informe para el proveedor del ERP", "COMITE_MIGRACION": "Informe para el comité de migración"}
DETALLE = {"GERENCIA_GENERAL": 10, "GERENCIA_FINANCIERA": 25, "CONTABILIDAD": 200, "AUDITORIA_INTERNA": 200, "SISTEMAS": 100, "PROVEEDOR_ERP": 100,
           "COMITE_MIGRACION": 50}
SECCIONES = ["portada", "resumen_ejecutivo", "antecedentes", "objetivo", "alcance", "sistemas", "fuentes", "metodologia", "limitaciones", "homologacion",
             "comparacion_balances", "saldos_iniciales", "movimientos", "anexos", "parametrizaciones", "origen_destino", "principales_diferencias",
             "impacto_financiero", "matriz_incidencias", "recomendaciones", "plan_accion", "conclusiones", "anexos_tecnicos"]


def _s(v):
    return str(v) if isinstance(v, Decimal) else v


def contenido(db, p, run, tipo: str) -> dict:
    emp = db.get(Empresa, p.empresa_id)
    rid = base_resultados(run)
    res = list(db.scalars(select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid)))
    ind = lj(run.indicadores)
    resumen = lj(run.resumen)
    extra = lj(run.resultados_extra)
    n = DETALLE[tipo]
    fuentes = []
    for f in db.scalars(select(FuenteComparacion).where(FuenteComparacion.project_id == p.id).order_by(FuenteComparacion.lado)):
        vid = lj(run.versiones).get(f"{f.lado}:{f.contenido}")
        v = db.get(VersionFuente, vid) if vid else None
        fuentes.append({"lado": f.lado, "contenido": f.contenido, "origen": f.origen, "sistema": f.sistema, "nombre": f.nombre,
                        "archivo": v.nombre_archivo if v else None, "version": v.version if v else None, "hash": (v.hash[:16] if v else None),
                        "registros": v.registros if v else None, "avisos": lj(v.normalizacion).get("avisos", []) if v else []})
    difs = sorted([r for r in res if r.clasificacion not in ("SIN_DIFERENCIA",)], key=lambda r: -abs(r.dif_sf))
    incs = list(db.scalars(select(IncidenciaComparacion).where(IncidenciaComparacion.project_id == p.id).order_by(IncidenciaComparacion.id)))
    planes = list(db.scalars(select(PlanAccionComparacion).where(PlanAccionComparacion.finding_id.in_([i.id for i in incs] or [0]))))
    cfg = list(db.scalars(select(DiferenciaConfiguracion).where(DiferenciaConfiguracion.run_id == rid)))
    bruta = sum((abs(r.dif_sf) for r in res), CERO)
    neta = sum((r.dif_sf for r in res), CERO)
    sin_eq = [r.categoria for r in res if r.estado == "SIN_EQUIVALENCIA"]
    criticos = [i for i in incs if i.riesgo in ("CRITICO", "ALTO") and i.estado not in ("CERRADO", "VERIFICADO")]
    c = {
        "portada": {"titulo": TIPOS[tipo], "empresa": emp.razon_social, "ruc": emp.ruc, "comparacion": f"{p.codigo} · {p.nombre}", "tipo": p.tipo,
                    "fecha_corte": p.fecha_corte, "ejecucion": run.numero, "fecha_emision": datetime.now().strftime("%d/%m/%Y %H:%M")},
        "resumen_ejecutivo": {"cuentas_comparadas": ind.get("cuentas_comparadas"), "cuentas_con_diferencias": ind.get("cuentas_con_diferencias"),
                              "cuentas_sin_equivalencia": ind.get("cuentas_sin_equivalencia"), "diferencia_bruta": _s(bruta), "diferencia_neta": _s(neta),
                              "incidencias_abiertas": sum(1 for i in incs if i.estado not in ("CERRADO",)), "incidencias_criticas_o_altas": len(criticos),
                              "cobertura_homologacion": (ind.get("cobertura_homologacion") or {}).get("valor"),
                              "coincidencia_monetaria": (ind.get("coincidencia_monetaria") or {}).get("valor"),
                              "advertencia": "Una diferencia neta de cero no garantiza la integridad: se informan las diferencias individuales."},
        "antecedentes": f"Comparación {p.tipo.replace('_', ' ').lower()} entre {p.sistema_a or 'fuente A'} y {p.sistema_b or 'fuente B'}"
                        + (f" vinculada a la migración #{p.migration_id}" if p.migration_id else "") + ".",
        "objetivo": "Identificar, cuantificar, explicar y documentar las diferencias entre las fuentes contables, distinguiendo errores de "
                    "migración o contabilización de diferencias temporales, de homologación, parametrización, presentación o alcance.",
        "alcance": {"ejercicio": p.ejercicio, "periodo": p.periodo, "moneda": p.moneda, "nivel_cuenta": p.nivel_cuenta or "detalle", "filtros": lj(p.filtros),
                    "alcance_fuentes": resumen.get("alcance")},
        "sistemas": {"origen": p.sistema_a, "destino": p.sistema_b,
                     "nota": "No se afirma integración nativa con estos ERP: se usan los archivos exportados y sus plantillas de importación validadas."},
        "fuentes": fuentes,
        "metodologia": ["Normalización de cada fuente (códigos con ceros a la izquierda, saldos firmados, separación del saldo inicial incluido en "
                        "debe/haber, exclusión de cuentas título).", "Homologación por reglas aprobadas y versionadas; cada cuenta pertenece a una sola "
                        "categoría para no duplicar importes.", "Saldo final = saldo inicial + debe − haber; diferencia = B − A por categoría.",
                        f"Tolerancia monetaria {lj(run.configuracion).get('tolerancia_monto')} y porcentual {lj(run.configuracion).get('tolerancia_pct')} %; "
                        "las diferencias dentro de tolerancia se mantienen visibles.", "Clasificación sugerida de causas por patrones verificables; las causas "
                        "confirmadas las registra un usuario con justificación."],
        "limitaciones": sorted({a for f in fuentes for a in f["avisos"]}) + [
            "Cuando solo se importaron balances resumidos no es posible identificar el asiento de origen de una diferencia.",
            "Las plantillas de importación por ERP son configurables y deben validarse con los archivos reales de cada sistema."],
        "homologacion": {"version": run.mapping_version, "reglas_aplicadas": extra.get("reglas_aplicadas"), "identidad_codigos": extra.get("identidad_codigos"),
                         "cuentas_sin_equivalencia": sin_eq[:n]},
        "comparacion_balances": {"por_clasificacion": resumen.get("por_clasificacion"), "por_elemento": resumen.get("por_elemento"),
                                 "ocho_columnas": resumen.get("ocho_columnas"), "validaciones": lj(run.validaciones, [])},
        "saldos_iniciales": {"diferencia_bruta": _s(sum((abs(r.dif_si) for r in res), CERO)),
                             "cuentas": [{"cuenta": r.categoria, "a": _s(r.si_a), "b": _s(r.si_b), "diferencia": _s(r.dif_si)} for r in res if r.dif_si][:n],
                             "notas": extra.get("notas")},
        "movimientos": extra.get("movimientos") or "No se compararon movimientos (solo balances).",
        "anexos": extra.get("anexos") or extra.get("servicios") or extra.get("centros") or "No incluido en esta comparación.",
        "parametrizaciones": [{"componente": d.componente, "clave": d.clave, "atributo": d.atributo, "anterior": d.valor_a, "actual": d.valor_b,
                               "documentado": d.documentado, "impacto": d.impacto} for d in cfg[:n]] or "No incluido en esta comparación.",
        "origen_destino": _od(extra.get("origen_destino")),
        "principales_diferencias": [{"cuenta": r.categoria, "descripcion": r.descripcion, "a": _s(r.sf_a), "b": _s(r.sf_b), "diferencia": _s(r.dif_sf),
                                     "clasificacion": r.clasificacion, "causa_sugerida": r.causa_sugerida, "causa_confirmada": r.causa_confirmada}
                                    for r in difs[:n]],
        "impacto_financiero": {"por_elemento": resumen.get("por_elemento"), "nota": "Impacto potencial: depende de la confirmación de cada diferencia."},
        "matriz_incidencias": [{"codigo": i.codigo, "riesgo": i.riesgo, "categoria": i.categoria, "titulo": i.titulo, "diferencia": _s(i.diferencia),
                                "estado": i.estado, "responsable_seguimiento": i.responsable} for i in incs[:n]],
        "recomendaciones": sorted({i.recomendacion for i in incs if i.recomendacion}),
        "plan_accion": [{"descripcion": x.descripcion, "responsable": x.responsable, "fecha": x.fecha_compromiso, "estado": x.estado} for x in planes],
        "conclusiones": _conclusion(bruta, neta, len(sin_eq), len(criticos), resumen),
        "anexos_tecnicos": {"indicadores": ind, "configuracion": lj(run.configuracion), "versiones": lj(run.versiones)},
    }
    return json.loads(json.dumps(c, default=str))


def _od(od):
    if not od:
        return "No incluido en esta comparación."
    return {"comparacion_destinos": od.get("comparacion_destinos"), "diferencia_parametrizacion": od.get("diferencia_parametrizacion"),
            "alertas": {k: v.get("alertas") for k, v in (od.get("fuentes") or {}).items()}, "nota": od.get("nota")}


def _conclusion(bruta, neta, sin_eq, criticos, resumen):
    partes = [f"Diferencia bruta {bruta:,.2f} y neta {neta:,.2f}."]
    if bruta and not neta:
        partes.append("Las diferencias individuales se compensan en el neto: no se concluye que la migración sea correcta.")
    if sin_eq:
        partes.append(f"{sin_eq} cuentas sin equivalencia aprobada impiden concluir sobre su saldo.")
    if criticos:
        partes.append(f"{criticos} incidencias de riesgo alto o crítico pendientes.")
    if not bruta and not sin_eq:
        partes.append("No se observaron diferencias en las categorías comparadas; la conclusión se limita a las fuentes y al alcance evaluados.")
    partes.append("Conclusión preliminar, sujeta a la revisión profesional de las incidencias; no constituye una opinión de auditoría.")
    return " ".join(partes)


def generar(db, empresa_id, usuario, p, run, tipo) -> InformeComparacion:
    r = exigir(db, empresa_id, usuario, "exportar")
    if tipo not in TIPOS:
        raise ErrorComparador("Tipo de informe no válido.")
    c = contenido(db, p, run, tipo)
    texto = js(c)
    n = (db.scalar(select(func.max(InformeComparacion.version)).where(InformeComparacion.project_id == p.id, InformeComparacion.tipo == tipo)) or 0) + 1
    inf = InformeComparacion(empresa_id=empresa_id, project_id=p.id, run_id=run.id, tipo=tipo, version=n, contenido=texto,
                             hash=hashlib.sha256(texto.encode()).hexdigest(), usuario=usuario)
    db.add(inf)
    db.flush()
    evento(db, empresa_id, usuario, "INFORME", "informe", inf.id, {"tipo": tipo, "version": n, "hash": inf.hash}, r)
    return inf


def pdf(inf: InformeComparacion, empresa_id) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, PageBreak, Paragraph, Spacer, Table, TableStyle
    c = json.loads(inf.contenido)
    st = _estilos_pdf()
    ancho = landscape(A4)[0] - 20 * mm
    estilo = TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D2E0")),
                         ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F2742")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                         ("VALIGN", (0, 0), (-1, -1), "TOP")])
    P = lambda t, s="texto": Paragraph(_fmt(t, None), st[s])  # noqa: E731
    h = []
    logo = ruta_logo(empresa_id)
    if logo:
        h.append(Image(str(logo), width=30 * mm, height=12 * mm, kind="proportional"))
    pt = c["portada"]
    h += [Spacer(1, 30 * mm), Paragraph(_fmt(pt["titulo"], None), st["titulo"]), P(f"{pt['empresa']} · RUC {pt['ruc']}"), P(pt["comparacion"]),
          P(f"Fecha de corte: {pt['fecha_corte'] or '—'} · ejecución #{pt['ejecucion']} · versión {inf.version} · emitido {pt['fecha_emision']}"),
          P(f"Huella del informe: {inf.hash}", "nota"), Spacer(1, 10 * mm), P(AVISO, "nota"), PageBreak()]

    def tabla(cab, filas, anchos=None):
        t = Table([cab] + [[P(x, "celda") for x in f] for f in filas] if filas else [cab, ["—"] * len(cab)], colWidths=anchos, repeatRows=1)
        t.setStyle(estilo)
        h.append(t)

    def seccion(num, titulo, val):
        h.append(Paragraph(_fmt(f"{num}. {titulo}", None), st["h2"]))
        if isinstance(val, dict):
            for k, x in val.items():
                h.append(P(f"{k.replace('_', ' ')}: {json.dumps(x, ensure_ascii=False, default=str) if isinstance(x, (dict, list)) else x}"))
        elif isinstance(val, list):
            for x in val[:200]:
                h.append(P(f"• {json.dumps(x, ensure_ascii=False, default=str) if isinstance(x, dict) else x}"))
        else:
            h.append(P(val))
    nombres = ["Portada", "Resumen ejecutivo", "Antecedentes", "Objetivo", "Alcance", "Sistemas evaluados", "Fuentes de información", "Metodología",
               "Limitaciones", "Homologación del plan de cuentas", "Comparación de balances", "Comparación de saldos iniciales", "Comparación de movimientos",
               "Comparación de anexos", "Evaluación de parametrizaciones", "Evaluación de origen y destino", "Principales diferencias",
               "Impacto financiero potencial", "Matriz de incidencias", "Recomendaciones", "Plan de acción", "Conclusiones", "Anexos"]
    for i, (k, nombre) in enumerate(zip(SECCIONES, nombres), 1):
        if k == "portada":
            continue
        if k == "fuentes":
            h.append(Paragraph(_fmt(f"{i}. {nombre}", None), st["h2"]))
            tabla(["Lado", "Contenido", "Origen", "Sistema", "Archivo", "Versión", "Huella", "Registros"],
                  [[x["lado"], x["contenido"], x["origen"], x["sistema"] or "", x["archivo"] or "(sistema)", x["version"], x["hash"], x["registros"]] for x in c[k]])
        elif k == "principales_diferencias":
            h.append(Paragraph(_fmt(f"{i}. {nombre}", None), st["h2"]))
            tabla(["Cuenta", "Descripción", "A", "B", "Diferencia", "Clasificación (sugerida)", "Causa sugerida"],
                  [[x["cuenta"], x["descripcion"] or "", _fmt(x["a"], "importe"), _fmt(x["b"], "importe"), _fmt(x["diferencia"], "importe"), x["clasificacion"],
                    x["causa_confirmada"] or x["causa_sugerida"] or ""] for x in c[k]],
                  [35 * mm, 45 * mm, 25 * mm, 25 * mm, 25 * mm, 40 * mm, ancho - 195 * mm])
        elif k == "matriz_incidencias":
            h.append(Paragraph(_fmt(f"{i}. {nombre}", None), st["h2"]))
            tabla(["Código", "Riesgo", "Categoría", "Título", "Diferencia", "Estado", "Responsable de seguimiento"],
                  [[x["codigo"], x["riesgo"], x["categoria"], x["titulo"], _fmt(x["diferencia"], "importe"), x["estado"], x["responsable_seguimiento"] or ""] for x in c[k]],
                  [25 * mm, 18 * mm, 40 * mm, ancho - 168 * mm, 25 * mm, 30 * mm, 30 * mm])
        else:
            seccion(i, nombre, c[k])
    return _documento(h, pt["titulo"], f"{pt['empresa']} · {pt['titulo']} · v{inf.version} · {AVISO[:60]}…", True)


# ------------------------------------------------------------------ exportación a Excel (18 hojas)
HOJAS = ["Resumen ejecutivo", "Balance de origen", "Balance de destino", "Balance homologado", "Saldos iniciales", "Movimientos", "Saldos finales",
         "Diferencias por cuenta", "Diferencias por documento", "Cuentas sin equivalencia", "Homologación contable", "Origen y destino", "Centros de costo",
         "Análisis horizontal", "Análisis vertical", "Matriz de incidencias", "Plan de acción", "Evidencias"]


def excel(db, empresa_id, usuario, p, run) -> bytes:
    exigir(db, empresa_id, usuario, "exportar")
    from openpyxl import Workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    rid = base_resultados(run)
    res = list(db.scalars(select(ResultadoCuenta).where(ResultadoCuenta.run_id == rid).order_by(ResultadoCuenta.elemento, ResultadoCuenta.categoria)))
    extra, resumen, ind = lj(run.resultados_extra), lj(run.resumen), lj(run.indicadores)
    vers = {k: db.get(VersionFuente, v) for k, v in lj(run.versiones).items()}
    wb = Workbook()
    wb.remove(wb.active)
    cab_fill, cab_font = PatternFill("solid", fgColor="0F2742"), Font(bold=True, color="FFFFFF")
    roja = PatternFill("solid", fgColor="FDE2E1")
    fuente_txt = "; ".join(f"{k}: {v.nombre_archivo or 'sistema'} v{v.version} ({v.hash[:10]})" for k, v in vers.items() if v)
    numfmt, pctfmt = "#,##0.00;[Red]-#,##0.00", "0.00\\ %"

    def hoja(nombre, cab, filas, monetarias=(), porcentaje=(), totales=True, dif_col=None):
        ws = wb.create_sheet(nombre[:31])
        ws.append([f"{nombre} — {p.codigo} · {p.nombre}"])
        ws["A1"].font = Font(bold=True, size=12, color="0F2742")
        ws.append([f"Fecha de corte: {p.fecha_corte or '—'} · ejecución #{run.numero} · fuentes: {fuente_txt}"])
        ws.append([AVISO])
        ws.append(cab)
        for c_ in ws[4]:
            c_.fill, c_.font, c_.alignment = cab_fill, cab_font, Alignment(wrap_text=True, vertical="top")
        for f in filas:
            ws.append([float(x) if isinstance(x, Decimal) else x for x in f])
        ult = ws.max_row
        if totales and filas and monetarias:
            ws.append(["TOTAL"] + [None] * (len(cab) - 1))
            for i in monetarias:
                col = get_column_letter(i + 1)
                ws.cell(ult + 1, i + 1, f"=SUBTOTAL(9,{col}5:{col}{ult})").font = Font(bold=True)
        for i in monetarias:
            for row in ws.iter_rows(min_row=5, min_col=i + 1, max_col=i + 1):
                for c_ in row:
                    c_.number_format = numfmt
        for i in porcentaje:
            for row in ws.iter_rows(min_row=5, min_col=i + 1, max_col=i + 1):
                for c_ in row:
                    c_.number_format = pctfmt
        if dif_col is not None and filas:
            col = get_column_letter(dif_col + 1)
            ws.conditional_formatting.add(f"{col}5:{col}{ult}", CellIsRule(operator="notEqual", formula=["0"], fill=roja))
        ws.freeze_panes = "B5"
        ws.auto_filter.ref = f"A4:{get_column_letter(len(cab))}{max(ult, 4)}"
        for i in range(1, len(cab) + 1):
            ws.column_dimensions[get_column_letter(i)].width = 16 if i > 2 else 22
        return ws

    # 1 · resumen
    ws = hoja("Resumen ejecutivo", ["Indicador", "Valor", "Fórmula / nota"], [
        [k.replace("_", " "), (v.get("valor") if isinstance(v, dict) else v) if not isinstance(v, (list,)) else str(v),
         v.get("formula") if isinstance(v, dict) else ""] for k, v in ind.items() if not isinstance(v, dict) or "valor" in v] +
        [["clasificación: " + k, n, ""] for k, n in (resumen.get("por_clasificacion") or {}).items()], totales=False)
    ws.append([])
    ws.append(["Las diferencias se muestran brutas por cuenta; el neto no compensa diferencias de cuentas distintas."])
    # 2–3 · balances fuente
    from app.comparador import fuentes as fu
    for nombre, lado in (("Balance de origen", "A"), ("Balance de destino", "B")):
        v = next((x for k, x in vers.items() if k.startswith(f"{lado}:") and k.endswith("BALANCE")), None)
        filas = [[x.cuenta, x.descripcion, x.si, x.debe, x.haber, x.sf, "Sí" if x.es_agregado else "", x.fila] for x in (fu.saldos_version(db, v) if v else [])]
        hoja(nombre, ["Cuenta", "Descripción", "Saldo inicial", "Debe", "Haber", "Saldo final", "Cuenta título (excluida)", "Fila del archivo"], filas, (2, 3, 4, 5))
    cab = ["Cuenta homologada", "Cuentas A", "Cuentas B", "Descripción", "SI A", "SI B", "Dif. SI", "Debe A", "Debe B", "Dif. debe", "Haber A", "Haber B",
           "Dif. haber", "SF A", "SF B", "Dif. SF", "Var. %", "Estado", "Clasificación (sugerida)", "Causa sugerida", "Causa confirmada", "Regla"]
    fila = lambda r: [r.categoria, r.cuentas_a, r.cuentas_b, r.descripcion, r.si_a, r.si_b, r.dif_si, r.debe_a, r.debe_b, r.dif_debe, r.haber_a, r.haber_b,
                      r.dif_haber, r.sf_a, r.sf_b, r.dif_sf, (r.var_pct / 100) if r.var_pct is not None else "N/A", r.estado, r.clasificacion, r.causa_sugerida,
                      r.causa_confirmada, r.regla]
    mon = (4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)
    hoja("Balance homologado", cab, [fila(r) for r in res], mon, (16,), dif_col=15)
    hoja("Saldos iniciales", ["Cuenta homologada", "SI A", "SI B", "Diferencia", "Clasificación"], [[r.categoria, r.si_a, r.si_b, r.dif_si, r.clasificacion] for r in res],
         (1, 2, 3), dif_col=3)
    movs = list(db.scalars(select(ResultadoMovimiento).where(ResultadoMovimiento.run_id == rid).limit(50000)))
    hoja("Movimientos", ["Tipo", "Criterio", "Confianza", "Cuenta homologada", "Documento", "Tercero", "Importe A", "Importe B", "Diferencia", "Periodo A",
                         "Periodo B", "Clasificación"],
         [[m.tipo, m.criterio, m.confianza, m.categoria, m.documento, m.tercero, m.importe_a, m.importe_b, m.diferencia, m.periodo_a, m.periodo_b,
           m.clasificacion] for m in movs], (6, 7, 8), dif_col=8)
    hoja("Saldos finales", ["Cuenta homologada", "SF A", "SF B", "Diferencia", "Var. %", "Clasificación"],
         [[r.categoria, r.sf_a, r.sf_b, r.dif_sf, (r.var_pct / 100) if r.var_pct is not None else "N/A", r.clasificacion] for r in res], (1, 2, 3), (4,), dif_col=3)
    hoja("Diferencias por cuenta", cab, [fila(r) for r in res if r.clasificacion != "SIN_DIFERENCIA"], mon, (16,), dif_col=15)
    docs = list(db.scalars(select(ResultadoDocumento).where(ResultadoDocumento.run_id == rid).limit(50000)))
    hoja("Diferencias por documento", ["Ámbito", "Categoría", "Tercero", "Documento", "Importe A", "Importe B", "Diferencia", "Estado"],
         [[d.ambito, d.categoria, d.tercero, d.documento, d.importe_a, d.importe_b, d.diferencia, d.estado] for d in docs if d.estado != "COINCIDE"], (4, 5, 6), dif_col=6)
    hoja("Cuentas sin equivalencia", ["Cuenta", "Lado", "Descripción", "Saldo"],
         [[r.categoria, "A" if r.cuentas_a else "B", r.descripcion, r.sf_a or r.sf_b] for r in res if r.estado == "SIN_EQUIVALENCIA"], (3,))
    from app.comparador import homologacion as hm
    reglas = hm.reglas_vigentes(db, p.mapping_set_id, run.mapping_version, None)
    hoja("Homologación contable", ["Regla", "Cuentas origen", "Cuentas destino", "Tipo", "Distribución", "Porcentajes", "Vigencia", "Justificación"],
         [[f"#{x['id']}", ", ".join(x["a"]), ", ".join(x["b"]), x["tipo"], x["distribucion"], json.dumps(x.get("porcentajes")) if x.get("porcentajes") else "",
           f"{x.get('vigente_desde') or ''} – {x.get('vigente_hasta') or ''}", x.get("justificacion")] for x in reglas], totales=False)
    od = extra.get("origen_destino") or {}
    hoja("Origen y destino", ["Destino", "Fuente A", "Fuente B", "Diferencia"],
         [[x["destino"], Decimal(str(x["a"])), Decimal(str(x["b"])), Decimal(str(x["diferencia"]))] for x in od.get("comparacion_destinos") or []], (1, 2, 3), dif_col=3)
    hoja("Centros de costo", ["Centro de costo", "Grupo", "Importe A", "Importe B", "Diferencia", "Estado"],
         [[d.documento, d.categoria, d.importe_a, d.importe_b, d.diferencia, d.estado] for d in docs if d.ambito == "CENTROS"], (2, 3, 4), dif_col=4)
    hoja("Análisis horizontal", ["Cuenta", "Descripción", "Base", "Comparado", "Variación", "Variación %", "Clasificación", "Tendencia"],
         [[x["cuenta"], x["descripcion"], Decimal(str(x["base"])), Decimal(str(x["comparado"])), Decimal(str(x["variacion"])),
           (float(x["variacion_pct"]) / 100) if x["variacion_pct"] is not None else "N/A", x["clasificacion"], x["tendencia"]] for x in extra.get("horizontal") or []],
         (2, 3, 4), (5,))
    hoja("Análisis vertical", ["Rubro", "Base", "Importe A", "Importe B", "Participación A", "Participación B", "Cambio (p.p.)", "Nota"],
         [[x["rubro"], x["base"], Decimal(str(x["importe_a"])), Decimal(str(x["importe_b"])),
           float(x["participacion_a"]) / 100 if x["participacion_a"] is not None else "N/A", float(x["participacion_b"]) / 100 if x["participacion_b"] is not None else "N/A",
           x["cambio_pp"], x["nota"]] for x in (extra.get("vertical") or {}).get("filas", [])], (2, 3), (4, 5), totales=False)
    incs = list(db.scalars(select(IncidenciaComparacion).where(IncidenciaComparacion.project_id == p.id).order_by(IncidenciaComparacion.id)))
    hoja("Matriz de incidencias", ["Código", "Ámbito", "Cuenta", "Tercero", "Documento", "Importe A", "Importe B", "Diferencia", "Categoría", "Riesgo",
                                   "Causa sugerida", "Causa confirmada", "Responsable de seguimiento", "Fecha límite", "Estado", "Vigente"],
         [[i.codigo, i.ambito, i.cuenta, i.tercero, i.documento, i.importe_a, i.importe_b, i.diferencia, i.categoria, i.riesgo, i.causa_sugerida,
           i.causa_confirmada, i.responsable, i.fecha_limite, i.estado, "Sí" if i.vigente else "No"] for i in incs], (5, 6, 7), dif_col=7)
    planes = list(db.scalars(select(PlanAccionComparacion).where(PlanAccionComparacion.finding_id.in_([i.id for i in incs] or [0]))))
    hoja("Plan de acción", ["Incidencia", "Acción", "Tipo", "Responsable", "Fecha compromiso", "Estado", "Referencia"],
         [[x.finding_id, x.descripcion, x.tipo, x.responsable, x.fecha_compromiso, x.estado, x.referencia] for x in planes], totales=False)
    evs = list(db.scalars(select(EvidenciaComparacion).where(EvidenciaComparacion.finding_id.in_([i.id for i in incs] or [0])).limit(20000)))
    hoja("Evidencias", ["Incidencia", "Origen", "Tipo", "Descripción", "Archivo", "Hash"],
         [[x.finding_id, x.origen, x.tipo, x.descripcion, x.nombre_archivo, x.hash] for x in evs], totales=False)
    b = io.BytesIO()
    wb.save(b)
    evento(db, empresa_id, usuario, "EXPORTAR_EXCEL", "ejecucion", run.id, {"hojas": len(wb.sheetnames)})
    return b.getvalue()

