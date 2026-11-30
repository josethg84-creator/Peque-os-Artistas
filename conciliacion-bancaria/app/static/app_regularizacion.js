/* Fase 8 — Centro inteligente de regularizaciones contables: dashboard, bandeja de propuestas y solicitudes, editor
   profesional de asientos, generación automática por motor, biblioteca de plantillas, generador masivo, simulador financiero,
   comparador de balances, panel de aprobaciones, centro de exportaciones, historial y configuración.
   Herramienta complementaria al ERP: no modifica registros originales ni contabiliza en sistemas externos.
   Reutiliza app.js, app_contable.js (progreso), app_analisis.js (gráficos, verAsiento), app_compensacion.js (paginador) y
   app_anexos.js (bajar). */
"use strict";

const rg = { cat: null, ej: 2026, per: 1, f: { pagina: 1 }, sel: new Set() };
const EST_RG = { BORRADOR: "", PROPUESTO: "b-info", PENDIENTE_DOCUMENTACION: "b-warn", PENDIENTE_REVISION: "b-warn", OBSERVADO: "b-err",
  VALIDADO: "b-info", PENDIENTE_APROBACION: "b-warn", APROBADO: "b-ok", RECHAZADO: "b-err", EXPORTADO: "b-info", CONTABILIZADO: "b-ok",
  REVERTIDO: "", ANULADO: "" };
const pRG = (x = {}) => ({ empresa_id: estado.empresaId, ...x });
const estRG = (e) => `<span class="badge ${EST_RG[e] || ""}">${esc((e || "").replace(/_/g, " "))}</span>`;
const puedeRG = (a) => !!rg.cat?.permisos?.[a];
const dRG = (v) => Number(v || 0);

async function inicioRG() {
  if (!requiereEmpresa()) return false;
  rg.cat = await vigente(api("/regularizacion/catalogo", { params: pRG() }));
  const g = JSON.parse(almacen.leer(`rg_ctx_${estado.empresaId}`, "null") || "null");
  if (g) Object.assign(rg, { ej: g.ej, per: g.per });
  return true;
}
function guardarCtxRG() { almacen.guardar(`rg_ctx_${estado.empresaId}`, JSON.stringify({ ej: rg.ej, per: rg.per })); }
function barraCtxRG(extra = "") {
  setTimeout(() => {
    $("#rg-ej")?.addEventListener("change", (e) => { rg.ej = Number(e.target.value); guardarCtxRG(); navegar(); });
    $("#rg-per")?.addEventListener("change", (e) => { rg.per = Number(e.target.value); guardarCtxRG(); navegar(); });
  });
  return `<div class="ctx-bar"><label>Ejercicio <input id="rg-ej" type="number" value="${rg.ej}" style="width:90px;min-width:0"></label>
    <label>Periodo <select id="rg-per">${Array.from({ length: 13 }, (_, i) => i + 1).map((p) => `<option ${p === rg.per ? "selected" : ""}>${p}</option>`).join("")}</select></label>
    <span class="sub">Rol: <b>${esc(rg.cat.rol || "—")}</b></span>${extra}</div>`;
}
async function bajarPostRG(ruta, body, nombre) {
  const r = await fetch(`/api${ruta}?${new URLSearchParams(pRG())}`, { method: "POST", headers: { "X-Usuario": encodeURIComponent(usuario()), "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Error ${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a"); a.href = url; a.download = nombre; document.body.appendChild(a); a.click(); a.remove();
}
const AVISO_RG = '<div class="alerta alerta-warn" style="margin-bottom:10px">Herramienta complementaria al ERP: las propuestas no modifican los registros importados; exportar no es contabilizar y la simulación no constituye estados financieros definitivos.</div>';

// ------------------------------------------------------------------ dashboard
rutas["rg"] = async () => {
  if (!(await inicioRG())) return;
  const d = await vigente(api("/regularizacion/tablero", { params: pRG({ ejercicio: rg.ej }) }));
  const k = d.kpi;
  const tile = (l, v, s = "", h = "") => `<div class="kpi"><div class="l">${l}</div><div class="v">${h ? `<a href="${h}">${v}</a>` : v}</div>${s ? `<div class="l">${s}</div>` : ""}</div>`;
  const imp = (x) => d.impacto[x] || {};
  vista().innerHTML = `<div class="cab-vista"><div><h1>Centro de regularizaciones contables</h1><p class="sub">Propuestas sustentadas a partir de hallazgos confirmados, conciliaciones y análisis.</p></div>
    <div class="acciones" style="margin:0"><a class="btn btn-primario" href="#/rg-generar">Generar propuesta</a><a class="btn" href="#/rg-editor">Asiento manual</a></div></div>
    ${AVISO_RG}${barraCtxRG()}
    <div class="grid grid-5">${tile("Propuestas", k.propuestas, "", "#/rg-bandeja")}${tile("Pendientes", k.pendientes, "", "#/rg-aprobaciones")}${tile("Observadas", k.observadas)}
      ${tile("Aprobadas", k.aprobadas)}${tile("Rechazadas", k.rechazadas)}${tile("Exportadas", k.exportadas, "", "#/rg-exportar")}${tile("Contabilizadas", k.contabilizadas, "con confirmación del ERP")}
      ${tile("Hallazgos pendientes de regularizar", k.hallazgos_pendientes, "confirmados en auditoría, sin solicitud")}${tile("Solicitudes pendientes", k.solicitudes_pendientes, `${k.solicitudes_sin_asiento} sin asiento`)}
      ${tile("Confirmaciones con diferencias", k.confirmaciones_con_diferencias, "pendientes de revisión", "#/rg-exportar")}</div>
    <div class="grid grid-2" style="margin-top:12px">
      <div class="card"><h2>Impacto económico proyectado</h2><table class="tabla"><thead><tr><th>Rubro</th><th class="num">Aprobado</th><th class="num">En proceso</th></tr></thead><tbody>
        ${["resultado", "activo", "pasivo", "patrimonio"].map((r) => `<tr><td>${r[0].toUpperCase() + r.slice(1)}</td><td class="num">${num(imp("aprobado")[r] || 0)}</td><td class="num">${num(imp("en_proceso")[r] || 0)}</td></tr>`).join("")}
        <tr><td class="sub">Movimiento contable (no es impacto)</td><td class="num sub">${num(d.movimiento_contable.aprobado)}</td><td class="num sub">${num(d.movimiento_contable.en_proceso)}</td></tr></tbody></table>
        <p class="sub">${esc(d.nota)}</p></div>
      <div class="card"><h2>Propuestas por estado</h2>${graficoBarras(Object.entries(d.por_estado).map(([e, n]) => ({ etiqueta: e.replace(/_/g, " "), valor: n })), { etiquetaValor: (v) => String(v) })}</div>
      <div class="card"><h2>Ajustes por tipo</h2>${graficoBarras(Object.entries(d.por_tipo).map(([e, n]) => ({ etiqueta: e.replace(/_/g, " "), valor: n })), { etiquetaValor: (v) => String(v), color: SERIES[2] })}</div>
      <div class="card"><h2>Integración con fases anteriores</h2><p class="sub">Convierte hallazgos y diferencias en solicitudes de regularización (una por hecho económico).</p>
        <div class="acciones"><button class="btn" id="rg-desde-aud">Traer hallazgos confirmados de auditoría</button><a class="btn" href="#/rg-bandeja?vista=solicitudes">Ver solicitudes</a></div></div></div>`;
  $("#rg-desde-aud").addEventListener("click", async () => {
    try { const r = await api("/regularizacion/solicitudes/desde/auditoria", { method: "POST", params: pRG(), body: { ids: [] } });
      toast(`${r.creadas.length} solicitudes nuevas · ${r.existentes.length} ya existentes · ${r.omitidos.length} sin clasificar`, "ok"); navegar(); }
    catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ bandeja de propuestas y solicitudes
function tablaPropRG(items, seleccion = true) {
  if (!items.length) return '<div class="vacio">Sin propuestas</div>';
  return `<div class="tabla-scroll"><table class="tabla"><thead><tr>${seleccion ? '<th><input type="checkbox" id="rg-todos"></th>' : ""}<th>Código</th><th>Periodo</th><th>Tipo</th><th>Glosa</th><th class="num">Importe</th><th>Estado</th><th>Elaboró</th><th></th></tr></thead>
    <tbody>${items.map((p) => `<tr>${seleccion ? `<td><input type="checkbox" data-sel="${p.id}" ${rg.sel.has(p.id) ? "checked" : ""}></td>` : ""}<td class="clic" data-p="${p.id}"><b>${esc(p.codigo)}</b>${p.version > 1 ? ` <small>v${p.version}</small>` : ""}</td>
      <td>${String(p.periodo).padStart(2, "0")}/${p.ejercicio}</td><td><small>${esc(p.tipo.replace(/_/g, " "))}</small></td><td>${esc(p.glosa)}${p.validacion_profesional ? ' <span class="badge b-warn" title="Requiere validación profesional">estimación</span>' : ""}${p.aprobacion_especial ? ' <span class="badge b-err" title="Aprobación especializada">especial</span>' : ""}</td>
      <td class="num">${num(p.total_debe)}</td><td>${estRG(p.estado)}</td><td><small>${esc(p.usuario)}</small></td><td><a class="btn btn-sm" href="#/rg-editor?id=${p.id}">Abrir</a></td></tr>`).join("")}</tbody></table></div>`;
}
function enlazarPropRG(recargar) {
  $$("[data-p]").forEach((td) => td.addEventListener("click", () => detalleRG(Number(td.dataset.p), recargar)));
  $$("[data-sel]").forEach((c) => c.addEventListener("change", () => { const i = Number(c.dataset.sel); c.checked ? rg.sel.add(i) : rg.sel.delete(i); }));
  $("#rg-todos")?.addEventListener("change", (e) => $$("[data-sel]").forEach((c) => { c.checked = e.target.checked; c.dispatchEvent(new Event("change")); }));
}

rutas["rg-bandeja"] = async () => {
  if (!(await inicioRG())) return;
  const f = { ...rg.f, ...parametrosHash() };
  const sol = f.vista === "solicitudes";
  const r = await vigente(api(sol ? "/regularizacion/solicitudes" : "/regularizacion/propuestas", { params: pRG({ ...f, vista: undefined, ejercicio: sol ? undefined : f.ejercicio, por_pagina: 50 }) }));
  const filtros = sol ? `<select data-rf="estado"><option value="">Todos los estados</option>${["PENDIENTE", "EN_PROPUESTA", "ATENDIDA", "SIN_ASIENTO", "DESCARTADA"].map((x) => `<option ${f.estado === x ? "selected" : ""}>${x}</option>`).join("")}</select>
      <select data-rf="clasificacion"><option value="">Todas las clasificaciones</option>${rg.cat.clasificaciones.map((x) => `<option ${f.clasificacion === x ? "selected" : ""}>${x}</option>`).join("")}</select>`
    : `<select data-rf="estado"><option value="">Todos los estados</option>${Object.keys(EST_RG).map((x) => `<option ${f.estado === x ? "selected" : ""}>${x}</option>`).join("")}</select>
      <select data-rf="tipo"><option value="">Todos los tipos</option>${rg.cat.tipos.map((t) => `<option value="${t.codigo}" ${f.tipo === t.codigo ? "selected" : ""}>${esc(t.nombre)}</option>`).join("")}</select>
      <input data-rf="cuenta" placeholder="Cuenta" value="${esc(f.cuenta || "")}" style="width:90px;min-width:0"><input data-rf="buscar" placeholder="Código o glosa" value="${esc(f.buscar || "")}">`;
  vista().innerHTML = `<div class="cab-vista"><div><h1>Bandeja de ${sol ? "solicitudes" : "propuestas"}</h1><p class="sub">${sol ? "Hechos a regularizar clasificados (con o sin asiento)." : "Propuestas de asiento con su estado de revisión y aprobación."}</p></div>
    <div class="acciones" style="margin:0"><a class="btn ${sol ? "" : "btn-primario"}" href="#/rg-bandeja">Propuestas</a><a class="btn ${sol ? "btn-primario" : ""}" href="#/rg-bandeja?vista=solicitudes">Solicitudes</a></div></div>
    <div class="card"><div class="filtros">${filtros}</div>
    ${sol ? tablaSolRG(r.items) : tablaPropRG(r.items)}${paginador(r.total, r.pagina, r.por_pagina, (p) => { rg.f.pagina = p; navegar(); })}
    ${sol ? "" : `<div class="filtros"><select id="rg-masiva">${["solicitar_revision", "validar", "solicitar_aprobacion", "rechazar", "anular"].map((a) => `<option>${a}</option>`).join("")}</select>
      <input id="rg-masiva-c" placeholder="Comentario"><button class="btn" id="rg-masiva-ok">Aplicar a seleccionadas</button>
      <button class="btn" id="rg-sim-sel">Simular seleccionadas</button></div><p class="sub">Las acciones masivas aplican las validaciones de cada propuesta; nada se aprueba automáticamente.</p>`}</div>`;
  $$("[data-rf]").forEach((i) => i.addEventListener("change", () => { rg.f[i.dataset.rf] = i.value; rg.f.pagina = 1; navegar(); }));
  if (sol) enlazarSolRG(); else enlazarPropRG(() => navegar());
  $("#rg-masiva-ok")?.addEventListener("click", async () => {
    if (!rg.sel.size) { toast("Seleccione propuestas", "err"); return; }
    const r2 = await api("/regularizacion/propuestas/accion-masiva", { method: "POST", params: pRG(), body: { ids: [...rg.sel], accion: $("#rg-masiva").value, comentario: $("#rg-masiva-c").value || null } });
    toast(`${r2.ok.length} aplicadas · ${r2.errores.length} con observaciones`, r2.errores.length ? "err" : "ok");
    if (r2.errores.length) abrirModal("Propuestas no procesadas", `<ul>${r2.errores.map((x) => `<li>#${x.id}: ${esc(x.mensaje)}</li>`).join("")}</ul>`);
    rg.sel.clear(); navegar();
  });
  $("#rg-sim-sel")?.addEventListener("click", () => { almacen.guardar(`rg_sim_${estado.empresaId}`, JSON.stringify([...rg.sel])); location.hash = "#/rg-simulador"; });
};

function tablaSolRG(items) {
  if (!items.length) return '<div class="vacio">Sin solicitudes</div>';
  return `<div class="tabla-scroll"><table class="tabla"><thead><tr><th>Código</th><th>Origen</th><th>Clasificación</th><th>Título</th><th>Cuenta</th><th class="num">Importe</th><th>Estado</th><th></th></tr></thead>
    <tbody>${items.map((s) => `<tr><td>${esc(s.codigo)}</td><td><small>${esc(s.origen)}</small></td><td><small>${esc(s.clasificacion.replace(/_/g, " "))}</small></td>
      <td>${esc(s.titulo)}${s.motivo_sin_asiento ? `<br><small class="sub">${esc(s.motivo_sin_asiento)}</small>` : ""}</td><td>${esc(s.cuenta || "")}</td><td class="num">${num(s.importe)}</td><td>${esc(s.estado)}</td>
      <td>${s.estado === "PENDIENTE" ? `<a class="btn btn-sm" href="#/rg-generar?request_id=${s.id}&motor=${motorDeTipoRG(s.tipo_sugerido)}">Generar</a> ` : ""}<button class="btn btn-sm" data-sol="${s.id}">Clasificar</button></td></tr>`).join("")}</tbody></table></div>`;
}
function motorDeTipoRG(t) { return rg.cat.tipos.find((x) => x.codigo === t)?.motor || "MANUAL"; }
function enlazarSolRG() {
  $$("[data-sol]").forEach((b) => b.addEventListener("click", () => {
    const m = abrirModal("Clasificar solicitud", `<form id="fs" class="form-grid form-q"><label>Clasificación <select name="clasificacion">${rg.cat.clasificaciones.map((x) => `<option>${x}</option>`).join("")}</select></label>
      <label>Responsable <input name="responsable"></label><label style="grid-column:1/-1">Motivo (obligatorio si no requiere asiento o se descarta) <textarea name="motivo" rows="2"></textarea></label>
      <div class="acciones"><button class="btn btn-primario">Guardar</button><button type="button" class="btn btn-peligro" id="fs-desc">Descartar</button></div></form>`);
    const env = async (extra) => { const d = { ...datosForm(m.querySelector("#fs")), ...extra };
      try { await api(`/regularizacion/solicitudes/${b.dataset.sol}`, { method: "PATCH", params: pRG(), body: d }); cerrarModal(); navegar(); } catch (x) { toast(x.message, "err"); } };
    m.querySelector("#fs").addEventListener("submit", (e) => { e.preventDefault(); env({}); });
    m.querySelector("#fs-desc").addEventListener("click", () => env({ estado: "DESCARTADA", clasificacion: undefined }));
  }));
}

// ------------------------------------------------------------------ detalle (panel de evidencias, validaciones, historial)
async function detalleRG(id, recargar) {
  const p = await api(`/regularizacion/propuestas/${id}`, { params: pRG() });
  const v = p.validaciones.map((x) => `<tr><td>${x.codigo}</td><td>${esc(x.control)}</td><td>${x.resultado === "OK" ? '<span class="badge b-ok">OK</span>' : `<span class="badge ${x.severidad === "BLOQUEANTE" ? "b-err" : "b-warn"}">${x.severidad}</span>`}</td><td><small>${esc(x.mensaje)}</small></td></tr>`).join("");
  const m = abrirModal(`${p.codigo} · ${p.glosa}`, `<p>${estRG(p.estado)} <small class="sub">${esc(p.tipo)} · ${String(p.periodo).padStart(2, "0")}/${p.ejercicio} · v${p.version} · elaboró ${esc(p.usuario)}${p.revisado_por ? ` · revisó ${esc(p.revisado_por)}` : ""}${p.aprobado_por ? ` · aprobó ${esc(p.aprobado_por)}` : ""}</small></p>
    ${p.advertencias.map((a) => `<div class="alerta alerta-warn">${esc(a)}</div>`).join("")}
    <table class="tabla"><tbody>${[["Problema detectado", p.problema], ["Sustento", p.sustento], ["Justificación", p.justificacion], ["Efecto", p.efecto], ["Documentación requerida", p.documentacion_requerida], ["Documento sustentatorio", p.documento_sustento], ["Responsable de aprobación", p.responsable_aprobacion]].map(([a, b]) => `<tr><th style="width:26%">${a}</th><td>${esc(b || "—")}</td></tr>`).join("")}</tbody></table>
    <h3>Asiento propuesto</h3>${tablaLineasRG(p.lineas)}
    <p class="sub">Impacto: resultado ${num(p.impacto.resultado)} · activo ${num(p.impacto.activo)} · pasivo ${num(p.impacto.pasivo)} · patrimonio ${num(p.impacto.patrimonio)}</p>
    ${p.originales.length ? `<h3>Registro original (solo lectura)</h3><table class="tabla"><thead><tr><th>Asiento</th><th>Cuenta</th><th>Glosa</th><th class="num">Debe</th><th class="num">Haber</th><th></th></tr></thead><tbody>${p.originales.map((o) => `<tr><td>${esc(o.asiento)}</td><td>${esc(o.cuenta)}</td><td>${esc(o.glosa || "")}</td><td class="num">${num(o.debe)}</td><td class="num">${num(o.haber)}</td><td><a href="#" data-orig="${o.id}">ver</a></td></tr>`).join("")}</tbody></table>` : ""}
    <h3>Validaciones</h3><table class="tabla"><tbody>${v}</tbody></table>
    <h3>Evidencias</h3><table class="tabla"><tbody>${p.evidencias.map((e) => `<tr><td><small>${esc(e.origen)} · ${esc(e.tipo)}</small></td><td>${esc(e.descripcion)}${e.nombre_archivo ? ` <a href="#" data-ev="${e.id}">${esc(e.nombre_archivo)}</a>` : ""}${e.tabla === "lineas_diario" && e.registro_id ? ` <a href="#" data-orig="${e.registro_id}">asiento</a>` : ""}</td></tr>`).join("") || '<tr><td class="vacio">Sin evidencias</td></tr>'}</tbody></table>
    <form id="rg-adj" class="filtros"><input type="file" name="archivo" required><input name="descripcion" placeholder="Descripción"><button class="btn btn-sm">Adjuntar evidencia</button></form>
    <h3>Acciones</h3><div class="filtros"><input id="rg-com" placeholder="Comentario / motivo" style="flex:1">
      ${Object.entries(rg.cat.acciones).filter(([, a]) => a.origen.includes(p.estado)).map(([k]) => `<button class="btn btn-sm" data-ac="${k}">${k.replace(/_/g, " ")}</button>`).join("")}
      ${p.validacion_profesional && !p.validado_profesional_por ? '<button class="btn btn-sm" data-ac="validar_profesional">validación profesional</button>' : ""}
      <button class="btn btn-sm" data-ac="autorizar_excepcion">autorizar excepción de periodo</button>
      ${["APROBADO", "RECHAZADO", "OBSERVADO"].includes(p.estado) ? '<button class="btn btn-sm" data-ac="nueva_version">nueva versión</button>' : ""}
      ${["APROBADO", "EXPORTADO", "CONTABILIZADO"].includes(p.estado) ? '<button class="btn btn-sm" id="rg-revertir">proponer reversión</button>' : ""}
      <button class="btn btn-sm" data-ac="comentar">comentar</button><a class="btn btn-sm" href="#/rg-editor?id=${p.id}">Editor</a></div>
    <h3>Historial</h3><table class="tabla"><tbody>${p.historial.map((h) => `<tr><td><small>${fechaHora(h.creado_en)}</small></td><td>${esc(h.usuario)}</td><td>${esc(h.de_estado || "")} → ${esc(h.a_estado || "")}</td><td><small>${esc(h.comentario || "")}</small></td></tr>`).join("")}</tbody></table>
    ${p.confirmaciones.length ? `<h3>Confirmaciones del ERP</h3>${p.confirmaciones.map((c) => `<p>${esc(c.numero_asiento_erp)} · ${fecha(c.fecha_contabilizacion)} · ${num(c.importe_contabilizado)} · <b>${esc(c.resultado)}</b></p>`).join("")}` : ""}`);
  $$("[data-orig]", m).forEach((a) => a.addEventListener("click", (ev) => { ev.preventDefault(); verAsiento(Number(a.dataset.orig)); }));
  $$("[data-ev]", m).forEach((a) => a.addEventListener("click", (ev) => { ev.preventDefault(); bajar(`/regularizacion/evidencias/${a.dataset.ev}`, pRG(), "evidencia").catch((x) => toast(x.message, "err")); }));
  m.querySelector("#rg-adj").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api(`/regularizacion/propuestas/${id}/evidencias`, { method: "POST", params: pRG(), form: new FormData(ev.target) }); detalleRG(id, recargar); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-ac]", m).forEach((b) => b.addEventListener("click", async () => {
    try { const r = await api(`/regularizacion/propuestas/${id}/accion`, { method: "POST", params: pRG(), body: { accion: b.dataset.ac, comentario: $("#rg-com").value || null, lock_version: p.lock_version } });
      toast(`${b.dataset.ac.replace(/_/g, " ")}: ${r.estado}`, "ok"); detalleRG(r.id, recargar); recargar?.(); }
    catch (x) { toast(x.message, "err"); }
  }));
  $("#rg-revertir")?.addEventListener("click", async () => {
    try { const r = await api("/regularizacion/generar", { method: "POST", params: pRG(), body: { motor: "EXTORNO", ejercicio: p.ejercicio, periodo: p.periodo, parametros: { entry_id: id, tipo_reversion: "TOTAL", justificacion: $("#rg-com").value || "Reversión de la regularización aprobada" } } });
      toast(r.propuestas.length ? `Reversión ${r.propuestas[0].codigo} creada` : (r.duplicadas[0]?.mensaje || "Sin propuesta"), r.propuestas.length ? "ok" : "err"); if (r.propuestas.length) detalleRG(r.propuestas[0].id, recargar); }
    catch (x) { toast(x.message, "err"); }
  });
}
function tablaLineasRG(ls) {
  const td = ls.reduce((a, x) => a + dRG(x.debe_mn), 0), th = ls.reduce((a, x) => a + dRG(x.haber_mn), 0);
  return `<div class="tabla-scroll"><table class="tabla"><thead><tr><th>#</th><th>Cuenta</th><th>Descripción</th><th class="num">Debe</th><th class="num">Haber</th><th>Tercero</th><th>Documento</th><th>CC</th><th>Proyecto</th><th>Glosa</th></tr></thead>
    <tbody>${ls.map((x) => `<tr><td>${x.numero_linea}</td><td><b>${esc(x.cuenta)}</b></td><td><small>${esc(x.descripcion_cuenta || "")}</small></td><td class="num">${dRG(x.debe_mn) ? num(x.debe_mn) : ""}</td><td class="num">${dRG(x.haber_mn) ? num(x.haber_mn) : ""}</td>
      <td><small>${esc(x.documento_tercero || "")}</small></td><td><small>${esc([x.tipo_documento, x.serie, x.numero_documento].filter(Boolean).join(" "))}</small></td><td>${esc(x.centro_costo || "")}</td><td>${esc(x.proyecto || "")}</td><td><small>${esc(x.glosa || "")}</small></td></tr>`).join("")}</tbody>
    <tfoot><tr><th colspan="3">Totales</th><th class="num">${num(td)}</th><th class="num">${num(th)}</th><th colspan="5">${Math.abs(td - th) < 0.005 ? '<span class="badge b-ok">Cuadrado</span>' : `<span class="badge b-err">Descuadre ${num(td - th)}</span>`}</th></tr></tfoot></table></div>`;
}

// ------------------------------------------------------------------ editor profesional de asientos
const edRG = { lineas: [], cab: {}, id: null, p: null };
rutas["rg-editor"] = async () => {
  if (!(await inicioRG())) return;
  const f = parametrosHash();
  edRG.id = f.id ? Number(f.id) : null;
  edRG.p = edRG.id ? await vigente(api(`/regularizacion/propuestas/${edRG.id}`, { params: pRG() })) : null;
  const p = edRG.p;
  edRG.lineas = p ? p.lineas.map((x) => ({ cuenta: x.cuenta, debe: dRG(x.debe_mn) || "", haber: dRG(x.haber_mn) || "", tercero: x.documento_tercero || "", centro_costo: x.centro_costo || "",
    proyecto: x.proyecto || "", tipo_documento: x.tipo_documento || "", serie: x.serie || "", numero: x.numero_documento || "", glosa: x.glosa || "", linea_original_id: x.linea_original_id }))
    : [{ cuenta: "", debe: "", haber: "" }, { cuenta: "", debe: "", haber: "" }];
  const editable = !p || ["BORRADOR", "PROPUESTO", "OBSERVADO", "PENDIENTE_DOCUMENTACION"].includes(p.estado);
  const cc = await api("/regularizacion/centros", { params: pRG() });
  vista().innerHTML = `<div class="cab-vista"><div><h1>${p ? `Editor · ${esc(p.codigo)}` : "Nuevo asiento de regularización"}</h1><p class="sub">Enter: siguiente celda · Ctrl+Enter: nueva línea · Ctrl+Supr: quitar línea · Ctrl+S: guardar</p></div>
    <div class="acciones" style="margin:0">${p ? `${estRG(p.estado)} <button class="btn" id="ed-det">Detalle y acciones</button>` : ""}</div></div>
    ${editable ? "" : '<div class="alerta alerta-warn">Propuesta no editable en su estado: genere una nueva versión o una reversión desde el detalle.</div>'}
    <div class="grid grid-2"><div class="card"><form id="ed-cab" class="form-grid form-q">
      <label>Fecha contable <input type="date" name="fecha_contable" value="${p ? p.fecha_contable : `${rg.ej}-${String(Math.min(rg.per, 12)).padStart(2, "0")}-${new Date(rg.ej, Math.min(rg.per, 12), 0).getDate()}`}"></label>
      <label>Subdiario <input name="subdiario" value="${esc(p?.subdiario || "")}"></label><label>Moneda <select name="moneda"><option>PEN</option><option ${p?.moneda === "USD" ? "selected" : ""}>USD</option></select></label>
      <label>Tipo de cambio <input name="tipo_cambio" value="${p?.tipo_cambio || ""}"></label><label>Fuente del TC <input name="fuente_tipo_cambio" value="${esc(p?.fuente_tipo_cambio || "")}"></label>
      <label>Documento sustentatorio <input name="documento_sustento" value="${esc(p?.documento_sustento || "")}"></label>
      <label style="grid-column:1/-1">Glosa general <input name="glosa" value="${esc(p?.glosa || "")}" required></label>
      <label style="grid-column:1/-1">Problema detectado <input name="problema" value="${esc(p?.problema || "")}"></label>
      <label style="grid-column:1/-1">Justificación <input name="justificacion" value="${esc(p?.justificacion || "")}"></label></form></div>
      <div class="card" id="ed-imp"></div></div>
    <div class="card"><div class="tabla-scroll" style="max-height:55vh"><table class="tabla tabla-editor" id="ed-tab"><thead><tr><th>#</th><th>Cuenta</th><th class="num">Debe</th><th class="num">Haber</th><th>Tercero</th><th>T.D.</th><th>Serie</th><th>Número</th><th>CC</th><th>Proyecto</th><th>Glosa</th><th></th></tr></thead><tbody></tbody>
      <tfoot><tr><th colspan="2">Totales</th><th class="num" id="ed-td"></th><th class="num" id="ed-th"></th><th colspan="8" id="ed-cuadre"></th></tr></tfoot></table></div>
      <datalist id="dl-cuentas"></datalist><datalist id="dl-terceros"></datalist><datalist id="dl-cc">${cc.map((x) => `<option value="${esc(x.codigo)}">${esc(x.descripcion || "")}</option>`).join("")}</datalist>
      <div id="ed-val" class="sub"></div>
      <div class="acciones">${editable ? '<button class="btn" id="ed-mas">Agregar línea</button><button class="btn btn-primario" id="ed-ok">Guardar</button>' : ""}</div></div>
    ${p && p.originales.length ? `<div class="card"><h2>Asiento original (solo lectura)</h2><table class="tabla"><tbody>${p.originales.map((o) => `<tr><td>${esc(o.asiento)}</td><td>${esc(o.cuenta)}</td><td>${esc(o.glosa || "")}</td><td class="num">${num(o.debe)}</td><td class="num">${num(o.haber)}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
  pintarEdRG(editable);
  $("#ed-det")?.addEventListener("click", () => detalleRG(edRG.id, () => navegar()));
  $("#ed-mas")?.addEventListener("click", () => { edRG.lineas.push({ cuenta: "", debe: "", haber: "" }); pintarEdRG(true); });
  $("#ed-ok")?.addEventListener("click", guardarEdRG);
  document.onkeydown = (e) => {
    if (!location.hash.startsWith("#/rg-editor")) { document.onkeydown = null; return; }
    if (e.ctrlKey && e.key.toLowerCase() === "s") { e.preventDefault(); if (editable) guardarEdRG(); }
  };
};
const COLS_ED = ["cuenta", "debe", "haber", "tercero", "tipo_documento", "serie", "numero", "centro_costo", "proyecto", "glosa"];
function pintarEdRG(editable) {
  const tb = $("#ed-tab tbody");
  tb.innerHTML = edRG.lineas.map((l, i) => `<tr><td>${i + 1}</td>${COLS_ED.map((c) => `<td><input data-l="${i}" data-c="${c}" value="${esc(l[c] ?? "")}" ${editable ? "" : "disabled"}
      ${c === "cuenta" ? 'list="dl-cuentas" style="width:90px"' : c === "tercero" ? 'list="dl-terceros" style="width:110px"' : c === "centro_costo" ? 'list="dl-cc" style="width:70px"' : ["debe", "haber"].includes(c) ? 'class="num" style="width:95px" inputmode="decimal"' : c === "glosa" ? 'style="width:180px"' : 'style="width:70px"'}></td>`).join("")}
      <td>${editable ? `<button class="btn btn-sm" data-q="${i}" title="Quitar">×</button>` : ""}</td></tr>`).join("");
  $$("#ed-tab input").forEach((inp) => {
    inp.addEventListener("input", async () => {
      edRG.lineas[inp.dataset.l][inp.dataset.c] = inp.value;
      if (inp.dataset.c === "cuenta" && inp.value.length >= 2) {
        const r = await api("/regularizacion/cuentas", { params: pRG({ q: inp.value }) }).catch(() => []);
        $("#dl-cuentas").innerHTML = r.map((x) => `<option value="${esc(x.cuenta)}">${esc(x.descripcion || "")}${x.movimiento ? "" : " (título)"}</option>`).join("");
      }
      if (inp.dataset.c === "tercero" && inp.value.length >= 3) {
        const r = await api("/regularizacion/terceros", { params: pRG({ q: inp.value }) }).catch(() => []);
        $("#dl-terceros").innerHTML = r.map((x) => `<option value="${esc(x.documento)}">${esc(x.razon_social || "")}</option>`).join("");
      }
      totalesEdRG();
    });
    inp.addEventListener("keydown", (e) => {
      const ins = $$("#ed-tab input"); const k = ins.indexOf(inp);
      if (e.key === "Enter" && e.ctrlKey) { e.preventDefault(); edRG.lineas.push({ cuenta: "", debe: "", haber: "" }); pintarEdRG(true); $$(`#ed-tab input[data-l="${edRG.lineas.length - 1}"]`)[0]?.focus(); }
      else if (e.key === "Enter") { e.preventDefault(); ins[k + 1]?.focus(); }
      else if (e.key === "Delete" && e.ctrlKey) { e.preventDefault(); edRG.lineas.splice(Number(inp.dataset.l), 1); pintarEdRG(true); totalesEdRG(); }
    });
  });
  $$("[data-q]").forEach((b) => b.addEventListener("click", () => { edRG.lineas.splice(Number(b.dataset.q), 1); pintarEdRG(true); totalesEdRG(); }));
  totalesEdRG();
}
let edTimerRG = null;
function totalesEdRG() {
  const td = edRG.lineas.reduce((a, x) => a + (Number(x.debe) || 0), 0), th = edRG.lineas.reduce((a, x) => a + (Number(x.haber) || 0), 0);
  $("#ed-td").textContent = num(td); $("#ed-th").textContent = num(th);
  $("#ed-cuadre").innerHTML = Math.abs(td - th) < 0.005 && td > 0 ? '<span class="badge b-ok">Cuadrado</span>' : `<span class="badge b-err">Descuadre ${num(td - th)}</span>`;
  const ef = { activo: 0, pasivo: 0, patrimonio: 0, resultado: 0 };
  edRG.lineas.forEach((x) => { const c = x.cuenta || "", n = (Number(x.debe) || 0) - (Number(x.haber) || 0);
    if ("123".includes(c[0])) ef.activo += n; else if (c[0] === "4") ef.pasivo -= n; else if (c[0] === "5") ef.patrimonio -= n; else if ("678".includes(c[0]) && !c.startsWith("79")) ef.resultado -= n; });
  $("#ed-imp").innerHTML = `<h2>Impacto financiero</h2><table class="tabla"><tbody>${Object.entries(ef).map(([k, v]) => `<tr><td>${k[0].toUpperCase() + k.slice(1)}</td><td class="num">${num(v)}</td></tr>`).join("")}</tbody></table>
    <p class="sub">Efecto neto por rubro (la clase 9 y la 79 no afectan el resultado por naturaleza).</p>`;
  clearTimeout(edTimerRG);
  edTimerRG = setTimeout(async () => {
    const cab = datosForm($("#ed-cab")); const fch = cab.fecha_contable || "";
    const r = await api("/regularizacion/validar", { method: "POST", params: pRG(), body: { cabecera: { ejercicio: Number(fch.slice(0, 4)), periodo: Number(fch.slice(5, 7)) }, lineas: edRG.lineas } }).catch(() => null);
    if (r && $("#ed-val")) $("#ed-val").innerHTML = (r.periodo_cerrado ? '<div class="alerta alerta-warn">Periodo cerrado: requiere procedimiento excepcional autorizado.</div>' : "")
      + (r.errores.length ? `<ul>${r.errores.map((x) => `<li>Línea ${x.linea}: ${esc(x.mensaje)}</li>`).join("")}</ul>` : '<span class="badge b-ok">Sin observaciones en línea</span>');
  }, 350);
}
async function guardarEdRG() {
  const cab = datosForm($("#ed-cab"));
  const lineas = edRG.lineas.filter((x) => (x.cuenta || "").trim());
  try {
    if (edRG.id) {
      await api(`/regularizacion/propuestas/${edRG.id}`, { method: "PUT", params: pRG(), body: { ...cab, lineas, lock_version: edRG.p.lock_version } });
      toast("Propuesta guardada y revalidada", "ok"); navegar();
    } else {
      const f = cab.fecha_contable;
      const r = await api("/regularizacion/manual", { method: "POST", params: pRG(), body: { motor: "MANUAL", ejercicio: Number(f.slice(0, 4)), periodo: Number(f.slice(5, 7)), fecha: f,
        parametros: { ...cab, lineas } } });
      toast(`Borrador ${r.codigo} creado`, "ok"); location.hash = `#/rg-editor?id=${r.id}`;
    }
  } catch (x) { toast(x.message, "err"); }
}

// ------------------------------------------------------------------ generación automática por motor
const FORM_MOTOR = {
  RECLASIFICACION: [["cuenta_origen", "Cuenta origen"], ["cuenta_destino", "Cuenta destino"], ["importe", "Importe"], ["tercero", "Tercero"], ["centro_costo", "Centro de costo"], ["lineas_ids", "Líneas originales (ids, coma)"], ["justificacion", "Justificación"]],
  EXTORNO: [["linea_id", "Línea del asiento original (id)"], ["entry_id", "Propuesta a revertir (id)"], ["tipo_reversion", "Tipo", ["TOTAL", "PARCIAL", "CON_RECLASIFICACION", "PROVISION", "PROGRAMADA"]], ["importe", "Importe parcial"], ["cuenta_reclasificar", "Cuenta a reclasificar"], ["cuenta_nueva", "Cuenta nueva"], ["fecha_programada", "Fecha programada", "date"], ["justificacion", "Justificación"]],
  PROVISIONES: [["concepto", "Concepto", "concepto"], ["naturaleza", "Naturaleza", ["DEVENGADA", "INCIERTA"]], ["importe_estimado", "Importe estimado"], ["importe_confirmado", "Importe confirmado"], ["prestacion_desde", "Prestación desde", "date"], ["prestacion_hasta", "Prestación hasta", "date"], ["metodo_calculo", "Método de cálculo"], ["tercero", "Tercero"], ["centro_costo", "Centro de costo"], ["documento", "Documento de sustento"], ["fecha_prevista_facturacion", "Facturación prevista", "date"], ["fecha_prevista_reversion", "Reversión prevista", "date"], ["reversion_automatica", "Programar reversión", "check"], ["responsable", "Responsable"]],
  ANTICIPADOS: [["codigo", "Código del contrato (registro auxiliar)"], ["cuenta_gasto", "Cuenta de gasto"], ["cuenta_destino", "Cuenta de destino (9)"], ["centro_costo", "Centro de costo"], ["metodo", "Método", ["MENSUAL", "DIARIO", "PERSONALIZADO"]], ["importe_original", "Importe (si no hay registro)"], ["fecha_inicio", "Inicio", "date"], ["fecha_fin", "Fin", "date"], ["cuenta_anticipado", "Cuenta 18"], ["reconocido_libros", "Ya reconocido en libros"]],
  DIFERENCIA_CAMBIO: [["moneda", "Moneda"], ["modo", "Modo", ["CIERRE", "LIQUIDACION", "CONVERSION"]], ["cuenta", "Cuenta (liquidación)"], ["importe_me", "Importe ME (liquidación)"], ["tc_registro", "TC de registro"], ["tc_liquidacion", "TC de liquidación"], ["fuente_tipo_cambio", "Fuente del TC"]],
  DEPRECIACION: [["codigos", "Activos (códigos, coma)"], ["nueva_vida_util_meses", "Nueva vida útil (cambio de estimación)"], ["fecha_cambio", "Fecha del cambio", "date"], ["baja", "Baja de activo", "check"], ["documento_baja", "Documento de baja"], ["depreciacion_acumulada_baja", "Depreciación acumulada a la baja"]],
  DETERIORO: [["clase", "Clase", ["CXC", "EXISTENCIAS", "ACTIVO"]], ["metodologia", "Metodología", "metodologia"], ["evidencia", "Evidencia"], ["factores_prospectivos", "Factores prospectivos"], ["items", "Partidas (cuenta;tercero;recuperable por línea)", "area"]],
  SERVICIOS: [["proyecto", "Proyecto"], ["caso", "Caso", ["", "RECONOCIMIENTO", "PENDIENTE", "SUSPENDIDO", "EJERCICIO_ANTERIOR", "RECLASIFICACION_PROYECTO", "COSTO_DUPLICADO", "COSTO_CAPITALIZADO"]], ["porcentaje_ingreso_reconocido", "% de ingreso reconocido"], ["costo_ya_reconocido", "Costo ya reconocido"]],
  DESTINO: [["solo_presentacion", "Solo error de presentación (sin asiento)", "check"]],
  CUENTAS: [["lado", "Lado", ["CXC", "CXP"]], ["caso", "Caso", ["ANTICIPO_APLICACION", "COBRANZA_SIN_APLICACION", "PAGO_SIN_APLICACION", "NOTA_CREDITO_PENDIENTE", "RECLASIFICACION", "CORRIENTE_NO_CORRIENTE", "OBLIGACION_OMITIDA", "DIFERENCIA_AUXILIAR", "SALDO_ANTIGUO", "PROVISION_DUPLICADA", "DIFERENCIA_CAMBIO", "DETERIORO"]], ["tercero", "Tercero"], ["importe", "Importe"], ["cuenta_origen", "Cuenta origen"], ["cuenta_destino", "Cuenta destino"], ["documento", "Documento"], ["justificacion", "Justificación"]],
  BANCARIA: [["concepto", "Concepto", "banco"], ["cuenta_banco", "Cuenta bancaria (10x)"], ["importe", "Importe"], ["fecha", "Fecha", "date"], ["cuenta_contrapartida", "Contrapartida (si aplica)"], ["tercero", "Tercero"], ["diferencia_id", "Diferencia de conciliación (id)"]],
  PLANILLAS: [["modo", "Modo", ["AGRUPADO", "DETALLADO"]], ["diferencias", "Diferencias (concepto;planilla;libro;CC por línea)", "area"]],
  TRIBUTARIA: [["tratamiento", "Tratamiento", "tributario"], ["impuesto", "Impuesto"], ["importe", "Importe"], ["regla_id", "Regla tributaria validada (id)"], ["cuenta_debe", "Cuenta debe"], ["cuenta_haber", "Cuenta haber"], ["sentido", "Sentido", ["DEDUCIBLE", "IMPONIBLE"]]],
  PRESTAMOS: [["contrato", "Contrato"], ["caso", "Caso", ["INTERES_DEVENGADO", "RECLASIFICACION", "CUOTAS_NO_REGISTRADAS", "DIFERENCIA_CRONOGRAMA"]], ["metodo", "Método", ["PRORRATA", "INTERES_EFECTIVO"]], ["tasa_efectiva_anual", "TEA %"], ["cuenta_corriente", "Cuenta corriente"], ["cuenta_no_corriente", "Cuenta no corriente"], ["cuenta_contrapartida", "Contrapartida"]],
  NIC8: [["naturaleza", "Naturaleza", "nic8"], ["ejercicio_afectado", "Ejercicio afectado"], ["importe", "Importe"], ["cuenta_afectada", "Cuenta afectada"], ["lado_cuenta_afectada", "Lado de la cuenta afectada", ["D", "H"]], ["material", "Material", ["", "true", "false"]], ["cuenta_resultado", "Cuenta de resultados (no material / estimación)"], ["tercero", "Tercero"]],
};
rutas["rg-generar"] = async () => {
  if (!(await inicioRG())) return;
  const f = parametrosHash();
  const motor = f.motor && FORM_MOTOR[f.motor] ? f.motor : "RECLASIFICACION";
  const opts = { concepto: rg.cat.conceptos_provision, metodologia: rg.cat.metodologias, banco: rg.cat.conceptos_banco, tributario: rg.cat.tratamientos_tributarios, nic8: rg.cat.naturalezas_nic8 };
  const campo = ([k, l, t]) => Array.isArray(t) || opts[t] ? `<label>${l} <select name="${k}">${(Array.isArray(t) ? t : opts[t]).map((x) => `<option>${x}</option>`).join("")}</select></label>`
    : t === "check" ? `<label><input type="checkbox" name="${k}"> ${l}</label>` : t === "area" ? `<label style="grid-column:1/-1">${l} <textarea name="${k}" rows="4"></textarea></label>`
      : `<label>${l} <input name="${k}" ${t === "date" ? 'type="date"' : ""}></label>`;
  vista().innerHTML = `<div class="cab-vista"><div><h1>Generar propuesta automática</h1><p class="sub">Cada motor documenta problema, sustento, justificación, cuentas, efecto y documentación requerida; si el hecho no requiere asiento lo indica.</p></div></div>
    ${barraCtxRG(f.request_id ? ` <span class="badge b-info">Solicitud #${esc(f.request_id)}</span>` : "")}
    <div class="card"><div class="filtros">${Object.keys(FORM_MOTOR).map((m) => `<a class="btn btn-sm ${m === motor ? "btn-primario" : ""}" href="#/rg-generar?motor=${m}${f.request_id ? `&request_id=${f.request_id}` : ""}">${m.replace(/_/g, " ").toLowerCase()}</a>`).join("")}</div>
      <form id="fg" class="form-grid form-q">${FORM_MOTOR[motor].map(campo).join("")}<div class="acciones" style="grid-column:1/-1"><button class="btn btn-primario">Generar</button></div></form></div><div id="rg-res"></div>`;
  $("#fg").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = datosForm(ev.target);
    Object.keys(d).forEach((k) => { if (d[k] === "" || d[k] === false) delete d[k]; });
    if (d.lineas_ids) d.lineas_ids = d.lineas_ids.split(",").map((x) => Number(x.trim())).filter(Boolean);
    if (d.codigos) d.codigos = d.codigos.split(",").map((x) => x.trim()).filter(Boolean);
    if (d.material) d.material = d.material === "true";
    if (d.items) d.items = d.items.split("\n").filter((x) => x.trim()).map((x) => { const [cuenta, tercero, rec] = x.split(";"); return { cuenta, tercero, importe_recuperable: rec }; });
    if (d.diferencias) d.diferencias = d.diferencias.split("\n").filter((x) => x.trim()).map((x) => { const [concepto, pl, li, cc] = x.split(";"); return { concepto, importe_planilla: pl, importe_libro: li, centro_costo: cc }; });
    try {
      const r = await api("/regularizacion/generar", { method: "POST", params: pRG(), body: { motor, ejercicio: rg.ej, periodo: rg.per, parametros: d, request_id: f.request_id ? Number(f.request_id) : null } });
      $("#rg-res").innerHTML = `${r.propuestas.length ? `<div class="card"><h2>${r.propuestas.length} propuesta(s) generada(s)</h2>${tablaPropRG(r.propuestas, false)}</div>` : ""}
        ${r.sin_asiento.map((s) => `<div class="alerta alerta-ok"><b>Sin asiento — ${esc(s.clasificacion)}</b>: ${esc(s.justificacion)}${s.accion_alternativa ? `<br>Acción: ${esc(s.accion_alternativa)}` : ""}</div>`).join("")}
        ${r.duplicadas.map((s) => `<div class="alerta alerta-warn">${esc(s.mensaje)}</div>`).join("")}`;
      enlazarPropRG();
    } catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ biblioteca de plantillas
rutas["rg-plantillas"] = async () => {
  if (!(await inicioRG())) return;
  const ts = await vigente(api("/regularizacion/plantillas", { params: pRG() }));
  vista().innerHTML = `<div class="cab-vista"><div><h1>Biblioteca de plantillas</h1><p class="sub">Plantillas multilínea con fórmulas seguras (sin código). Las cuentas deben existir en el plan de la empresa.</p></div>
    <div class="acciones" style="margin:0">${puedeRG("plantillas") ? '<button class="btn btn-primario" id="tp-nueva">Nueva plantilla</button>' : ""}</div></div>
    <div class="card"><table class="tabla"><thead><tr><th>Código</th><th>Nombre</th><th>Categoría</th><th>Líneas</th><th>Dimensiones</th><th>Versión</th><th></th></tr></thead><tbody>
    ${ts.map((t) => `<tr><td><b>${esc(t.codigo)}</b>${t.personalizada ? ' <span class="badge b-info">empresa</span>' : ""}</td><td>${esc(t.nombre)}<br><small class="sub">${esc(t.descripcion || "")}</small></td><td><small>${esc(t.categoria)}</small></td>
      <td><small>${t.lineas.map((l) => `${l.lado} ${esc(l.cuenta)} = ${esc(l.formula)}`).join("<br>")}</small></td><td><small>${t.dimensiones_obligatorias.join(", ")}</small></td><td>${t.version}</td>
      <td><button class="btn btn-sm" data-ap="${esc(t.codigo)}">Aplicar</button> ${puedeRG("plantillas") ? `<button class="btn btn-sm" data-ed="${esc(t.codigo)}">Versionar</button>` : ""}</td></tr>`).join("")}</tbody></table>
    <p class="sub">Variables: ${rg.cat.variables.join(", ")} · cuentas como variables {cuenta_…} o códigos del plan.</p></div>`;
  const form = (t) => {
    const m = abrirModal(t ? `Nueva versión de ${t.codigo}` : "Nueva plantilla", `<form id="ft" class="form-grid form-q"><label>Código <input name="codigo" value="${esc(t?.codigo || "")}" ${t ? "readonly" : ""} required></label>
      <label>Nombre <input name="nombre" value="${esc(t?.nombre || "")}"></label><label>Categoría <select name="categoria">${rg.cat.tipos.map((x) => `<option ${t?.categoria === x.codigo ? "selected" : ""}>${x.codigo}</option>`).join("")}</select></label>
      <label>Glosa sugerida <input name="glosa_sugerida" value="${esc(t?.glosa_sugerida || "")}"></label><label>Documentación requerida <input name="documentacion_requerida" value="${esc(t?.documentacion_requerida || "")}"></label>
      <label>Responsable de aprobación <select name="responsable_aprobacion"><option>SUPERVISOR</option><option>CONTADOR</option><option>GERENCIA</option></select></label>
      <label style="grid-column:1/-1">Líneas (lado;cuenta;fórmula;glosa por línea) <textarea name="lineas" rows="5">${(t?.lineas || []).map((l) => `${l.lado};${l.cuenta};${l.formula};${l.glosa || ""}`).join("\n")}</textarea></label>
      <label style="grid-column:1/-1">Motivo <input name="motivo"></label><div class="acciones"><button class="btn btn-primario">Guardar versión</button></div></form>`);
    m.querySelector("#ft").addEventListener("submit", async (ev) => {
      ev.preventDefault(); const d = datosForm(ev.target);
      d.lineas = d.lineas.split("\n").filter((x) => x.trim()).map((x) => { const [lado, cuenta, formula, glosa] = x.split(";"); return { lado: lado.trim(), cuenta: cuenta.trim(), formula: (formula || "").trim(), glosa }; });
      try { await api("/regularizacion/plantillas", { method: "POST", params: pRG(), body: d }); cerrarModal(); navegar(); } catch (x) { toast(x.message, "err"); }
    });
  };
  $("#tp-nueva")?.addEventListener("click", () => form(null));
  $$("[data-ed]").forEach((b) => b.addEventListener("click", () => form(ts.find((t) => t.codigo === b.dataset.ed))));
  $$("[data-ap]").forEach((b) => b.addEventListener("click", () => {
    const t = ts.find((x) => x.codigo === b.dataset.ap);
    const vars = [...new Set(t.lineas.flatMap((l) => (l.formula.match(/[a-z_]+/g) || [])).filter((v) => rg.cat.variables.includes(v)))];
    const ctas = [...new Set(t.lineas.map((l) => (l.cuenta.match(/^\{([a-z_]+)\}$/) || [])[1]).filter(Boolean))];
    const m = abrirModal(`Aplicar ${t.codigo}`, `<form id="fa" class="form-grid form-q">${vars.map((v) => `<label>${v} <input name="v_${v}" required></label>`).join("")}
      ${ctas.map((c) => `<label>${c} <input name="c_${c}" list="dl-c2" required></label>`).join("")}<label>Centro de costo <input name="centro_costo"></label><label>Proyecto <input name="proyecto"></label>
      <label>Tercero <input name="tercero"></label><label style="grid-column:1/-1">Problema <input name="problema"></label><div class="acciones"><button class="btn btn-primario">Crear borrador</button></div></form>`);
    m.querySelector("#fa").addEventListener("submit", async (ev) => {
      ev.preventDefault(); const d = datosForm(ev.target);
      const variables = Object.fromEntries(vars.map((v) => [v, d[`v_${v}`]])); const cuentas = Object.fromEntries(ctas.map((c) => [c, d[`c_${c}`]]));
      try { const r = await api("/regularizacion/plantillas/aplicar", { method: "POST", params: pRG(), body: { codigo: t.codigo, ejercicio: rg.ej, periodo: rg.per, variables, cuentas,
        dimensiones: { centro_costo: d.centro_costo, proyecto: d.proyecto, tercero: d.tercero }, problema: d.problema } });
        cerrarModal(); location.hash = `#/rg-editor?id=${r.id}`; } catch (x) { toast(x.message, "err"); }
    });
  }));
};

// ------------------------------------------------------------------ generador masivo e importación
rutas["rg-masivo"] = async () => {
  if (!(await inicioRG())) return;
  const ls = await vigente(api("/regularizacion/lotes", { params: pRG() }));
  vista().innerHTML = `<div class="cab-vista"><div><h1>Generador masivo</h1><p class="sub">Selección múltiple, vista previa, validación individual y global, duplicados, cancelación y reintentos. Ningún ajuste se aprueba automáticamente.</p></div></div>
    ${barraCtxRG()}<div class="grid grid-2"><div class="card"><h2>Nuevo lote</h2><form id="fm" class="form-grid form-q">
      <label>Motor <select name="motor">${rg.cat.motores.filter((m) => m !== "MANUAL").map((m) => `<option>${m}</option>`).join("")}</select></label>
      <label>Agrupación <select name="agrupacion">${rg.cat.agrupaciones.map((a) => `<option>${a}</option>`).join("")}</select></label>
      <label style="grid-column:1/-1">Elementos (JSON: lista de parámetros por elemento) <textarea name="items" rows="8" style="font-family:monospace" placeholder='[{"cuenta_origen":"6361","cuenta_destino":"6311","importe":"100"}]'></textarea></label>
      <div class="acciones" style="grid-column:1/-1"><button type="button" class="btn" id="fm-prev">Vista previa</button><button class="btn btn-primario">Procesar lote</button></div></form><div id="fm-prog"></div><div id="fm-prev-r"></div></div>
      <div class="card"><h2>Importar asientos (CSV / XLSX)</h2><p class="sub">Columnas: asiento, fecha, cuenta, debe, haber, glosa, tercero, centro_costo, proyecto… Se crean como borradores validados.</p>
        <form id="fi" class="filtros"><input type="file" name="archivo" required><button class="btn btn-primario">Importar</button></form><div id="fi-r"></div></div></div>
    <div class="card"><h2>Lotes</h2><table class="tabla"><thead><tr><th>Lote</th><th>Motor</th><th>Estado</th><th class="num">Elementos</th><th class="num">Generadas</th><th class="num">Errores</th><th class="num">Duplicadas</th><th class="num">Con bloqueos</th><th class="num">ms</th><th></th></tr></thead>
    <tbody>${ls.map((l) => `<tr><td>${esc(l.codigo)}</td><td>${esc(l.motor)}</td><td>${esc(l.estado)}</td><td class="num">${l.total}</td><td class="num">${l.generadas}</td><td class="num">${l.con_errores}</td><td class="num">${l.duplicadas}</td><td class="num">${l.con_bloqueos}</td><td class="num">${l.duracion_ms ?? ""}</td>
      <td><button class="btn btn-sm" data-lv="${l.id}">Revisar</button> ${["REVISION_EXCEPCIONES", "COMPLETADO"].includes(l.estado) ? `<button class="btn btn-sm" data-lc="${l.id}">Enviar a revisión</button>` : ""} ${["ERROR", "CANCELADO"].includes(l.estado) ? `<button class="btn btn-sm" data-lr="${l.id}">Reintentar</button>` : ""}</td></tr>`).join("") || '<tr><td colspan="10" class="vacio">Sin lotes</td></tr>'}</tbody></table></div>`;
  const items = () => { try { return JSON.parse($("#fm [name=items]").value || "[]"); } catch { toast("JSON no válido", "err"); return null; } };
  $("#fm-prev").addEventListener("click", () => { const it = items(); if (it) $("#fm-prev-r").innerHTML = `<p>${it.length} elementos</p><pre style="max-height:200px;overflow:auto">${esc(JSON.stringify(it.slice(0, 10), null, 1))}</pre>`; });
  $("#fm").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const it = items(); if (!it) return; const d = datosForm(ev.target);
    try {
      const r = await api("/regularizacion/lotes", { method: "POST", params: pRG(), body: { motor: d.motor, agrupacion: d.agrupacion, items: it, ejercicio: rg.ej, periodo: rg.per } });
      $("#fm-prog").innerHTML = `${barraProgreso(0, "En cola")}<button class="btn btn-sm btn-peligro" id="fm-cancel">Cancelar</button>`;
      $("#fm-cancel").addEventListener("click", () => api(`/regularizacion/lotes/${r.lote_id}/cancelar`, { method: "POST", params: pRG() }));
      await esperarTrabajo(r.trabajo, (t) => { const b = $("#fm-prog .progreso-barra"); if (b) { b.style.width = `${Math.max(2, t.progreso)}%`; $("#fm-prog .progreso-txt").innerHTML = `<span>${esc(t.etapa)}</span><b>${t.progreso}%</b>`; } });
      toast("Lote procesado: revise las excepciones", "ok"); navegar();
    } catch (x) { toast(x.message, "err"); }
  });
  $("#fi").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const r = await api("/regularizacion/importar", { method: "POST", params: pRG(), form: new FormData(ev.target) });
      $("#fi-r").innerHTML = `<p>${r.creadas.length} borradores creados.</p>${r.errores.map((e) => `<div class="alerta alerta-warn">${esc(e.asiento)}: ${esc(e.mensaje)}</div>`).join("")}`; } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-lv]").forEach((b) => b.addEventListener("click", async () => {
    const l = await api(`/regularizacion/lotes/${b.dataset.lv}`, { params: pRG() });
    const ps = await api("/regularizacion/propuestas", { params: pRG({ lote: b.dataset.lv, por_pagina: 100 }) });
    abrirModal(`Lote ${l.codigo}`, `<p>Validación global: ${esc(JSON.stringify(l.validacion_global))}</p><h3>Excepciones</h3><table class="tabla"><tbody>${l.errores.map((e) => `<tr><td>#${e.elemento}</td><td>${esc(e.tipo)}</td><td><small>${esc(e.mensaje)}</small></td></tr>`).join("") || '<tr><td class="vacio">Sin excepciones</td></tr>'}</tbody></table>
      <h3>Propuestas (${ps.total})</h3>${tablaPropRG(ps.items, false)}`);
    enlazarPropRG();
  }));
  $$("[data-lc]").forEach((b) => b.addEventListener("click", async () => { try { const r = await api(`/regularizacion/lotes/${b.dataset.lc}/continuar`, { method: "POST", params: pRG() }); toast(`${r.enviadas.length} enviadas a revisión · ${r.retenidas.length} retenidas`, "ok"); navegar(); } catch (x) { toast(x.message, "err"); } }));
  $$("[data-lr]").forEach((b) => b.addEventListener("click", async () => { try { await api(`/regularizacion/lotes/${b.dataset.lr}/reintentar`, { method: "POST", params: pRG() }); navegar(); } catch (x) { toast(x.message, "err"); } }));
};

// ------------------------------------------------------------------ simulador financiero y escenarios
function eeffRG(r) {
  const o = r.estados.original, p = r.estados.proyectado;
  const fila = (k, l) => `<tr><td>${l}</td><td class="num">${num(o[k])}</td><td class="num">${num(Number(p[k]) - Number(o[k]))}</td><td class="num"><b>${num(p[k])}</b></td></tr>`;
  const io = r.indicadores.original, ip = r.indicadores.proyectado;
  const fi = (k, l) => `<tr><td>${l}</td><td class="num">${io[k] ?? "—"}</td><td class="num">${ip[k] ?? "—"}</td></tr>`;
  return `<div class="grid grid-2"><div class="card"><h2>Estados simulados</h2><table class="tabla"><thead><tr><th></th><th class="num">Original</th><th class="num">Ajustes</th><th class="num">Proyectado</th></tr></thead><tbody>
    ${fila("activo_corriente", "Activo corriente")}${fila("activo_no_corriente", "Activo no corriente")}${fila("pasivo_corriente", "Pasivo corriente")}${fila("pasivo_no_corriente", "Pasivo no corriente")}
    ${fila("patrimonio", "Patrimonio")}${fila("ingresos", "Ingresos")}${fila("costo_ventas", "Costo de ventas")}${fila("gastos", "Gastos")}${fila("resultado_ejercicio", "Resultado del ejercicio")}</tbody></table></div>
    <div class="card"><h2>Indicadores</h2><table class="tabla"><thead><tr><th></th><th class="num">Original</th><th class="num">Proyectado</th></tr></thead><tbody>
    ${fi("capital_trabajo", "Capital de trabajo")}${fi("liquidez_corriente", "Liquidez corriente")}${fi("endeudamiento", "Endeudamiento")}${fi("margen_neto", "Margen neto")}${fi("rentabilidad_activo", "Rentabilidad del activo")}${fi("rentabilidad_patrimonio", "Rentabilidad del patrimonio")}</tbody></table></div></div>`;
}
function balanceRG(r) {
  const f = r.filas.filter((x) => Number(x.ajuste_debe) || Number(x.ajuste_haber) || Number(x.deudor_original) || Number(x.acreedor_original));
  return `<div class="tabla-scroll" style="max-height:60vh"><table class="tabla"><thead><tr><th>Cuenta</th><th>Descripción</th><th class="num">S. inicial</th><th class="num">Debe</th><th class="num">Haber</th><th class="num">Deudor orig.</th><th class="num">Acreedor orig.</th><th class="num">Ajuste D</th><th class="num">Ajuste H</th><th class="num">Deudor proy.</th><th class="num">Acreedor proy.</th><th class="num">Variación</th><th>Ref.</th></tr></thead>
    <tbody>${f.map((x) => `<tr class="${Number(x.ajuste_debe) || Number(x.ajuste_haber) ? "fila-ajuste" : ""}"><td>${esc(x.cuenta)}</td><td><small>${esc(x.descripcion || "")}</small></td>${["saldo_inicial", "debe", "haber", "deudor_original", "acreedor_original", "ajuste_debe", "ajuste_haber", "deudor_proyectado", "acreedor_proyectado", "variacion"].map((k) => `<td class="num">${Number(x[k]) ? num(x[k]) : ""}</td>`).join("")}<td><small>${esc(x.referencias.join(", "))}</small></td></tr>`).join("")}</tbody>
    <tfoot><tr><th colspan="2">Totales</th>${["saldo_inicial", "debe", "haber", "deudor_original", "acreedor_original", "ajuste_debe", "ajuste_haber", "deudor_proyectado", "acreedor_proyectado"].map((k) => `<th class="num">${num(r.totales[k] || 0)}</th>`).join("")}<th colspan="2">${r.integridad.ajustes_cuadran && r.integridad.saldos_proyectados_cuadran ? '<span class="badge b-ok">Totales íntegros</span>' : '<span class="badge b-err">Revisar totales</span>'}</th></tr></tfoot></table></div>`;
}
rutas["rg-simulador"] = async () => {
  if (!(await inicioRG())) return;
  const sel = JSON.parse(almacen.leer(`rg_sim_${estado.empresaId}`, "[]") || "[]");
  const [props, escs] = await vigente(Promise.all([api("/regularizacion/propuestas", { params: pRG({ ejercicio: rg.ej, por_pagina: 300 }) }), api("/regularizacion/escenarios", { params: pRG() })]));
  const vivas = props.items.filter((p) => !["RECHAZADO", "ANULADO"].includes(p.estado));
  vista().innerHTML = `<div class="cab-vista"><div><h1>Simulador de impacto contable</h1><p class="sub">Original · ajustes propuestos · proyectado. No modifica los registros originales.</p></div></div>
    ${barraCtxRG()}<div class="grid grid-2"><div class="card"><h2>Propuestas a simular</h2><div class="tabla-scroll" style="max-height:260px"><table class="tabla"><tbody>
      ${vivas.map((p) => `<tr><td><input type="checkbox" data-s="${p.id}" ${sel.includes(p.id) ? "checked" : ""}></td><td>${esc(p.codigo)}</td><td><small>${esc(p.glosa)}</small></td><td class="num">${num(p.total_debe)}</td><td>${estRG(p.estado)}</td></tr>`).join("") || '<tr><td class="vacio">Sin propuestas</td></tr>'}</tbody></table></div>
      <div class="filtros"><label>Hasta periodo <input id="sm-h" type="number" value="${Math.min(rg.per, 12)}" style="width:70px;min-width:0"></label><label>Vista <select id="sm-v">${["NATURALEZA", "FUNCION", "CENTRO_COSTO", "PROYECTO", "MONEDA"].map((v) => `<option>${v}</option>`).join("")}</select></label>
        <button class="btn btn-primario" id="sm-ok">Simular</button><button class="btn" id="sm-xls">Balance ajustado (Excel)</button></div></div>
      <div class="card"><h2>Escenarios</h2><table class="tabla"><tbody>${escs.map((s) => `<tr><td>${esc(s.nombre)}</td><td><small>${esc(s.tipo)} · v${s.version}</small></td><td><button class="btn btn-sm" data-esc="${s.id}">Ejecutar</button></td></tr>`).join("") || '<tr><td class="vacio">Sin escenarios</td></tr>'}</tbody></table>
        <form id="se" class="filtros"><input name="nombre" placeholder="Nombre"><select name="tipo">${["SELECCIONADOS", "APROBADOS", "CIERRE_MENSUAL", "CIERRE_ANUAL", "PERSONALIZADO", "ORIGINAL"].map((t) => `<option>${t}</option>`).join("")}</select><button class="btn btn-sm">Crear con la selección</button></form>
        <a class="btn btn-sm" href="#/rg-comparador">Comparar escenarios</a></div></div><div id="sm-r"></div>`;
  const ids = () => $$("[data-s]").filter((c) => c.checked).map((c) => Number(c.dataset.s));
  const pintar = (r) => {
    $("#sm-r").innerHTML = `<div class="alerta alerta-warn">${esc(r.aviso)}</div>${r.advertencias.map((a) => `<div class="alerta alerta-warn">${esc(a)}</div>`).join("")}
      ${eeffRG(r)}<div class="card"><h2>Efecto individual de cada propuesta</h2><table class="tabla"><thead><tr><th>Propuesta</th><th>Estado</th><th class="num">Movimiento</th><th class="num">Activo</th><th class="num">Pasivo</th><th class="num">Patrimonio</th><th class="num">Resultado</th></tr></thead><tbody>
      ${r.efecto_individual.map((x) => `<tr><td>${esc(x.codigo)}</td><td>${estRG(x.estado)}</td>${["movimiento", "activo", "pasivo", "patrimonio", "resultado"].map((k) => `<td class="num">${num(x[k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      ${r.vista ? `<div class="card"><h2>Vista por ${esc($("#sm-v").value.toLowerCase().replace("_", " "))}</h2><table class="tabla"><thead><tr><th>Clave</th><th class="num">Original</th><th class="num">Ajuste</th><th class="num">Proyectado</th></tr></thead><tbody>${r.vista.map((x) => `<tr><td>${esc(x.clave)}</td><td class="num">${num(x.original)}</td><td class="num">${num(x.ajuste)}</td><td class="num">${num(x.proyectado)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <div class="card"><h2>Balance de comprobación ajustado (simulado)</h2>${balanceRG(r)}</div>`;
  };
  $("#sm-ok").addEventListener("click", async () => {
    try { pintar(await api("/regularizacion/simular", { method: "POST", params: pRG(), body: { ejercicio: rg.ej, desde: 1, hasta: Number($("#sm-h").value), ids: ids(), vista: $("#sm-v").value } })); } catch (x) { toast(x.message, "err"); }
  });
  $("#sm-xls").addEventListener("click", () => bajarPostRG("/regularizacion/simular/excel", { ejercicio: rg.ej, desde: 1, hasta: Number($("#sm-h").value), ids: ids() }, "balance_ajustado.xlsx").catch((x) => toast(x.message, "err")));
  $("#se").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const d = datosForm(ev.target);
    try { await api("/regularizacion/escenarios", { method: "POST", params: pRG(), body: { ...d, ejercicio: rg.ej, desde: 1, hasta: Number($("#sm-h").value), asientos: ["SELECCIONADOS", "PERSONALIZADO"].includes(d.tipo) ? ids() : [] } }); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-esc]").forEach((b) => b.addEventListener("click", async () => { try { pintar(await api(`/regularizacion/escenarios/${b.dataset.esc}/ejecutar`, { method: "POST", params: pRG({ vista: $("#sm-v").value }) })); } catch (x) { toast(x.message, "err"); } }));
};

rutas["rg-comparador"] = async () => {
  if (!(await inicioRG())) return;
  const escs = await vigente(api("/regularizacion/escenarios", { params: pRG() }));
  const op = escs.map((s) => `<option value="${s.id}">${esc(s.nombre)} (${esc(s.tipo)})</option>`).join("");
  vista().innerHTML = `<div class="cab-vista"><div><h1>Comparador de balances</h1><p class="sub">Diferencias por cuenta y por rubro entre dos escenarios simulados.</p></div></div>
    <div class="card"><div class="filtros"><label>Escenario A <select id="ca">${op}</select></label><label>Escenario B <select id="cb">${op}</select></label><button class="btn btn-primario" id="cmp">Comparar</button></div><div id="cmp-r"></div></div>`;
  $("#cmp").addEventListener("click", async () => {
    try { const r = await api("/regularizacion/escenarios/comparar", { params: pRG({ a: $("#ca").value, b: $("#cb").value }) });
      $("#cmp-r").innerHTML = `<div class="alerta alerta-warn">${esc(r.aviso)}</div><p>Solo en A: ${esc(r.solo_en_a.join(", ") || "—")} · Solo en B: ${esc(r.solo_en_b.join(", ") || "—")}</p>
        <table class="tabla"><thead><tr><th>Rubro</th><th class="num">A</th><th class="num">B</th><th class="num">Diferencia</th></tr></thead><tbody>${Object.entries(r.estados).map(([k, v]) => `<tr><td>${esc(k.replace(/_/g, " "))}</td><td class="num">${num(v.a)}</td><td class="num">${num(v.b)}</td><td class="num">${num(v.diferencia)}</td></tr>`).join("")}</tbody></table>
        <h3>Cuentas con diferencias</h3><table class="tabla"><tbody>${r.cuentas.map((x) => `<tr><td>${esc(x.cuenta)}</td><td class="num">${num(x.escenario_a)}</td><td class="num">${num(x.escenario_b)}</td><td class="num">${num(x.diferencia)}</td></tr>`).join("") || '<tr><td class="vacio">Sin diferencias</td></tr>'}</tbody></table>`; }
    catch (x) { toast(x.message, "err"); }
  });
};

// ------------------------------------------------------------------ panel de aprobaciones
rutas["rg-aprobaciones"] = async () => {
  if (!(await inicioRG())) return;
  const [rev, apr, obs] = await vigente(Promise.all(["PENDIENTE_REVISION,PENDIENTE_DOCUMENTACION", "VALIDADO,PENDIENTE_APROBACION", "OBSERVADO"].map((e) => api("/regularizacion/propuestas", { params: pRG({ estado: e, por_pagina: 200 }) }))));
  vista().innerHTML = `<div class="cab-vista"><div><h1>Panel de aprobaciones</h1><p class="sub">Separación de funciones: elabora ≠ revisa ≠ aprueba. Estimaciones con validación profesional previa; patrimonio, ejercicios anteriores y periodos cerrados con aprobación especializada.</p></div></div>
    <div class="card"><h2>Pendientes de revisión (${rev.total})</h2>${tablaPropRG(rev.items)}</div>
    <div class="card"><h2>Pendientes de aprobación (${apr.total})</h2>${tablaPropRG(apr.items)}</div>
    <div class="card"><h2>Observadas (${obs.total})</h2>${tablaPropRG(obs.items, false)}</div>`;
  enlazarPropRG(() => navegar());
};

// ------------------------------------------------------------------ centro de exportaciones y confirmaciones
rutas["rg-exportar"] = async () => {
  if (!(await inicioRG())) return;
  const [tpls, aprob, exps, conf] = await vigente(Promise.all([api("/regularizacion/exportacion/plantillas", { params: pRG() }), api("/regularizacion/propuestas", { params: pRG({ estado: "APROBADO,EXPORTADO", por_pagina: 300 }) }),
    api("/regularizacion/exportaciones", { params: pRG() }), api("/regularizacion/confirmaciones", { params: pRG({ pendientes: true }) })]));
  vista().innerHTML = `<div class="cab-vista"><div><h1>Centro de exportaciones</h1><p class="sub">Exportar no es contabilizar: la propuesta se marca contabilizada solo con la confirmación del ERP sin diferencias.</p></div></div>
    <div class="card"><h2>Plantillas de exportación</h2><table class="tabla"><tbody>${tpls.map((t) => `<tr><td><b>${esc(t.nombre)}</b></td><td>${esc(t.sistema)} · ${esc(t.formato)}</td><td>${t.formato_validado ? `<span class="badge b-ok">validado por ${esc(t.validado_por)}</span>` : '<span class="badge b-warn">formato no validado con el ERP</span>'}</td>
      <td><small>${t.columnas.map((c) => esc(c.encabezado)).join(" · ")}</small></td><td>${!t.formato_validado && puedeRG("configurar") ? `<button class="btn btn-sm" data-tv="${t.id}">Marcar validado</button>` : ""}</td></tr>`).join("")}</tbody></table></div>
    <div class="card"><h2>Propuestas aprobadas</h2>${tablaPropRG(aprob.items)}<div class="filtros"><select id="ex-t">${tpls.map((t) => `<option value="${t.id}">${esc(t.nombre)}</option>`).join("")}</select>
      <input id="ex-m" placeholder="Motivo de reexportación (si aplica)"><button class="btn btn-primario" id="ex-ok">Exportar seleccionadas</button></div></div>
    <div class="card"><h2>Exportaciones</h2><table class="tabla"><thead><tr><th>Identificador</th><th>Formato</th><th>Asientos</th><th class="num">Total</th><th>Usuario</th><th></th></tr></thead><tbody>
      ${exps.map((x) => `<tr><td>${esc(x.identificador)}${x.reexportacion ? ' <span class="badge b-warn">reexportación</span>' : ""}</td><td>${esc(x.formato)}</td><td><small>${x.asientos.map((a) => esc(a.codigo)).join(", ")}</small></td><td class="num">${num(x.total_debe)}</td><td>${esc(x.usuario)}</td><td><button class="btn btn-sm" data-xd="${x.id}">Descargar</button></td></tr>`).join("") || '<tr><td colspan="6" class="vacio">Sin exportaciones</td></tr>'}</tbody></table></div>
    <div class="grid grid-2"><div class="card"><h2>Confirmar contabilización</h2><form id="fc" class="form-grid form-q"><label>Propuesta (id) <input name="id" required></label><label>Asiento en el ERP <input name="numero_asiento_erp" required></label>
      <label>Fecha de contabilización <input type="date" name="fecha_contabilizacion" required></label><label>Importe contabilizado <input name="importe_contabilizado" required></label><label>Usuario ERP <input name="usuario_erp"></label>
      <label>Documento <input type="file" name="archivo"></label><div class="acciones"><button class="btn btn-primario">Registrar</button></div></form>
      <form id="fr" class="filtros"><input type="file" name="archivo" required><button class="btn">Importar respuesta del ERP</button></form></div>
    <div class="card"><h2>Confirmaciones con diferencias (${conf.length})</h2>${conf.map((c) => `<div class="alerta alerta-warn">Propuesta #${c.entry_id} · ERP ${esc(c.numero_asiento_erp)}: ${c.diferencias.map((d) => esc(`${d.concepto} (${d.aprobado} → ${d.contabilizado})`)).join("; ")}
      <div class="filtros"><input data-cc="${c.id}" placeholder="Resolución"><button class="btn btn-sm" data-ca="${c.id}" data-d="ACEPTAR">Aceptar</button><button class="btn btn-sm" data-ca="${c.id}" data-d="RECHAZAR">Rechazar</button></div></div>`).join("") || '<p class="sub">Sin diferencias pendientes.</p>'}</div></div>`;
  enlazarPropRG(() => navegar());
  $("#ex-ok").addEventListener("click", async () => {
    try { const r = await api("/regularizacion/exportar", { method: "POST", params: pRG(), body: { template_id: Number($("#ex-t").value), ids: [...rg.sel], motivo_reexportacion: $("#ex-m").value || null } });
      toast(`Exportación ${r.identificador}`, "ok"); rg.sel.clear(); bajar(`/regularizacion/exportaciones/${r.id}/archivo`, pRG(), r.nombre_archivo); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-xd]").forEach((b) => b.addEventListener("click", () => bajar(`/regularizacion/exportaciones/${b.dataset.xd}/archivo`, pRG(), "exportacion").catch((x) => toast(x.message, "err"))));
  $$("[data-tv]").forEach((b) => b.addEventListener("click", async () => { const nota = prompt("Describa la prueba de importación realizada en el ERP:"); if (!nota) return;
    try { await api(`/regularizacion/exportacion/plantillas/${b.dataset.tv}/validar`, { method: "POST", params: pRG(), body: { nota } }); navegar(); } catch (x) { toast(x.message, "err"); } }));
  $("#fc").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const fd = new FormData(ev.target); const id = fd.get("id"); fd.delete("id"); if (!fd.get("archivo")?.name) fd.delete("archivo");
    try { const r = await api(`/regularizacion/propuestas/${id}/confirmacion`, { method: "POST", params: pRG(), form: fd }); toast(`Confirmación ${r.resultado}`, r.resultado === "CONFORME" ? "ok" : "err"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $("#fr").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const r = await api("/regularizacion/confirmaciones/importar", { method: "POST", params: pRG(), form: new FormData(ev.target) }); toast(`${r.procesadas.length} procesadas · ${r.errores.length} errores`, "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-ca]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/regularizacion/confirmaciones/${b.dataset.ca}/revisar`, { method: "POST", params: pRG(), body: { decision: b.dataset.d, comentario: $(`[data-cc="${b.dataset.ca}"]`).value } }); navegar(); } catch (x) { toast(x.message, "err"); }
  }));
};

// ------------------------------------------------------------------ historial y configuración
rutas["rg-historial"] = async () => {
  if (!(await inicioRG())) return;
  const h = await vigente(api("/regularizacion/historial", { params: pRG() }));
  const b = puedeRG("revisar") ? await api("/regularizacion/bitacora", { params: pRG() }).catch(() => null) : null;
  vista().innerHTML = `<div class="cab-vista"><div><h1>Historial de regularizaciones</h1><p class="sub">Cambios de estado, revisiones, aprobaciones, exportaciones, confirmaciones y reversiones. Nada se elimina.</p></div></div>
    ${b ? `<div class="alerta ${b.verificacion.integra ? "alerta-ok" : "alerta-err"}">Bitácora encadenada: ${b.verificacion.integra ? `íntegra (${b.verificacion.eventos} eventos)` : `ALTERADA en el evento ${b.verificacion.primer_evento_alterado}`}</div>` : ""}
    <div class="card"><table class="tabla"><thead><tr><th>Fecha</th><th>Propuesta</th><th>Usuario</th><th>Rol</th><th>Cambio</th><th>Comentario</th></tr></thead><tbody>
    ${h.items.map((x) => `<tr><td><small>${fechaHora(x.creado_en)}</small></td><td>${x.codigo ? `<a href="#/rg-editor?id=${x.entidad_id}">${esc(x.codigo)}</a>` : `${esc(x.entidad)} ${x.entidad_id}`}</td><td>${esc(x.usuario)}</td><td>${esc(x.rol || "")}</td><td>${esc(x.de_estado || "")} → ${esc(x.a_estado || "")}</td><td><small>${esc(x.comentario || "")}</small></td></tr>`).join("") || '<tr><td colspan="6" class="vacio">Sin historial</td></tr>'}</tbody></table></div>`;
};

rutas["rg-config"] = async () => {
  if (!(await inicioRG())) return;
  const [reglas, pers] = await vigente(Promise.all([api("/regularizacion/reglas", { params: pRG() }), api("/regularizacion/periodos", { params: pRG() })]));
  const cuentas = reglas.find((r) => r.tipo === "CUENTAS")?.parametros || {};
  vista().innerHTML = `<div class="cab-vista"><div><h1>Configuración de regularizaciones</h1><p class="sub">Cuentas por concepto (solo cuentas del plan), periodos, políticas y reglas tributarias con fuente oficial y validación.</p></div></div>
    <div class="grid grid-2"><div class="card"><h2>Cuentas por concepto</h2><form id="fcu" class="form-grid form-q">${rg.cat.cuentas_configurables.map((c) => `<label>${c.replace(/_/g, " ")} <input name="${c}" value="${esc(cuentas[c] || "")}" placeholder="sugerencia PCGE"></label>`).join("")}
      <div class="acciones" style="grid-column:1/-1"><button class="btn btn-primario">Guardar</button></div></form></div>
    <div class="card"><h2>Periodos</h2><table class="tabla"><tbody>${pers.map((p) => `<tr><td>${p.ejercicio}-${String(p.periodo).padStart(2, "0")}</td><td>${esc(p.estado)}</td><td><small>${esc(p.usuario)} ${esc(p.motivo || "")}</small></td></tr>`).join("") || '<tr><td class="vacio">Todos abiertos</td></tr>'}</tbody></table>
      <form id="fpe" class="filtros"><input name="ejercicio" type="number" value="${rg.ej}" style="width:90px;min-width:0"><input name="periodo" type="number" value="${rg.per}" style="width:60px;min-width:0"><select name="estado"><option>CERRADO</option><option>ABIERTO</option></select><input name="motivo" placeholder="Motivo"><button class="btn btn-sm">Aplicar</button></form>
      <h2>Reglas</h2><table class="tabla"><tbody>${reglas.map((r) => `<tr><td>${esc(r.tipo)} · ${esc(r.clave)}</td><td><small>${esc(JSON.stringify(r.parametros))}</small></td><td><small>${esc(r.fuente_oficial || "")}</small></td><td>${esc(r.estado_validacion)}${r.estado_validacion === "PENDIENTE" ? ` <button class="btn btn-sm" data-vr="${r.id}">Validar</button>` : ""}</td></tr>`).join("") || '<tr><td class="vacio">Sin reglas</td></tr>'}</tbody></table>
      <form id="fre" class="form-grid form-q"><label>Tipo <select name="tipo">${rg.cat.tipos_regla.filter((t) => t !== "CUENTAS").map((t) => `<option>${t}</option>`).join("")}</select></label><label>Clave <input name="clave" value="*"></label>
        <label style="grid-column:1/-1">Parámetros (JSON) <input name="parametros" value="{}"></label><label>Norma de referencia <input name="norma_referencia"></label><label>Fuente oficial <input name="fuente_oficial"></label>
        <label>Vigente desde <input type="date" name="vigente_desde"></label><div class="acciones"><button class="btn btn-sm">Registrar regla</button></div></form></div></div>`;
  $("#fcu").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const d = datosForm(ev.target); Object.keys(d).forEach((k) => { if (!d[k]) delete d[k]; });
    try { await api("/regularizacion/reglas", { method: "POST", params: pRG(), body: { tipo: "CUENTAS", parametros: d } }); toast("Cuentas guardadas", "ok"); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $("#fpe").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const d = datosForm(ev.target);
    try { await api("/regularizacion/periodos", { method: "POST", params: pRG(), body: { ...d, ejercicio: Number(d.ejercicio), periodo: Number(d.periodo) } }); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $("#fre").addEventListener("submit", async (ev) => {
    ev.preventDefault(); const d = datosForm(ev.target);
    try { d.parametros = JSON.parse(d.parametros || "{}"); Object.keys(d).forEach((k) => { if (d[k] === "") delete d[k]; });
      await api("/regularizacion/reglas", { method: "POST", params: pRG(), body: d }); navegar(); } catch (x) { toast(x.message, "err"); }
  });
  $$("[data-vr]").forEach((b) => b.addEventListener("click", async () => { try { await api(`/regularizacion/reglas/${b.dataset.vr}/validar`, { method: "POST", params: pRG() }); navegar(); } catch (x) { toast(x.message, "err"); } }));
};
