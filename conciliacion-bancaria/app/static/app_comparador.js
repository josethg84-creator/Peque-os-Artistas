/* Fase 9 — Comparador contable inteligente 360 y auditoría de migraciones ERP: centro de comparaciones, asistente de 7 pasos
   (retomable), asistente de importación con vista previa y mapeo, editor de homologaciones, comparador de balances, explorador
   de diferencias (rastreo), comparador de movimientos, parametrizaciones y simulador de presentación, auditoría de migraciones,
   incidencias con flujo de subsanación, informes y exportaciones.
   Las sugerencias no son conclusiones: toda diferencia se muestra con su clasificación sugerida y su evidencia; nada modifica
   los balances originales ni genera asientos. Reutiliza app.js, app_contable.js (progreso), app_analisis.js (gráficos),
   app_compensacion.js (paginador) y app_anexos.js (bajar). */
"use strict";

const cz = { cat: null, f: { pagina: 1 }, run: null };
const EST_CZ = { DETECTADO: "b-warn", EN_REVISION: "b-info", CONFIRMADO: "b-err", JUSTIFICADO: "", ASIGNADO: "b-info", EN_CORRECCION: "b-warn",
  SUBSANADO: "b-info", VERIFICADO: "b-ok", CERRADO: "b-ok", REABIERTO: "b-err", DESCARTADO: "" };
const CLS_CZ = { SIN_DIFERENCIA: "b-ok", DENTRO_TOLERANCIA: "b-ok", DIFERENCIA_REDONDEO: "b-ok", DIFERENCIA_TEMPORAL: "b-info", DIFERENCIA_MONEDA: "b-info",
  DIFERENCIA_HOMOLOGACION: "b-warn", DIFERENCIA_ALCANCE: "b-info", DIFERENCIA_PARAMETRIZACION: "b-warn", MOVIMIENTO_OMITIDO: "b-err",
  MOVIMIENTO_DUPLICADO_POTENCIAL: "b-err", RECLASIFICACION: "b-warn", ERROR_CONFIRMADO: "b-err", PENDIENTE_INVESTIGACION: "b-warn" };
const pCZ = (x = {}) => ({ empresa_id: estado.empresaId, ...x });
const txCZ = (s) => esc(String(s ?? "").replace(/_/g, " ").toLowerCase());
const bdgCZ = (v, mapa) => `<span class="badge ${mapa[v] || ""}">${txCZ(v)}</span>`;
const puedeCZ = (a) => !!cz.cat?.permisos?.[a];
const nCZ = (v) => Number(v || 0);
const difCZ = (v) => `<td class="num ${nCZ(v) ? "dif-cz" : "sub"}">${num(v)}</td>`;

async function inicioCZ() {
  if (!requiereEmpresa()) return false;
  cz.cat = await vigente(api("/comparador/catalogo", { params: pCZ() }));
  return true;
}
function avisoCZ() {
  return `<div class="alerta alerta-warn" style="margin-bottom:10px">${esc(cz.cat.aviso)} Las causas mostradas son <b>sugeridas</b> hasta que un usuario autorizado las confirme.</div>`;
}
function cabCZ(t, s, acciones = "") {
  return `<div class="cab-vista"><div><h1>${t}</h1><p class="sub">${s}</p></div><div class="acciones" style="margin:0">${acciones}</div></div>`;
}
async function ejecutarCZ(pid, caja, forzar = false) {
  const r = await api(`/comparador/proyectos/${pid}/ejecutar`, { method: "POST", params: pCZ({ forzar }) });
  if (r.reutilizada) { toast("Sin cambios en datos, reglas ni configuración: se reutiliza la ejecución anterior.", "ok"); return r.run_id; }
  caja.innerHTML = barraProgreso(0, "En cola");
  caja.insertAdjacentHTML("beforeend", `<button class="btn btn-sm" id="cz-cancelar">Cancelar</button>`);
  $("#cz-cancelar")?.addEventListener("click", () => api(`/comparador/ejecuciones/${r.run_id}/cancelar`, { method: "POST", params: pCZ() }).catch((x) => toast(x.message, "err")));
  await esperarTrabajo(r.trabajo, (t) => { const b = caja.querySelector(".progreso"); if (b) { caja.querySelector(".progreso-barra").style.width = `${Math.max(2, t.progreso || 0)}%`; caja.querySelector(".progreso-txt").innerHTML = `<span>${esc(t.etapa || t.estado)}</span><b>${t.progreso || 0}%</b>`; } });
  return r.run_id;
}

// ------------------------------------------------------------------ dashboard ejecutivo
rutas["cmp"] = async () => {
  if (!(await inicioCZ())) return;
  const d = await vigente(api("/comparador/tablero", { params: pCZ() }));
  const k = d.kpi;
  const tile = (l, v, s = "") => `<div class="kpi"><div class="l">${l}</div><div class="v">${v ?? "—"}</div>${s ? `<div class="l">${s}</div>` : ""}</div>`;
  const barras = (o, color) => graficoBarras(Object.entries(o || {}).map(([e, v]) => ({ etiqueta: e, valor: Number(v) })), color ? { color } : {});
  vista().innerHTML = `${cabCZ("Comparador contable inteligente 360", "Balances, periodos, ERP, migraciones, parametrizaciones y anexos: diferencias explicadas con evidencia.",
      `<a class="btn btn-primario" href="#/cmp-nueva">Nueva comparación</a><a class="btn" href="#/cmp-centro">Centro de comparaciones</a>`)}
    ${avisoCZ()}
    <div class="grid grid-5">${tile("Comparaciones", k.comparaciones, `${k.ejecutadas} ejecutadas`)}${tile("Cuentas comparadas", k.cuentas_comparadas)}
      ${tile("Cuentas coincidentes", k.cuentas_coincidentes)}${tile("Cuentas con diferencias", k.cuentas_con_diferencias)}${tile("Sin equivalencia", k.cuentas_sin_equivalencia)}
      ${tile("Diferencia bruta", num(k.diferencia_bruta), "Σ |diferencia|")}${tile("Diferencia neta", num(k.diferencia_neta), "puede compensarse")}
      ${tile("Hallazgos críticos / altos", k.hallazgos_criticos)}${tile("Incidencias pendientes", k.incidencias_pendientes, `${k.incidencias_subsanadas} subsanadas`)}
      ${tile("Cobertura de homologación", k.cobertura_migracion == null ? "—" : `${k.cobertura_migracion}%`, "promedio de ejecuciones")}</div>
    <p class="sub">${esc(d.nota)}</p>
    <div class="grid grid-2" style="margin-top:12px">
      <div class="card"><h2>Diferencias por elemento</h2>${barras(d.por_elemento)}</div>
      <div class="card"><h2>Diferencias por cuenta</h2>${barras(d.por_cuenta, SERIES[1])}</div>
      <div class="card"><h2>Diferencias por sistema</h2>${barras(d.por_sistema, SERIES[2])}</div>
      <div class="card"><h2>Diferencias por centro de costo</h2>${barras(d.por_centro_costo, SERIES[3])}</div>
      <div class="card"><h2>Evolución de diferencias (bruta)</h2>${barras(d.evolucion)}</div>
      <div class="card"><h2>Estado de subsanación</h2>${graficoBarras(Object.entries(d.subsanacion).map(([e, n]) => ({ etiqueta: e.replace(/_/g, " "), valor: n })), { etiquetaValor: (v) => String(v) })}</div>
      <div class="card"><h2>Gastos (elemento 6) A vs B</h2>${graficoBarras([{ etiqueta: "Fuente A", valor: nCZ(d.gastos.A) }, { etiqueta: "Fuente B", valor: nCZ(d.gastos.B) }])}</div>
      <div class="card"><h2>Resultado del ejercicio por fuente</h2>${d.resultados.length ? `<div class="tabla-scroll"><table class="tabla"><thead><tr><th>Comparación</th><th>Fuente</th><th class="num">Por inventario</th><th class="num">Por naturaleza</th></tr></thead><tbody>
        ${d.resultados.flatMap((r) => ["a", "b"].map((l) => `<tr><td>${esc(r.proyecto)}</td><td>${l.toUpperCase()}</td><td class="num">${num(r[l]?.resultado_inventario)}</td><td class="num">${num(r[l]?.resultado_naturaleza)}</td></tr>`)).join("")}</tbody></table></div>` : '<div class="vacio">Sin datos</div>'}</div></div>
    <div class="card" style="margin-top:12px"><h2>Principales variaciones</h2>${d.principales_variaciones.length ? `<table class="tabla"><thead><tr><th>Comparación</th><th>Cuenta / categoría</th><th>Descripción</th><th class="num">Diferencia</th><th class="num">Var. %</th><th></th></tr></thead><tbody>
      ${d.principales_variaciones.map((x) => `<tr><td>${esc(x.proyecto)}</td><td><b>${esc(x.cuenta)}</b></td><td>${esc(x.descripcion || "")}</td>${difCZ(x.diferencia)}<td class="num">${x.var_pct == null ? "n.a." : num(x.var_pct)}</td>
        <td><a class="btn btn-sm" href="#/cmp-explorar?run=${x.run_id}&nivel=cuenta&clave=${x.resultado_id}">Rastrear</a></td></tr>`).join("")}</tbody></table>` : '<div class="vacio">Sin diferencias registradas</div>'}</div>`;
};

// ------------------------------------------------------------------ centro de comparaciones
rutas["cmp-centro"] = async () => {
  if (!(await inicioCZ())) return;
  const ps = await vigente(api("/comparador/proyectos", { params: pCZ() }));
  vista().innerHTML = `${cabCZ("Centro de comparaciones", "Comparaciones guardadas: se retoman en el paso donde quedaron.", '<a class="btn btn-primario" href="#/cmp-nueva">Nueva comparación</a>')}
    <div class="card">${ps.length ? `<div class="tabla-scroll"><table class="tabla"><thead><tr><th>Código</th><th>Nombre</th><th>Tipo</th><th>Sistemas</th><th>Periodo</th><th>Corte</th><th>Estado</th><th>Paso</th><th></th></tr></thead><tbody>
      ${ps.map((p) => `<tr><td><b>${esc(p.codigo)}</b></td><td>${esc(p.nombre)}</td><td>${txCZ(p.tipo)}</td><td>${esc(p.sistema_a || "—")} → ${esc(p.sistema_b || "—")}</td>
        <td>${p.periodo ? String(p.periodo).padStart(2, "0") + "/" : ""}${p.ejercicio || ""}</td><td>${fecha(p.fecha_corte)}</td><td>${txCZ(p.estado)}</td><td>${p.paso}/7 <small class="sub">${esc(p.paso_nombre || "")}</small></td>
        <td><a class="btn btn-sm" href="#/cmp-proyecto?id=${p.id}">${p.estado === "BORRADOR" ? "Retomar" : "Abrir"}</a></td></tr>`).join("")}</tbody></table></div>` : '<div class="vacio">Aún no hay comparaciones</div>'}</div>`;
};

// ------------------------------------------------------------------ nueva comparación (paso 1)
rutas["cmp-nueva"] = async () => {
  if (!(await inicioCZ())) return;
  const [sets, migs] = await vigente(Promise.all([api("/comparador/homologaciones", { params: pCZ() }), api("/comparador/migraciones", { params: pCZ() })]));
  const opt = (xs, sel) => xs.map((x) => `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
  vista().innerHTML = `${cabCZ("Nueva comparación", "Paso 1 de 7 · tipo de comparación y alcance.")}
    <div class="grid grid-2"><form class="card" id="cz-f"><h2>Selectores principales</h2>
      <div class="form-grid">
        <label>Plantilla <select name="settings_id"><option value="">(ninguna)</option>${cz.cat.plantillas.map((t) => `<option value="${t.id}">${esc(t.nombre)}${t.referencial ? " · referencial" : ""}</option>`).join("")}</select></label>
        <label>Tipo de comparación <select name="tipo"><option value="">(según plantilla)</option>${opt(cz.cat.tipos)}</select></label>
        <label>Nombre <input name="nombre" placeholder="p. ej. Migración SAP → Proficont enero"></label>
        <label>Sistema A <select name="sistema_a"><option value=""></option>${opt(cz.cat.sistemas)}</select></label>
        <label>Sistema B <select name="sistema_b"><option value=""></option>${opt(cz.cat.sistemas)}</select></label>
        <label>Ejercicio <input name="ejercicio" type="number" value="${new Date().getFullYear()}"></label>
        <label>Periodo <input name="periodo" type="number" min="0" max="13"></label>
        <label>Fecha de corte <input name="fecha_corte" type="date"></label>
        <label>Moneda <select name="moneda"><option>PEN</option><option>USD</option><option>EUR</option></select></label>
        <label>Nivel de cuenta <input name="nivel_cuenta" type="number" min="1" max="12" placeholder="todas"></label>
        <label>Centro de costo <input name="f_cc"></label><label>Proyecto <input name="f_proyecto"></label>
        <label>Unidad de negocio <input name="f_unidad"></label>
        <label>Tolerancia monetaria <input name="tolerancia_monto" value="0"></label><label>Tolerancia porcentual <input name="tolerancia_pct" placeholder="%"></label>
        <label>Conjunto de homologación <select name="mapping_set_id"><option value="">(identidad de códigos)</option>${sets.map((s) => `<option value="${s.id}">${esc(s.nombre)} (v${s.version_actual || 0})</option>`).join("")}</select></label>
        <label>Proyecto de migración <select name="migration_id"><option value=""></option>${migs.map((m) => `<option value="${m.id}">${esc(m.codigo)} ${esc(m.nombre)}</option>`).join("")}</select></label>
      </div><div class="acciones"><button class="btn btn-primario">Crear y continuar</button></div></form>
      <div class="card"><h2>Tipos disponibles</h2><p class="sub">ERP vs ERP, balances, periodos (mensual, trimestral, anual), ejercicios, planes de cuentas, anexos, movimientos, parametrizaciones, origen y destino, ajustes antes/después (fase 8), saldos iniciales, centros de costo, servicios en proceso y auditoría de migración.</p>
        <p class="sub">Las plantillas marcadas como <b>referenciales</b> (p. ej. SAP vs Proficont) proponen columnas habituales; no implican integración nativa con esos sistemas.</p></div></div>`;
  $("#cz-f").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const body = { filtros: { centro_costo: d.f_cc || undefined, proyecto: d.f_proyecto || undefined, unidad_negocio: d.f_unidad || undefined } };
    ["settings_id", "tipo", "nombre", "sistema_a", "sistema_b", "fecha_corte", "moneda", "tolerancia_monto", "tolerancia_pct"].forEach((k) => { if (d[k]) body[k] = d[k]; });
    ["ejercicio", "periodo", "nivel_cuenta", "mapping_set_id", "migration_id"].forEach((k) => { if (d[k]) body[k] = Number(d[k]); });
    try { const p = await api("/comparador/proyectos", { method: "POST", params: pCZ(), body }); toast(`Comparación ${p.codigo} creada`, "ok"); location.hash = `#/cmp-proyecto?id=${p.id}`; }
    catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ asistente de 7 pasos
function pasosCZ(p) {
  return `<div class="pasos-cz">${Object.entries(cz.cat.pasos).map(([n, t]) => `<button class="paso-cz ${Number(n) === p.paso ? "activo" : ""} ${Number(n) < p.paso ? "hecho" : ""}" data-paso="${n}"><b>${n}</b> ${esc(t)}</button>`).join("")}</div>`;
}
rutas["cmp-proyecto"] = async () => {
  if (!(await inicioCZ())) return;
  const id = Number(parametrosHash().id);
  const p = await vigente(api(`/comparador/proyectos/${id}`, { params: pCZ() }));
  const paso = Number(parametrosHash().paso || p.paso || 2);
  const cuerpo = await cuerpoPasoCZ(p, paso);
  vista().innerHTML = `${cabCZ(`${esc(p.codigo)} · ${esc(p.nombre)}`, `${txCZ(p.tipo)} · ${esc(p.sistema_a || "A")} → ${esc(p.sistema_b || "B")} · corte ${fecha(p.fecha_corte)}`,
      `<button class="btn" id="cz-plantilla">Guardar como plantilla</button>${p.ejecuciones.length ? `<a class="btn" href="#/cmp-resultados?run=${p.ejecuciones[0].id}">Últimos resultados</a>` : ""}`)}
    ${pasosCZ({ paso })}<div id="cz-paso">${cuerpo}</div>`;
  $$(".paso-cz").forEach((b) => b.addEventListener("click", async () => {
    const n = Number(b.dataset.paso);
    if (n === 1) return;
    try { await api(`/comparador/proyectos/${id}`, { method: "PATCH", params: pCZ(), body: { paso: n } }); } catch { /* el paso es solo navegación */ }
    location.hash = `#/cmp-proyecto?id=${id}&paso=${n}`;
  }));
  $("#cz-plantilla").addEventListener("click", async () => {
    const nombre = prompt("Nombre de la plantilla reutilizable");
    if (!nombre) return;
    try { await api(`/comparador/proyectos/${id}/plantilla`, { method: "POST", params: pCZ(), body: { nombre } }); toast("Plantilla guardada", "ok"); } catch (x) { toast(x.message, "err"); }
  });
  enlazarPasoCZ(p, paso);
};

async function cuerpoPasoCZ(p, paso) {
  if (paso === 2 || paso === 3) {
    const lado = paso === 2 ? "A" : "B";
    const fs = p.fuentes.filter((f) => f.lado === lado || (lado === "B" && f.lado > "B"));
    return `<div class="grid grid-2"><div class="card"><h2>Fuentes del lado ${lado}${lado === "B" ? " (y C, D…)" : ""}</h2>
      ${fs.length ? fs.map((f) => `<div class="fuente-cz"><b>${esc(f.lado)} · ${txCZ(f.contenido)}</b> <span class="sub">${txCZ(f.origen)} ${esc(f.sistema || "")}</span>
        ${f.versiones.length ? `<div class="sub">v${f.versiones[0].version} · ${esc(f.versiones[0].nombre_archivo || "datos del sistema")} · ${f.versiones[0].registros} registros · ${fechaHora(f.versiones[0].creado_en)}</div>` : '<div class="sub">sin datos</div>'}
        <div class="acciones">${["ARCHIVO", "PRESUPUESTO"].includes(f.origen) ? `<button class="btn btn-sm" data-imp="${f.id}">Importar archivo</button>` : `<button class="btn btn-sm" data-rec="${f.id}">Recargar del sistema</button>`}
        ${f.versiones[0]?.nombre_archivo ? `<button class="btn btn-sm" data-orig="${f.id}|${f.versiones[0].id}|${esc(f.versiones[0].nombre_archivo)}">Archivo original</button>` : ""}</div></div>`).join("") : '<div class="vacio">Sin fuentes</div>'}</div>
      <form class="card" id="cz-fuente"><h2>Agregar fuente</h2><div class="form-grid">
        <label>Lado <select name="lado">${(lado === "A" ? ["A"] : ["B", "C", "D"]).map((x) => `<option>${x}</option>`).join("")}</select></label>
        <label>Contenido <select name="contenido">${cz.cat.contenidos.filter((c) => c !== "CONFIG").map((c) => `<option>${c}</option>`).join("")}</select></label>
        <label>Origen <select name="origen">${cz.cat.origenes.map((c) => `<option>${c}</option>`).join("")}</select></label>
        <label>Sistema <select name="sistema"><option value=""></option>${cz.cat.sistemas.map((s) => `<option ${s === (lado === "A" ? p.sistema_a : p.sistema_b) ? "selected" : ""}>${s}</option>`).join("")}</select></label>
        <label>Ejercicio (sistema) <input name="ejercicio" type="number" value="${p.ejercicio || ""}"></label>
        <label>Desde periodo <input name="desde" type="number" value="${p.periodo || 1}"></label><label>Hasta periodo <input name="hasta" type="number" value="${p.periodo || 1}"></label>
        <label>Escenario (ajustado) <select name="escenario"><option></option><option>PROPUESTOS</option><option>APROBADOS</option><option>CONTABILIZADOS</option></select></label>
        <label>Lote (fase 2) <input name="lote_id" type="number"></label></div>
        <p class="sub">SISTEMA toma los datos ya cargados (fases 2–3); AJUSTADO simula el balance con las regularizaciones de la fase 8 (marcado como SIMULADO); LOTE usa un lote de importación concreto. Los datos se congelan en una versión: cambios posteriores no alteran la comparación.</p>
        <div class="acciones"><button class="btn btn-primario">Agregar fuente</button><button type="button" class="btn" id="cz-sig">Continuar al paso ${paso + 1}</button></div></form></div>`;
  }
  if (paso === 4) {
    const filas = p.fuentes.map((f) => { const v = f.versiones[0]; const n = v?.normalizacion || {};
      return `<tr><td><b>${esc(f.lado)}</b></td><td>${txCZ(f.contenido)}</td><td>${v ? `v${v.version}` : "—"}</td><td class="num">${v?.registros ?? "—"}</td>
        <td>${n.alcance ? `<span class="badge ${n.alcance === "COMPLETO" ? "b-ok" : "b-warn"}">${txCZ(n.alcance)}</span>` : ""}${n.simulado ? ' <span class="badge b-warn">simulado</span>' : ""}</td>
        <td>${esc(n.modo_movimientos || "")}</td><td class="num">${n.total_debe ? num(n.total_debe) : "—"}</td><td class="num">${n.total_haber ? num(n.total_haber) : "—"}</td>
        <td><small>${[...(n.avisos || []), n.nota_alcance].filter(Boolean).map(esc).join("<br>")}${(n.duplicadas || []).length ? `<br>Duplicadas: ${esc(n.duplicadas.join(", "))}` : ""}${(n.agregados || []).length ? `<br>Cuentas título excluidas: ${n.agregados.length}` : ""}</small></td>
        <td>${v && f.contenido === "BALANCE" ? `<button class="btn btn-sm" data-ver="${f.id}|${v.id}">Ver normalizado</button>` : ""}</td></tr>`; }).join("");
    return `<div class="card"><h2>Validación y normalización</h2><p class="sub">Los archivos originales se conservan intactos (hash); se comparan versiones normalizadas: códigos con ceros a la izquierda, importes decimales, saldo inicial separado de los movimientos del periodo (nunca se suma dos veces) y cuentas título excluidas.</p>
      <div class="tabla-scroll"><table class="tabla"><thead><tr><th>Lado</th><th>Contenido</th><th>Versión</th><th class="num">Registros</th><th>Alcance</th><th>Movimientos</th><th class="num">Debe</th><th class="num">Haber</th><th>Avisos</th><th></th></tr></thead><tbody>${filas}</tbody></table></div>
      <div id="cz-normal"></div><div class="acciones"><button class="btn btn-primario" id="cz-sig">Continuar</button></div></div>`;
  }
  if (paso === 5) {
    const sets = await api("/comparador/homologaciones", { params: pCZ() });
    return `<div class="card"><h2>Homologación de cuentas y dimensiones</h2>
      <p class="sub">${p.mapping_set_id ? "Conjunto asignado: <b>" + esc(sets.find((s) => s.id === p.mapping_set_id)?.nombre || p.mapping_set_id) + "</b>." : "Sin conjunto: se comparan códigos idénticos (mismo plan de cuentas)."} Las cuentas sin equivalencia aprobada se muestran como tales; nunca se ocultan.</p>
      <div class="form-grid"><label>Conjunto de homologación <select id="cz-set"><option value="">(identidad de códigos)</option>${sets.map((s) => `<option value="${s.id}" ${s.id === p.mapping_set_id ? "selected" : ""}>${esc(s.nombre)} · ${s.reglas.filter((r) => r.estado === "APROBADA").length} reglas aprobadas</option>`).join("")}</select></label>
      <label class="check"><input type="checkbox" id="cz-ident" ${p.opciones.identidad !== false ? "checked" : ""}> Tratar códigos idénticos como la misma cuenta</label></div>
      <div class="acciones"><button class="btn" id="cz-guardar-set">Guardar</button><a class="btn" href="#/cmp-homologacion?proyecto=${p.id}${p.mapping_set_id ? `&set=${p.mapping_set_id}` : ""}">Abrir editor de homologaciones</a><button class="btn btn-primario" id="cz-sig">Continuar</button></div></div>`;
  }
  if (paso === 6) {
    const tols = await api("/comparador/tolerancias", { params: pCZ() });
    return `<div class="grid grid-2"><form class="card" id="cz-reglas"><h2>Reglas de la comparación</h2><div class="form-grid">
        <label>Tolerancia monetaria <input name="tolerancia_monto" value="${esc(p.tolerancia_monto)}"></label><label>Tolerancia % <input name="tolerancia_pct" value="${esc(p.tolerancia_pct ?? "")}"></label>
        <label>Medida (periodos) <select name="medida"><option ${p.opciones.medida === "SALDO" ? "selected" : ""}>SALDO</option><option ${p.opciones.medida === "MOVIMIENTO" ? "selected" : ""}>MOVIMIENTO</option></select></label>
        <label>Días de corte (movimientos) <input name="dias" type="number" value="${p.opciones.dias ?? 5}"></label>
        <label>Cuenta de resultados acumulados <input name="cuenta_resultados" value="${esc(p.opciones.cuenta_resultados || "")}" placeholder="p. ej. 5911"></label>
        <label>Destinos (clase 9) <input name="destinos" value="${esc(Object.keys(p.opciones.destinos || {}).join(",") || "94,95,96,97")}"></label></div>
        <p class="sub">Las diferencias dentro de tolerancia siguen visibles; la diferencia bruta y la neta se muestran por separado y nunca se compensan sin justificación.</p>
        <div class="acciones"><button class="btn btn-primario">Guardar y continuar</button></div></form>
      <div class="card"><h2>Tolerancias y materialidad vigentes (empresa)</h2>${tols.length ? `<table class="tabla"><thead><tr><th>Ámbito</th><th>Clave</th><th class="num">Monto</th><th class="num">%</th></tr></thead><tbody>${tols.map((t) => `<tr><td>${txCZ(t.ambito)}</td><td>${esc(t.clave)}</td><td class="num">${num(t.monto)}</td><td class="num">${t.porcentaje ?? "—"}</td></tr>`).join("")}</tbody></table>` : '<div class="vacio">Sin tolerancias específicas</div>'}
        <a class="btn btn-sm" href="#/cmp-config">Configurar</a></div></div>`;
  }
  return `<div class="card"><h2>Ejecución y resultados</h2><p class="sub">La comparación se procesa en segundo plano por lotes; puede cancelarse y reintentarse. Si los datos, reglas y configuración no cambiaron se reutiliza la ejecución anterior.</p>
    <div class="acciones"><button class="btn btn-primario" id="cz-ejecutar">Ejecutar comparación</button><button class="btn" id="cz-forzar">Forzar nueva ejecución</button></div><div id="cz-prog"></div>
    ${p.ejecuciones.length ? `<table class="tabla"><thead><tr><th>#</th><th>Estado</th><th>Etapa</th><th class="num">Duración</th><th>Usuario</th><th>Fecha</th><th></th></tr></thead><tbody>${p.ejecuciones.map((r) => `<tr><td>${r.numero}</td><td>${txCZ(r.estado_proceso)}</td><td><small>${esc(r.error || r.etapa || "")}</small></td>
      <td class="num">${r.duracion_ms != null ? (r.duracion_ms / 1000).toFixed(1) + " s" : "—"}</td><td>${esc(r.usuario)}</td><td>${fechaHora(r.creado_en)}</td>
      <td>${["COMPLETADO", "REUTILIZADA"].includes(r.estado_proceso) ? `<a class="btn btn-sm" href="#/cmp-resultados?run=${r.id}">Resultados</a>` : ["ERROR", "CANCELADO"].includes(r.estado_proceso) ? `<button class="btn btn-sm" data-reint="${r.id}">Reintentar</button>` : ""}</td></tr>`).join("")}</tbody></table>` : ""}</div>`;
}

function enlazarPasoCZ(p, paso) {
  const ir = (n) => api(`/comparador/proyectos/${p.id}`, { method: "PATCH", params: pCZ(), body: { paso: n } }).then(() => { location.hash = `#/cmp-proyecto?id=${p.id}&paso=${n}`; }).catch((x) => toast(x.message, "err"));
  $("#cz-sig")?.addEventListener("click", () => ir(Math.min(7, paso + 1)));
  $("#cz-fuente")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const parametros = {};
    ["ejercicio", "desde", "hasta", "lote_id"].forEach((k) => { if (d[k]) parametros[k] = Number(d[k]); });
    if (d.escenario) parametros.escenario = d.escenario;
    try { await api(`/comparador/proyectos/${p.id}/fuentes`, { method: "POST", params: pCZ(), body: { lado: d.lado, contenido: d.contenido, origen: d.origen, sistema: d.sistema || null, parametros } });
      toast("Fuente agregada", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-imp]").forEach((b) => b.addEventListener("click", () => importarCZ(Number(b.dataset.imp))));
  $$("[data-rec]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/comparador/fuentes/${b.dataset.rec}/recargar`, { method: "POST", params: pCZ() }); toast("Nueva versión tomada del sistema", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  }));
  $$("[data-orig]").forEach((b) => b.addEventListener("click", () => { const [f, v, n] = b.dataset.orig.split("|"); bajar(`/comparador/fuentes/${f}/versiones/${v}/original`, pCZ(), n).catch((x) => toast(x.message, "err")); }));
  $$("[data-ver]").forEach((b) => b.addEventListener("click", async () => {
    const [f, v] = b.dataset.ver.split("|");
    const r = await api(`/comparador/fuentes/${f}/versiones/${v}/saldos`, { params: pCZ({ por_pagina: 300 }) });
    $("#cz-normal").innerHTML = `<h3>Saldos normalizados (${r.total})</h3><div class="tabla-scroll alto-cz"><table class="tabla congelada-cz"><thead><tr><th>Cuenta</th><th>Descripción</th><th class="num">SI</th><th class="num">Debe</th><th class="num">Haber</th><th class="num">SF</th><th>Moneda</th><th>CC</th><th>Fila</th><th>Título</th></tr></thead><tbody>
      ${r.items.map((x) => `<tr class="${x.es_agregado ? "sub" : ""}"><td><code>${esc(x.cuenta)}</code></td><td>${esc(x.descripcion || "")}</td><td class="num">${num(x.si)}</td><td class="num">${num(x.debe)}</td><td class="num">${num(x.haber)}</td><td class="num">${num(x.sf)}</td><td>${esc(x.moneda || "")}</td><td>${esc(x.centro_costo || "")}</td><td>${x.fila ?? ""}</td><td>${x.es_agregado ? "sí" : ""}</td></tr>`).join("")}</tbody></table></div>`;
  }));
  $("#cz-guardar-set")?.addEventListener("click", async () => {
    try { await api(`/comparador/proyectos/${p.id}`, { method: "PATCH", params: pCZ(), body: { mapping_set_id: $("#cz-set").value ? Number($("#cz-set").value) : null, opciones: { identidad: $("#cz-ident").checked } } });
      toast("Homologación asignada", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $("#cz-reglas")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const destinos = Object.fromEntries((d.destinos || "").split(",").map((x) => x.trim()).filter(Boolean).map((x) => [x, (p.opciones.destinos || {})[x] || x]));
    try { await api(`/comparador/proyectos/${p.id}`, { method: "PATCH", params: pCZ(), body: { tolerancia_monto: d.tolerancia_monto || "0", tolerancia_pct: d.tolerancia_pct || null,
      opciones: { medida: d.medida, dias: Number(d.dias || 5), cuenta_resultados: d.cuenta_resultados || null, destinos } } }); ir(7); } catch (x) { toast(x.message, "err"); }
  });
  const lanzar = async (forzar) => {
    try { const rid = await ejecutarCZ(p.id, $("#cz-prog"), forzar); toast("Comparación completada", "ok"); location.hash = `#/cmp-resultados?run=${rid}`; }
    catch (x) { $("#cz-prog").innerHTML = `<div class="alerta alerta-err">${esc(x.message)}</div>`; }
  };
  $("#cz-ejecutar")?.addEventListener("click", () => lanzar(false));
  $("#cz-forzar")?.addEventListener("click", () => lanzar(true));
  $$("[data-reint]").forEach((b) => b.addEventListener("click", async () => {
    try { const r = await api(`/comparador/ejecuciones/${b.dataset.reint}/reintentar`, { method: "POST", params: pCZ() });
      $("#cz-prog").innerHTML = barraProgreso(0, "En cola"); await esperarTrabajo(r.trabajo, (t) => { $("#cz-prog").innerHTML = barraProgreso(t.progreso || 0, t.etapa || t.estado); }); navegar(); }
    catch (x) { toast(x.message, "err"); }
  }));
}

// ------------------------------------------------------------------ asistente de importación (vista previa, mapeo, plantilla)
async function importarCZ(fid) {
  const m = abrirModal("Asistente de importación", `<form id="cz-imp"><label>Archivo (XLSX, XLS, CSV, TXT o JSON) <input type="file" name="archivo" required accept=".xlsx,.xls,.csv,.txt,.json"></label>
    <div id="cz-prev"></div></form>`);
  const inp = m.querySelector("input[type=file]");
  inp.addEventListener("change", async () => {
    const fd = new FormData(); fd.append("archivo", inp.files[0]);
    try {
      const v = await api(`/comparador/fuentes/${fid}/vista-previa`, { method: "POST", params: pCZ(), form: fd });
      const opcCol = (sel) => `<option value="">(sin columna)</option>` + v.columnas.map((c, i) => `<option value="${i}" ${sel === i ? "selected" : ""}>${esc(c)}</option>`).join("");
      $("#cz-prev").innerHTML = `<p class="sub">Formato ${esc(v.formato)} · ${v.filas} filas · encabezado en la fila ${v.encabezado.fila + 1}${v.plantilla ? ` · plantilla «${esc(v.plantilla)}»` : ""}</p>
        <div class="tabla-scroll"><table class="tabla"><thead><tr>${v.columnas.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${v.muestra.map((f) => `<tr>${f.map((c) => `<td><small>${esc(c)}</small></td>`).join("")}</tr>`).join("")}</tbody></table></div>
        <h3>Mapeo de campos</h3><div class="form-grid">${v.campos.map((c) => `<label>${esc(c)} ${v.confianza[c] != null ? `<small class="sub">(${v.confianza[c]}%)</small>` : ""}<select data-campo="${esc(c)}">${opcCol(v.mapeo_sugerido[c])}</select></label>`).join("")}</div>
        <div class="form-grid"><label>Movimientos del archivo <select name="movimientos"><option value="AUTO">Detectar</option><option value="PERIODO">Solo del periodo</option><option value="ACUMULADO_INCLUYE_SI">Acumulados (incluyen saldo inicial)</option></select></label>
          <label>Separador decimal <select name="separador_decimal"><option>AUTO</option><option value=".">Punto</option><option value=",">Coma</option></select></label>
          <label>Guardar mapeo como plantilla <input name="guardar_como" placeholder="nombre (opcional)"></label></div>
        <div class="acciones"><button class="btn btn-primario">Importar</button></div>`;
    } catch (x) { $("#cz-prev").innerHTML = `<div class="alerta alerta-err">${esc(x.message)}</div>`; }
  });
  $("#cz-imp").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const mapeo = {};
    $$("[data-campo]", ev.target).forEach((s) => { if (s.value !== "") mapeo[s.dataset.campo] = Number(s.value); });
    const d = datosForm(ev.target);
    const fd = new FormData(); fd.append("archivo", inp.files[0]); fd.append("mapeo", JSON.stringify(mapeo));
    fd.append("opciones", JSON.stringify({ movimientos: d.movimientos, separador_decimal: d.separador_decimal }));
    if (d.guardar_como) fd.append("guardar_como", d.guardar_como);
    try { const r = await api(`/comparador/fuentes/${fid}/importar`, { method: "POST", params: pCZ(), form: fd });
      cerrarModal(); toast(`Versión ${r.version}: ${r.registros} registros${(r.normalizacion.avisos || []).length ? " · " + r.normalizacion.avisos[0] : ""}`, "ok"); navegar(); }
    catch (x) { toast(x.message, "err"); }
  });
}

// ------------------------------------------------------------------ editor de homologaciones
rutas["cmp-homologacion"] = async () => {
  if (!(await inicioCZ())) return;
  const q = parametrosHash();
  const sets = await vigente(api("/comparador/homologaciones", { params: pCZ() }));
  const s = sets.find((x) => x.id === Number(q.set)) || sets[0];
  const proyectos = await vigente(api("/comparador/proyectos", { params: pCZ() }));
  const pid = Number(q.proyecto) || null;
  let sug = null;
  if (s && pid) sug = await vigente(api(`/comparador/homologaciones/${s.id}/sugerencias`, { params: pCZ({ project_id: pid }) })).catch(() => null);
  const rel = (r) => `${r.cuentas_origen.map(esc).join(" + ")} → ${r.cuentas_destino.map(esc).join(" + ")}`;
  vista().innerHTML = `${cabCZ("Editor de homologaciones", "Equivalencias entre planes de cuentas: uno a uno, uno a varios, varios a uno y varios a varios (con justificación).",
      `<button class="btn" id="cz-nuevo-set">Nuevo conjunto</button>`)}
    <div class="ctx-bar"><label>Conjunto <select id="cz-sel-set">${sets.map((x) => `<option value="${x.id}" ${x.id === s?.id ? "selected" : ""}>${esc(x.nombre)} · v${x.version_actual || 0}</option>`).join("")}</select></label>
      <label>Proyecto (valida cuentas) <select id="cz-sel-p"><option value=""></option>${proyectos.map((p) => `<option value="${p.id}" ${p.id === pid ? "selected" : ""}>${esc(p.codigo)} ${esc(p.nombre)}</option>`).join("")}</select></label></div>
    ${s ? `<div class="grid grid-2"><form class="card" id="cz-regla"><h2>Nueva equivalencia</h2><div class="form-grid">
        <label>Cuentas origen (A) <input name="a" placeholder="631101, 631102" required></label><label>Cuentas destino (B) <input name="b" placeholder="631100" required></label>
        <label>Distribución (uno a varios) <select name="dist"><option value="">—</option><option>PORCENTAJE</option><option>PENDIENTE</option></select></label>
        <label>Porcentajes <input name="pct" placeholder="63611:60, 63612:40"></label>
        <label>Vigente desde <input type="date" name="desde"></label><label>Vigente hasta <input type="date" name="hasta"></label>
        <label>Responsable <input name="resp"></label><label>Justificación <input name="just" placeholder="obligatoria para varios a varios"></label></div>
        <div class="acciones"><button class="btn btn-primario" ${puedeCZ("homologar") ? "" : "disabled"}>Registrar (queda pendiente de aprobación)</button></div></form>
      <div class="card"><h2>Sugerencias automáticas</h2>${sug ? `<p class="sub">${esc(sug.nota)}</p>
        <div class="tabla-scroll alto-cz"><table class="tabla"><thead><tr><th>A</th><th>B</th><th>Nivel</th><th class="num">Confianza</th><th>Motivos</th><th></th></tr></thead><tbody>
        ${[...sug.grupos, ...sug.sugerencias].slice(0, 200).map((x, i) => `<tr><td>${x.a.map(esc).join(" + ")}</td><td>${x.b.map(esc).join(" + ")}</td><td>${txCZ(x.nivel || x.tipo)}</td><td class="num">${x.confianza}</td><td><small>${(x.motivos || []).map(esc).join("; ")}</small></td>
          <td><button class="btn btn-sm" data-sug="${i}" ${puedeCZ("homologar") ? "" : "disabled"}>Proponer</button></td></tr>`).join("")}</tbody></table></div>
        <p class="sub">${sug.sin_equivalencia.length} cuentas sin equivalencia sugerida: ${sug.sin_equivalencia.slice(0, 30).map((c) => esc(c.cuenta || c)).join(", ")}</p>` : '<div class="vacio">Elija un proyecto con fuentes cargadas para obtener sugerencias</div>'}</div></div>
      <div class="card" style="margin-top:12px"><h2>Reglas del conjunto (${s.reglas.length})</h2><div class="tabla-scroll"><table class="tabla"><thead><tr><th>#</th><th>Relación</th><th>Tipo</th><th>Distribución</th><th>Vigencia</th><th>Estado</th><th>Versión</th><th>Propuso</th><th>Aprobó</th><th></th></tr></thead><tbody>
        ${s.reglas.map((r) => `<tr><td>${r.id}</td><td><b>${rel(r)}</b>${r.justificacion ? `<br><small class="sub">${esc(r.justificacion)}</small>` : ""}${r.confianza != null ? `<br><small>sugerida · ${r.confianza}%</small>` : ""}</td><td>${txCZ(r.tipo)}</td>
          <td>${txCZ(r.regla_distribucion || "")}${Object.keys(r.porcentajes || {}).length ? `<br><small>${Object.entries(r.porcentajes).map(([k, v]) => `${esc(k)}: ${esc(v)}%`).join(", ")}</small>` : ""}</td>
          <td><small>${fecha(r.vigente_desde)} – ${r.vigente_hasta ? fecha(r.vigente_hasta) : "…"}</small></td><td>${txCZ(r.estado)}</td><td>${r.version_aprobada ?? ""}</td><td>${esc(r.usuario)}</td><td>${esc(r.aprobado_por || "")}</td>
          <td>${["PENDIENTE", "SUGERIDA"].includes(r.estado) && puedeCZ("aprobar_homologacion") ? `<button class="btn btn-sm" data-dec="${r.id}|APROBADA">Aprobar</button><button class="btn btn-sm" data-dec="${r.id}|RECHAZADA">Rechazar</button>` : ""}
            ${r.estado === "APROBADA" && puedeCZ("aprobar_homologacion") ? `<button class="btn btn-sm" data-dec="${r.id}|RETIRADA">Retirar</button>` : ""}</td></tr>`).join("")}</tbody></table></div>
        <p class="sub">Quien propone no aprueba. Aprobar o retirar crea una nueva versión del conjunto; las comparaciones registran la versión usada. Una cuenta de A solo puede estar en una regla aprobada (los importes no se duplican).</p></div>
      <div class="card" style="margin-top:12px"><h2>Homologación de dimensiones</h2>
        <table class="tabla"><thead><tr><th>Dimensión</th><th>Valor A</th><th>Valor B</th><th>Estado</th><th></th></tr></thead><tbody>${s.dimensiones.map((x) => `<tr><td>${txCZ(x.dimension)}</td><td>${esc(x.valor_a)}</td><td>${esc(x.valor_b)}</td><td>${txCZ(x.estado)}</td><td>${x.estado !== "APROBADA" && puedeCZ("aprobar_homologacion") ? `<button class="btn btn-sm" data-dim="${x.id}">Aprobar</button>` : ""}</td></tr>`).join("") || '<tr><td colspan="5" class="vacio">Sin reglas</td></tr>'}</tbody></table>
        <form id="cz-dimf" class="form-grid"><label>Dimensión <select name="dimension"><option>CENTRO_COSTO</option><option>PROYECTO</option><option>UNIDAD_NEGOCIO</option><option>TERCERO</option></select></label><label>Valor A <input name="valor_a" required></label><label>Valor B <input name="valor_b" required></label><label>Justificación <input name="justificacion"></label><button class="btn">Agregar</button></form></div>` : '<div class="vacio">Cree un conjunto de homologación</div>'}`;
  $("#cz-sel-set")?.addEventListener("change", (e) => { location.hash = `#/cmp-homologacion?set=${e.target.value}${pid ? `&proyecto=${pid}` : ""}`; });
  $("#cz-sel-p")?.addEventListener("change", (e) => { location.hash = `#/cmp-homologacion?set=${s?.id || ""}&proyecto=${e.target.value}`; });
  $("#cz-nuevo-set").addEventListener("click", () => {
    const m = abrirModal("Nuevo conjunto de homologación", `<form id="cz-setf" class="form-grid"><label>Nombre <input name="nombre" required></label>
      <label>Sistema A <select name="sistema_a">${cz.cat.sistemas.map((x) => `<option>${x}</option>`).join("")}</select></label><label>Sistema B <select name="sistema_b">${cz.cat.sistemas.map((x) => `<option>${x}</option>`).join("")}</select></label><button class="btn btn-primario">Crear</button></form>`);
    m.querySelector("form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try { const x = await api("/comparador/homologaciones", { method: "POST", params: pCZ(), body: datosForm(ev.target) }); cerrarModal(); location.hash = `#/cmp-homologacion?set=${x.id}${pid ? `&proyecto=${pid}` : ""}`; } catch (e) { toast(e.message, "err"); }
    });
  });
  const lista = (t) => (t || "").split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean);
  const crear = async (body) => {
    try { await api(`/comparador/homologaciones/${s.id}/reglas`, { method: "POST", params: pCZ(), body: { project_id: pid, ...body } }); toast("Equivalencia registrada: pendiente de aprobación", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  };
  $("#cz-regla")?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const pct = d.pct ? Object.fromEntries(d.pct.split(",").map((x) => x.split(":").map((y) => y.trim()))) : null;
    crear({ cuentas_origen: lista(d.a), cuentas_destino: lista(d.b), regla_distribucion: d.dist || null, porcentajes: pct, vigente_desde: d.desde || null,
      vigente_hasta: d.hasta || null, responsable: d.resp || null, justificacion: d.just || null });
  });
  const todas = sug ? [...sug.grupos, ...sug.sugerencias] : [];
  $$("[data-sug]").forEach((b) => b.addEventListener("click", () => { const x = todas[Number(b.dataset.sug)];
    crear({ cuentas_origen: x.a, cuentas_destino: x.b, sugerida: true, confianza: x.confianza, nivel_sugerencia: x.nivel, motivos: x.motivos }); }));
  $$("[data-dec]").forEach((b) => b.addEventListener("click", async () => {
    const [rid, dec] = b.dataset.dec.split("|");
    const comentario = prompt(`Comentario (${dec.toLowerCase()})`);
    if (comentario === null) return;
    try { await api(`/comparador/homologaciones/reglas/${rid}/decision`, { method: "POST", params: pCZ(), body: { decision: dec, comentario } }); toast("Decisión registrada", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  }));
  $$("[data-dim]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/comparador/homologaciones/dimensiones/${b.dataset.dim}/aprobar`, { method: "POST", params: pCZ() }); navegar(); } catch (x) { toast(x.message, "err"); }
  }));
  $("#cz-dimf")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api(`/comparador/homologaciones/${s.id}/dimensiones`, { method: "POST", params: pCZ(), body: datosForm(ev.target) }); navegar(); } catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ comparador de balances (resultados)
const PEST_CZ = [["cuentas", "Balance comparado"], ["ocho", "Ocho columnas"], ["movimientos", "Movimientos"], ["documentos", "Documentos y anexos"], ["validaciones", "Validaciones"], ["analisis", "Análisis y especializados"]];
rutas["cmp-resultados"] = async () => {
  if (!(await inicioCZ())) return;
  const q = parametrosHash();
  const run = await vigente(api(`/comparador/ejecuciones/${q.run}`, { params: pCZ() }));
  cz.run = run;
  const pest = q.vista || "cuentas";
  const ind = run.indicadores;
  const tile = (l, v, s = "") => `<div class="kpi"><div class="l">${l}</div><div class="v">${v ?? "—"}</div>${s ? `<div class="l" title="${esc(s)}">${esc(s).slice(0, 70)}</div>` : ""}</div>`;
  vista().innerHTML = `${cabCZ(`Resultados · ejecución #${run.numero}`, `${txCZ(run.estado_proceso)} · ${fechaHora(run.creado_en)} · homologación v${run.mapping_version ?? "—"}${run.extra.base_run_id ? " · reutiliza resultados anteriores" : ""}`,
      `<a class="btn" href="#/cmp-proyecto?id=${run.project_id}">Volver al asistente</a><a class="btn" href="#/cmp-explorar?run=${run.id}">Explorador de diferencias</a>
       <button class="btn" id="cz-xlsx" ${puedeCZ("exportar") ? "" : "disabled"}>Excel (18 hojas)</button><a class="btn" href="#/cmp-informes?run=${run.id}">Informes</a>`)}
    ${avisoCZ()}
    <div class="grid grid-5">${tile("Cuentas comparadas", ind.cuentas_comparadas)}${tile("Coincidentes", ind.cuentas_coincidentes)}${tile("Con diferencias", ind.cuentas_con_diferencias)}
      ${tile("Sin equivalencia", ind.cuentas_sin_equivalencia)}${tile("Diferencia bruta", num(ind.diferencia_bruta))}${tile("Diferencia neta", num(ind.diferencia_neta))}
      ${tile("Cobertura de homologación", ind.cobertura_homologacion?.valor == null ? "—" : ind.cobertura_homologacion.valor + "%", ind.cobertura_homologacion?.formula)}
      ${tile("Coincidencia de cuentas", ind.coincidencia_cuentas?.valor == null ? "—" : ind.coincidencia_cuentas.valor + "%", ind.coincidencia_cuentas?.formula)}
      ${tile("Coincidencia monetaria", ind.coincidencia_monetaria?.valor == null ? "—" : ind.coincidencia_monetaria.valor + "%", ind.coincidencia_monetaria?.formula)}
      ${ind.coincidencia_documentos ? tile("Coincidencia de documentos", ind.coincidencia_documentos.valor == null ? "—" : ind.coincidencia_documentos.valor + "%", ind.coincidencia_documentos.formula) : tile("Incidencias nuevas", ind.incidencias?.nuevas ?? 0)}</div>
    ${ind.nota ? `<p class="sub">${esc(ind.nota)}</p>` : ""}
    <div class="acciones">${PEST_CZ.map(([k, t]) => `<a class="btn btn-sm ${k === pest ? "btn-primario" : ""}" href="#/cmp-resultados?run=${run.id}&vista=${k}">${t}</a>`).join("")}</div><div id="cz-pest"></div>`;
  $("#cz-xlsx").addEventListener("click", () => bajar(`/comparador/ejecuciones/${run.id}/excel`, pCZ(), "comparacion.xlsx").catch((x) => toast(x.message, "err")));
  await ({ cuentas: pestCuentasCZ, ocho: pestOchoCZ, movimientos: pestMovsCZ, documentos: pestDocsCZ, validaciones: pestValCZ, analisis: pestAnalisisCZ }[pest] || pestCuentasCZ)(run, q);
};

async function pestCuentasCZ(run, q) {
  const f = { elemento: q.elemento || "", clasificacion: q.clasificacion || "", buscar: q.buscar || "", ocultar_coincidencias: q.ocultar === "1", orden: q.orden || "cuenta", pagina: Number(q.pagina || 1), por_pagina: 200 };
  const r = await vigente(api(`/comparador/ejecuciones/${run.id}/resultados`, { params: pCZ(f) }));
  const ir = (cambios) => { const n = { ...q, ...cambios }; location.hash = "#/cmp-resultados?" + new URLSearchParams(Object.entries(n).filter(([, v]) => v !== "" && v != null)); };
  const grupos = {};
  r.items.forEach((x) => (grupos[x.elemento] ||= []).push(x));
  const fila = (x) => `<tr class="cz-fila" data-id="${x.id}"><td class="col-fija"><b>${esc(x.categoria)}</b><br><small class="sub">${esc(x.descripcion || "")}</small></td>
    <td><small>${esc(x.cuentas_a || "—")}</small></td><td><small>${esc(x.cuentas_b || "—")}</small></td><td><small>${esc(x.regla || "")}</small></td>
    <td class="num">${num(x.si_a)}</td><td class="num">${num(x.si_b)}</td>${difCZ(x.dif_si)}<td class="num">${num(x.debe_a)}</td><td class="num">${num(x.debe_b)}</td>${difCZ(x.dif_debe)}
    <td class="num">${num(x.haber_a)}</td><td class="num">${num(x.haber_b)}</td>${difCZ(x.dif_haber)}<td class="num">${num(x.sf_a)}</td><td class="num">${num(x.sf_b)}</td>${difCZ(x.dif_sf)}
    <td class="num">${x.var_pct == null ? "n.a." : num(x.var_pct)}</td><td>${txCZ(x.estado)}</td><td>${bdgCZ(x.clasificacion, CLS_CZ)}${x.dentro_tolerancia ? ' <small class="sub">tolerancia</small>' : ""}${x.material ? ' <span class="badge b-err">material</span>' : ""}${x.patron ? `<br><small>${txCZ(x.patron)}</small>` : ""}</td>
    <td><small>${esc(x.causa_confirmada ? "Confirmada: " + x.causa_confirmada : x.causa_sugerida ? "Sugerida: " + x.causa_sugerida : "")}</small></td></tr>`;
  $("#cz-pest").innerHTML = `<div class="ctx-bar"><label>Elemento <select id="cz-el"><option value="">Todos</option>${Object.entries(cz.cat.elementos).map(([k, v]) => `<option value="${k}" ${k === f.elemento ? "selected" : ""}>${k} · ${esc(v)}</option>`).join("")}</select></label>
      <label>Clasificación <select id="cz-cl"><option value="">Todas</option>${cz.cat.clasificaciones.map((c) => `<option value="${c}" ${c === f.clasificacion ? "selected" : ""}>${txCZ(c)}</option>`).join("")}</select></label>
      <label>Orden <select id="cz-or"><option value="cuenta">Cuenta</option><option value="materialidad" ${f.orden === "materialidad" ? "selected" : ""}>Materialidad</option><option value="variacion" ${f.orden === "variacion" ? "selected" : ""}>Variación %</option></select></label>
      <label class="check"><input type="checkbox" id="cz-oc" ${f.ocultar_coincidencias ? "checked" : ""}> Ocultar coincidencias</label>
      <label>Buscar <input id="cz-bu" value="${esc(f.buscar)}" placeholder="cuenta o descripción"></label></div>
    <div class="tabla-scroll alto-cz"><table class="tabla congelada-cz"><thead><tr><th class="col-fija">Categoría homologada</th><th>Cuentas A</th><th>Cuentas B</th><th>Regla</th>
      <th class="num">SI A</th><th class="num">SI B</th><th class="num">Dif. SI</th><th class="num">Debe A</th><th class="num">Debe B</th><th class="num">Dif. debe</th><th class="num">Haber A</th><th class="num">Haber B</th><th class="num">Dif. haber</th>
      <th class="num">SF A</th><th class="num">SF B</th><th class="num">Dif. SF</th><th class="num">Var. %</th><th>Estado</th><th>Clasificación</th><th>Causa</th></tr></thead>
      <tbody>${Object.entries(grupos).map(([el, xs]) => `<tr class="grupo-cz" data-el="${el}"><td class="col-fija" colspan="20"><b>▾ Elemento ${el} · ${esc(cz.cat.elementos[el] || "")}</b> <small class="sub">${xs.length} categorías · bruta ${num(xs.reduce((a, x) => a + Math.abs(nCZ(x.dif_sf)), 0))} · neta ${num(xs.reduce((a, x) => a + nCZ(x.dif_sf), 0))}</small></td></tr>${xs.map(fila).join("")}`).join("") || '<tr><td colspan="20" class="vacio">Sin resultados</td></tr>'}</tbody></table></div>
    ${paginador(r.total, f.pagina, f.por_pagina, (n) => ir({ pagina: n }))}`;
  $("#cz-el").addEventListener("change", (e) => ir({ elemento: e.target.value, pagina: 1 }));
  $("#cz-cl").addEventListener("change", (e) => ir({ clasificacion: e.target.value, pagina: 1 }));
  $("#cz-or").addEventListener("change", (e) => ir({ orden: e.target.value }));
  $("#cz-oc").addEventListener("change", (e) => ir({ ocultar: e.target.checked ? "1" : "", pagina: 1 }));
  $("#cz-bu").addEventListener("change", (e) => ir({ buscar: e.target.value, pagina: 1 }));
  $$(".grupo-cz").forEach((g) => g.addEventListener("click", () => {
    let n = g.nextElementSibling; const ocultar = !g.classList.toggle("cerrado");
    while (n && !n.classList.contains("grupo-cz")) { n.hidden = !ocultar; n = n.nextElementSibling; }
  }));
  $$(".cz-fila").forEach((tr) => tr.addEventListener("click", () => detalleCZ(run, r.items.find((x) => String(x.id) === tr.dataset.id))));
}

function detalleCZ(run, x) {
  const m = abrirModal(`${x.categoria} · ${x.descripcion || ""}`, `<p>${bdgCZ(x.clasificacion, CLS_CZ)} ${x.patron ? txCZ(x.patron) : ""}</p>
    <p class="sub">${esc(x.causa_sugerida || "")}${x.causa_confirmada ? `<br><b>Causa confirmada:</b> ${esc(x.causa_confirmada)} (${esc(x.clasificado_por || "")})` : ""}</p>
    ${x.detalle?.distribucion ? `<h3>Distribución esperada</h3><table class="tabla"><tr><th>Cuenta B</th><th>%</th><th class="num">Esperado</th><th class="num">Registrado</th></tr>${x.detalle.distribucion.map((d) => `<tr><td>${esc(d.cuenta_b)}</td><td>${esc(d.porcentaje)}</td><td class="num">${num(d.esperado)}</td><td class="num">${num(d.registrado)}</td></tr>`).join("")}</table>` : ""}
    ${x.detalle?.pendiente_asignacion ? `<div class="alerta alerta-warn">${esc(x.detalle.pendiente_asignacion)}</div>` : ""}
    ${x.detalle?.antiguedad ? `<h3>Antigüedad</h3><pre>${esc(JSON.stringify(x.detalle.antiguedad, null, 1))}</pre>` : ""}
    <div class="acciones"><a class="btn" href="#/cmp-explorar?run=${run.id}&nivel=cuenta&clave=${x.id}">Rastrear hasta el origen</a></div>
    ${puedeCZ("clasificar") ? `<form id="cz-recl"><h3>Reclasificar (documentado)</h3><div class="form-grid"><label>Clasificación <select name="clasificacion">${cz.cat.clasificaciones.map((c) => `<option ${c === x.clasificacion ? "selected" : ""}>${c}</option>`).join("")}</select></label>
      <label>Justificación <input name="justificacion" required minlength="15"></label><label>Causa confirmada <input name="causa_confirmada"></label></div><button class="btn btn-primario">Guardar</button></form>` : ""}`);
  m.querySelector("#cz-recl")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api(`/comparador/resultados/${x.id}/clasificacion`, { method: "POST", params: pCZ(), body: datosForm(ev.target) }); cerrarModal(); toast("Clasificación registrada con su justificación", "ok"); navegar(); } catch (e) { toast(e.message, "err"); }
  });
}

async function pestOchoCZ(run) {
  const o8 = run.resumen.ocho_columnas || {};
  const res = run.resumen.resultado || {};
  const nombres = { saldo_deudor: "Saldo deudor", saldo_acreedor: "Saldo acreedor", inv_activo: "Inventario · activo", inv_pasivo: "Inventario · pasivo y patrimonio",
    nat_perdida: "Resultados por naturaleza · pérdidas", nat_ganancia: "Resultados por naturaleza · ganancias", fun_perdida: "Resultados por función · pérdidas", fun_ganancia: "Resultados por función · ganancias",
    sumas_debe: "Sumas debe", sumas_haber: "Sumas haber" };
  $("#cz-pest").innerHTML = Object.entries(o8).map(([par, t]) => `<div class="card"><h2>Balance de comprobación de ocho columnas · ${esc(par)}</h2>
      <table class="tabla"><thead><tr><th>Columna</th><th class="num">A</th><th class="num">B</th><th class="num">Diferencia</th></tr></thead><tbody>
      ${Object.entries(t).map(([k, v]) => `<tr><td>${esc(nombres[k] || txCZ(k))}</td><td class="num">${num(v.a)}</td><td class="num">${num(v.b)}</td>${difCZ(v.diferencia)}</tr>`).join("")}</tbody></table>
      ${res[par] ? `<h3>Resultado del ejercicio</h3><table class="tabla"><thead><tr><th>Fuente</th><th class="num">Por inventario</th><th class="num">Por naturaleza</th></tr></thead><tbody>
        ${["a", "b"].map((l) => `<tr><td>${l.toUpperCase()}</td><td class="num">${num(res[par][l]?.resultado_inventario)}</td><td class="num">${num(res[par][l]?.resultado_naturaleza)}</td></tr>`).join("")}</tbody></table>` : ""}
      <p class="sub">Alcance: A ${txCZ(run.resumen.alcance?.[par]?.a)} · B ${txCZ(run.resumen.alcance?.[par]?.b)}. Un balance que no cuadra no se fuerza; un balance que cuadra no prueba por sí solo una migración correcta.</p></div>`).join("") || '<div class="vacio">Sin balances de ocho columnas en este tipo de comparación</div>';
}

async function pestMovsCZ(run, q) {
  const pag = Number(q.pagina || 1);
  const r = await vigente(api(`/comparador/ejecuciones/${run.id}/movimientos`, { params: pCZ({ tipo: q.tipo || "", pagina: pag, por_pagina: 100 }) }));
  const lineas = (ls) => ls.map((l) => `<div><small>${esc(l.asiento || "")} ${fecha(l.fecha)} ${esc(l.cuenta)} ${num(nCZ(l.debe) - nCZ(l.haber))} <span class="sub">${esc(l.glosa || "")}</span></small></div>`).join("");
  $("#cz-pest").innerHTML = `<div class="ctx-bar"><label>Tipo <select id="cz-mt"><option value="">Todos</option>${["EXACTA", "UNO_A_VARIOS", "VARIOS_A_UNO", "SUGERIDA", "DUPLICADO", "SOLO_A", "SOLO_B"].map((t) => `<option ${t === q.tipo ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <span class="sub">Criterios: identificador de migración, referencia, documento + RUC + cuenta homologada, asiento + fecha + importe. Nunca se vincula solo por importe.</span></div>
    ${run.extra.movimientos ? `<p class="sub">${Object.entries(run.extra.movimientos).filter(([, v]) => typeof v !== "object").map(([k, v]) => `${txCZ(k)}: <b>${esc(v)}</b>`).join(" · ")}</p>` : ""}
    <div class="tabla-scroll alto-cz"><table class="tabla"><thead><tr><th>Tipo</th><th>Criterio</th><th class="num">Confianza</th><th>Categoría</th><th>Documento</th><th>Tercero</th><th>Líneas A</th><th>Líneas B</th><th class="num">Importe A</th><th class="num">Importe B</th><th class="num">Diferencia</th><th>Clasificación</th></tr></thead><tbody>
      ${r.items.map((m) => `<tr><td>${txCZ(m.tipo)}</td><td><small>${esc(m.criterio)}</small></td><td class="num">${m.confianza ?? ""}</td><td>${esc(m.categoria || "")}</td><td>${esc(m.documento || "")}</td><td>${esc(m.tercero || "")}</td>
        <td>${lineas(m.lineas_a)}</td><td>${lineas(m.lineas_b)}</td><td class="num">${num(m.importe_a)}</td><td class="num">${num(m.importe_b)}</td>${difCZ(m.diferencia)}<td>${m.clasificacion ? bdgCZ(m.clasificacion, CLS_CZ) : ""}</td></tr>`).join("") || '<tr><td colspan="12" class="vacio">Sin movimientos comparados (importe diarios en ambos lados)</td></tr>'}</tbody></table></div>
    ${paginador(r.total, pag, 100, (n) => { location.hash = `#/cmp-resultados?run=${run.id}&vista=movimientos&tipo=${q.tipo || ""}&pagina=${n}`; })}`;
  $("#cz-mt").addEventListener("change", (e) => { location.hash = `#/cmp-resultados?run=${run.id}&vista=movimientos&tipo=${e.target.value}`; });
}

async function pestDocsCZ(run, q) {
  const pag = Number(q.pagina || 1);
  const r = await vigente(api(`/comparador/ejecuciones/${run.id}/documentos`, { params: pCZ({ ocultar_coincidencias: q.ocultar === "1", pagina: pag, por_pagina: 100 }) }));
  $("#cz-pest").innerHTML = `<div class="ctx-bar"><label class="check"><input type="checkbox" id="cz-doc-oc" ${q.ocultar === "1" ? "checked" : ""}> Ocultar coincidencias</label></div>
    <div class="tabla-scroll alto-cz"><table class="tabla"><thead><tr><th>Ámbito</th><th>Categoría</th><th>Tercero</th><th>Documento / CC</th><th class="num">A</th><th class="num">B</th><th class="num">Diferencia</th><th>Estado</th></tr></thead><tbody>
      ${r.items.map((d) => `<tr><td>${txCZ(d.ambito)}</td><td>${esc(d.categoria || "")}</td><td>${esc(d.tercero || "")}</td><td>${esc(d.documento || "")}</td><td class="num">${num(d.importe_a)}</td><td class="num">${num(d.importe_b)}</td>${difCZ(d.diferencia)}<td>${txCZ(d.estado)}</td></tr>`).join("") || '<tr><td colspan="8" class="vacio">Sin documentos</td></tr>'}</tbody></table></div>
    ${paginador(r.total, pag, 100, (n) => { location.hash = `#/cmp-resultados?run=${run.id}&vista=documentos&ocultar=${q.ocultar || ""}&pagina=${n}`; })}`;
  $("#cz-doc-oc").addEventListener("change", (e) => { location.hash = `#/cmp-resultados?run=${run.id}&vista=documentos&ocultar=${e.target.checked ? "1" : ""}`; });
}

async function pestValCZ(run) {
  const mig = run.extra.migracion;
  $("#cz-pest").innerHTML = `<div class="card"><h2>Validaciones de los balances</h2><table class="tabla"><thead><tr><th>Fuente</th><th>Control</th><th>Resultado</th><th>Detalle</th></tr></thead><tbody>
      ${run.validaciones.map((v) => `<tr><td>${esc(v.fuente)}</td><td>${esc(v.control)}</td><td><span class="badge ${v.resultado === "OK" ? "b-ok" : v.resultado === "DIFERENCIA" ? "b-err" : ""}">${esc(v.resultado)}</span></td><td><small>${esc(v.detalle || "")}</small></td></tr>`).join("") || '<tr><td colspan="4" class="vacio">Sin validaciones</td></tr>'}</tbody></table></div>
    ${mig ? `<div class="card"><h2>Auditoría de migración</h2><table class="tabla"><thead><tr><th>Control</th><th class="num">Origen</th><th class="num">Destino</th><th class="num">Diferencia</th><th>Resultado</th><th>Explicación</th></tr></thead><tbody>
      ${mig.controles.map((c) => `<tr><td>${esc(c.control)}</td><td class="num">${esc(c.origen ?? "—")}</td><td class="num">${esc(c.destino ?? "—")}</td><td class="num">${esc(c.diferencia ?? "")}</td><td>${txCZ(c.resultado)}</td><td><small>${esc(c.explicacion || "")}</small></td></tr>`).join("")}</tbody></table></div>` : ""}`;
}

async function pestAnalisisCZ(run) {
  const e = run.extra;
  const partes = [];
  if (e.horizontal) partes.push(`<div class="card"><h2>Análisis horizontal (${txCZ(e.medida)})</h2>${e.advertencia_duracion ? `<div class="alerta alerta-warn">${esc(e.advertencia_duracion)}</div>` : ""}
    <div class="tabla-scroll alto-cz"><table class="tabla"><thead><tr><th>Cuenta</th><th class="num">Base</th><th class="num">Comparado</th><th class="num">Variación</th><th class="num">Var. %</th><th>Clasificación</th></tr></thead><tbody>
    ${e.horizontal.map((h) => `<tr><td>${esc(h.cuenta)} <small class="sub">${esc(h.descripcion || "")}</small></td><td class="num">${num(h.base)}</td><td class="num">${num(h.comparado)}</td>${difCZ(h.variacion)}<td class="num">${h.variacion_pct == null ? "n.a." : num(h.variacion_pct)}</td><td>${txCZ(h.clasificacion)}</td></tr>`).join("")}</tbody></table></div>
    <p class="sub">Base cero: el porcentaje no es aplicable (cuenta nueva). Con base negativa la variación se calcula sobre el valor absoluto de la base.</p></div>`);
  if (e.vertical) partes.push(`<div class="card"><h2>Análisis vertical</h2><table class="tabla"><thead><tr><th>Rubro</th><th class="num">A</th><th class="num">% A</th><th class="num">B</th><th class="num">% B</th><th class="num">Cambio (p.p.)</th></tr></thead><tbody>
    ${e.vertical.filas.map((v) => `<tr><td>${txCZ(v.rubro)}</td><td class="num">${num(v.a)}</td><td class="num">${num(v.participacion_a)}</td><td class="num">${num(v.b)}</td><td class="num">${num(v.participacion_b)}</td>${difCZ(v.cambio_pp)}</tr>`).join("")}</tbody></table></div>`);
  if (e.estacionalidad) partes.push(`<div class="card"><h2>Estacionalidad</h2>${graficoBarras(e.estacionalidad.map((x) => ({ etiqueta: `${x.cuenta} · ${x.periodo || ""}`, valor: nCZ(x.importe || x.valor) })))}</div>`);
  if (e.origen_destino) { const od = e.origen_destino;
    partes.push(`<div class="card"><h2>Origen y destino</h2>${Object.entries(od.fuentes).map(([l, f]) => `<h3>Fuente ${esc(l)}</h3><p class="sub">Gasto económico (origen): <b>${num(f.gasto_economico)}</b> · destinos: ${num(f.destinos)} · transferencia: ${num(f.transferencia)}</p>
      ${f.alertas.map((a) => `<div class="alerta alerta-warn"><b>${txCZ(a.tipo)}</b> ${esc(a.detalle || "")}</div>`).join("")}`).join("")}
      <table class="tabla"><thead><tr><th>Destino</th><th class="num">A</th><th class="num">B</th><th class="num">Diferencia</th></tr></thead><tbody>${(od.comparacion_destinos || []).map((d) => `<tr><td>${esc(d.destino)}</td><td class="num">${num(d.a)}</td><td class="num">${num(d.b)}</td>${difCZ(d.diferencia)}</tr>`).join("")}</tbody></table>
      <p class="sub">${esc(od.nota || "")}</p></div>`); }
  if (e.ajustes) partes.push(`<div class="card"><h2>Antes y después de regularizaciones</h2><p class="sub">${esc(e.ajustes.nota)}</p><table class="tabla"><thead><tr><th>Cuenta</th><th class="num">Original</th><th class="num">Ajuste</th><th class="num">Proyectado (sin duplicar)</th><th class="num">Importado</th></tr></thead><tbody>
    ${e.ajustes.cuentas.map((c) => `<tr><td>${esc(c.cuenta)}</td><td class="num">${num(c.original)}</td><td class="num">${num(c.ajuste)}</td><td class="num">${num(c.proyectado_sin_duplicar)}</td><td class="num">${num(c.importado)}</td></tr>`).join("")}</tbody></table></div>`);
  if (e.centros) partes.push(`<div class="card"><h2>Centros de costo</h2><p class="sub">Sin asignación de centro: A ${num(e.centros.sin_asignacion?.a)} · B ${num(e.centros.sin_asignacion?.b)}. El detalle por centro está en «Documentos y anexos».</p></div>`);
  if (e.notas) partes.push(`<div class="card"><h2>Notas</h2>${e.notas.map((n) => `<p>${esc(n)}</p>`).join("")}</div>`);
  if (e.auxiliares) partes.push(`<div class="card"><h2>Mayor vs registros auxiliares</h2><pre>${esc(JSON.stringify(e.auxiliares, null, 1))}</pre></div>`);
  $("#cz-pest").innerHTML = partes.join("") || '<div class="vacio">Sin análisis especializados para este tipo de comparación</div>';
}

// ------------------------------------------------------------------ explorador de diferencias (rastreo)
rutas["cmp-explorar"] = async () => {
  if (!(await inicioCZ())) return;
  const q = parametrosHash();
  const nivel = q.nivel || "balance";
  const r = await vigente(api(`/comparador/ejecuciones/${q.run}/rastreo`, { params: pCZ({ nivel, clave: q.clave || "" }) }));
  const migas = JSON.parse(almacen.leer("cz_migas", "[]") || "[]").filter((m) => m.run === q.run);
  const pos = migas.findIndex((m) => m.nivel === nivel && m.clave === (q.clave || ""));
  const nuevas = pos >= 0 ? migas.slice(0, pos + 1) : [...migas, { run: q.run, nivel, clave: q.clave || "", nombre: q.nombre || nivel }];
  almacen.guardar("cz_migas", JSON.stringify(nuevas));
  const link = (h) => `#/cmp-explorar?run=${q.run}&nivel=${h.nivel}&clave=${encodeURIComponent(h.clave)}&nombre=${encodeURIComponent(h.nombre)}`;
  const lineas = (ls, lado) => ls.length ? `<table class="tabla"><thead><tr><th>${lado}</th><th>Asiento</th><th>Fecha</th><th>Cuenta</th><th class="num">Debe</th><th class="num">Haber</th><th>Glosa</th><th>Origen</th></tr></thead><tbody>${ls.map((l) => `<tr><td></td><td>${esc(l.asiento || "")}</td><td>${fecha(l.fecha)}</td><td>${esc(l.cuenta)}</td><td class="num">${num(l.debe)}</td><td class="num">${num(l.haber)}</td><td><small>${esc(l.glosa || "")}</small></td><td><small>${esc(l.archivo)}${l.fila_archivo ? ` · fila ${l.fila_archivo}` : ""}${l.linea_id ? ` · línea ${l.linea_id}` : ""}</small></td></tr>`).join("")}</tbody></table>` : `<p class="sub">Sin líneas en ${lado}</p>`;
  vista().innerHTML = `${cabCZ("Explorador de diferencias", "Balance → elemento → cuenta → subcuenta → tercero → documento → asiento → línea → archivo original.", `<a class="btn" href="#/cmp-resultados?run=${q.run}">Volver a resultados</a>`)}
    <div class="migas-cz">${[{ nivel: "balance", clave: "", nombre: "Balance" }, ...nuevas.filter((m) => m.nivel !== "balance")].map((m) => `<a href="${link(m)}">${esc(m.nombre)}</a>`).join(" › ")}</div>
    ${r.mensaje ? `<div class="alerta alerta-warn">${esc(r.mensaje)}</div>` : ""}
    ${r.resultado ? `<div class="card"><h2>${esc(r.resultado.categoria)} · ${esc(r.resultado.descripcion || "")}</h2><p>${bdgCZ(r.resultado.clasificacion, CLS_CZ)} Regla: ${esc(r.regla_homologacion || "—")}</p>
      <p class="sub">Causa sugerida: ${esc(r.evidencia.causa_sugerida || "—")}${r.evidencia.causa_confirmada ? ` · confirmada: ${esc(r.evidencia.causa_confirmada)}` : ""}</p>
      <h3>Subcuentas y filas del archivo</h3><table class="tabla"><thead><tr><th>Lado</th><th>Cuenta</th><th>Descripción</th><th class="num">Saldo</th><th>Tercero</th><th>CC</th><th>Archivo · fila</th></tr></thead><tbody>${r.subcuentas.map((s) => `<tr><td>${s.lado}</td><td>${esc(s.cuenta)}</td><td>${esc(s.descripcion || "")}</td><td class="num">${num(s.saldo)}</td><td>${esc(s.tercero || "")}</td><td>${esc(s.centro_costo || "")}</td><td><small>${esc(s.archivo || "sistema")} · ${s.fila_archivo ?? ""}</small></td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="card">${(r.hijos || []).length ? `<table class="tabla"><thead><tr><th>${txCZ(r.hijos[0].nivel)}</th><th class="num">A / bruta</th><th class="num">B / neta</th><th class="num">Diferencia</th><th>Clasificación</th></tr></thead><tbody>
      ${r.hijos.map((h) => `<tr><td>${h.nivel === "documento" ? `<b>${esc(h.nombre)}</b>` : `<a href="${link(h)}"><b>${esc(h.nombre)}</b></a>`}${h.cuentas ? ` <small class="sub">${h.cuentas} cuentas</small>` : ""}</td>
        <td class="num">${num(h.a ?? h.bruta)}</td><td class="num">${num(h.b ?? h.neta)}</td>${difCZ(h.diferencia ?? "")}<td>${h.clasificacion ? bdgCZ(h.clasificacion, CLS_CZ) : ""}</td></tr>
        ${h.nivel === "documento" ? `<tr><td colspan="5">${lineas(h.lineas_a, "A")}${lineas(h.lineas_b, "B")}</td></tr>` : ""}`).join("")}</tbody></table>` : '<div class="vacio">Sin detalle adicional en este nivel</div>'}
      ${r.nota ? `<p class="sub">${esc(r.nota)}</p>` : ""}</div>`;
};

// ------------------------------------------------------------------ parametrizaciones y simulador de presentación
rutas["cmp-parametrizacion"] = async () => {
  if (!(await inicioCZ())) return;
  const snaps = await vigente(api("/comparador/configuraciones", { params: pCZ() }));
  const ps = (await vigente(api("/comparador/proyectos", { params: pCZ() })));
  vista().innerHTML = `${cabCZ("Parametrizaciones y simulador de presentación", "Versiones aprobada, anterior, actual y propuesta de la configuración contable; la presentación se simula sin generar asientos.")}
    <div class="grid grid-2"><div class="card"><h2>Versiones de configuración</h2><table class="tabla"><thead><tr><th>#</th><th>Nombre</th><th>Tipo</th><th>Sistema</th><th>Componentes</th><th>Estado</th><th></th></tr></thead><tbody>
      ${snaps.map((s) => `<tr><td>${s.id}</td><td>${esc(s.nombre)}</td><td>${txCZ(s.tipo)}</td><td>${esc(s.sistema || "")}</td><td><small>${Object.entries(s.componentes).map(([k, n]) => `${esc(k)}: ${n}`).join(", ")}</small></td><td>${s.aprobado_por ? `aprobada por ${esc(s.aprobado_por)}` : "—"}</td>
        <td>${!s.aprobado_por && puedeCZ("parametrizacion") ? `<button class="btn btn-sm" data-apr="${s.id}">Aprobar</button>` : ""}</td></tr>`).join("") || '<tr><td colspan="7" class="vacio">Sin versiones</td></tr>'}</tbody></table>
      <form id="cz-snap" class="form-grid"><label>Tipo <select name="tipo"><option>APROBADA</option><option>ANTERIOR</option><option>ACTUAL</option><option>PROPUESTA</option><option>SISTEMA</option></select></label><label>Nombre <input name="nombre"></label>
        <label>Archivo JSON o CSV (componente;clave;atributo;valor) <input type="file" name="archivo"></label><button class="btn">Registrar versión</button></form>
      <p class="sub">El tipo SISTEMA toma una fotografía del plan de cuentas y la política de destinos cargados (fases 2–3).</p></div>
      <form class="card" id="cz-cmp-par"><h2>Comparar versiones</h2><div class="form-grid">
        ${["snapshot_a", "snapshot_b", "snapshot_propuesta"].map((k, i) => `<label>${["Base (A)", "Comparada (B)", "Propuesta (opcional)"][i]} <select name="${k}"><option value=""></option>${snaps.map((s) => `<option value="${s.id}">${s.id} · ${esc(s.nombre)}</option>`).join("")}</select></label>`).join("")}</div>
        <div class="acciones"><button class="btn btn-primario">Comparar</button></div><div id="cz-prog"></div><div id="cz-difs"></div></form></div>
    <div class="card" style="margin-top:12px"><h2>Simulador de presentación</h2><p class="sub">Aplica distintas configuraciones de reporte a un mismo balance: muestra cómo cambiaría el estado de resultados. No modifica registros ni genera asientos.</p>
      <div class="form-grid"><label>Balance (versión) <select id="cz-sim-v">${ps.length ? "" : "<option></option>"}</select></label>
        <label>Escenario 1 <select id="cz-sim-1">${Object.keys(cz.cat.presentaciones).map((k) => `<option>${k}</option>`).join("")}</select></label>
        <label>Escenario 2 <select id="cz-sim-2">${Object.keys(cz.cat.presentaciones).map((k, i) => `<option ${i === 1 ? "selected" : ""}>${k}</option>`).join("")}</select></label></div>
      <div class="acciones"><button class="btn btn-primario" id="cz-sim">Simular</button></div><div id="cz-sim-res"></div></div>`;
  const versiones = [];
  for (const p of ps.slice(0, 30)) {
    const d = await api(`/comparador/proyectos/${p.id}`, { params: pCZ() }).catch(() => null);
    d?.fuentes.filter((f) => f.contenido === "BALANCE" && f.versiones[0]).forEach((f) => versiones.push({ id: f.versiones[0].id, nombre: `${p.codigo} · ${f.lado} · ${f.versiones[0].nombre_archivo || "sistema"}` }));
  }
  $("#cz-sim-v").innerHTML = versiones.map((v) => `<option value="${v.id}">${esc(v.nombre)}</option>`).join("");
  $$("[data-apr]").forEach((b) => b.addEventListener("click", async () => { try { await api(`/comparador/configuraciones/${b.dataset.apr}/aprobar`, { method: "POST", params: pCZ() }); navegar(); } catch (x) { toast(x.message, "err"); } }));
  $("#cz-snap").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target); const arch = ev.target.archivo.files[0];
    try {
      if (arch) { const fd = new FormData(); fd.append("archivo", arch); fd.append("tipo", d.tipo); if (d.nombre) fd.append("nombre", d.nombre); await api("/comparador/configuraciones/importar", { method: "POST", params: pCZ(), form: fd }); }
      else await api("/comparador/configuraciones", { method: "POST", params: pCZ(), body: { tipo: d.tipo, nombre: d.nombre || null } });
      toast("Versión registrada", "ok"); navegar();
    } catch (x) { toast(x.message, "err"); }
  });
  $("#cz-cmp-par").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const opciones = {}; ["snapshot_a", "snapshot_b", "snapshot_propuesta"].forEach((k) => { if (d[k]) opciones[k] = Number(d[k]); });
    try {
      const p = await api("/comparador/proyectos", { method: "POST", params: pCZ(), body: { tipo: "PARAMETRIZACIONES", nombre: "Comparación de parametrizaciones", opciones } });
      const rid = await ejecutarCZ(p.id, $("#cz-prog"));
      const difs = await api(`/comparador/ejecuciones/${rid}/configuracion`, { params: pCZ() });
      $("#cz-difs").innerHTML = `<table class="tabla"><thead><tr><th>Componente</th><th>Clave</th><th>Atributo</th><th>A</th><th>B</th><th>Documentado</th><th>Impacto</th><th>Recomendación</th></tr></thead><tbody>
        ${difs.map((x) => `<tr><td>${esc(x.componente)}</td><td>${esc(x.clave)}</td><td>${esc(x.atributo || "")}</td><td>${esc(x.valor_a ?? "—")}</td><td>${esc(x.valor_b ?? "—")}</td><td>${x.documentado ? "sí" : '<span class="badge b-warn">no</span>'}</td><td><small>${esc(x.impacto || "")}</small></td><td><small>${esc(x.recomendacion || "")}</small></td></tr>`).join("") || '<tr><td colspan="8" class="vacio">Sin diferencias</td></tr>'}</tbody></table>`;
    } catch (x) { toast(x.message, "err"); }
  });
  $("#cz-sim").addEventListener("click", async () => {
    try {
      const r = await api("/comparador/presentacion/simular", { method: "POST", params: pCZ(), body: { version_id: Number($("#cz-sim-v").value), escenarios: [{ tipo: $("#cz-sim-1").value, nombre: $("#cz-sim-1").value }, { tipo: $("#cz-sim-2").value, nombre: $("#cz-sim-2").value }] } });
      const lin = [...new Set(r.escenarios.flatMap((e) => Object.keys(e.lineas)))];
      $("#cz-sim-res").innerHTML = `<table class="tabla"><thead><tr><th>Línea</th>${r.escenarios.map((e) => `<th class="num">${esc(e.nombre)}</th>`).join("")}</tr></thead><tbody>
        ${lin.map((l) => `<tr><td>${txCZ(l)}</td>${r.escenarios.map((e) => `<td class="num">${num(e.lineas[l] || 0)}</td>`).join("")}</tr>`).join("")}
        ${["resultado_operativo", "resultado_antes_impuestos", "resultado_neto"].map((k) => `<tr><td><b>${txCZ(k)}</b></td>${r.escenarios.map((e) => `<td class="num"><b>${num(e[k])}</b></td>`).join("")}</tr>`).join("")}</tbody></table>
        ${r.escenarios.flatMap((e) => e.avisos).map((a) => `<div class="alerta alerta-warn">${esc(a)}</div>`).join("")}<p class="sub">${esc(r.nota)}</p>`;
    } catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ auditoría de migraciones
rutas["cmp-migracion"] = async () => {
  if (!(await inicioCZ())) return;
  const ms = await vigente(api("/comparador/migraciones", { params: pCZ() }));
  vista().innerHTML = `${cabCZ("Auditoría de migraciones ERP", "Registro de la migración, controles de cantidades, totales y saldos. Un balance que cuadra no prueba por sí solo una migración correcta.")}
    <div class="grid grid-2"><form class="card" id="cz-mig"><h2>Registrar migración</h2><div class="form-grid">
      <label>Nombre <input name="nombre" required></label><label>Sistema origen <select name="sistema_origen">${cz.cat.sistemas.map((s) => `<option>${s}</option>`).join("")}</select></label>
      <label>Sistema destino <select name="sistema_destino">${cz.cat.sistemas.map((s, i) => `<option ${i === 1 ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <label>Fecha de migración <input type="date" name="fecha_migracion"></label><label>Ejercicio <input type="number" name="ejercicio"></label>
      <label>Periodo desde <input type="number" name="periodo_desde"></label><label>Periodo hasta <input type="number" name="periodo_hasta"></label><label>Responsable <input name="responsable"></label>
      <label>Módulos <select name="modulos" multiple size="4">${cz.cat.modulos_migracion.map((m) => `<option>${m}</option>`).join("")}</select></label>
      <label>Transformaciones documentadas (JSON) <textarea name="transf" rows="3" placeholder='{"asientos": "CONSOLIDACION diaria"}'></textarea></label></div>
      <div class="acciones"><button class="btn btn-primario" ${puedeCZ("migracion") ? "" : "disabled"}>Registrar</button></div></form>
      <div class="card"><h2>Cómo se audita</h2><p class="sub">Cree una comparación de tipo MIGRACIÓN asociada a este registro con el balance (y, si existe, el diario) de cada sistema. Los controles comparan cantidades de cuentas, asientos, documentos y terceros, sumas debe/haber, saldos por cuenta (diferencia bruta), resultado y cuadre. Las consolidaciones documentadas se marcan como explicadas, no como errores.</p></div></div>
    ${ms.map((m) => `<div class="card" style="margin-top:12px"><h2>${esc(m.codigo)} · ${esc(m.nombre)}</h2><p class="sub">${esc(m.sistema_origen)} → ${esc(m.sistema_destino)} · ${fecha(m.fecha_migracion)} · módulos: ${esc((m.alcance?.modulos || []).join(", "))}</p>
      ${m.validaciones.map((v) => `<h3>Validación #${v.id} · ${fechaHora(v.creado_en)}</h3><p>${Object.entries(v.resumen).map(([k, n]) => `<span class="badge ${k === "OK" ? "b-ok" : k === "DIFERENCIA" ? "b-err" : k === "EXPLICADA" ? "b-info" : ""}">${txCZ(k)}: ${n}</span>`).join(" ")}</p>
        <table class="tabla"><thead><tr><th>Control</th><th class="num">Origen</th><th class="num">Destino</th><th class="num">Diferencia</th><th>Resultado</th><th>Explicación</th></tr></thead><tbody>${v.controles.map((c) => `<tr><td>${esc(c.control)}</td><td class="num">${esc(c.valor_origen ?? "—")}</td><td class="num">${esc(c.valor_destino ?? "—")}</td><td class="num">${esc(c.diferencia ?? "")}</td><td>${txCZ(c.resultado)}</td><td><small>${esc(c.explicacion || "")}</small></td></tr>`).join("")}</tbody></table>`).join("") || '<div class="vacio">Sin validaciones ejecutadas</div>'}</div>`).join("")}`;
  $("#cz-mig").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    const body = { nombre: d.nombre, sistema_origen: d.sistema_origen, sistema_destino: d.sistema_destino, fecha_migracion: d.fecha_migracion || null, responsable: d.responsable || null,
      modulos: [...ev.target.modulos.selectedOptions].map((o) => o.value) };
    ["ejercicio", "periodo_desde", "periodo_hasta"].forEach((k) => { if (d[k]) body[k] = Number(d[k]); });
    try { if (d.transf) body.transformaciones_documentadas = JSON.parse(d.transf);
      await api("/comparador/migraciones", { method: "POST", params: pCZ(), body }); toast("Migración registrada", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ centro de incidencias
rutas["cmp-incidencias"] = async () => {
  if (!(await inicioCZ())) return;
  const q = parametrosHash();
  const pag = Number(q.pagina || 1);
  const r = await vigente(api("/comparador/incidencias", { params: pCZ({ estado: q.estado || "", riesgo: q.riesgo || "", vigentes: q.vigentes === "1", pagina: pag, por_pagina: 50 }) }));
  const ir = (c) => { location.hash = "#/cmp-incidencias?" + new URLSearchParams(Object.entries({ ...q, ...c }).filter(([, v]) => v !== "" && v != null)); };
  vista().innerHTML = `${cabCZ("Centro de incidencias", "Diferencias que requieren revisión, con evidencia y flujo de subsanación. Ninguna se cierra sin verificación posterior.")}
    <div class="ctx-bar"><label>Estado <select id="cz-ie"><option value="">Todos</option>${cz.cat.estados_incidencia.map((e) => `<option ${e === q.estado ? "selected" : ""}>${e}</option>`).join("")}</select></label>
      <label>Riesgo <select id="cz-ir"><option value="">Todos</option>${["CRITICO", "ALTO", "MEDIO", "BAJO"].map((e) => `<option ${e === q.riesgo ? "selected" : ""}>${e}</option>`).join("")}</select></label>
      <label class="check"><input type="checkbox" id="cz-iv" ${q.vigentes === "1" ? "checked" : ""}> Solo vigentes (se reproducen en la última ejecución)</label></div>
    <div class="card"><div class="tabla-scroll"><table class="tabla"><thead><tr><th>Código</th><th>Título</th><th>Categoría</th><th>Cuenta</th><th class="num">A</th><th class="num">B</th><th class="num">Diferencia</th><th>Riesgo</th><th>Estado</th><th>Responsable</th><th>Límite</th></tr></thead><tbody>
      ${r.items.map((i) => `<tr class="clic" data-inc="${i.id}"><td><b>${esc(i.codigo)}</b>${i.vigente ? "" : ' <small class="sub">no reproducida</small>'}</td><td>${esc(i.titulo)}</td><td>${bdgCZ(i.categoria, CLS_CZ)}</td><td>${esc(i.cuenta || "")}</td>
        <td class="num">${num(i.importe_a)}</td><td class="num">${num(i.importe_b)}</td>${difCZ(i.diferencia)}<td>${txCZ(i.riesgo)}</td><td>${bdgCZ(i.estado, EST_CZ)}</td><td>${esc(i.responsable || "")}</td><td>${fecha(i.fecha_limite)}</td></tr>`).join("") || '<tr><td colspan="11" class="vacio">Sin incidencias</td></tr>'}</tbody></table></div>
      ${paginador(r.total, pag, 50, (n) => ir({ pagina: n }))}</div>`;
  $("#cz-ie").addEventListener("change", (e) => ir({ estado: e.target.value, pagina: 1 }));
  $("#cz-ir").addEventListener("change", (e) => ir({ riesgo: e.target.value, pagina: 1 }));
  $("#cz-iv").addEventListener("change", (e) => ir({ vigentes: e.target.checked ? "1" : "", pagina: 1 }));
  $$("[data-inc]").forEach((tr) => tr.addEventListener("click", () => incidenciaCZ(Number(tr.dataset.inc))));
};

const SIG_CZ = { DETECTADO: ["EN_REVISION", "DESCARTADO"], EN_REVISION: ["CONFIRMADO", "JUSTIFICADO", "DESCARTADO"], CONFIRMADO: ["ASIGNADO", "EN_CORRECCION"], ASIGNADO: ["EN_CORRECCION"],
  EN_CORRECCION: ["SUBSANADO"], SUBSANADO: ["VERIFICADO", "REABIERTO"], VERIFICADO: ["CERRADO", "REABIERTO"], JUSTIFICADO: ["CERRADO", "REABIERTO"], CERRADO: ["REABIERTO"], REABIERTO: ["EN_REVISION"], DESCARTADO: ["REABIERTO"] };
async function incidenciaCZ(id) {
  const i = await api(`/comparador/incidencias/${id}`, { params: pCZ() });
  const m = abrirModal(`${i.codigo} · ${i.titulo}`, `<p>${bdgCZ(i.estado, EST_CZ)} ${bdgCZ(i.categoria, CLS_CZ)} riesgo <b>${txCZ(i.riesgo)}</b>${i.hallazgo_auditoria_id ? ` · vinculada al hallazgo de auditoría #${i.hallazgo_auditoria_id}` : ""}${i.solicitud_codigo ? ` · solicitud ${esc(i.solicitud_codigo)}` : ""}</p>
    <p class="sub">Causa sugerida: ${esc(i.causa_sugerida || "—")}${i.causa_confirmada ? `<br><b>Causa confirmada:</b> ${esc(i.causa_confirmada)}` : ""}</p><p class="sub">Recomendación: ${esc(i.recomendacion || "")}</p>
    <h3>Evidencia</h3><pre class="pre-cz">${esc(JSON.stringify(i.evidencia, null, 1))}</pre>
    ${i.evidencias.length ? `<ul>${i.evidencias.map((e) => `<li>${esc(e.tipo)} · ${esc(e.descripcion || "")}${e.nombre_archivo ? ` <button class="btn btn-sm" data-ev="${e.id}|${esc(e.nombre_archivo)}">${esc(e.nombre_archivo)}</button>` : ""}</li>`).join("")}</ul>` : ""}
    <h3>Planes de acción</h3>${i.planes.map((p) => `<div><small>${esc(p.descripcion)} · ${esc(p.responsable)} · ${fecha(p.fecha_compromiso)} · ${txCZ(p.estado)}</small></div>`).join("") || '<p class="sub">Sin planes</p>'}
    <form id="cz-est" class="form-grid"><label>Nuevo estado <select name="estado">${(SIG_CZ[i.estado] || []).map((e) => `<option>${e}</option>`).join("")}</select></label>
      <label>Causa confirmada (para CONFIRMADO) <input name="causa_confirmada"></label><label>Comentario <input name="comentario"></label><button class="btn btn-primario">Cambiar estado</button></form>
    <form id="cz-plan" class="form-grid"><label>Acción correctiva <input name="descripcion" required></label><label>Responsable <input name="responsable" required></label><label>Compromiso <input type="date" name="fecha_compromiso" required></label><button class="btn">Agregar plan</button></form>
    <div class="acciones"><button class="btn" data-sol="REGULARIZACION">Solicitar regularización (fase 8)</button><button class="btn" data-sol="PARAMETRIZACION">Solicitar cambio de parametrización</button>
      <label class="btn">Adjuntar evidencia <input type="file" id="cz-adj" hidden></label></div>
    <h3>Historial</h3>${i.historial.map((h) => `<div><small>${fechaHora(h.creado_en)} · ${esc(h.usuario)} · ${esc(h.de_estado || "")} → ${esc(h.a_estado || "")} · ${esc(h.comentario || "")}</small></div>`).join("")}
    <p class="sub">Quien subsana no verifica; quien verifica no cierra. La verificación exige una nueva comparación en la que la diferencia ya no se reproduzca.</p>`);
  const recargar = () => incidenciaCZ(id);
  m.querySelector("#cz-est").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    try { await api(`/comparador/incidencias/${id}/estado`, { method: "POST", params: pCZ(), body: { estado: d.estado, comentario: d.comentario || null, causa_confirmada: d.causa_confirmada || null, lock_version: i.lock_version } }); toast("Estado actualizado", "ok"); recargar(); } catch (x) { toast(x.message, "err"); }
  });
  m.querySelector("#cz-plan").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api(`/comparador/incidencias/${id}/planes`, { method: "POST", params: pCZ(), body: datosForm(ev.target) }); recargar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-sol]", m).forEach((b) => b.addEventListener("click", async () => {
    try { const r = await api(`/comparador/incidencias/${id}/solicitar`, { method: "POST", params: pCZ(), body: { tipo: b.dataset.sol } }); toast(`Solicitud ${r.solicitud} registrada en el centro de regularizaciones`, "ok"); recargar(); } catch (x) { toast(x.message, "err"); }
  }));
  $$("[data-ev]", m).forEach((b) => b.addEventListener("click", () => { const [eid, n] = b.dataset.ev.split("|"); bajar(`/comparador/evidencias/${eid}`, pCZ(), n).catch((x) => toast(x.message, "err")); }));
  m.querySelector("#cz-adj").addEventListener("change", async (ev) => {
    const fd = new FormData(); fd.append("archivo", ev.target.files[0]);
    try { await api(`/comparador/incidencias/${id}/evidencias`, { method: "POST", params: pCZ(), form: fd }); recargar(); } catch (x) { toast(x.message, "err"); }
  });
}

// ------------------------------------------------------------------ informes y exportaciones
rutas["cmp-informes"] = async () => {
  if (!(await inicioCZ())) return;
  const q = parametrosHash();
  const infs = await vigente(api("/comparador/informes", { params: pCZ() }));
  vista().innerHTML = `${cabCZ("Informes y exportaciones", "Informe de 23 secciones en siete versiones, PDF y Excel de 18 hojas con fuentes, corte y versión.")}
    ${avisoCZ()}
    <div class="grid grid-2"><form class="card" id="cz-inf"><h2>Generar informe</h2><div class="form-grid">
      <label>Ejecución <input name="run" type="number" value="${esc(q.run || "")}" required></label>
      <label>Versión <select name="tipo">${Object.entries(cz.cat.informes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label></div>
      <div class="acciones"><button class="btn btn-primario" ${puedeCZ("exportar") ? "" : "disabled"}>Generar</button><button type="button" class="btn" id="cz-x" ${puedeCZ("exportar") ? "" : "disabled"}>Descargar Excel</button></div>
      <p class="sub">Hojas del Excel: ${cz.cat.hojas_excel.map(esc).join(", ")}.</p></form>
      <div class="card"><h2>Informes generados</h2><table class="tabla"><thead><tr><th>Proyecto</th><th>Versión</th><th>#</th><th>Hash</th><th>Generó</th><th>Fecha</th><th></th></tr></thead><tbody>
        ${infs.map((x) => `<tr><td>${x.project_id}</td><td>${esc(cz.cat.informes[x.tipo] || x.tipo)}</td><td>v${x.version}</td><td><code>${esc((x.hash || "").slice(0, 10))}</code></td><td>${esc(x.usuario)}</td><td>${fechaHora(x.creado_en)}</td>
          <td><button class="btn btn-sm" data-pdf="${x.id}|${x.tipo}|${x.version}">PDF</button></td></tr>`).join("") || '<tr><td colspan="7" class="vacio">Sin informes</td></tr>'}</tbody></table></div></div>`;
  $("#cz-inf").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    try { const x = await api(`/comparador/ejecuciones/${d.run}/informes`, { method: "POST", params: pCZ(), body: { tipo: d.tipo } }); toast(`Informe v${x.version} generado`, "ok");
      await bajar(`/comparador/informes/${x.id}/pdf`, pCZ(), `informe_${d.tipo.toLowerCase()}.pdf`); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $("#cz-x").addEventListener("click", () => { const r = $("#cz-inf").run.value; if (r) bajar(`/comparador/ejecuciones/${r}/excel`, pCZ(), "comparacion.xlsx").catch((x) => toast(x.message, "err")); });
  $$("[data-pdf]").forEach((b) => b.addEventListener("click", () => { const [id, t, v] = b.dataset.pdf.split("|"); bajar(`/comparador/informes/${id}/pdf`, pCZ(), `informe_${t.toLowerCase()}_v${v}.pdf`).catch((x) => toast(x.message, "err")); }));
};

// ------------------------------------------------------------------ tolerancias, materialidad y bitácora
rutas["cmp-config"] = async () => {
  if (!(await inicioCZ())) return;
  const [tols, bit] = await vigente(Promise.all([api("/comparador/tolerancias", { params: pCZ() }), api("/comparador/bitacora", { params: pCZ() })]));
  vista().innerHTML = `${cabCZ("Tolerancias, materialidad y bitácora", `Rol: ${esc(cz.cat.rol || "—")}`)}
    <div class="grid grid-2"><form class="card" id="cz-tol"><h2>Tolerancias y materialidad</h2><div class="form-grid">
      <label>Ámbito <select name="ambito"><option>GLOBAL</option><option>CUENTA</option><option>MONEDA</option><option>TIPO</option><option>MATERIALIDAD_GLOBAL</option><option>MATERIALIDAD_ESPECIFICA</option></select></label>
      <label>Clave (cuenta, moneda o tipo) <input name="clave"></label><label>Monto <input name="monto"></label><label>Porcentaje <input name="porcentaje"></label></div>
      <div class="acciones"><button class="btn btn-primario" ${puedeCZ("configurar") ? "" : "disabled"}>Guardar</button></div>
      <table class="tabla"><thead><tr><th>Ámbito</th><th>Clave</th><th class="num">Monto</th><th class="num">%</th><th>Usuario</th></tr></thead><tbody>${tols.map((t) => `<tr><td>${txCZ(t.ambito)}</td><td>${esc(t.clave)}</td><td class="num">${num(t.monto)}</td><td class="num">${t.porcentaje ?? "—"}</td><td>${esc(t.usuario)}</td></tr>`).join("")}</tbody></table></form>
      <div class="card"><h2>Bitácora</h2><p>${bit.verificacion.integra ? '<span class="badge b-ok">cadena íntegra</span>' : '<span class="badge b-err">cadena alterada</span>'} <small class="sub">${bit.verificacion.eventos ?? ""} eventos encadenados por hash; no se pueden modificar ni eliminar.</small></p>
        <div class="tabla-scroll alto-cz"><table class="tabla"><thead><tr><th>Fecha</th><th>Usuario</th><th>Rol</th><th>Acción</th><th>Entidad</th></tr></thead><tbody>
        ${bit.items.map((e) => `<tr><td><small>${fechaHora(e.creado_en)}</small></td><td>${esc(e.usuario)}</td><td>${esc(e.rol || "")}</td><td>${txCZ(e.accion)}</td><td><small>${esc(e.entidad || "")} ${e.entidad_id ?? ""}</small></td></tr>`).join("")}</tbody></table></div></div></div>`;
  $("#cz-tol").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/comparador/tolerancias", { method: "POST", params: pCZ(), body: datosForm(ev.target) }); toast("Tolerancia guardada", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
};
