"""Pruebas de la fase 9: comparador contable inteligente 360 y auditoría de migraciones (datos sintéticos).

Los balances, diarios, anexos y configuraciones se importan como archivos (CSV/JSON) o se toman del sistema (fases 2, 3 y 8).
Se verifican los 35 escenarios obligatorios, la homologación sin duplicar importes, la separación de funciones y que las
fuentes originales no cambian."""
import hashlib
import io
import json
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from tests.test_analisis import importar_bytes
from tests.test_conciliaciones import CONTADOR, SUPERVISOR, asiento as _asiento, csv as csv_diario, q, roles


def asiento(sub, asi, fecha, lineas):
    return _asiento(sub, asi, fecha, [(c, t, {"glosa": "MOVIMIENTO", **kw}) for c, t, kw in lineas])

D = Decimal
AUDITOR, CONSULTOR = "aldo.auditor", "carla.consultora"
CAB_BAL = "Cuenta;Descripcion;Saldo Inicial;Debe;Haber;Saldo Final"


def bal(filas, cab=CAB_BAL):
    return (cab + "\n" + "\n".join(";".join(str(x) for x in f) for f in filas) + "\n").encode()


def H(u):
    return {"X-Usuario": u}


@pytest.fixture()
def emp(cliente, monkeypatch):
    monkeypatch.setenv("CONTABLE_TRABAJOS_SINCRONOS", "1")
    e = cliente.post("/api/empresas", json={"ruc": "20609876540", "razon_social": "Migraciones Andinas SAC"}).json()["id"]
    roles(cliente, e, [(CONTADOR, "CONTADOR"), (SUPERVISOR, "SUPERVISOR"), (AUDITOR, "AUDITOR"), (CONSULTOR, "CONSULTOR_ERP"), ("carlos.consulta", "CONSULTA")])
    cliente.headers.update(H(CONTADOR))
    return e


def proy(c, e, tipo, **kw):
    r = c.post("/api/comparador/proyectos", params=q(e), json={"tipo": tipo, "ejercicio": 2026, "periodo": 1, "fecha_corte": "2026-01-31", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def fuente(c, e, pid, lado, contenido="BALANCE", origen="ARCHIVO", **kw):
    r = c.post(f"/api/comparador/proyectos/{pid}/fuentes", params=q(e), json={"lado": lado, "contenido": contenido, "origen": origen, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def subir(c, e, fid, nombre, datos, mapeo=None, opciones=None, guardar_como=None, status=201):
    data = {}
    if mapeo:
        data["mapeo"] = json.dumps(mapeo)
    if opciones:
        data["opciones"] = json.dumps(opciones)
    if guardar_como:
        data["guardar_como"] = guardar_como
    r = c.post(f"/api/comparador/fuentes/{fid}/importar", params=q(e), files={"archivo": (nombre, datos)}, data=data)
    assert r.status_code == status, r.text
    return r.json()


def par_archivos(c, e, tipo, a, b, contenido="BALANCE", nombre=("a.csv", "b.csv"), **kw):
    p = proy(c, e, tipo, **kw)
    fa = fuente(c, e, p["id"], "A", contenido, sistema=kw.get("sistema_a"))
    fb = fuente(c, e, p["id"], "B", contenido, sistema=kw.get("sistema_b"))
    subir(c, e, fa["id"], nombre[0], a)
    subir(c, e, fb["id"], nombre[1], b)
    return p, fa, fb


def correr(c, e, pid, forzar=False, usuario=CONTADOR):
    r = c.post(f"/api/comparador/proyectos/{pid}/ejecutar", params=q(e, forzar=forzar), headers=H(usuario))
    assert r.status_code == 202, r.text
    assert r.json()["trabajo"]["estado"] == "COMPLETADO", c.get(f"/api/comparador/ejecuciones/{r.json()['run_id']}", params=q(e)).json().get("error")
    return c.get(f"/api/comparador/ejecuciones/{r.json()['run_id']}", params=q(e)).json()


def res(c, e, rid, **f):
    r = c.get(f"/api/comparador/ejecuciones/{rid}/resultados", params=q(e, por_pagina=1000, **f))
    assert r.status_code == 200, r.text
    return {x["categoria"]: x for x in r.json()["items"]}


BASE = [("104101", "BANCO MN", "1000", "5000", "2000", "4000"), ("1212", "FACTURAS POR COBRAR", "500", "3000", "1000", "2500"),
        ("4212", "FACTURAS POR PAGAR", "-800", "1000", "2200", "-2000"), ("5011", "CAPITAL", "-700", "0", "0", "-700"),
        ("6311", "TRANSPORTE", "0", "1200", "0", "1200"), ("6361", "ENERGIA", "0", "300", "0", "300"), ("7011", "VENTAS", "0", "0", "5300", "-5300")]


# ===================================================================== 1–7 · balances
def test_01_balances_identicos(cliente, emp):
    e = emp
    p, _, _ = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(BASE))
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert len(rs) == 7 and all(r["clasificacion"] == "SIN_DIFERENCIA" for r in rs.values())
    ind = run["indicadores"]
    assert D(str(ind["diferencia_bruta"])) == 0 and ind["coincidencia_cuentas"]["valor"] == 100.0 and "formula" in ind["coincidencia_monetaria"]
    v = {x["control"]: x for x in run["validaciones"] if x["fuente"] == "A"}
    assert v["Igualdad de sumas debe y haber"]["resultado"] == "OK" and v["Integridad de saldos (SI + debe − haber = SF)"]["resultado"] == "OK"
    assert v["Resultado del ejercicio: inventario vs resultados por naturaleza"]["resultado"] == "OK"
    o8 = run["resumen"]["ocho_columnas"]["A-B"]
    assert D(o8["saldo_deudor"]["a"]) == D(o8["saldo_acreedor"]["a"]) and D(o8["inv_activo"]["diferencia"]) == 0
    # segunda ejecución sin cambios: incremental (reutiliza)
    r2 = cliente.post(f"/api/comparador/proyectos/{p['id']}/ejecutar", params=q(e)).json()
    assert r2["reutilizada"] is True


def test_02_a_07_patrones_de_diferencia(cliente, emp):
    e = emp
    b = [list(x) for x in BASE if x[0] != "4212"]                         # 2 · cuenta omitida en destino
    b = [x for x in b if x[0] != "1212"] + [["1212", "FACTURAS POR COBRAR", "-500", "1000", "3000", "-2500"]]   # 4 · signo invertido
    b = [x for x in b if x[0] != "104101"] + [["104101", "BANCO MN", "1100", "5000", "2000", "4100"]]           # 5 · saldo inicial
    b = [x for x in b if x[0] != "6361"] + [["6361", "ENERGIA", "0", "350", "0", "350"]]                         # 6 · debe
    b = [x for x in b if x[0] != "7011"] + [["7011", "VENTAS", "0", "0", "5900", "-5900"]]                      # 7 · haber
    b += [["6311", "TRANSPORTE", "0", "0", "0", "0"]]                                                          # 3 · cuenta duplicada (dos filas)
    p, _, fb = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(b))
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert rs["4212"]["estado"] == "SOLO_A" and rs["4212"]["clasificacion"] == "MOVIMIENTO_OMITIDO"
    assert rs["6311"]["patron"] == "CUENTA_DUPLICADA" or rs["6311"]["clasificacion"] in ("SIN_DIFERENCIA",)
    assert rs["1212"]["patron"] == "SIGNO_INVERTIDO" and rs["1212"]["clasificacion"] == "PENDIENTE_INVESTIGACION"
    assert rs["104101"]["patron"] == "SALDO_INICIAL" and D(rs["104101"]["dif_si"]) == 100
    assert D(rs["6361"]["dif_debe"]) == 50 and "debe" in rs["6361"]["causa_sugerida"]
    assert D(rs["7011"]["dif_haber"]) == 600 and "haber" in rs["7011"]["causa_sugerida"]
    dup = next(x for x in run["validaciones"] if x["fuente"] == "B" and x["control"] == "Cuentas duplicadas")
    assert dup["resultado"] == "DIFERENCIA" and "6311" in dup["detalle"]
    norm = cliente.get(f"/api/comparador/proyectos/{p['id']}", params=q(e)).json()["fuentes"]
    vb = next(f for f in norm if f["lado"] == "B")["versiones"][0]["normalizacion"]
    assert "6311" in vb["duplicadas"] and vb["alcance"] == "PARCIAL"
    # ninguna causa sugerida se presenta como confirmada
    assert all(r["causa_confirmada"] is None for r in rs.values())


# ===================================================================== 8–12 · homologación
SAP = [("104101", "BANCO MN", "0", "0", "0", "4000"), ("631101", "TRANSPORTE", "0", "0", "0", "300"), ("631102", "MOVILIDAD", "0", "0", "0", "200"),
       ("631103", "FLETES", "0", "0", "0", "500"), ("636100", "ENERGIA ELECTRICA", "0", "0", "0", "1000"), ("659900", "OTROS GASTOS", "0", "0", "0", "90"),
       ("701100", "VENTAS LOCALES", "0", "0", "0", "-6090")]
PRO = [("1041", "CUENTAS CORRIENTES", "0", "0", "0", "4000"), ("631100", "TRANSPORTE Y MOVILIDAD", "0", "0", "0", "1000"), ("63611", "ENERGIA ADM", "0", "0", "0", "600"),
       ("63612", "ENERGIA PLANTA", "0", "0", "0", "400"), ("701100", "VENTAS", "0", "0", "0", "-6000"), ("659900", "OTROS GASTOS DE GESTION", "0", "0", "0", "90")]


def regla(c, e, sid, a, b, usuario=CONTADOR, status=201, **kw):
    r = c.post(f"/api/comparador/homologaciones/{sid}/reglas", params=q(e), json={"cuentas_origen": a, "cuentas_destino": b, **kw}, headers=H(usuario))
    assert r.status_code == status, r.text
    return r.json()


def aprobar(c, e, rid, usuario=SUPERVISOR, comentario="Revisado contra el plan aprobado", status=200):
    r = c.post(f"/api/comparador/homologaciones/reglas/{rid}/decision", params=q(e), json={"decision": "APROBADA", "comentario": comentario}, headers=H(usuario))
    assert r.status_code == status, r.text
    return r.json()


def test_08_a_12_homologacion_erp(cliente, emp):
    e = emp
    s = cliente.post("/api/comparador/homologaciones", params=q(e), json={"nombre": "SAP → Proficont", "sistema_a": "SAP", "sistema_b": "PROFICONT"}).json()
    p, _, _ = par_archivos(cliente, e, "ERP", bal(SAP), bal(PRO), sistema_a="SAP", sistema_b="PROFICONT", mapping_set_id=s["id"])
    # sugerencias: varias a una (631101/02/03 → 631100) con confianza; texto similar nunca como prueba
    sug = cliente.get(f"/api/comparador/homologaciones/{s['id']}/sugerencias", params=q(e, project_id=p["id"])).json()
    g = next(x for x in sug["grupos"] if x["b"] == ["631100"])
    assert g["a"] == ["631101", "631102", "631103"] and g["tipo"] == "VARIOS_A_UNO" and g["confianza"] >= 70
    ex = next(x for x in sug["sugerencias"] if x["a"] == ["701100"] and x["b"] == ["701100"])
    assert ex["nivel"] == "EXACTA"
    assert "requieren revisión" in sug["nota"]
    # no se inventan cuentas; varias a varias exige justificación
    regla(cliente, e, s["id"], ["999999"], ["1041"], project_id=p["id"], status=422)
    regla(cliente, e, s["id"], ["631101", "631102"], ["631100", "63611"], project_id=p["id"], status=422)
    r1 = regla(cliente, e, s["id"], ["104101"], ["1041"], project_id=p["id"])                                    # 8 · uno a uno
    r2 = regla(cliente, e, s["id"], ["631101", "631102", "631103"], ["631100"], project_id=p["id"])               # 10 · varios a uno
    r3 = regla(cliente, e, s["id"], ["636100"], ["63611", "63612"], project_id=p["id"], regla_distribucion="PORCENTAJE",
               porcentajes={"63611": "60", "63612": "40"})                                                       # 9 · uno a varios
    r4 = regla(cliente, e, s["id"], ["701100"], ["701100"], project_id=p["id"])
    aprobar(cliente, e, r1["id"], usuario=CONTADOR, status=403)                                                   # quien propone no aprueba
    for r in (r1, r2, r3, r4):
        aprobar(cliente, e, r["id"])
    dup = regla(cliente, e, s["id"], ["104101"], ["1041"])
    assert cliente.post(f"/api/comparador/homologaciones/reglas/{dup['id']}/decision", params=q(e), json={"decision": "APROBADA", "comentario": "duplicada"},
                        headers=H(SUPERVISOR)).status_code == 409                                                  # duplicaría importes
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert rs["104101 ⇄ 1041"]["clasificacion"] == "SIN_DIFERENCIA" and rs["104101 ⇄ 1041"]["cuentas_b"] == "1041"
    cat_n1 = next(k for k in rs if "631101" in k)
    assert D(rs[cat_n1]["sf_a"]) == D(rs[cat_n1]["sf_b"]) == 1000                                                  # sin duplicar importes
    cat_1n = next(k for k in rs if "636100" in k)
    assert D(rs[cat_1n]["sf_a"]) == D(rs[cat_1n]["sf_b"]) == 1000
    assert [x["esperado"] for x in rs[cat_1n]["detalle"]["distribucion"]] == ["600.00", "400.00"]
    assert rs["659900"]["estado"] == "SIN_EQUIVALENCIA" and rs["659900"]["clasificacion"] == "DIFERENCIA_HOMOLOGACION"   # 12
    assert D(rs["701100"]["dif_sf"]) == 90
    assert run["indicadores"]["cuentas_sin_equivalencia"] >= 2
    # 11 · sin información suficiente para distribuir: queda pendiente de asignación (sin repartir el saldo)
    cliente.post(f"/api/comparador/homologaciones/reglas/{r3['id']}/decision", params=q(e), json={"decision": "RETIRADA", "comentario": "Falta el criterio de reparto"},
                 headers=H(SUPERVISOR))
    r5 = regla(cliente, e, s["id"], ["636100"], ["63611", "63612"], regla_distribucion="PENDIENTE")
    aprobar(cliente, e, r5["id"])
    run2 = correr(cliente, e, p["id"])
    rs2 = res(cliente, e, run2["id"])
    c2 = next(k for k in rs2 if "636100" in k)
    assert "pendiente de asignación" in rs2[c2]["detalle"]["pendiente_asignacion"] and D(rs2[c2]["sf_b"]) == 1000
    assert run2["mapping_version"] > run["mapping_version"]


# ===================================================================== 13–15 · redondeo, moneda, temporal
def test_13_14_redondeo_y_moneda(cliente, emp):
    e = emp
    cab = CAB_BAL + ";Moneda;Saldo ME"
    a = bal([("104102", "BANCO USD", "0", "3600", "0", "3600", "USD", "1000"), ("6311", "TRANSPORTE", "0", "100.00", "0", "100.00", "PEN", "")], cab)
    b = bal([("104102", "BANCO USD", "0", "3710", "0", "3710", "USD", "1000"), ("6311", "TRANSPORTE", "0", "100.05", "0", "100.05", "PEN", "")], cab)
    p, _, _ = par_archivos(cliente, e, "BALANCES", a, b)
    rs = res(cliente, e, correr(cliente, e, p["id"])["id"])
    assert rs["6311"]["clasificacion"] == "DIFERENCIA_REDONDEO"
    assert rs["104102"]["clasificacion"] == "DIFERENCIA_MONEDA" and rs["104102"]["patron"] == "TIPO_CAMBIO"


def test_15_diferencia_temporal(cliente, emp):
    e = emp
    da = asiento("11", "F1", "30/01/2026", [("6311", "", {"debe": "500", "glosa": "FLETE"}), ("4212", "20100100101", {"td": "01", "serie": "F001", "num": "9",
                                                                                                                  "haber": "500", "glosa": "FACTURA"})])
    db_ = asiento("11", "F1", "02/02/2026", [("6311", "", {"debe": "500", "glosa": "FLETE"}), ("4212", "20100100101", {"td": "01", "serie": "F001", "num": "9",
                                                                                                                   "haber": "500", "glosa": "FACTURA"})])
    p = proy(cliente, e, "BALANCES", periodo=1)
    fa, fb = fuente(cliente, e, p["id"], "A"), fuente(cliente, e, p["id"], "B")
    subir(cliente, e, fa["id"], "a.csv", bal([("6311", "TRANSPORTE", "0", "500", "0", "500"), ("4212", "FACTURAS", "0", "0", "500", "-500")]))
    subir(cliente, e, fb["id"], "b.csv", bal([("6311", "TRANSPORTE", "0", "0", "0", "0"), ("4212", "FACTURAS", "0", "0", "0", "0")]))
    subir(cliente, e, fuente(cliente, e, p["id"], "A", "DIARIO")["id"], "da.csv", csv_diario(da))
    subir(cliente, e, fuente(cliente, e, p["id"], "B", "DIARIO")["id"], "db.csv", csv_diario(db_))
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert rs["6311"]["clasificacion"] == "DIFERENCIA_TEMPORAL" and rs["4212"]["clasificacion"] == "DIFERENCIA_TEMPORAL"
    movs = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/movimientos", params=q(e)).json()["items"]
    assert all(m["clasificacion"] == "DIFERENCIA_TEMPORAL" for m in movs if m["tipo"] == "EXACTA")
    # rastreo: balance → elemento → cuenta → tercero → documento → líneas con su archivo y fila
    t = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/rastreo", params=q(e, nivel="cuenta", clave=rs["4212"]["id"])).json()
    ter = t["hijos"][0]
    docs = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/rastreo", params=q(e, nivel="tercero", clave=ter["clave"])).json()
    linea = docs["hijos"][0]["lineas_a"][0]
    assert linea["archivo"] == "da.csv" and linea["fila_archivo"]


# ===================================================================== 16–19 · movimientos
def test_16_a_19_movimientos(cliente, emp):
    e = emp
    R = "20100100101"
    fac = lambda asi, num, imp, fecha="10/01/2026", **kw: asiento("11", asi, fecha, [("6311", "", {"debe": imp, "glosa": f"SERVICIO {num}"}),
                                                                                    ("4212", R, {"td": "01", "serie": "F001", "num": num, "haber": imp, "glosa": "FACTURA", **kw})])
    a = (fac("A1", "1", "100") + fac("A2", "2", "200") + fac("A3", "3", "1000")
         + asiento("11", "A4", "12/01/2026", [("6311", "", {"debe": "70", "glosa": "PEAJE"}), ("4699", "", {"haber": "70", "glosa": "PEAJE", "ref": "P-1"})])
         + asiento("11", "A5", "12/01/2026", [("6311", "", {"debe": "30", "glosa": "PEAJE"}), ("4699", "", {"haber": "30", "glosa": "PEAJE", "ref": "P-2"})]))
    b = (fac("B1", "1", "100")                                                           # 16 · F001-2 omitido en B
         + fac("B3", "3", "1000") + fac("B3X", "3", "1000")                              # 17 · F001-3 duplicado en B
         + asiento("11", "B9", "10/01/2026", [("6311", "", {"debe": "600", "glosa": "SERVICIO 3"})]))
    # 18 · asiento dividido: F001-4 de A (1 línea de 4212 por 900) llega a B en dos líneas (500 + 400)
    a += asiento("11", "A6", "15/01/2026", [("6311", "", {"debe": "900", "glosa": "OBRA"}), ("4212", R, {"td": "01", "serie": "F001", "num": "4", "haber": "900"})])
    b += asiento("11", "B6", "15/01/2026", [("6311", "", {"debe": "900", "glosa": "OBRA"}), ("4212", R, {"td": "01", "serie": "F001", "num": "4", "haber": "500"}),
                                            ("4212", R, {"td": "01", "serie": "F001", "num": "4", "haber": "400"})])
    # 19 · consolidados: los dos peajes de A (F-líneas de 4699) llegan a B en una línea con identificador de migración
    p = proy(cliente, e, "MOVIMIENTOS")
    fa, fb = fuente(cliente, e, p["id"], "A", "DIARIO"), fuente(cliente, e, p["id"], "B", "DIARIO")
    va = subir(cliente, e, fa["id"], "diario_a.csv", csv_diario(a))
    from app.comparador import fuentes as fu
    from app.core.database import SessionLocal
    from app.models import VersionFuente
    with SessionLocal() as s:
        ids = [m["id"] for m in fu.movimientos(s.get(VersionFuente, va["id"])) if m["cuenta"] == "4699"]
    assert len(ids) == 2
    ref = "MIG:" + ",".join(sorted(ids))
    b += asiento("11", "B7", "12/01/2026", [("6311", "", {"debe": "100", "glosa": "PEAJES"}), ("4699", "", {"haber": "100", "glosa": "PEAJES", "ref": ref})])
    subir(cliente, e, fb["id"], "diario_b.csv", csv_diario(b))
    run = correr(cliente, e, p["id"])
    movs = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/movimientos", params=q(e, por_pagina=500)).json()["items"]
    tipos = {(m["tipo"], m["documento"]) for m in movs}
    assert ("SOLO_A", "F001-2") in tipos                                                                         # 16
    assert any(m["tipo"] == "DUPLICADO" and m["documento"] == "F001-3" for m in movs)                             # 17
    assert any(m["tipo"] == "UNO_A_VARIOS" and m["documento"] == "F001-4" and len(m["lineas_b"]) == 2 for m in movs)   # 18
    assert any(m["tipo"] == "VARIOS_A_UNO" and m["criterio"] == "Identificador de migración" and len(m["lineas_a"]) == 2 for m in movs)  # 19
    # B9 (6311 por 600) no se vincula solo por importe ni por cuenta
    assert any(m["tipo"] == "SOLO_B" and D(m["importe_b"]) == 600 for m in movs)
    docs = {d["documento"]: d for d in cliente.get(f"/api/comparador/ejecuciones/{run['id']}/documentos", params=q(e)).json()["items"]}
    assert docs["01-F001-2"]["estado"] == "OMITIDO_EN_B" and docs["01-F001-3"]["estado"] == "DUPLICADO_EN_B" and docs["01-F001-4"]["estado"] == "COINCIDE"
    assert run["indicadores"]["coincidencia_documentos"]["valor"] is not None


# ===================================================================== 20 · centros de costo
def test_20_centros_de_costo(cliente, emp):
    e = emp
    cab = CAB_BAL + ";Centro Costo"
    a = bal([("6311", "TRANSPORTE", "0", "1000", "0", "1000", "ADM"), ("6211", "SUELDOS", "0", "500", "0", "500", "OPE"), ("6361", "ENERGIA", "0", "80", "0", "80", "")], cab)
    b = bal([("6311", "TRANSPORTE", "0", "1000", "0", "1000", "OPE"), ("6211", "SUELDOS", "0", "500", "0", "500", "OPE"), ("6361", "ENERGIA", "0", "80", "0", "80", "")], cab)
    p, _, _ = par_archivos(cliente, e, "CENTROS_COSTO", a, b)
    run = correr(cliente, e, p["id"])
    docs = {(d["documento"], d["categoria"]): d for d in cliente.get(f"/api/comparador/ejecuciones/{run['id']}/documentos", params=q(e)).json()["items"]}
    assert docs[("ADM", "SERVICIOS_TERCEROS")]["estado"] == "OMITIDO_EN_B" and docs[("OPE", "SERVICIOS_TERCEROS")]["estado"] == "OMITIDO_EN_A"
    assert docs[("OPE", "PERSONAL")]["estado"] == "COINCIDE"
    assert run["extra"]["centros"]["sin_asignacion"] == {"a": "80.00", "b": "80.00"}


# ===================================================================== 21–22 · origen y destino
def test_21_22_origen_destino(cliente, emp):
    e = emp
    cab = CAB_BAL + ";Perdidas;Ganancias"
    a = bal([("6311", "TRANSPORTE", "0", "1000", "0", "1000", "1000", ""), ("9411", "ADMINISTRACION", "0", "1000", "0", "1000", "", ""),
             ("791", "CARGAS IMPUTABLES", "0", "0", "1000", "-1000", "", ""), ("7011", "VENTAS", "0", "0", "3000", "-3000", "", "3000")], cab)
    # B: la clase 9 figura como pérdida por naturaleza (gasto adicional) y no hay cuenta 79
    b = bal([("6311", "TRANSPORTE", "0", "1000", "0", "1000", "1000", ""), ("9511", "VENTAS FUNCION", "0", "1000", "0", "1000", "1000", ""),
             ("7011", "VENTAS", "0", "0", "3000", "-3000", "", "3000")], cab)
    p, _, _ = par_archivos(cliente, e, "ORIGEN_DESTINO", a, b, opciones={"destinos": {"94": "Administración", "95": "Ventas", "96": "Operaciones", "97": "Servicios"}})
    run = correr(cliente, e, p["id"])
    od = run["extra"]["origen_destino"]
    alertas_b = {x["tipo"] for x in od["fuentes"]["B"]["alertas"]}
    assert "CLASE_9_TRATADA_COMO_GASTO_ADICIONAL" in alertas_b                                                     # 21
    assert "OMISION_CUENTA_TRANSFERENCIA" in alertas_b                                                             # 22
    assert not od["fuentes"]["A"]["alertas"]
    assert D(od["fuentes"]["A"]["gasto_economico"]) == 1000                                                        # no se suman origen y destino
    assert od["diferencia_parametrizacion"] is True and {x["destino"] for x in od["comparacion_destinos"]} == {"Administración", "Ventas"}


# ===================================================================== 23 · parametrización sin error en el diario
def test_23_parametrizacion_sin_error_en_diario(cliente, emp):
    e = emp
    base = {"plan": {"6361": {"descripcion": "ENERGIA", "naturaleza": "D", "tipo_cuenta": "MOVIMIENTO", "destino_debe": "9411"}},
            "presentacion": {"94": {"linea": "GASTOS_ADMINISTRATIVOS"}, "95": {"linea": "GASTOS_VENTAS"}}}
    actual = json.loads(json.dumps(base))
    actual["plan"]["6361"]["destino_debe"] = "9511"
    actual["presentacion"]["94"]["linea"] = "GASTOS_VENTAS"
    a = cliente.post("/api/comparador/configuraciones", params=q(e), json={"tipo": "APROBADA", "nombre": "Aprobada 2025", "contenido": base}).json()
    b = cliente.post("/api/comparador/configuraciones", params=q(e), json={"tipo": "ACTUAL", "nombre": "Actual", "contenido": actual,
                                                                          "cambios_documentados": ["plan:6361"]}).json()
    p = proy(cliente, e, "PARAMETRIZACIONES", opciones={"snapshot_a": a["id"], "snapshot_b": b["id"]})
    run = correr(cliente, e, p["id"])
    difs = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/configuracion", params=q(e)).json()
    d1 = next(x for x in difs if x["clave"] == "6361")
    d2 = next(x for x in difs if x["clave"] == "94")
    assert d1["valor_a"] == "9411" and d1["valor_b"] == "9511" and d1["documentado"] is True
    assert d2["documentado"] is False and "no corresponde un asiento" in d2["recomendacion"]
    incs = cliente.get("/api/comparador/incidencias", params=q(e, project_id=p["id"])).json()["items"]
    assert [i["categoria"] for i in incs] == ["DIFERENCIA_PARAMETRIZACION"]                                         # solo el cambio no documentado
    # el diario no tiene error: balances idénticos; la presentación cambia sin generar asientos
    p2, fa, _ = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(BASE))
    assert all(r["clasificacion"] == "SIN_DIFERENCIA" for r in res(cliente, e, correr(cliente, e, p2["id"])["id"]).values())
    vid = cliente.get(f"/api/comparador/proyectos/{p2['id']}", params=q(e)).json()["fuentes"][0]["versiones"][0]["id"]
    sim = cliente.post("/api/comparador/presentacion/simular", params=q(e), json={"version_id": vid, "escenarios": [
        {"nombre": "Aprobada", "mapeo": {"70": "INGRESOS", "6311": "GASTOS_VENTAS", "6361": "GASTOS_ADMINISTRATIVOS", "79": "EXCLUIR", "9": "EXCLUIR"}},
        {"nombre": "Actual", "mapeo": {"70": "INGRESOS", "6311": "GASTOS_VENTAS", "6361": "GASTOS_VENTAS", "79": "EXCLUIR", "9": "EXCLUIR"}}]}).json()
    ap, ac = sim["escenarios"]
    assert sim["sin_asiento"] is True and D(ap["lineas"]["GASTOS_ADMINISTRATIVOS"]) == 300 and D(ac["lineas"]["GASTOS_ADMINISTRATIVOS"]) == 0
    assert D(ac["diferencias_vs_Aprobada"]["resultado_operativo"]) == 0                                             # misma utilidad, distinta presentación


# ===================================================================== 24–26 · periodos (sistema), ejercicios, base cero
def test_24_comparacion_mensual_con_datos_del_sistema(cliente, emp):
    e = emp
    importar_bytes(cliente, e, "apertura.csv", b"Cuenta;RUC;Debe;Haber\n104101;;10000;\n5011;;;10000\n", "SALDOS_INICIALES", periodo=0, ejercicio=2026)
    libro = (asiento("11", "M1", "15/01/2026", [("6311", "", {"debe": "400", "glosa": "FLETE"}), ("104101", "", {"haber": "400", "glosa": "PAGO"})])
             + asiento("11", "M2", "15/02/2026", [("6311", "", {"debe": "600", "glosa": "FLETE"}), ("104101", "", {"haber": "600", "glosa": "PAGO"})])
             + asiento("11", "M3", "16/02/2026", [("6361", "", {"debe": "90", "glosa": "LUZ"}), ("104101", "", {"haber": "90", "glosa": "PAGO"})]))
    importar_bytes(cliente, e, "diario.csv", csv_diario(libro), "DIARIO", periodo=None, ejercicio=2026)
    antes = _huella_lineas(e)
    p = proy(cliente, e, "PERIODOS", periodo=2, opciones={"medida": "MOVIMIENTO"})
    fuente(cliente, e, p["id"], "A", origen="SISTEMA", parametros={"ejercicio": 2026, "desde": 1, "hasta": 1})
    fuente(cliente, e, p["id"], "B", origen="SISTEMA", parametros={"ejercicio": 2026, "desde": 2, "hasta": 2})
    fuente(cliente, e, p["id"], "A", "DIARIO", origen="SISTEMA", parametros={"ejercicio": 2026, "desde": 1, "hasta": 12})
    run = correr(cliente, e, p["id"])
    h = {x["cuenta"]: x for x in run["extra"]["horizontal"]}
    assert D(h["6311"]["base"]) == 400 and D(h["6311"]["comparado"]) == 600 and D(h["6311"]["variacion_pct"]) == 50
    assert h["6361"]["clasificacion"] == "CUENTA_NUEVA" and h["6361"]["variacion_pct"] is None                       # 26 · base cero
    assert run["extra"]["advertencia_duracion"] == "Los periodos tienen distinto número de días (31 y 28)."
    assert {x["cuenta"] for x in run["extra"]["estacionalidad"]} >= {"6311"}
    assert _huella_lineas(e) == antes


def _huella_lineas(e):
    from app.core.database import SessionLocal
    with SessionLocal() as s:
        f = s.execute(text("SELECT id, cuenta, debe_mn, haber_mn FROM lineas_diario WHERE empresa_id=:e ORDER BY id"), {"e": e}).all()
        g = s.execute(text("SELECT id, cuenta, saldo_inicial_debe FROM saldos_cuenta WHERE empresa_id=:e ORDER BY id"), {"e": e}).all()
    return hashlib.sha256(repr((f, g)).encode()).hexdigest()


def test_25_26_comparacion_anual_horizontal_y_vertical(cliente, emp):
    e = emp
    a = bal([("104101", "BANCO", "0", "0", "0", "6000"), ("3341", "VEHICULOS", "0", "0", "0", "4000"), ("4212", "PROVEEDORES", "0", "0", "0", "-3000"),
             ("5011", "CAPITAL", "0", "0", "0", "-7000"), ("7011", "VENTAS", "0", "0", "0", "-10000"), ("6311", "TRANSPORTE", "0", "0", "0", "10000")])
    b = bal([("104101", "BANCO", "0", "0", "0", "9000"), ("3341", "VEHICULOS", "0", "0", "0", "3000"), ("4212", "PROVEEDORES", "0", "0", "0", "-5000"),
             ("5011", "CAPITAL", "0", "0", "0", "-7000"), ("7011", "VENTAS", "0", "0", "0", "-12000"), ("6311", "TRANSPORTE", "0", "0", "0", "11000"),
             ("6511", "SEGUROS", "0", "0", "0", "1000")])
    p, _, _ = par_archivos(cliente, e, "EJERCICIOS", a, b)
    run = correr(cliente, e, p["id"])
    h = {x["cuenta"]: x for x in run["extra"]["horizontal"]}
    assert D(h["4212"]["variacion_pct"]) == D("-66.67") and h["6511"]["variacion_pct"] is None and h["6511"]["clasificacion"] == "CUENTA_NUEVA"
    v = {x["rubro"]: x for x in run["extra"]["vertical"]["filas"]}
    assert D(v["ACTIVO_CORRIENTE"]["participacion_a"]) == 60 and D(v["ACTIVO_CORRIENTE"]["participacion_b"]) == 75 and D(v["ACTIVO_CORRIENTE"]["cambio_pp"]) == 15
    assert D(v["GASTOS"]["participacion_b"]) == D("100.00")


# ===================================================================== 27 · anexos
def test_27_anexos_igual_total_distinta_composicion(cliente, emp):
    e = emp
    cab = "Cuenta;RUC;Razon Social;Tipo Doc;Serie;Numero;Fecha Vencimiento;Saldo Pendiente"
    a = bal([("1212", "20111111111", "CLIENTE A", "01", "F001", "1", "15/01/2026", "700"), ("1212", "20222222222", "CLIENTE B", "01", "F001", "2", "20/12/2025", "300")], cab)
    b = bal([("1212", "20111111111", "CLIENTE A", "01", "F001", "1", "15/01/2026", "500"), ("1212", "20222222222", "CLIENTE B", "01", "F001", "2", "20/12/2025", "500")], cab)
    p, _, _ = par_archivos(cliente, e, "ANEXOS", a, b, contenido="ANEXO")
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert rs["1212"]["patron"] == "IGUAL_TOTAL_DISTINTA_COMPOSICION" and D(rs["1212"]["dif_sf"]) == 0 and rs["1212"]["clasificacion"] == "PENDIENTE_INVESTIGACION"
    docs = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/documentos", params=q(e, ocultar_coincidencias=True)).json()["items"]
    assert {d["tercero"] for d in docs} == {"20111111111", "20222222222"}
    assert "MAS_180" not in rs["1212"]["detalle"]["antiguedad"] and "31-90" in rs["1212"]["detalle"]["antiguedad"]


# ===================================================================== 28 · diferencias compensadas (neto cero) y migración
def test_28_diferencias_compensadas_y_auditoria_de_migracion(cliente, emp):
    e = emp
    b = [list(x) for x in BASE]
    b[4] = ["6311", "TRANSPORTE", "0", "1300", "0", "1300"]
    b[5] = ["6361", "ENERGIA", "0", "200", "0", "200"]
    m = cliente.post("/api/comparador/migraciones", params=q(e), json={"nombre": "Migración SAP → Proficont", "sistema_origen": "SAP", "sistema_destino": "PROFICONT",
                                                                       "modulos": ["CONTABILIDAD"], "transformaciones_documentadas": {"asientos": "CONSOLIDACION diaria"}},
                     headers=H(CONSULTOR)).json()
    p, _, _ = par_archivos(cliente, e, "MIGRACION", bal(BASE), bal(b), migration_id=m["id"])
    run = correr(cliente, e, p["id"])
    ind = run["indicadores"]
    assert D(str(ind["diferencia_neta"])) == 0 and D(str(ind["diferencia_bruta"])) == 200
    rs = res(cliente, e, run["id"])
    assert rs["6311"]["clasificacion"] == rs["6361"]["clasificacion"] == "RECLASIFICACION"                          # sugerida, sin compensar
    assert D(rs["6311"]["dif_sf"]) == 100 and D(rs["6361"]["dif_sf"]) == -100
    ctl = {x["control"]: x for x in run["extra"]["migracion"]["controles"]}
    assert ctl["Saldos finales (diferencia bruta por cuenta)"]["resultado"] == "DIFERENCIA"
    assert "neta de cero no valida" in ctl["Saldos finales (diferencia bruta por cuenta)"]["explicacion"]
    assert ctl["Cantidad de asientos"]["resultado"] == "NO_DISPONIBLE"
    mig = cliente.get("/api/comparador/migraciones", params=q(e)).json()[0]
    assert mig["validaciones"][0]["resumen"]["DIFERENCIA"] >= 1


# ===================================================================== saldos iniciales (cierre vs apertura)
def test_saldos_iniciales_cierre_vs_apertura(cliente, emp):
    e = emp
    cierre = bal([("104101", "BANCO", "0", "0", "0", "5000"), ("1212", "CLIENTES", "0", "0", "0", "2000"), ("4212", "PROVEEDORES", "0", "0", "0", "-1000"),
                  ("5011", "CAPITAL", "0", "0", "0", "-4000"), ("5911", "RESULTADOS ACUMULADOS", "0", "0", "0", "0"), ("7011", "VENTAS", "0", "0", "0", "-3000"),
                  ("6311", "TRANSPORTE", "0", "0", "0", "1000")])
    apertura = bal([("104101", "BANCO", "5000", "0", "0", "5000"), ("1212", "CLIENTES", "1500", "0", "0", "1500"), ("4212", "PROVEEDORES", "-2000", "0", "0", "-2000"),
                    ("5011", "CAPITAL", "-4000", "0", "0", "-4000"), ("5911", "RESULTADOS ACUMULADOS", "-2000", "0", "0", "-2000")])
    p, _, _ = par_archivos(cliente, e, "SALDOS_INICIALES", cierre, apertura, opciones={"cuenta_resultados": "5911"})
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert rs["5911"]["clasificacion"] == "SIN_DIFERENCIA"                    # resultado del ejercicio anterior (2 000) transferido
    assert "7011" not in rs or rs["7011"]["clasificacion"] == "SIN_DIFERENCIA"   # las cuentas de resultados abren en cero
    assert rs["1212"]["patron"] == "MIGRADO_PARCIALMENTE"
    assert rs["4212"]["patron"] == "IMPORTE_DUPLICADO" and rs["4212"]["clasificacion"] == "MOVIMIENTO_DUPLICADO_POTENCIAL"
    assert "transferido a 5911" in run["extra"]["notas"][0]


# ===================================================================== 29–30 · regularizaciones (fase 8)
def test_29_30_balance_ajustado_y_ajuste_ya_incluido(cliente, emp):
    e = emp
    importar_bytes(cliente, e, "plan.csv", b"Codigo;Descripcion;Movimiento\n104101;BANCO;S\n4699;OTRAS CXP;S\n6311;TRANSPORTE;S\n6361;ENERGIA;S\n5011;CAPITAL;S\n", "PLAN_CUENTAS")
    importar_bytes(cliente, e, "apertura.csv", b"Cuenta;RUC;Debe;Haber\n104101;;10000;\n5011;;;10000\n", "SALDOS_INICIALES", periodo=0, ejercicio=2026)
    importar_bytes(cliente, e, "diario.csv", csv_diario(asiento("11", "X1", "10/01/2026", [("6361", "", {"debe": "500", "glosa": "FLETE MAL REGISTRADO"}),
                                                                                         ("104101", "", {"haber": "500", "glosa": "PAGO"})])), "DIARIO", periodo=None, ejercicio=2026)
    r = cliente.post("/api/regularizacion/manual", params=q(e), json={"motor": "MANUAL", "ejercicio": 2026, "periodo": 1, "parametros": {
        "glosa": "Reclasificación de flete", "lineas": [{"cuenta": "6311", "debe": "500"}, {"cuenta": "6361", "haber": "500"}]}})
    assert r.status_code == 201, r.text
    # 29 · balance ajustado SIMULADO (propuestas) frente al original
    p = proy(cliente, e, "AJUSTES")
    fuente(cliente, e, p["id"], "A", origen="SISTEMA", parametros={"ejercicio": 2026, "desde": 1, "hasta": 1})
    fb = fuente(cliente, e, p["id"], "B", origen="AJUSTADO", parametros={"ejercicio": 2026, "desde": 1, "hasta": 1, "escenario": "PROPUESTOS"})
    assert fb["version"]["normalizacion"]["simulado"] is True and "SIMULADO" in fb["version"]["normalizacion"]["avisos"][0]
    run = correr(cliente, e, p["id"])
    rs = res(cliente, e, run["id"])
    assert D(rs["6311"]["dif_sf"]) == 500 and D(rs["6361"]["dif_sf"]) == -500
    aj = run["extra"]["ajustes"]
    assert aj["propuestas"][0]["contabilizado_confirmado"] is False and "no son saldos contabilizados" in aj["nota"]
    # 30 · el balance importado después ya incluye el ajuste: no se vuelve a sumar
    p2 = proy(cliente, e, "AJUSTES")
    fuente(cliente, e, p2["id"], "A", origen="SISTEMA", parametros={"ejercicio": 2026, "desde": 1, "hasta": 1})
    fb2 = fuente(cliente, e, p2["id"], "B")
    subir(cliente, e, fb2["id"], "balance_actualizado.csv", bal([("104101", "BANCO", "10000", "0", "500", "9500"), ("5011", "CAPITAL", "-10000", "0", "0", "-10000"),
                                                                 ("6311", "TRANSPORTE", "0", "500", "0", "500")]))
    run2 = correr(cliente, e, p2["id"])
    aj2 = run2["extra"]["ajustes"]
    assert aj2["propuestas"][0]["ya_incluido_en_importado"] is True
    c6311 = next(x for x in aj2["cuentas"] if x["cuenta"] == "6311")
    assert D(c6311["proyectado_sin_duplicar"]) == 500 and D(c6311["importado"]) == 500                              # no 1 000


# ===================================================================== 31 · subsanación de incidencias
def test_31_subsanacion_de_incidencias(cliente, emp):
    e = emp
    b = [x for x in BASE if x[0] != "4212"]
    p, _, fb = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(b))
    correr(cliente, e, p["id"])
    inc = next(i for i in cliente.get("/api/comparador/incidencias", params=q(e, project_id=p["id"])).json()["items"] if i["cuenta"] == "4212")
    assert inc["categoria"] == "MOVIMIENTO_OMITIDO" and inc["riesgo"] in ("ALTO", "CRITICO") and inc["causa_confirmada"] is None
    st = lambda est, u, **kw: cliente.post(f"/api/comparador/incidencias/{inc['id']}/estado", params=q(e), json={"estado": est, **kw}, headers=H(u))
    assert st("CONFIRMADO", AUDITOR).status_code == 422                                     # la causa sugerida no es una conclusión
    assert st("CONFIRMADO", AUDITOR, causa_confirmada="La cuenta 4212 no se exportó en el lote 3 de Proficont").status_code == 200
    sol = cliente.post(f"/api/comparador/incidencias/{inc['id']}/solicitar", params=q(e), json={"tipo": "REGULARIZACION"}).json()
    assert sol["clasificacion"] == "REQUIERE_ASIENTO"
    s8 = cliente.get("/api/regularizacion/solicitudes", params=q(e)).json()["items"]
    assert s8[0]["origen"] == "COMPARACION" and s8[0]["codigo"] == sol["solicitud"]
    assert st("EN_CORRECCION", CONTADOR).status_code == 200                                 # la solicitud registró la acción correctiva
    assert st("SUBSANADO", CONTADOR).status_code == 200
    r = st("VERIFICADO", AUDITOR)
    assert r.status_code == 422 and "nueva comparación" in r.json()["detail"]               # no se cierra sin verificar
    subir(cliente, e, fb["id"], "b_corregido.csv", bal(BASE))                               # el ERP corrige y se vuelve a comparar
    correr(cliente, e, p["id"])
    assert st("VERIFICADO", CONTADOR).status_code == 403                                    # quien subsanó no verifica
    assert st("VERIFICADO", AUDITOR).status_code == 200
    assert st("CERRADO", SUPERVISOR, comentario="Verificado con la ejecución posterior a la corrección").status_code == 200
    det = cliente.get(f"/api/comparador/incidencias/{inc['id']}", params=q(e)).json()
    assert [h["a_estado"] for h in det["historial"] if h["a_estado"]][-4:] == ["EN_CORRECCION", "SUBSANADO", "VERIFICADO", "CERRADO"]
    # si la diferencia reaparece, la incidencia se reabre (no se duplica)
    subir(cliente, e, fb["id"], "b_otra_vez.csv", bal(b))
    correr(cliente, e, p["id"])
    incs = [i for i in cliente.get("/api/comparador/incidencias", params=q(e, project_id=p["id"])).json()["items"] if i["cuenta"] == "4212"]
    assert len(incs) == 1 and incs[0]["estado"] == "REABIERTO"


# ===================================================================== 32–33 · exportaciones
def test_32_33_excel_y_pdf(cliente, emp):
    e = emp
    b = [list(x) for x in BASE if x[0] != "4212"]
    p, _, _ = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(b), nombre=("sap.csv", "proficont.csv"))
    run = correr(cliente, e, p["id"])
    x = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/excel", params=q(e))
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    from app.comparador.informes import HOJAS
    assert wb.sheetnames == [h[:31] for h in HOJAS] and len(wb.sheetnames) == 18
    ws = wb["Balance homologado"]
    assert ws.freeze_panes == "B5" and ws.auto_filter.ref.startswith("A4") and "sap.csv" in ws["A2"].value and "2026-01-31" in ws["A2"].value
    assert any(isinstance(c.value, str) and c.value.startswith("=SUBTOTAL(9,") for c in ws[ws.max_row])
    assert ws.conditional_formatting and "Dictamen" not in ws["A3"].value and "No constituye un dictamen" in ws["A3"].value
    inf = cliente.post(f"/api/comparador/ejecuciones/{run['id']}/informes", params=q(e), json={"tipo": "COMITE_MIGRACION"}).json()
    from app.comparador.informes import SECCIONES
    assert set(inf["contenido"]) == set(SECCIONES) and len(SECCIONES) == 23 and inf["version"] == 1
    assert "no constituye una opinión de auditoría" in inf["contenido"]["conclusiones"]
    assert "No se afirma integración nativa" in inf["contenido"]["sistemas"]["nota"]
    pdf = cliente.get(f"/api/comparador/informes/{inf['id']}/pdf", params=q(e))
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    inf2 = cliente.post(f"/api/comparador/ejecuciones/{run['id']}/informes", params=q(e), json={"tipo": "COMITE_MIGRACION"}).json()
    assert inf2["version"] == 2


# ===================================================================== 34 · procesamiento masivo
def test_34_procesamiento_masivo(cliente, emp, capsys):
    import time
    e = emp
    filas = [(f"{60000000 + i}", f"CUENTA {i}", "0", f"{i % 997 + 1}.00", "0", f"{i % 997 + 1}.00") for i in range(10000)]
    fb = list(filas)
    fb[10] = (fb[10][0], fb[10][1], "0", "1.00", "0", "1.00")
    t0 = time.perf_counter()
    p, _, _ = par_archivos(cliente, e, "BALANCES", bal(filas), bal(fb))
    t1 = time.perf_counter()
    run = correr(cliente, e, p["id"])
    t2 = time.perf_counter()
    assert run["indicadores"]["cuentas_comparadas"] == 10000 and run["indicadores"]["cuentas_con_diferencias"] == 1
    pag = cliente.get(f"/api/comparador/ejecuciones/{run['id']}/resultados", params=q(e, ocultar_coincidencias=True, por_pagina=50)).json()
    assert pag["total"] == 1
    with capsys.disabled():
        print(f"\n[volumen fase 9] 10 000 cuentas: importación de dos balances {t1 - t0:.1f} s · comparación {t2 - t1:.1f} s")


# ===================================================================== 35 · seguridad y trazabilidad
def test_35_seguridad_multiempresa_y_bitacora(cliente, emp):
    e = emp
    p, fa, _ = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(BASE))
    run = correr(cliente, e, p["id"])
    otra = cliente.post("/api/empresas", json={"ruc": "20100047218", "razon_social": "Otra SAC"}).json()["id"]
    cliente.post("/api/compensacion/roles", params=q(otra), json={"usuario": "intruso", "rol": "ADMINISTRADOR"}, headers=H("intruso"))
    assert cliente.get(f"/api/comparador/proyectos/{p['id']}", params=q(e), headers=H("intruso")).status_code == 403
    assert cliente.get(f"/api/comparador/proyectos/{p['id']}", params=q(otra), headers=H("intruso")).status_code == 404
    assert cliente.get(f"/api/comparador/ejecuciones/{run['id']}/resultados", params=q(otra), headers=H("intruso")).status_code == 404
    assert cliente.post("/api/comparador/proyectos", params=q(e), json={"tipo": "BALANCES"}, headers=H("carlos.consulta")).status_code == 403
    assert cliente.get("/api/comparador/tablero", params=q(e), headers=H("carlos.consulta")).status_code == 200
    # el archivo original se conserva intacto (hash)
    v = cliente.get(f"/api/comparador/proyectos/{p['id']}", params=q(e)).json()["fuentes"][0]["versiones"][0]
    orig = cliente.get(f"/api/comparador/fuentes/{fa['id']}/versiones/{v['id']}/original", params=q(e)).content
    assert hashlib.sha256(orig).hexdigest() == v["hash"] and orig == bal(BASE)
    b = cliente.get("/api/comparador/bitacora", params=q(e)).json()
    assert b["verificacion"]["integra"] and b["items"]
    from app.core.database import SessionLocal
    with SessionLocal() as s:
        with pytest.raises(Exception):
            s.execute(text("DELETE FROM comparison_audit_logs"))
            s.commit()
        s.rollback()


# ===================================================================== asistente, plantillas y formatos
def test_asistente_plantillas_y_formatos(cliente, emp):
    e = emp
    cat = cliente.get("/api/comparador/catalogo", params=q(e)).json()
    sap = next(x for x in cat["plantillas"] if x["nombre"].startswith("SAP vs Proficont"))
    assert sap["referencial"] is True and "no implica integración nativa" in sap["configuracion"]["nota"]
    p = proy(cliente, e, None, settings_id=sap["id"], nombre="Migración real")
    assert p["tipo"] == "ERP" and p["sistema_a"] == "SAP" and p["paso"] == 2
    cliente.patch(f"/api/comparador/proyectos/{p['id']}", params=q(e), json={"paso": 4})
    assert any(x["id"] == p["id"] and x["paso"] == 4 for x in cliente.get("/api/comparador/proyectos", params=q(e, pendientes=True)).json())   # retomable
    # SAP: columnas propias y saldo acumulado que incluye el arrastre; JSON y códigos con ceros a la izquierda
    sap_csv = ("Cuenta;Texto explicativo;Saldo arrastre;Período informe Debe;Período informe Haber;Saldo acumulado\n"
               "0104101;BANCO;1000;6000;2000;4000\n1212;CLIENTES;0;300;0;300\n").encode()
    fa = fuente(cliente, e, p["id"], "A", sistema="SAP")
    prev = cliente.post(f"/api/comparador/fuentes/{fa['id']}/vista-previa", params=q(e), files={"archivo": ("sap.csv", sap_csv)}).json()
    assert {"cuenta", "saldo_inicial", "movimiento_debe", "movimiento_haber", "saldo_final"} <= set(prev["mapeo_sugerido"])
    v = subir(cliente, e, fa["id"], "sap.csv", sap_csv, guardar_como="SAP balance mensual")
    n = v["normalizacion"]
    assert n["modo_movimientos"] == "ACUMULADO_INCLUYE_SI" and "no sumarlo dos veces" in n["avisos"][0]
    filas = cliente.get(f"/api/comparador/fuentes/{fa['id']}/versiones/{v['id']}/saldos", params=q(e)).json()["items"]
    banco = next(x for x in filas if x["cuenta"] == "0104101")
    assert D(banco["debe"]) == 5000 and D(banco["sf"]) == 4000
    js_ = json.dumps([{"cuenta": "0104101", "descripcion": "BANCOS", "saldo final": "4000"}]).encode()
    fb = fuente(cliente, e, p["id"], "B", sistema="PROFICONT")
    vb = subir(cliente, e, fb["id"], "proficont.json", js_)
    assert vb["formato"] == "JSON" and vb["registros"] == 1
    t = cliente.post(f"/api/comparador/proyectos/{p['id']}/plantilla", params=q(e), json={"nombre": "Mi comparación SAP"}).json()
    p2 = proy(cliente, e, None, settings_id=t["id"])
    assert p2["sistema_b"] == "PROFICONT"
    # tolerancias: la diferencia dentro de tolerancia sigue visible
    cliente.post("/api/comparador/tolerancias", params=q(e), json={"ambito": "GLOBAL", "monto": "50"}, headers=H(SUPERVISOR))
    bb = [list(x) for x in BASE]
    bb[5] = ["6361", "ENERGIA", "0", "330", "0", "330"]
    p3, _, _ = par_archivos(cliente, e, "BALANCES", bal(BASE), bal(bb))
    rs = res(cliente, e, correr(cliente, e, p3["id"])["id"], ocultar_coincidencias=True)
    assert rs["6361"]["clasificacion"] == "DENTRO_TOLERANCIA" and rs["6361"]["dentro_tolerancia"] is True
    # reclasificación documentada de una diferencia
    r = cliente.post(f"/api/comparador/resultados/{rs['6361']['id']}/clasificacion", params=q(e), json={"clasificacion": "ERROR_CONFIRMADO",
                                                                                                      "justificacion": "corto"}, headers=H(AUDITOR))
    assert r.status_code == 422
    r = cliente.post(f"/api/comparador/resultados/{rs['6361']['id']}/clasificacion", params=q(e), json={
        "clasificacion": "ERROR_CONFIRMADO", "justificacion": "Factura de energía registrada dos veces en Proficont", "causa_confirmada": "Duplicado"}, headers=H(AUDITOR))
    assert r.status_code == 200 and r.json()["clasificado_por"] == AUDITOR
    tab = cliente.get("/api/comparador/tablero", params=q(e)).json()
    assert tab["kpi"]["comparaciones"] >= 3 and "neta puede ser cero" in tab["nota"]
