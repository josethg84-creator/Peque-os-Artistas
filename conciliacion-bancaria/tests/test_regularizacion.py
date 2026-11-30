"""Pruebas de la fase 8: generador inteligente de asientos de regularización (datos sintéticos).

El libro, el plan, los centros de costo, los tipos de cambio y los registros auxiliares se importan por los flujos reales de las
fases 2 y 5; la conciliación bancaria y la auditoría usan los flujos de las fases 6 y 7. Se verifican los 34 escenarios
obligatorios, la separación de funciones y que los registros originales no cambian."""
import hashlib
import io
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from tests.test_analisis import importar_bytes
from tests.test_conciliaciones import (CONTADOR, GERENTE, PROV, SUPERVISOR, aux, asiento, base, conciliar, diario, difs, estado_banco,  # noqa: F401
                                       gasto, provision, q, roles, una, LIBRO_OK, MOVS_OK)
from tests.test_auditoria import AUDITOR, correr, de, enc, estado, hz

D = Decimal
PLANILLAS = "pedro.planillas"
C1, C2 = "20555555551", "20555555552"
PLAN = [("10", "EFECTIVO", "N"), ("104101", "BCP MN", "S"), ("104102", "BCP USD", "S"), ("12", "CXC", "N"), ("1212", "FACTURAS POR COBRAR", "S"),
        ("1221", "ANTICIPOS DE CLIENTES", "S"), ("1411", "PRESTAMOS AL PERSONAL", "S"), ("1821", "SEGUROS PAGADOS POR ANTICIPADO", "S"),
        ("1911", "ESTIMACION COBRANZA DUDOSA", "S"), ("2111", "PRODUCTOS TERMINADOS", "S"), ("2311", "SERVICIOS EN PROCESO", "S"),
        ("3341", "VEHICULOS", "S"), ("3913", "DEPRECIACION ACUMULADA", "S"), ("40111", "IGV", "S"), ("4031", "ESSALUD", "S"), ("4032", "ONP", "S"),
        ("407", "AFP", "S"), ("4111", "SUELDOS POR PAGAR", "S"), ("4212", "FACTURAS POR PAGAR", "S"), ("4221", "ANTICIPOS A PROVEEDORES", "S"),
        ("4511", "PRESTAMOS CORTO PLAZO", "S"), ("4512", "PRESTAMOS LARGO PLAZO", "S"), ("4699", "OTRAS CUENTAS POR PAGAR", "S"),
        ("5011", "CAPITAL", "S"), ("5911", "RESULTADOS ACUMULADOS", "S"), ("62", "GASTOS DE PERSONAL", "N"), ("6211", "SUELDOS", "S"),
        ("6271", "ESSALUD", "S"), ("63", "SERVICIOS", "N"), ("6311", "TRANSPORTE", "S"), ("6361", "ENERGIA", "S"), ("6391", "GASTOS BANCARIOS", "S"),
        ("6413", "ITF", "S"), ("6511", "SEGUROS", "S"), ("6599", "OTROS GASTOS", "S"), ("6731", "INTERESES PRESTAMOS", "S"),
        ("6761", "PERDIDA POR DIFERENCIA DE CAMBIO", "S"), ("6814", "DEPRECIACION VEHICULOS", "S"), ("6841", "ESTIMACION CXC", "S"),
        ("6921", "COSTO DE SERVICIOS", "S"), ("7011", "VENTAS", "S"), ("7121", "VARIACION PRODUCCION", "S"), ("7721", "INTERESES GANADOS", "S"),
        ("7761", "GANANCIA POR DIFERENCIA DE CAMBIO", "S"), ("791", "CARGAS IMPUTABLES", "S"), ("9211", "COSTO DE PRODUCCION", "S"),
        ("9411", "GASTOS ADMINISTRATIVOS", "S")]

LIBRO = (
    # 1 · gasto que corresponde a un seguro pagado por anticipado · 2 · gasto en otra cuenta de gasto (con destino)
    asiento("11", "R1", "05/01/2026", [("6599", "", {"debe": "1200", "glosa": "POLIZA SEGURO 2026", "cc": "ADM"}),
                                        ("4212", PROV["P1"], {"td": "01", "serie": "F100", "num": "10", "haber": "1200", "glosa": "FACTURA F100-10"})])
    + asiento("11", "R2", "06/01/2026", [("6361", "", {"debe": "500", "glosa": "FLETE LOCAL", "cc": "ADM"}),
                                          ("9411", "", {"debe": "500", "glosa": "DESTINO", "cc": "ADM"}), ("791", "", {"haber": "500", "glosa": "CARGAS"}),
                                          ("4212", PROV["P2"], {"td": "01", "serie": "F200", "num": "20", "haber": "500", "glosa": "FACTURA F200-20"})])
    # 3 · factura duplicada · 4 · servicio estimado en exceso
    + provision("D1", "08/01/2026", PROV["P3"], "F300", "30", "1000", "180", gasto="6311", cc="ADM")
    + provision("D2", "09/01/2026", PROV["P3"], "F300", "30", "1000", "180", gasto="6311", cc="ADM")
    + asiento("11", "X1", "10/01/2026", [("6311", "", {"debe": "2000", "glosa": "SERVICIO ESTIMADO", "cc": "ADM"}),
                                          ("4699", "", {"haber": "2000", "glosa": "SERVICIO ESTIMADO"})])
    # 8 · 9 · partidas en dólares (y un anticipo, no monetario)
    + asiento("21", "U1", "15/01/2026", [("104102", "", {"debe": "3600", "mon": "USD", "tc": "3.60", "dme": "1000", "glosa": "ANTICIPO CLIENTE USD"}),
                                          ("1221", C1, {"haber": "3600", "mon": "USD", "tc": "3.60", "hme": "1000", "glosa": "ANTICIPO CLIENTE USD"})])
    + asiento("11", "U2", "16/01/2026", [("6311", "", {"debe": "1800", "glosa": "FLETE INTERNACIONAL", "cc": "ADM", "mon": "USD", "tc": "3.60", "dme": "500"}),
                                          ("4212", PROV["P4"], {"td": "01", "serie": "F400", "num": "40", "haber": "1800", "mon": "USD", "tc": "3.60",
                                                                "hme": "500", "glosa": "FACTURA USD"})])
    # 11 · depreciación duplicada del AF-2
    + asiento("61", "DP1", "31/01/2026", [("6814", "", {"debe": "1000", "glosa": "DEPRECIACION AF-2", "cc": "OPE", "maq": "AF-2"}),
                                           ("3913", "", {"haber": "1000", "glosa": "DEPRECIACION AF-2", "maq": "AF-2"})])
    + asiento("61", "DP2", "31/01/2026", [("6814", "", {"debe": "1000", "glosa": "DEPRECIACION AF-2", "cc": "OPE", "maq": "AF-2"}),
                                           ("3913", "", {"haber": "1000", "glosa": "DEPRECIACION AF-2", "maq": "AF-2"})])
    # 12 · cuenta por cobrar a evaluar · 13 · servicio en proceso culminado
    + asiento("05", "V1", "20/01/2026", [("1212", C2, {"td": "01", "serie": "F001", "num": "1", "debe": "5000", "glosa": "VENTA", "rs": "CLIENTE DOS"}),
                                          ("7011", C2, {"haber": "5000", "glosa": "VENTA"})])
    + asiento("71", "SP1", "31/01/2026", [("2311", "", {"debe": "5000", "glosa": "COSTOS P-100", "proyecto": "P-100"}),
                                           ("7121", "", {"haber": "5000", "glosa": "VARIACION P-100"})])
    # 14 · gasto sin destino · 15 · destino registrado dos veces
    + gasto("G5", "22/01/2026", "6361", "800")
    + gasto("G6", "23/01/2026", "6311", "500", [("9411", "1000")])
    # 19 · planilla · 20 · préstamo
    + asiento("35", "PL1", "31/01/2026", [("6211", "", {"debe": "5000", "glosa": "REMUNERACIONES", "cc": "ADM"}),
                                           ("6271", "", {"debe": "450", "glosa": "ESSALUD", "cc": "ADM"}), ("4111", "", {"haber": "4500", "glosa": "NETO"}),
                                           ("407", "", {"haber": "500", "glosa": "AFP"}), ("4031", "", {"haber": "450", "glosa": "ESSALUD"})])
    + asiento("21", "PR1", "02/01/2026", [("104101", "", {"debe": "60000", "glosa": "DESEMBOLSO PR-77"}), ("4511", "20100047218", {"haber": "60000",
                                                                                                                                    "glosa": "PRESTAMO PR-77"})])
    + asiento("21", "PR2", "31/01/2026", [("4511", "20100047218", {"debe": "2500", "glosa": "CUOTA 1 PR-77"}), ("6731", "", {"debe": "600", "glosa": "INTERES"}),
                                           ("104101", "", {"haber": "3100", "glosa": "PAGO CUOTA 1"})])
)
ACTIVOS = ("codigo;cuenta;descripcion;categoria;fecha_adquisicion;fecha_uso;costo_inicial;vida_util_meses;valor_residual;cuenta_depreciacion;"
           "depreciacion_acumulada_inicial;tasa_tributaria;centro_costo\n"
           "AF-1;3341;CAMION VOLVO;VEHICULOS;01/01/2024;01/01/2024;120000;120;0;3913;24000;20;OPE\n"
           "AF-2;3341;CAMION ISUZU;VEHICULOS;01/01/2025;01/01/2025;60000;60;0;3913;12000;20;OPE\n").encode()
SEGUROS = ("codigo;cuenta;tipo;concepto;proveedor;ruc;importe;fecha_documento;fecha_inicio;fecha_fin\n"
           f"POL-1;1821;SEGURO;POLIZA VEHICULAR 2026;ASEGURADORA;{PROV['P1']};12000;01/01/2026;01/01/2026;31/12/2026\n").encode()
SERVICIOS = ("proyecto;cuenta;cliente;contrato;centro_costo;fecha_inicio;fecha_estimada;fecha_real;estado_operativo;estado_facturacion\n"
             "P-100;2311;MINERA ANDINA;CT-55;OPE;01/11/2025;15/01/2026;20/01/2026;CULMINADO;PENDIENTE DE FACTURAR\n").encode()
CONTRATOS = ("contrato;cuenta;entidad;ruc_entidad;tipo;moneda;capital;tasa;fecha_desembolso\n"
             "PR-77;4511;BANCO DE CREDITO;20100047218;PRESTAMO;PEN;60000;12;02/01/2026\n").encode()
CUOTAS = ("contrato;numero;fecha_vencimiento;capital;interes;comision;pagada\n" + "".join(
    f"PR-77;{n};{'31/01/2026' if n == 1 else date(2026 + (n - 1) // 12, (n - 1) % 12 + 1, 28).strftime('%d/%m/%Y')};2500;{600 - 20 * n};;{'S' if n == 1 else 'N'}\n"
    for n in range(1, 25))).encode()


@pytest.fixture()
def emp(cliente, base):
    e = base["e"]
    importar_bytes(cliente, e, "plan.csv", ("Codigo;Descripcion;Movimiento\n" + "".join(f"{c};{d};{m}\n" for c, d, m in PLAN)).encode(), "PLAN_CUENTAS")
    importar_bytes(cliente, e, "cc.csv", b"Codigo;Descripcion;Cuenta destino\nADM;ADMINISTRACION;9411\nOPE;OPERACIONES;9211\n", "CENTROS_COSTO")
    importar_bytes(cliente, e, "tc.csv", b"Fecha;Moneda;Compra;Venta\n31/01/2026;USD;3.700;3.710\n", "TIPOS_CAMBIO")
    diario(cliente, e, LIBRO)
    for tipo, nombre, cont in (("ACTIVO_FIJO", "activos.csv", ACTIVOS), ("GASTO_ANTICIPADO", "seguros.csv", SEGUROS),
                               ("SERVICIO_PROCESO", "servicios.csv", SERVICIOS), ("CONTRATO_FINANCIERO", "contratos.csv", CONTRATOS),
                               ("CUOTA_FINANCIERA", "cuotas.csv", CUOTAS)):
        aux(cliente, e, tipo, nombre, cont)
    roles(cliente, e, [(CONTADOR, "CONTADOR"), (SUPERVISOR, "SUPERVISOR"), (AUDITOR, "AUDITOR"), (GERENTE, "GERENCIA"), (PLANILLAS, "PLANILLAS")])
    cliente.headers.update(H(CONTADOR))     # usuario por defecto de las consultas
    return e


def H(u):
    return {"X-Usuario": u}


def gen(cliente, e, motor, params=None, periodo=1, usuario=CONTADOR, status=201, **kw):
    r = cliente.post("/api/regularizacion/generar", params=q(e), json={"motor": motor, "ejercicio": 2026, "periodo": periodo, "parametros": params or {}, **kw},
                     headers=H(usuario))
    assert r.status_code == status, r.text
    return r.json()


def det(cliente, e, eid, usuario=CONTADOR):
    r = cliente.get(f"/api/regularizacion/propuestas/{eid}", params=q(e), headers=H(usuario))
    assert r.status_code == 200, r.text
    return r.json()


def acc(cliente, e, eid, accion, usuario, comentario=None):
    return cliente.post(f"/api/regularizacion/propuestas/{eid}/accion", params=q(e), json={"accion": accion, "comentario": comentario}, headers=H(usuario))


def aprobar_todo(cliente, e, eid):
    """Flujo completo con separación de funciones: elabora el contador, revisa el auditor, aprueba la supervisora."""
    p = det(cliente, e, eid)
    r = acc(cliente, e, eid, "solicitar_revision", CONTADOR)
    assert r.status_code == 200, r.text
    if r.json()["estado"] == "PENDIENTE_DOCUMENTACION":
        adjuntar(cliente, e, eid)
        assert acc(cliente, e, eid, "solicitar_revision", CONTADOR).json()["estado"] == "PENDIENTE_REVISION"
    if p["validacion_profesional"]:
        assert acc(cliente, e, eid, "validar_profesional", AUDITOR, "Estimación revisada con la evidencia y la metodología documentada").status_code == 200
    for a, u in (("validar", AUDITOR), ("solicitar_aprobacion", AUDITOR), ("aprobar", SUPERVISOR)):
        r = acc(cliente, e, eid, a, u, "Conforme")
        assert r.status_code == 200, (a, r.text)
    return r.json()


def adjuntar(cliente, e, eid, nombre="sustento.pdf"):
    r = cliente.post(f"/api/regularizacion/propuestas/{eid}/evidencias", params=q(e), files={"archivo": (nombre, b"%PDF-1.4 sustento")},
                     data={"descripcion": "Documento sustentatorio"}, headers=H(CONTADOR))
    assert r.status_code == 201, r.text


def lineas(p):
    return [(x["cuenta"], D(x["debe_mn"]), D(x["haber_mn"])) for x in p["lineas"]]


def linea_id(cliente, e, asi, cuenta):
    from app.core.database import SessionLocal
    from app.models import LineaDiario
    with SessionLocal() as s:
        return s.scalar(select(LineaDiario.id).where(LineaDiario.empresa_id == e, LineaDiario.numero_asiento == asi, LineaDiario.cuenta == cuenta))


def huella_original(e):
    """Huella de los registros importados (no deben cambiar por ninguna regularización)."""
    from app.core.database import SessionLocal
    with SessionLocal() as s:
        filas = s.execute(text("SELECT id, cuenta, debe_mn, haber_mn, debe_me, haber_me, centro_costo, proyecto, glosa FROM lineas_diario "
                               "WHERE empresa_id = :e ORDER BY id"), {"e": e}).all()
        sal = s.execute(text("SELECT id, cuenta, saldo_inicial_debe, saldo_inicial_haber FROM saldos_cuenta WHERE empresa_id = :e ORDER BY id"), {"e": e}).all()
        aux_ = s.execute(text("SELECT id, datos FROM annex_support_records WHERE empresa_id = :e ORDER BY id"), {"e": e}).all()
    return hashlib.sha256(repr((filas, sal, aux_)).encode()).hexdigest()


# ===================================================================== 1 · 2 · reclasificaciones
def test_01_02_reclasificaciones(cliente, emp):
    e = emp
    r = gen(cliente, e, "RECLASIFICACION", {"lineas_ids": [linea_id(cliente, e, "R1", "6599")], "cuenta_destino": "1821",
                                             "justificacion": "Póliza anual pagada por adelantado"})
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("1821", D("1200"), D(0)), ("6599", D(0), D("1200"))])
    assert p["afecta_resultados"] is True and D(p["impacto"]["resultado"]) == D("1200")       # 1 · el gasto pasa al activo
    assert any(c["cuenta"] == "6599" and D(c["saldo_anterior"]) == D("1200") and D(c["saldo_proyectado"]) == 0 for c in p["calculo"]["cuentas"])
    assert p["originales"] and p["originales"][0]["cuenta"] == "6599"                          # vista del asiento original
    r2 = gen(cliente, e, "RECLASIFICACION", {"cuenta_origen": "6361", "cuenta_destino": "6311", "importe": "500", "centro_costo": "ADM"})
    p2 = det(cliente, e, r2["propuestas"][0]["id"])
    assert p2["afecta_resultados"] is False and D(p2["impacto"]["resultado"]) == 0              # 2 · sin impacto en resultados
    assert "No afecta el resultado" in p2["efecto"]
    # solo cambia la dimensión analítica: corrección en el ERP, sin asiento
    r3 = gen(cliente, e, "RECLASIFICACION", {"lineas_ids": [linea_id(cliente, e, "G5", "6361")], "centro_costo": "OPE"})
    assert not r3["propuestas"] and r3["sin_asiento"][0]["clasificacion"] == "REQUIERE_CORRECCION_PARAMETRIZACION"
    # reclasificar más que el saldo no se permite
    assert gen(cliente, e, "RECLASIFICACION", {"cuenta_origen": "6361", "cuenta_destino": "6311", "importe": "99999"}, status=422)


# ===================================================================== 3 · 4 · extornos (integración con la auditoría)
def test_03_04_extornos_desde_hallazgo_confirmado(cliente, emp):
    e = emp
    a = enc(cliente, e)
    correr(cliente, e, a["id"], reglas=["DUP-01", "GAS-01"])
    hs = hz(cliente, e, a["id"])
    dup = de(hs, "DUP-01")
    assert dup and "F300" in dup[0]["titulo"]
    grupo = [h for h in hs if h["grupo_id"] == dup[0]["grupo_id"]]
    assert len(grupo) >= 2                                   # DUP-01 y GAS-01 ven el mismo hecho
    for h in grupo:
        r = estado(cliente, e, h["id"], "CONFIRMADO", AUDITOR, "Duplicado confirmado con el registro de compras", regularizacion="REQUIERE_AJUSTE")
        assert r.status_code == 200, r.text
        assert cliente.post(f"/api/auditoria360/hallazgos/{h['id']}/regularizacion", params=q(e), headers=H(CONTADOR)).status_code == 200
    s = cliente.post("/api/regularizacion/solicitudes/desde/auditoria", params=q(e), json={}, headers=H(CONTADOR)).json()
    assert len(s["creadas"]) == 1                            # un hecho económico, una solicitud
    again = cliente.post("/api/regularizacion/solicitudes/desde/auditoria", params=q(e), json={}, headers=H(CONTADOR)).json()
    assert not again["creadas"] and again["existentes"]
    sol = cliente.get("/api/regularizacion/solicitudes", params=q(e), headers=H(CONTADOR)).json()["items"][0]
    assert sol["clasificacion"] == "REQUIERE_ASIENTO" and sol["tipo_sugerido"] == "EXTORNO" and sol["finding_id"]
    # 3 · extorno total del asiento duplicado
    r = gen(cliente, e, "EXTORNO", {"linea_id": linea_id(cliente, e, "D2", "4212"), "tipo_reversion": "TOTAL"}, request_id=sol["id"])
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("4212", D("1180"), D(0)), ("6311", D(0), D("1000")), ("40111", D(0), D("180"))])
    assert all(x["linea_original_id"] for x in p["lineas"]) and p["asiento_original"]
    assert any(ev["tabla"] == "audit_findings" for ev in p["evidencias"]) and p["solicitud"]["estado"] == "EN_PROPUESTA"
    # el mismo extorno no se propone dos veces
    assert gen(cliente, e, "EXTORNO", {"linea_id": linea_id(cliente, e, "D2", "4212"), "tipo_reversion": "TOTAL"})["duplicadas"]
    # 4 · extorno parcial (600 de 2 000) y su tope
    r4 = gen(cliente, e, "EXTORNO", {"linea_id": linea_id(cliente, e, "X1", "6311"), "tipo_reversion": "PARCIAL", "importe": "600"})
    p4 = det(cliente, e, r4["propuestas"][0]["id"])
    assert sorted(lineas(p4)) == sorted([("4699", D("600"), D(0)), ("6311", D(0), D("600"))])
    assert p4["reversiones"][0]["tipo"] == "PARCIAL" and D(p4["reversiones"][0]["importe"]) == D("600")
    assert gen(cliente, e, "EXTORNO", {"linea_id": linea_id(cliente, e, "X1", "6311"), "tipo_reversion": "PARCIAL", "importe": "1500"}, status=422)


# ===================================================================== 5 · 6 · provisión y reversión
def test_05_06_provision_y_reversion(cliente, emp):
    e = emp
    r = gen(cliente, e, "PROVISIONES", {"concepto": "SERVICIO", "importe_estimado": "2400", "prestacion_desde": "2026-01-01",
                                         "prestacion_hasta": "2026-01-31", "metodo_calculo": "Horas de servicio conformadas × tarifa del contrato",
                                         "tercero": PROV["P5"], "centro_costo": "ADM", "documento": "Conformidad OS-55", "reversion_automatica": True,
                                         "fecha_prevista_reversion": "2026-02-28", "fecha_prevista_facturacion": "2026-02-10"})
    assert len(r["propuestas"]) == 2
    prov, rev = r["propuestas"]
    p = det(cliente, e, prov["id"])
    assert sorted(lineas(p)) == sorted([("6311", D("2400"), D(0)), ("4699", D(0), D("2400"))])
    assert p["tipo"] == "PROVISION_DEVENGO" and p["calculo"]["naturaleza"] == "DEVENGADA" and not p["validacion_profesional"]
    pr = det(cliente, e, rev["id"])                      # 6 · reversión programada, pendiente de aprobación
    assert pr["estado"] == "BORRADOR" and pr["periodo"] == 2 and sorted(lineas(pr)) == sorted([("4699", D("2400"), D(0)), ("6311", D(0), D("2400"))])
    assert pr["reversiones"][0]["tipo"] == "PROGRAMADA" and pr["fecha_reversion_prevista"] == "2026-02-28"
    # provisión incierta: requiere validación profesional
    ri = gen(cliente, e, "PROVISIONES", {"concepto": "OTRO", "naturaleza": "INCIERTA", "importe_estimado": "900", "prestacion_desde": "2026-01-01",
                                          "prestacion_hasta": "2026-01-31", "metodo_calculo": "Estimación del área legal", "cuenta_pasivo": "4699"})
    assert det(cliente, e, ri["propuestas"][0]["id"])["validacion_profesional"] is True
    # el comprobante ya contabilizado no se vuelve a provisionar (evita duplicar el gasto)
    r2 = gen(cliente, e, "PROVISIONES", {"concepto": "SERVICIO", "importe_estimado": "1000", "prestacion_desde": "2026-01-01",
                                          "prestacion_hasta": "2026-01-31", "metodo_calculo": "Factura", "tercero": PROV["P3"]})
    assert not r2["propuestas"] and "ya está contabilizado" in r2["sin_asiento"][0]["justificacion"]


# ===================================================================== 7 · seguro anticipado
def test_07_seguro_anticipado(cliente, emp):
    e = emp
    r = gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1", "cuenta_gasto": "6511", "centro_costo": "OPE"})
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("6511", D("1000"), D(0)), ("1821", D(0), D("1000"))])
    c = p["calculo"]
    assert len(c["cronograma"]) == 12 and D(c["cronograma"][-1]["acumulado"]) == D("12000") and D(c["pendiente_despues"]) == D("11000")
    assert gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1", "cuenta_gasto": "6511"})["duplicadas"]   # una vez por periodo
    # el reconocimiento acumulado no supera el importe del contrato
    r2 = gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1", "cuenta_gasto": "6511", "reconocido_libros": "10500"}, periodo=2)
    assert D(det(cliente, e, r2["propuestas"][0]["id"])["total_debe"]) == D("500")
    diario_ = gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-2", "importe_original": "3100", "fecha_inicio": "2026-01-15", "fecha_fin": "2026-02-14",
                                              "cuenta_anticipado": "1821", "cuenta_gasto": "6511", "metodo": "DIARIO"})
    assert D(diario_["propuestas"][0]["total_debe"]) == D("1700.00")   # 17 de 31 días en enero


# ===================================================================== 8 · 9 · diferencia de cambio
def test_08_09_diferencia_de_cambio(cliente, emp):
    e = emp
    r = gen(cliente, e, "DIFERENCIA_CAMBIO", {"moneda": "USD"})
    p = det(cliente, e, r["propuestas"][0]["id"])
    filas = {f["cuenta"]: f for f in p["calculo"]["filas"]}
    assert D(filas["104102"]["diferencia"]) == D("100") and filas["104102"]["naturaleza"] == "ACTIVO" and D(filas["104102"]["tc"]) == D("3.7")  # 8
    assert D(filas["4212"]["diferencia"]) == D("-55") and filas["4212"]["naturaleza"] == "PASIVO" and D(filas["4212"]["tc"]) == D("3.71")       # 9
    assert sorted(lineas(p)) == sorted([("104102", D("100"), D(0)), ("4212", D(0), D("55")), ("7761", D(0), D("100")), ("6761", D("55"), D(0))])
    assert any(x["cuenta"] == "1221" for x in p["calculo"]["excluidas"])      # el anticipo (no monetario) no se actualiza
    assert "Maestro de tipos de cambio" in p["fuente_tipo_cambio"]
    # sin tipo de cambio verificable no se calcula
    assert "tipo de cambio" in gen(cliente, e, "DIFERENCIA_CAMBIO", {"moneda": "EUR"}, status=422)["detail"]


# ===================================================================== 10 · 11 · depreciación
def test_10_11_depreciacion(cliente, emp):
    e = emp
    r = gen(cliente, e, "DEPRECIACION", {})
    ps = {x["calculo"]["activo"]: det(cliente, e, x["id"]) for x in r["propuestas"] for x in [det(cliente, e, x["id"])]}
    a1, a2 = ps["AF-1"], ps["AF-2"]
    assert a1["calculo"]["caso"] == "OMITIDA" and sorted(lineas(a1)) == sorted([("6814", D("1000"), D(0)), ("3913", D(0), D("1000"))])          # 10
    assert a2["calculo"]["caso"] == "DUPLICADA" and sorted(lineas(a2)) == sorted([("3913", D("1000"), D(0)), ("6814", D(0), D("1000"))])        # 11
    assert D(a1["calculo"]["depreciacion_tributaria"]) == D("2000") and any("tributaria" in x for x in a1["advertencias"])   # separada, no se registra
    # cambio de estimación: prospectivo
    r2 = gen(cliente, e, "DEPRECIACION", {"codigos": ["AF-1"], "nueva_vida_util_meses": 60, "fecha_cambio": "2026-01-01"}, periodo=1)
    assert r2["duplicadas"] or r2["propuestas"]


# ===================================================================== 12 · deterioro
def test_12_deterioro_requiere_validacion_profesional(cliente, emp):
    e = emp
    assert gen(cliente, e, "DETERIORO", {"clase": "CXC", "metodologia": "PERDIDA_ESPERADA", "evidencia": "Antigüedad",
                                          "items": [{"cuenta": "1212", "tercero": C2, "porcentaje": "40"}]}, status=422)   # no solo antigüedad
    r = gen(cliente, e, "DETERIORO", {"clase": "CXC", "metodologia": "INDIVIDUAL", "evidencia": "Cliente en concurso preventivo (resolución adjunta)",
                                       "items": [{"cuenta": "1212", "tercero": C2, "importe_recuperable": "3000"}]})
    eid = r["propuestas"][0]["id"]
    p = det(cliente, e, eid)
    assert p["validacion_profesional"] and sorted(lineas(p)) == sorted([("6841", D("2000"), D(0)), ("1911", D(0), D("2000"))])
    assert D(p["calculo"]["estimacion_existente"]) == 0 and D(p["calculo"]["estimacion_propuesta"]) == D("2000")
    adjuntar(cliente, e, eid)
    for a, u in (("solicitar_revision", CONTADOR), ("validar", AUDITOR), ("solicitar_aprobacion", AUDITOR)):
        assert acc(cliente, e, eid, a, u, "ok").status_code == 200
    r = acc(cliente, e, eid, "aprobar", SUPERVISOR, "ok")
    assert r.status_code == 422 and "validación profesional" in r.json()["detail"]
    assert acc(cliente, e, eid, "validar_profesional", CONTADOR, "Yo misma la valido con criterio").status_code == 403   # quien elabora no valida
    assert acc(cliente, e, eid, "validar_profesional", AUDITOR, "Evidencia de concurso revisada; recuperable estimado razonable").status_code == 200
    assert acc(cliente, e, eid, "aprobar", SUPERVISOR, "ok").json()["estado"] == "APROBADO"


# ===================================================================== 13 · servicios en proceso
def test_13_servicios_en_proceso(cliente, emp):
    e = emp
    r = gen(cliente, e, "SERVICIOS", {"proyecto": "P-100"})
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("2111", D("5000"), D(0)), ("2311", D(0), D("5000")), ("6921", D("5000"), D(0)), ("2111", D(0), D("5000"))])
    assert not [x for x in p["lineas"] if x["cuenta"].startswith("79")]                  # nunca 23 contra 79
    assert all(x["proyecto"] == "P-100" for x in p["lineas"]) and p["validacion_profesional"]
    assert any("pendiente de facturar" in a.lower() for a in p["advertencias"])
    assert set(p["calculo"]["etapas"]) == {"acumulacion", "transferencia", "reconocimiento"}
    r2 = gen(cliente, e, "SERVICIOS", {"proyecto": "P-100", "estado": "EN_PROCESO", "porcentaje_ingreso_reconocido": "0"})
    assert not r2["propuestas"] and r2["sin_asiento"][0]["clasificacion"] == "REQUIERE_DOCUMENTACION"


# ===================================================================== 14 · 15 · 16 · origen y destino, parametrización
def test_14_15_16_origen_destino_y_parametrizacion(cliente, emp):
    e = emp
    r = gen(cliente, e, "DESTINO", {})
    ps = {det(cliente, e, x["id"])["calculo"]["asiento"].split(":")[-1]: det(cliente, e, x["id"]) for x in r["propuestas"]}
    g5, g6 = ps["G5"], ps["G6"]
    assert g5["calculo"]["caso"] == "SIN_DESTINO" and sorted(lineas(g5)) == sorted([("9411", D("800"), D(0)), ("791", D(0), D("800"))])          # 14
    assert g6["calculo"]["caso"] == "DUPLICADO" and sorted(lineas(g6)) == sorted([("9411", D(0), D("500")), ("791", D("500"), D(0))])          # 15
    assert g5["afecta_resultados"] is False and D(g5["impacto"]["resultado"]) == 0      # la clase 9 no es gasto adicional
    f = g6["calculo"]["filas"][0]
    assert D(f["esperado"]) == D("500") and D(f["registrado"]) == D("1000") and D(f["saldo_proyectado"]) == D("500")
    assert "R2" not in ps                                                               # destino correcto: sin ajuste
    # 16 · error de presentación / parametrización: no requiere asiento
    r2 = gen(cliente, e, "DESTINO", {"solo_presentacion": True})
    assert not r2["propuestas"] and r2["sin_asiento"][0]["clasificacion"] == "REQUIERE_CORRECCION_PARAMETRIZACION"
    s = cliente.post("/api/regularizacion/solicitudes", params=q(e), json={"clasificacion": "REQUIERE_CORRECCION_PARAMETRIZACION",
                                                                          "titulo": "Rubro de gastos mal mapeado en el estado de resultados"},
                     headers=H(CONTADOR)).json()
    assert s["estado"] == "SIN_ASIENTO" and "no se genera un asiento" in s["motivo_sin_asiento"]


# ===================================================================== 17 · 18 · bancaria (integración con la conciliación)
def test_17_18_comision_y_deposito_en_transito(cliente, base):
    e = base["e"]
    from tests.test_conciliaciones import cobro
    diario(cliente, e, LIBRO_OK + cobro("C2", "31/01/2026", "0459999", "2000", "DEPOSITO CHEQUE CLIENTE"))
    estado_banco(cliente, base["cb"], MOVS_OK + [("31/01/2026", "COMISION MANTENIMIENTO CUENTA", "-15", "")])
    importar_bytes(cliente, e, "plan.csv", ("Codigo;Descripcion;Movimiento\n" + "".join(f"{c};{d};{m}\n" for c, d, m in PLAN)).encode(), "PLAN_CUENTAS")
    c = conciliar(cliente, e, "BANCARIA", {"cuenta_bancaria_id": base["cb"]})
    ds = difs(cliente, e, c["id"])
    com, dep = una(ds, subtipo="COMISION_BANCARIA"), una(ds, subtipo="DEPOSITO_EN_TRANSITO")
    s = cliente.post("/api/regularizacion/solicitudes/desde/conciliacion", params=q(e), json={"ids": [com["id"], dep["id"]]}).json()
    assert len(s["creadas"]) == 2
    sols = {x["origen_id"]: x for x in cliente.get("/api/regularizacion/solicitudes", params=q(e)).json()["items"]}
    assert sols[dep["id"]]["estado"] == "SIN_ASIENTO" and sols[dep["id"]]["clasificacion"] == "NO_REQUIERE_ASIENTO"    # 18
    r = gen(cliente, e, "BANCARIA", {"diferencia_id": com["id"]}, request_id=sols[com["id"]]["id"])                     # 17
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("6391", D("15"), D(0)), ("104101", D(0), D("15"))])
    assert any(ev["tabla"] == "reconciliation_differences" for ev in p["evidencias"])
    r2 = gen(cliente, e, "BANCARIA", {"diferencia_id": dep["id"]})
    assert not r2["propuestas"] and r2["sin_asiento"][0]["clasificacion"] == "NO_REQUIERE_ASIENTO"
    r3 = gen(cliente, e, "BANCARIA", {"concepto": "DESCONOCIDO", "cuenta_banco": "104101", "importe": "40"})
    assert r3["sin_asiento"][0]["clasificacion"] == "REQUIERE_DOCUMENTACION"            # sin cuenta definitiva para lo desconocido


# ===================================================================== 19 · planillas
def test_19_planillas_y_datos_personales(cliente, emp):
    e = emp
    difs_ = [{"concepto": "REMUNERACION", "importe_planilla": "5500", "importe_libro": "5000", "centro_costo": "ADM", "trabajador": "45678912"},
             {"concepto": "AFP", "importe_planilla": "550", "importe_libro": "500", "trabajador": "45678912"}]
    r = gen(cliente, e, "PLANILLAS", {"diferencias": difs_})
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert sorted(lineas(p)) == sorted([("6211", D("500"), D(0)), ("4111", D(0), D("500")), ("4111", D("50"), D(0)), ("407", D(0), D("50"))])
    assert all(f["trabajador"] == "(agrupado)" for f in p["calculo"]["filas"])
    assert any("no generan pagos" in a for a in p["advertencias"])
    assert gen(cliente, e, "PLANILLAS", {"diferencias": difs_, "modo": "DETALLADO"}, status=422)       # el contador no ve datos personales
    rd = gen(cliente, e, "PLANILLAS", {"diferencias": [{**difs_[0], "importe_planilla": "5600"}], "modo": "DETALLADO"}, usuario=PLANILLAS)
    pd = det(cliente, e, rd["propuestas"][0]["id"], usuario=PLANILLAS)
    assert pd["calculo"]["filas"][0]["trabajador"] == "45678912"
    assert det(cliente, e, rd["propuestas"][0]["id"], usuario=GERENTE)["calculo"]["filas"][0]["trabajador"] == "(protegido)"


# ===================================================================== 20 · préstamo
def test_20_prestamo(cliente, emp):
    e = emp
    r = gen(cliente, e, "PRESTAMOS", {"contrato": "PR-77", "caso": "RECLASIFICACION", "cuenta_no_corriente": "4512", "cuenta_corriente": "4511"})
    p = det(cliente, e, r["propuestas"][0]["id"])
    assert D(p["calculo"]["capital_pendiente"]) == D("57500") and D(p["calculo"]["corriente"]) == D("30000")
    assert sorted(lineas(p)) == sorted([("4511", D("27500"), D(0)), ("4512", D(0), D("27500"))])
    ri = gen(cliente, e, "PRESTAMOS", {"contrato": "PR-77", "caso": "INTERES_DEVENGADO"})
    assert not ri["propuestas"] and ri["sin_asiento"]          # el corte coincide con el vencimiento: no hay interés por devengar
    rc = gen(cliente, e, "PRESTAMOS", {"contrato": "PR-77", "caso": "DIFERENCIA_CRONOGRAMA"})
    assert not rc["propuestas"]                                 # saldo 57 500 = cronograma


# ===================================================================== 21 · tributaria
def test_21_reparo_sin_asiento_y_regla_validada(cliente, emp):
    e = emp
    r = gen(cliente, e, "TRIBUTARIA", {"tratamiento": "REPARO", "impuesto": "RENTA", "importe": "3000"})
    assert not r["propuestas"] and r["sin_asiento"][0]["clasificacion"] == "REQUIERE_EVALUACION_TRIBUTARIA"
    assert "NO genera automáticamente un asiento" in r["sin_asiento"][0]["justificacion"]
    r2 = gen(cliente, e, "TRIBUTARIA", {"tratamiento": "DIFERENCIA_TEMPORAL", "impuesto": "RENTA", "importe": "1000"})
    assert not r2["propuestas"] and "Pendiente de evaluación" in r2["sin_asiento"][0]["justificacion"]
    assert cliente.post("/api/regularizacion/reglas", params=q(e), json={"tipo": "TRIBUTARIA", "clave": "TASA_IR", "parametros": {"tasa": "29.5"}},
                        headers=H(SUPERVISOR)).status_code == 422                      # sin fuente oficial no hay regla
    regla = cliente.post("/api/regularizacion/reglas", params=q(e), json={"tipo": "TRIBUTARIA", "clave": "TASA_IR", "parametros": {"tasa": "29.5"},
                                                                         "norma_referencia": "Norma sintética de prueba", "fuente_oficial": "Fuente sintética",
                                                                         "vigente_desde": "2026-01-01"}, headers=H(SUPERVISOR)).json()
    assert regla["estado_validacion"] == "PENDIENTE"
    assert cliente.post(f"/api/regularizacion/reglas/{regla['id']}/validar", params=q(e), headers=H(SUPERVISOR)).status_code == 403
    r3 = gen(cliente, e, "TRIBUTARIA", {"tratamiento": "DIFERENCIA_TEMPORAL", "impuesto": "RENTA", "importe": "1000", "regla_id": regla["id"]})
    assert not r3["propuestas"]                                                         # aún no validada
    cliente.post("/api/compensacion/roles", params=q(e), json={"usuario": "ada.admin", "rol": "ADMINISTRADOR"}, headers=H("admin.general"))
    assert cliente.post(f"/api/regularizacion/reglas/{regla['id']}/validar", params=q(e), headers=H("ada.admin")).status_code == 200


# ===================================================================== 22 · error material de ejercicio anterior
def test_22_error_material_ejercicio_anterior(cliente, emp):
    e = emp
    params = {"naturaleza": "ERROR", "ejercicio_afectado": 2025, "importe": "50000", "cuenta_afectada": "1212", "lado_cuenta_afectada": "H",
              "material": True, "tercero": C2}
    r = gen(cliente, e, "NIC8", params, status=422)
    assert "resultados acumulados" in r["detail"] and "59" in r["detail"]                 # no usa la 59 automáticamente
    assert cliente.post("/api/regularizacion/reglas", params=q(e), json={"tipo": "CUENTAS", "parametros": {"resultados_acumulados": "5911"}},
                        headers=H(SUPERVISOR)).status_code == 201
    eid = gen(cliente, e, "NIC8", params)["propuestas"][0]["id"]
    p = det(cliente, e, eid)
    assert sorted(lineas(p)) == sorted([("5911", D("50000"), D(0)), ("1212", D(0), D("50000"))])
    assert p["aprobacion_especial"] and p["afecta_patrimonio"] and p["calculo"]["informacion_comparativa"] == "Reexpresar comparativos"
    adjuntar(cliente, e, eid)
    for a, u in (("solicitar_revision", CONTADOR), ("validar", AUDITOR), ("solicitar_aprobacion", AUDITOR)):
        assert acc(cliente, e, eid, a, u, "ok").status_code == 200
    assert acc(cliente, e, eid, "validar_profesional", AUDITOR, "Error material verificado con los estados del 2025").status_code == 200
    assert acc(cliente, e, eid, "aprobar", GERENTE, "ok").status_code == 403               # requiere aprobación especializada
    assert acc(cliente, e, eid, "aprobar", SUPERVISOR, "ok").json()["estado"] == "APROBADO"
    # no material: se corrige en resultados del periodo
    p2 = gen(cliente, e, "NIC8", {**params, "importe": "300", "material": False, "cuenta_resultado": "6599"})["propuestas"][0]
    assert {x[0] for x in lineas(det(cliente, e, p2["id"]))} == {"1212", "6599"}


# ===================================================================== 23 · 24 · 25 · 26 · validaciones
def manual(cliente, e, lineas_, periodo=1, usuario=CONTADOR, status=201, **kw):
    r = cliente.post("/api/regularizacion/manual", params=q(e), json={"motor": "MANUAL", "ejercicio": 2026, "periodo": periodo,
                                                                     "parametros": {"glosa": "Ajuste manual", "lineas": lineas_, **kw}}, headers=H(usuario))
    assert r.status_code == status, r.text
    return r.json()


def test_23_24_25_26_validaciones(cliente, emp):
    e = emp
    # 23 · descuadrado: bloqueado; nunca se completa con una cuenta puente
    m = manual(cliente, e, [{"cuenta": "6311", "debe": "100", "centro_costo": "ADM"}, {"cuenta": "4699", "haber": "90"}])
    v = {x["codigo"]: x for x in det(cliente, e, m["id"])["validaciones"]}
    assert v["V01"]["resultado"] == "FALLA" and len(det(cliente, e, m["id"])["lineas"]) == 2
    r = acc(cliente, e, m["id"], "solicitar_revision", CONTADOR)
    assert r.status_code == 422 and "V01" in r.json()["detail"]
    # 24 · cuenta inexistente
    m2 = manual(cliente, e, [{"cuenta": "6999999", "debe": "100"}, {"cuenta": "4699", "haber": "100"}])
    assert {x["codigo"]: x for x in det(cliente, e, m2["id"])["validaciones"]}["V02"]["resultado"] == "FALLA"
    pl_ = cliente.post("/api/regularizacion/plantillas", params=q(e), json={"codigo": "MI-01", "nombre": "x", "categoria": "MANUAL", "lineas": [
        {"lado": "D", "cuenta": "6999999", "formula": "importe"}, {"lado": "H", "cuenta": "4699", "formula": "importe"}]}, headers=H(SUPERVISOR))
    assert pl_.status_code == 422 and "no existe" in pl_.json()["detail"]
    ev = cliente.post("/api/regularizacion/plantillas", params=q(e), json={"codigo": "MI-02", "nombre": "x", "categoria": "MANUAL", "lineas": [
        {"lado": "D", "cuenta": "6311", "formula": "__import__('os').system('x')"}, {"lado": "H", "cuenta": "4699", "formula": "importe"}]}, headers=H(SUPERVISOR))
    assert ev.status_code == 422                                                          # sin ejecución de código
    vivo = cliente.post("/api/regularizacion/validar", params=q(e), headers=H(CONTADOR), json={"cabecera": {"ejercicio": 2026, "periodo": 1},
                                                                           "lineas": [{"cuenta": "6311", "debe": "10"}, {"cuenta": "1212", "haber": "10"}]}).json()
    assert vivo["cuadra"] and any("tercero" in x["mensaje"] for x in vivo["errores"])     # validación en tiempo real
    # 25 · periodo cerrado
    assert cliente.post("/api/regularizacion/periodos", params=q(e), json={"ejercicio": 2026, "periodo": 1, "estado": "CERRADO"},
                        headers=H(SUPERVISOR)).status_code == 200
    m3 = manual(cliente, e, [{"cuenta": "6311", "debe": "70", "centro_costo": "ADM"}, {"cuenta": "4699", "haber": "70"}], documento_sustento="DOC-1")
    v3 = {x["codigo"]: x for x in det(cliente, e, m3["id"])["validaciones"]}
    assert v3["V05"]["resultado"] == "FALLA"
    assert acc(cliente, e, m3["id"], "solicitar_revision", CONTADOR).status_code == 422
    assert acc(cliente, e, m3["id"], "autorizar_excepcion", CONTADOR, "Procedimiento excepcional de cierre").status_code == 403
    r = acc(cliente, e, m3["id"], "autorizar_excepcion", SUPERVISOR, "Ajuste requerido por auditoría externa tras el cierre (acta 12)")
    assert {x["codigo"]: x for x in r.json()["validaciones"]}["V05"]["resultado"] == "OK"
    cliente.post("/api/regularizacion/periodos", params=q(e), json={"ejercicio": 2026, "periodo": 1, "estado": "ABIERTO",
                                                                    "motivo": "Reapertura para pruebas posteriores"}, headers=H(SUPERVISOR))
    # 26 · ajuste duplicado
    a = manual(cliente, e, [{"cuenta": "6311", "debe": "33", "centro_costo": "ADM"}, {"cuenta": "4699", "haber": "33"}])
    b = manual(cliente, e, [{"cuenta": "6311", "debe": "33", "centro_costo": "ADM"}, {"cuenta": "4699", "haber": "33"}])
    vb = {x["codigo"]: x for x in det(cliente, e, b["id"])["validaciones"]}
    assert vb["V14"]["resultado"] == "FALLA" and a["codigo"] in vb["V14"]["mensaje"]


# ===================================================================== 27 · 28 · simulación
def test_27_28_simulacion(cliente, emp):
    e = emp
    antes = huella_original(e)
    p1 = gen(cliente, e, "RECLASIFICACION", {"lineas_ids": [linea_id(cliente, e, "R1", "6599")], "cuenta_destino": "1821"})["propuestas"][0]
    p2 = gen(cliente, e, "DESTINO", {"asientos": []})["propuestas"]
    p3 = gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1", "cuenta_gasto": "6511"})["propuestas"][0]
    s0 = cliente.post("/api/regularizacion/simular", params=q(e), json={"ejercicio": 2026, "desde": 1, "hasta": 1, "ids": []}).json()
    s1 = cliente.post("/api/regularizacion/simular", params=q(e), json={"ejercicio": 2026, "desde": 1, "hasta": 1, "ids": [p1["id"]]}).json()     # 27
    f = {x["cuenta"]: x for x in s1["filas"]}
    assert D(f["1821"]["ajuste_debe"]) == D("1200") and D(f["6599"]["acreedor_proyectado"]) + D(f["6599"]["deudor_proyectado"]) == 0
    assert D(s1["estados"]["variacion"]["resultado_ejercicio"]) == D("1200") and s1["integridad"]["ajustes_cuadran"]
    assert s1["efecto_individual"][0]["codigo"] == p1["codigo"] and D(s1["efecto_individual"][0]["resultado"]) == D("1200")
    assert "No constituyen estados financieros definitivos" in s1["aviso"]
    assert s0["totales"]["debe"] == s1["totales"]["debe"]                                # los movimientos originales no cambian
    ids = [p1["id"], p3["id"]] + [x["id"] for x in p2]
    s2 = cliente.post("/api/regularizacion/simular", params=q(e), json={"ejercicio": 2026, "desde": 1, "hasta": 1, "ids": ids + [p1["id"]]}).json()  # 28
    assert len(s2["codigos"]) == len(ids)                                                # no se incorpora dos veces
    assert D(s2["estados"]["variacion"]["resultado_ejercicio"]) == D("1200") - D("1000")
    esc = cliente.post("/api/regularizacion/escenarios", params=q(e), json={"tipo": "SELECCIONADOS", "ejercicio": 2026, "hasta": 1, "asientos": ids}).json()
    res = cliente.post(f"/api/regularizacion/escenarios/{esc['id']}/ejecutar", params=q(e)).json()
    assert len(res["codigos"]) == len(ids) and res["reutilizado"] is False
    assert cliente.post(f"/api/regularizacion/escenarios/{esc['id']}/ejecutar", params=q(e)).json()["reutilizado"] is True   # incremental
    cliente.post(f"/api/regularizacion/escenarios/{esc['id']}/asientos", params=q(e), json={"ids": [p3["id"]], "activo": False})
    assert p3["codigo"] not in cliente.post(f"/api/regularizacion/escenarios/{esc['id']}/ejecutar", params=q(e)).json()["codigos"]
    apr = cliente.post("/api/regularizacion/escenarios", params=q(e), json={"tipo": "APROBADOS", "ejercicio": 2026, "hasta": 1}).json()
    assert cliente.post(f"/api/regularizacion/escenarios/{apr['id']}/asientos", params=q(e), json={"ids": [p1["id"]]}).status_code == 422
    assert cliente.post(f"/api/regularizacion/escenarios/{apr['id']}/ejecutar", params=q(e)).json()["codigos"] == []
    # una propuesta rechazada no entra en ningún escenario
    adjuntar(cliente, e, p3["id"])
    acc(cliente, e, p3["id"], "solicitar_revision", CONTADOR)
    assert acc(cliente, e, p3["id"], "rechazar", AUDITOR, "No corresponde al periodo según la póliza").json()["estado"] == "RECHAZADO"
    s3 = cliente.post("/api/regularizacion/simular", params=q(e), json={"ejercicio": 2026, "hasta": 1, "ids": [p3["id"]]}).json()
    assert s3["codigos"] == []
    cmp_ = cliente.get("/api/regularizacion/escenarios/comparar", params=q(e, a=apr["id"], b=esc["id"])).json()
    assert {x["cuenta"] for x in cmp_["cuentas"]} >= {"1821", "6599"}
    vista = cliente.post("/api/regularizacion/simular", params=q(e), json={"ejercicio": 2026, "hasta": 1, "ids": ids, "vista": "CENTRO_COSTO"}).json()["vista"]
    assert any(x["clave"] == "ADM" for x in vista)
    xl = cliente.post("/api/regularizacion/simular/excel", params=q(e), json={"ejercicio": 2026, "hasta": 1, "ids": ids})
    assert xl.status_code == 200 and xl.content[:2] == b"PK"
    assert huella_original(e) == antes


# ===================================================================== 29 · 30 · 31 · 32 · flujo, exportación, confirmación, reversión
def test_29_30_31_32_aprobacion_exportacion_confirmacion_reversion(cliente, emp):
    e = emp
    eid = gen(cliente, e, "RECLASIFICACION", {"cuenta_origen": "6361", "cuenta_destino": "6311", "importe": "500", "centro_costo": "ADM"})["propuestas"][0]["id"]
    adjuntar(cliente, e, eid)
    assert acc(cliente, e, eid, "solicitar_revision", CONTADOR).json()["estado"] == "PENDIENTE_REVISION"
    assert acc(cliente, e, eid, "validar", CONTADOR, "ok").status_code == 403                 # 29 · quien elabora no revisa
    assert acc(cliente, e, eid, "rechazar", AUDITOR, "corto").status_code == 422              # motivo obligatorio
    assert acc(cliente, e, eid, "observar", AUDITOR, "Falta indicar la factura de origen").json()["estado"] == "OBSERVADO"
    assert cliente.put(f"/api/regularizacion/propuestas/{eid}", params=q(e), json={"documento_sustento": "F200-20"}, headers=H(CONTADOR)).status_code == 200
    for a, u in (("solicitar_revision", CONTADOR), ("validar", AUDITOR), ("solicitar_aprobacion", AUDITOR)):
        assert acc(cliente, e, eid, a, u, "ok").status_code == 200
    assert acc(cliente, e, eid, "aprobar", AUDITOR, "ok").status_code == 403                  # quien revisa no aprueba
    p = acc(cliente, e, eid, "aprobar", SUPERVISOR, "Conforme").json()
    assert p["estado"] == "APROBADO" and p["hash_aprobado"] and p["versiones"][0]["motivo"] == "APROBACION"
    assert cliente.put(f"/api/regularizacion/propuestas/{eid}", params=q(e), json={"glosa": "cambio"}, headers=H(CONTADOR)).status_code == 422  # inmutable
    # rechazo
    rj = gen(cliente, e, "BANCARIA", {"concepto": "COMISION", "cuenta_banco": "104101", "importe": "12", "fecha": "2026-01-31"})["propuestas"][0]["id"]
    adjuntar(cliente, e, rj)
    acc(cliente, e, rj, "solicitar_revision", CONTADOR)
    assert acc(cliente, e, rj, "rechazar", AUDITOR, "El cargo fue reembolsado por el banco").json()["estado"] == "RECHAZADO"
    # 30 · exportación al ERP
    tpls = cliente.get("/api/regularizacion/exportacion/plantillas", params=q(e)).json()
    concar = next(t for t in tpls if t["sistema"] == "CONCAR")
    assert concar["formato_validado"] is False and "NO está validado" in concar["nota_validacion"]
    assert cliente.post("/api/regularizacion/exportar", params=q(e), json={"template_id": concar["id"], "ids": [rj]}).status_code == 422
    x = cliente.post("/api/regularizacion/exportar", params=q(e), json={"template_id": concar["id"], "ids": [eid]}, headers=H(CONTADOR))
    assert x.status_code == 201, x.text
    exp = x.json()
    assert exp["identificador"].startswith("EXP-") and det(cliente, e, eid)["estado"] == "EXPORTADO"
    arch = cliente.get(f"/api/regularizacion/exportaciones/{exp['id']}/archivo", params=q(e)).content.decode()
    assert "|6311|" in arch and "|6361|" in arch and arch.count("\r\n") == 2
    again = cliente.post("/api/regularizacion/exportar", params=q(e), json={"template_id": concar["id"], "ids": [eid]}, headers=H(CONTADOR))
    assert again.status_code == 403                                                           # sin reexportación no autorizada
    sap = next(t for t in tpls if t["sistema"] == "SAP")
    ok = cliente.post("/api/regularizacion/exportar", params=q(e), json={"template_id": sap["id"], "ids": [eid],
                                                                         "motivo_reexportacion": "El ERP rechazó el primer archivo por formato"},
                      headers=H(SUPERVISOR))
    assert ok.status_code == 201 and ok.json()["reexportacion"] is True
    js_ = next(t for t in tpls if t["formato"] == "JSON")
    # 31 · confirmación: exportar no es contabilizar; diferencias quedan pendientes
    # la última exportación la hizo la supervisora: ella no confirma (separación de funciones)
    assert cliente.post(f"/api/regularizacion/propuestas/{eid}/confirmacion", params=q(e), headers=H(SUPERVISOR),
                        data={"numero_asiento_erp": "05-0001", "fecha_contabilizacion": "2026-01-31", "importe_contabilizado": "500"}).status_code == 403
    c2 = cliente.post(f"/api/regularizacion/propuestas/{eid}/confirmacion", params=q(e), headers=H(CONTADOR),
                      data={"numero_asiento_erp": "05-0001", "fecha_contabilizacion": "2026-01-31", "importe_contabilizado": "450"}).json()
    assert c2["resultado"] == "CON_DIFERENCIAS" and det(cliente, e, eid)["estado"] == "EXPORTADO"     # no se marca contabilizado
    cliente.post("/api/compensacion/roles", params=q(e), json={"usuario": "cora.contadora2", "rol": "CONTADOR"}, headers=H("admin.general"))
    resp = (f"propuesta;asiento_erp;fecha;importe;cuenta;debe;haber\n{det(cliente, e, eid)['codigo']};05-0002;31/01/2026;500;6311;500;0\n"
            f"{det(cliente, e, eid)['codigo']};05-0002;31/01/2026;500;6361;0;500\n").encode()
    imp = cliente.post("/api/regularizacion/confirmaciones/importar", params=q(e), files={"archivo": ("respuesta_erp.csv", resp)},
                       headers=H("cora.contadora2")).json()
    assert imp["procesadas"][0]["resultado"] == "CONFORME" and det(cliente, e, eid)["estado"] == "CONTABILIZADO"
    # nueva versión ya no procede: solo reversión
    assert acc(cliente, e, eid, "nueva_version", CONTADOR, "Corregir el centro de costo").status_code == 422
    # 32 · reversión de una propuesta aprobada
    rv = gen(cliente, e, "EXTORNO", {"entry_id": eid, "tipo_reversion": "TOTAL", "justificacion": "El flete correspondía a otro proveedor"})
    rid = rv["propuestas"][0]["id"]
    pr = det(cliente, e, rid)
    assert sorted(lineas(pr)) == sorted([("6311", D(0), D("500")), ("6361", D("500"), D(0))]) and pr["reversion_de_id"] == eid
    aprobar_todo(cliente, e, rid)
    assert det(cliente, e, eid)["estado"] == "REVERTIDO"
    # export JSON de la reversión
    xj = cliente.post("/api/regularizacion/exportar", params=q(e), json={"template_id": js_["id"], "ids": [rid]}, headers=H(CONTADOR)).json()
    assert xj["formato"] == "JSON"
    tab = cliente.get("/api/regularizacion/tablero", params=q(e)).json()
    assert tab["kpi"]["rechazadas"] == 1 and tab["kpi"]["revertidas"] == 1 and "no son dos impactos" in tab["nota"]


# ===================================================================== 33 · 34 · seguridad y conservación de registros
def test_33_34_seguridad_y_conservacion(cliente, emp):
    e = emp
    antes = huella_original(e)
    otra = cliente.post("/api/empresas", json={"ruc": "20100047218", "razon_social": "Otra SAC"}).json()["id"]
    cliente.post("/api/compensacion/roles", params=q(otra), json={"usuario": "intruso", "rol": "ADMINISTRADOR"}, headers=H("intruso"))
    eid = gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1", "cuenta_gasto": "6511"})["propuestas"][0]["id"]
    assert cliente.get(f"/api/regularizacion/propuestas/{eid}", params=q(e), headers=H("intruso")).status_code == 403
    assert cliente.get(f"/api/regularizacion/propuestas/{eid}", params=q(otra), headers=H("intruso")).status_code == 404
    s = cliente.post("/api/regularizacion/simular", params=q(otra), json={"ejercicio": 2026, "ids": [eid]}, headers=H("intruso")).json()
    assert s["codigos"] == []                                                                 # ids de otra empresa se ignoran
    assert gen(cliente, e, "ANTICIPADOS", {"codigo": "POL-1"}, usuario="carlos.consulta", status=403)
    aprobar_todo(cliente, e, eid)
    tab = cliente.get("/api/regularizacion/tablero", params=q(e)).json()
    assert D(tab["impacto"]["aprobado"]["resultado"]) == D("-1000") and D(tab["movimiento_contable"]["aprobado"]) == D("1000")
    b = cliente.get("/api/regularizacion/bitacora", params=q(e), headers=H(SUPERVISOR)).json()
    assert b["verificacion"]["integra"] and b["total"] > 5
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        with pytest.raises(Exception):
            db.execute(text("UPDATE adjustment_audit_logs SET usuario = 'x'"))
            db.commit()
        db.rollback()
    hist = cliente.get("/api/regularizacion/historial", params=q(e)).json()
    assert any(h["a_estado"] == "APROBADO" for h in hist["items"])
    assert huella_original(e) == antes                                                        # 34 · los registros originales no cambian


# ===================================================================== masivo, importación y plantillas
def test_masivo_importacion_y_plantillas(cliente, emp):
    e = emp
    items = [{"lineas_ids": [linea_id(cliente, e, "R1", "6599")], "cuenta_destino": "1821"},
             {"lineas_ids": [linea_id(cliente, e, "G5", "6361")], "cuenta_destino": "6311"},
             {"lineas_ids": [999999], "cuenta_destino": "6311"},                                  # error controlado
             {"lineas_ids": [linea_id(cliente, e, "R1", "6599")], "cuenta_destino": "1821"}]       # duplicado dentro del lote
    r = cliente.post("/api/regularizacion/lotes", params=q(e), json={"motor": "RECLASIFICACION", "items": items, "ejercicio": 2026, "periodo": 1},
                     headers=H(CONTADOR)).json()
    assert r["trabajo"]["estado"] == "COMPLETADO", r
    lote = cliente.get(f"/api/regularizacion/lotes/{r['lote_id']}", params=q(e)).json()
    assert lote["estado"] == "REVISION_EXCEPCIONES" and lote["generadas"] == 2 and lote["con_errores"] == 1 and lote["duplicadas"] == 1
    assert {x["tipo"] for x in lote["errores"]} == {"ERROR", "DUPLICADO"}
    props = cliente.get("/api/regularizacion/propuestas", params=q(e, lote=r["lote_id"])).json()["items"]
    assert all(p["estado"] == "PROPUESTO" for p in props)                                    # nada se aprueba automáticamente
    adjuntar(cliente, e, props[0]["id"])
    adjuntar(cliente, e, props[1]["id"])
    cont = cliente.post(f"/api/regularizacion/lotes/{r['lote_id']}/continuar", params=q(e), headers=H(CONTADOR)).json()
    assert len(cont["enviadas"]) == 2
    # importación de asientos
    csv_ = ("asiento;fecha;cuenta;debe;haber;glosa;centro_costo\nA1;31/01/2026;6311;150;;AJUSTE FLETE;ADM\nA1;31/01/2026;4699;;150;AJUSTE FLETE;\n"
            "A2;31/01/2026;6311;10;;DESCUADRADO;ADM\nA2;31/01/2026;4699;;9;DESCUADRADO;\n").encode()
    imp = cliente.post("/api/regularizacion/importar", params=q(e), files={"archivo": ("ajustes.csv", csv_)}, headers=H(CONTADOR)).json()
    assert len(imp["creadas"]) == 2                                                          # se importan y el descuadre queda bloqueado
    a2 = next(p for p in cliente.get("/api/regularizacion/propuestas", params=q(e, buscar="DESCUADRADO")).json()["items"])
    assert {x["codigo"]: x for x in det(cliente, e, a2["id"])["validaciones"]}["V01"]["resultado"] == "FALLA"
    # plantilla de varias líneas versionada y aplicada
    t = cliente.post("/api/regularizacion/plantillas", params=q(e), headers=H(SUPERVISOR), json={
        "codigo": "EMP-IGV", "nombre": "Gasto con IGV no recuperable", "categoria": "MANUAL", "documentacion_requerida": "Factura",
        "lineas": [{"lado": "D", "cuenta": "{cuenta_gasto}", "formula": "base"}, {"lado": "D", "cuenta": "{cuenta_gasto}", "formula": "igv"},
                   {"lado": "H", "cuenta": "4699", "formula": "base + igv"}]})
    assert t.status_code == 201 and t.json()["version"] == 1
    t2 = cliente.post("/api/regularizacion/plantillas", params=q(e), headers=H(SUPERVISOR), json={**{"codigo": "EMP-IGV", "lineas": [
        {"lado": "D", "cuenta": "{cuenta_gasto}", "formula": "base + igv"}, {"lado": "H", "cuenta": "4699", "formula": "base + igv"}]}})
    assert t2.json()["version"] == 2
    ap = cliente.post("/api/regularizacion/plantillas/aplicar", params=q(e), headers=H(CONTADOR), json={
        "codigo": "EMP-IGV", "ejercicio": 2026, "periodo": 1, "variables": {"base": "100", "igv": "18"}, "cuentas": {"cuenta_gasto": "6311"},
        "dimensiones": {"centro_costo": "ADM"}}).json()
    p = det(cliente, e, ap["id"])
    assert sorted(lineas(p)) == sorted([("6311", D("118"), D(0)), ("4699", D(0), D("118"))]) and p["template_version"] == 2
    lib = cliente.get("/api/regularizacion/plantillas", params=q(e)).json()
    assert {"SP-RECONOCIMIENTO", "OD-DESTINO", "EMP-IGV"} <= {x["codigo"] for x in lib}
    assert len(next(x for x in lib if x["codigo"] == "SP-RECONOCIMIENTO")["lineas"]) == 4


def test_volumen_lote_de_propuestas(cliente, emp, capsys):
    """Lote de 1 000 propuestas de reclasificación (tiempo real medido; 10 000 en scripts/benchmark_regularizacion.py)."""
    import time
    e = emp
    items = [{"cuenta_origen": "6311", "cuenta_destino": "6361", "importe": f"{1 + i / 100:.2f}", "centro_costo": "ADM", "permitir_exceso": True,
              "tercero": None, "glosa": f"Reclasificación {i}"} for i in range(1000)]
    t0 = time.perf_counter()
    r = cliente.post("/api/regularizacion/lotes", params=q(e), json={"motor": "RECLASIFICACION", "items": items, "ejercicio": 2026, "periodo": 1},
                     headers=H(CONTADOR)).json()
    dur = time.perf_counter() - t0
    lote = cliente.get(f"/api/regularizacion/lotes/{r['lote_id']}", params=q(e)).json()
    assert lote["generadas"] == 1000 and lote["validacion_global"]["cuadra"]
    with capsys.disabled():
        print(f"\n[volumen fase 8] 1 000 propuestas generadas y validadas en {dur:.1f} s")
    pag = cliente.get("/api/regularizacion/propuestas", params=q(e, lote=r["lote_id"], por_pagina=50, pagina=3)).json()
    assert pag["total"] == 1000 and len(pag["items"]) == 50
