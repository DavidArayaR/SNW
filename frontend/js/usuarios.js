/* Gestión de usuarios y permisos (administrador / desarrollador).
   Página «Usuarios» (usuarios.html) */
(function () {
const $ = (s) => document.querySelector(s);

function authHeaders(extra = {}) {
  return { Authorization: "Bearer " + (localStorage.getItem("snw_token") || ""), ...extra };
}

if (!localStorage.getItem("snw_token")) location.replace("login.html");

const selEl = $("#selUsuario");
const detalleEl = $("#detalle");
const vacioEl = $("#vacio");
const toastEl = $("#toast");

const PERM_LABEL = {
  mensajeria: "Mensajería",
  historial: "Historial",
  plantillas_editar: "Editar plantillas",
  plantillas_eliminar: "Eliminar plantillas",
  csv_subir: "Subir CSV",
  pacientes_vaciar: "Vaciar pacientes de un área",
  pacientes_ver_datos: "Ver datos de pacientes (Historial y Base de datos)",
  envio_manual: "Crear envíos manuales",
  envio_programado: "Crear envíos programados",
  call_center_registro: "Ver registro de respuestas de call center",
  clinimetrics_acceso: "Mostrar CliniMetrics en el menú",
  call_center_reintentar: "Reintentar derivaciones de call center",
  envios_decidir: "Aprobar o rechazar envíos",
  envios_cancelar: "Cancelar, pausar o reanudar envíos",
};
const _EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;
const PERM_PAGINAS = ["mensajeria", "historial", "clinimetrics_acceso"];
const PERM_ACCIONES = ["plantillas_editar", "plantillas_eliminar", "csv_subir", "pacientes_vaciar",
  "pacientes_ver_datos", "call_center_registro", "call_center_reintentar",
  "envios_decidir", "envios_cancelar"];
const PERMISOS_BASICOS = ["mensajeria", "historial", "plantillas_editar"];
const ROL_LABEL = { usuario: "Usuario", supervisor: "Supervisor", administrador: "Administrador", desarrollador: "Desarrollador" };
const ROLES_TOTALES = ["administrador", "desarrollador"];

let estado = { usuarios: [], roles: [], mi_rol: "", puede_cambiar_rol: false };
let seleccion = null;   // correo de la cuenta mostrada en el panel
let borrarCorreo = null;

let toastTimer;
function toast(msg, tipo = "ok") {
  clearTimeout(toastTimer);
  toastEl.textContent = msg;
  toastEl.className = `toast visible toast--${tipo}`;
  // Los errores no se desvanecen solos: se cierran con click para leerlos bien.
  if (tipo === "ok") {
    toastTimer = setTimeout(() => toastEl.classList.remove("visible"), 3200);
  }
}

// Los errores no se desvanecen solos: se cierran con click para leerlos bien.
toastEl.addEventListener("click", () => toastEl.classList.remove("visible"));

function esc(t) {
  const d = document.createElement("div");
  d.textContent = t ?? "";
  return d.innerHTML;
}

function fmtMoneda(monto, moneda) {
  const entero = Number.isInteger(monto);
  const s = monto.toLocaleString("de-DE", {
    minimumFractionDigits: entero ? 0 : 2,
    maximumFractionDigits: entero ? 0 : 2,
  });
  return `${s} ${moneda}`;
}

const ENVIO_ESTADO_LABEL = {
  completado: "Enviado", enviado: "Enviado", cancelado: "Cancelado",
  aprobado: "Aprobado", pendiente: "Programado", enviando: "Enviando",
  rechazado: "Rechazado", error: "Error",
};

// Paginación de las tablas «Envíos realizados» y «Actividad»: igual que en
// Pacientes —paginador arriba con navegación completa, info y «Por página» (10 a 100)—
// y tabla scrolleable con header fijo.
const PAGE_SIZES = [10, 25, 50, 100];

function renderPaginado(contenedor, lista, renderTabla, vacioTxt, sizeKey) {
  const total = lista.length;
  let pageSize = Math.min(100, Math.max(10,
    Number(contenedor._pageSize || localStorage.getItem(sizeKey)) || 10));
  contenedor._pageSize = pageSize;
  const paginas = Math.max(1, Math.ceil(total / pageSize));
  let pagina = contenedor._pagina || 1;
  if (pagina > paginas) pagina = paginas;
  if (pagina < 1) pagina = 1;
  contenedor._pagina = pagina;
  const parte = lista.slice((pagina - 1) * pageSize, pagina * pageSize);
  const repaginar = () => renderPaginado(contenedor, lista, renderTabla, vacioTxt, sizeKey);
  contenedor.innerHTML =
    `<div class="pag-grupo">` +
      `<span class="pag-info">Página ${pagina} de ${paginas} · ${total} registro${total === 1 ? "" : "s"}</span>` +
      `<span class="pag-fila pag-navegacion">` +
        `<button type="button" class="btn btn--ghost" data-pag="prim" title="Primera página" aria-label="Primera página"${pagina <= 1 ? " disabled" : ""}><i class="fa-solid fa-angles-left" aria-hidden="true"></i></button>` +
        `<button type="button" class="btn btn--ghost" data-pag="ant" title="Página anterior" aria-label="Página anterior"${pagina <= 1 ? " disabled" : ""}><i class="fa-solid fa-angle-left" aria-hidden="true"></i></button>` +
        `<input class="pag-ir" data-pag-ir type="number" min="1" max="${paginas}" step="1" inputmode="numeric" placeholder="..." value="${pagina}" aria-label="Ir a la página, de 1 a ${paginas}"${paginas === 1 ? " disabled" : ""}>` +
        `<button type="button" class="btn btn--ghost" data-pag="sig" title="Página siguiente" aria-label="Página siguiente"${pagina >= paginas ? " disabled" : ""}><i class="fa-solid fa-angle-right" aria-hidden="true"></i></button>` +
        `<button type="button" class="btn btn--ghost" data-pag="ult" title="Última página" aria-label="Última página"${pagina >= paginas ? " disabled" : ""}><i class="fa-solid fa-angles-right" aria-hidden="true"></i></button>` +
      `</span>` +
      `<span class="pag-fila">` +
        `<label class="pag-label">Por página:</label>` +
        `<select data-pagesize aria-label="Registros por página">` +
          PAGE_SIZES.map((n) => `<option value="${n}"${n === pageSize ? " selected" : ""}>${n}</option>`).join("") +
        `</select>` +
      `</span>` +
    `</div>` +
    (parte.length
      ? `<div class="usr-tabla-scroll">${renderTabla(parte)}</div>`
      : `<p class="usr-envios__vacio">${vacioTxt}</p>`);
  contenedor.querySelectorAll("[data-pag]").forEach((b) =>
    b.addEventListener("click", () => {
      const destino = { prim: 1, ant: pagina - 1, sig: pagina + 1, ult: paginas }[b.dataset.pag];
      contenedor._pagina = Math.max(1, Math.min(paginas, destino || pagina));
      repaginar();
    }));
  const irPagina = contenedor.querySelector("[data-pag-ir]");
  const confirmarPagina = () => {
    const destino = Number(irPagina.value);
    if (!Number.isSafeInteger(destino) || destino < 1) { irPagina.value = String(pagina); return; }
    contenedor._pagina = Math.min(paginas, destino);
    repaginar();
  };
  irPagina.addEventListener("focus", () => irPagina.select());
  irPagina.addEventListener("change", confirmarPagina);
  irPagina.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); confirmarPagina(); }
  });
  const selTam = contenedor.querySelector("[data-pagesize]");
  if (selTam) selTam.addEventListener("change", () => {
    contenedor._pageSize = Math.min(100, Math.max(10, Number(selTam.value) || 10));
    localStorage.setItem(sizeKey, String(contenedor._pageSize));
    contenedor._pagina = 1;
    repaginar();
  });
}

function renderEnviosUsuario(lista) {
  if (!lista.length) return `<p class="usr-envios__vacio">Sin envíos registrados.</p>`;
  const filas = lista.map((e) => {
    const costoTxt = e.costo ? fmtMoneda(e.costo.costo, e.costo.moneda) : "—";
    return `<tr>` +
      `<td>${esc(e.fecha)}</td>` +
      `<td>${esc(e.plantilla_nombre || e.plantilla_clave || "—")}</td>` +
      `<td>${e.origen === "programado" ? "Programado" : "Manual"}</td>` +
      `<td><span class="usr-tag usr-tag--envio-${esc(e.estado)}">${esc(ENVIO_ESTADO_LABEL[e.estado] || e.estado)}</span></td>` +
      `<td>${e.total_pacientes ?? 0}</td>` +
      `<td>${costoTxt}</td>` +
    `</tr>`;
  }).join("");
  return `<table class="usr-envios__tabla">` +
    `<thead><tr><th>Fecha</th><th>Plantilla</th><th>Tipo de envío</th><th>Estado</th><th>Pacientes</th><th>Costo</th></tr></thead>` +
    `<tbody>${filas}</tbody></table>`;
}

async function cargarEnviosUsuario(correo, contenedor) {
  if (!contenedor) return;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(correo) + "/envios", {
      headers: authHeaders(), cache: "no-store",
    });
    if (r.status === 401) { window.snwSesionExpirada(); return; }
    if (!r.ok) throw new Error();
    const lista = await r.json();
    if (seleccion !== correo) return;   // la selección cambió mientras cargaba
    contenedor._pagina = 1;
    renderPaginado(contenedor, Array.isArray(lista) ? lista : [], renderEnviosUsuario, "Sin envíos registrados.", "snw_page_size_usr_envios");
  } catch (e) {
    console.error("[usuarios.js cargarEnviosUsuario()]", e);
    if (seleccion === correo) contenedor.innerHTML = `<p class="usr-envios__vacio">No se pudieron cargar los envíos.</p>`;
  }
}

const AUDITORIA_ACCION_LABEL = {
  invitar: "Invitación enviada",
  cuenta_creada: "Cuenta creada",
  editar: "Cambios en la cuenta",
  correo_recuperacion: "Correo de recuperación asignado",
  reset_clave: "Cambio de contraseña activado",
  eliminar: "Cuenta eliminada",
  plantilla_creada: "Plantilla creada",
  paciente_creado: "Paciente agregado",
};

function renderAuditoriaUsuario(lista) {
  if (!lista.length) return `<p class="usr-envios__vacio">Sin actividad registrada.</p>`;
  const filas = lista.map((a) => {
    return `<tr>` +
      `<td>${esc(a.fecha)}</td>` +
      `<td><span class="usr-tag usr-tag--${esc(a.accion)}">${esc(AUDITORIA_ACCION_LABEL[a.accion] || a.accion)}</span></td>` +
      `<td>${esc(a.objetivo || "—")}</td>` +
      `<td>${esc(a.detalle || "")}</td>` +
    `</tr>`;
  }).join("");
  return `<table class="usr-envios__tabla">` +
    `<thead><tr><th>Fecha</th><th>Acción</th><th>Objetivo</th><th>Detalle</th></tr></thead>` +
    `<tbody>${filas}</tbody></table>`;
}

async function cargarAuditoriaUsuario(correo, contenedor) {
  if (!contenedor) return;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(correo) + "/auditoria", {
      headers: authHeaders(), cache: "no-store",
    });
    if (r.status === 401) { window.snwSesionExpirada(); return; }
    if (!r.ok) throw new Error();
    const lista = await r.json();
    if (seleccion !== correo) return;
    contenedor._pagina = 1;
    renderPaginado(contenedor, Array.isArray(lista) ? lista : [], renderAuditoriaUsuario, "Sin actividad registrada.", "snw_page_size_usr_auditoria");
  } catch (e) {
    console.error("[usuarios.js cargarAuditoriaUsuario()]", e);
    if (seleccion === correo) contenedor.innerHTML = `<p class="usr-envios__vacio">No se pudo cargar la actividad.</p>`;
  }
}

async function cargar(mostrarFeedback = false) {
  try {
    const r = await fetch("api/usuarios", { headers: authHeaders(), cache: "no-store" });
    if (r.status === 401) { window.snwSesionExpirada(); return; }
    if (r.status === 403) { location.replace("mensajeria.html"); return; }
    if (!r.ok) throw new Error();
    estado = await r.json();
    $("#badgeRol").textContent = ROL_LABEL[estado.mi_rol] || estado.mi_rol || "";
    const info = $("#devInfo");
    if (info && estado.max_desarrolladores) {
      info.textContent = `Desarrolladores: ${estado.desarrolladores} de ${estado.max_desarrolladores}.`;
    }
    render();
    if (mostrarFeedback) toast("Usuarios actualizados correctamente.");
  } catch (e) {
    console.error("[usuarios.js cargar()]", e);
    if (detalleEl) detalleEl.innerHTML = '<p class="usuarios-cargando usuarios-cargando--error">No se pudieron cargar las cuentas.</p>';
    toast("No se pudieron cargar las cuentas.", "error");
  }
}

function permisosCheckboxes(rol, permisos, editable) {
  if (ROLES_TOTALES.indexOf(rol) !== -1) {
    return `<p class="usr-total-nota">El rol <strong>${esc(ROL_LABEL[rol] || rol)}</strong> tiene acceso total a todo el sistema; sus permisos no se editan por separado.</p>`;
  }
  const set = new Set(permisos || []);
  const bloque = (titulo, claves) =>
    `<div class="usr-perms__grupo">${titulo}</div>` +
    claves.map((k) => {
      const on = set.has(k);
      return `<label class="usr-perm${on ? "" : " usr-perm--off"}">` +
        `<input type="checkbox" data-perm="${k}"${on ? " checked" : ""}${editable ? "" : " disabled"}>` +
        `<span>${esc(PERM_LABEL[k] || k)}</span></label>`;
    }).join("");
  const envios = ["envio_manual", "envio_programado"].map((k) => {
    const on = set.has(k);
    const directo = set.has(`${k}_directo`);
    return `<div class="usr-perm-envio">` +
      `<label class="usr-perm${on ? "" : " usr-perm--off"}">` +
        `<input type="checkbox" data-perm="${k}"${on ? " checked" : ""}${editable ? "" : " disabled"}>` +
        `<span>${esc(PERM_LABEL[k])}</span></label>` +
      `<label class="usr-perm usr-perm--confirmacion">` +
        `<input type="checkbox" data-requiere-confirmacion="${k}"${directo ? "" : " checked"}${editable && on ? "" : " disabled"}>` +
        `<span>Necesita confirmación</span></label></div>`;
  }).join("");
  return `<div class="usr-perms">${bloque("Páginas", PERM_PAGINAS)}${bloque("Acciones", PERM_ACCIONES)}` +
    `<div class="usr-perms__grupo">Envíos</div>${envios}</div>`;
}

function rolControl(u) {
  if (estado.puede_cambiar_rol && u.editable) {
    // Un administrador solo puede ascender a «administrador»; nunca a «desarrollador».
    let disponibles = estado.roles || ["usuario", "supervisor", "administrador", "desarrollador"];
    if (estado.mi_rol === "administrador") {
      disponibles = disponibles.filter((r) => r !== "desarrollador");
    }
    const opts = disponibles
      .map((r) => `<option value="${r}"${r === u.rol ? " selected" : ""}>${esc(ROL_LABEL[r] || r)}</option>`)
      .join("");
    return `<select data-rol>${opts}</select>`;
  }
  return `<span class="usr-tag usr-tag--${esc(u.rol)}">${esc(ROL_LABEL[u.rol] || u.rol)}</span>`;
}

// Cuentas agrupadas por rol para el select (Desarrolladores,
// Administradores, Supervisores, Usuarios; roles nuevos al final).
const ORDEN_ROLES = ["desarrollador", "administrador", "supervisor", "usuario"];
const GRUPO_ROL_LABEL = {
  desarrollador: "Desarrolladores",
  administrador: "Administradores",
  supervisor: "Supervisores",
  usuario: "Usuarios",
};
function gruposCuentas(us) {
  const grupos = [];
  for (const r of ORDEN_ROLES) {
    const cuentas = us.filter((u) => u.rol === r);
    if (cuentas.length) grupos.push({ etiqueta: GRUPO_ROL_LABEL[r], cuentas });
  }
  const resto = us.filter((u) => ORDEN_ROLES.indexOf(u.rol) === -1);
  if (resto.length) grupos.push({ etiqueta: "Otras cuentas", cuentas: resto });
  return grupos;
}

function render() {
  const us = estado.usuarios || [];
  vacioEl.hidden = us.length > 0;
  selEl.parentElement.hidden = us.length === 0;

  // Mantener la selección si sigue existiendo; si no, abrir en la primera
  // cuenta gestionable (o la primera de la lista si no hay ninguna).
  if (!us.some((u) => u.usuario === seleccion)) {
    const primeraEditable = us.find((u) => u.editable);
    seleccion = (primeraEditable || us[0] || {}).usuario || null;
  }

  selEl.innerHTML = gruposCuentas(us).map((g) => {
    const ops = g.cuentas.map((u) => {
      const etq = u.usuario + (u.es_actual ? " (tú)" : "");
      return `<option value="${esc(u.usuario)}"${u.usuario === seleccion ? " selected" : ""}>${esc(etq)}</option>`;
    }).join("");
    return `<optgroup label="${esc(g.etiqueta)}">${ops}</optgroup>`;
  }).join("");
  if (seleccion) selEl.value = seleccion;

  renderDetalle();
}

let tabUsr = localStorage.getItem("snw_tab_usuarios") || "cuenta";
if (["cuenta", "permisos", "auditoria"].indexOf(tabUsr) === -1) tabUsr = "cuenta";

function posicionarIndicadorTabsUsr() {
  const barra = detalleEl.querySelector(".usr-tabs");
  const activa = barra?.querySelector(".usr-tab.activo");
  if (!barra || !activa) return;
  const rectBarra = barra.getBoundingClientRect();
  const rectActiva = activa.getBoundingClientRect();
  barra.style.setProperty("--usr-indicador-x", `${rectActiva.left - rectBarra.left - barra.clientLeft}px`);
  barra.style.setProperty("--usr-indicador-ancho", `${rectActiva.width}px`);
}

function renderDetalle() {
  const u = (estado.usuarios || []).find((x) => x.usuario === seleccion);
  if (!u) { detalleEl.innerHTML = ""; return; }
  const bloqueada = !u.editable;
  const tabActiva = (t) => (t === tabUsr ? " activo" : "");
  const panelOculto = (t) => (t === tabUsr ? "" : " hidden");
  detalleEl.innerHTML =
    // Card única con pestañas: Cuenta (datos), Permisos y Auditoría.
    `<div class="usr-card${bloqueada ? " usr-card--bloqueada" : ""}" data-correo="${esc(u.usuario)}">` +
      `<div class="usr-card__cab">` +
        `<span class="usr-card__correo">${esc(u.usuario)}</span>` +
        (u.es_actual ? `<span class="usr-tag usr-tag--yo">Tú</span>` : "") +
        (estado.puede_cambiar_rol && u.editable ? "" : `<span class="usr-tag usr-tag--${esc(u.rol)}">${esc(ROL_LABEL[u.rol] || u.rol)}</span>`) +
        (u.activo === false ? `<span class="usr-tag usr-tag--inactivo">Desactivada</span>` : "") +
      `</div>` +
      `<div class="usr-tabs" role="tablist">` +
        `<button type="button" class="usr-tab${tabActiva("cuenta")}" data-tab="cuenta" role="tab">Cuenta</button>` +
        `<button type="button" class="usr-tab${tabActiva("permisos")}" data-tab="permisos" role="tab">Permisos</button>` +
        `<button type="button" class="usr-tab${tabActiva("auditoria")}" data-tab="auditoria" role="tab">Auditoría</button>` +
      `</div>` +
      `<div class="usr-grid" data-panel="cuenta"${panelOculto("cuenta")}>` +
        `<label>Nombre</label>` +
        `<div><input type="text" data-nombre value="${esc(u.nombre)}" maxlength="120"${u.editable ? "" : " disabled"}></div>` +
        (estado.puede_cambiar_rol && u.editable ? `<label>Rol</label><div>${rolControl(u)}</div>` : "") +
        `<label>Áreas</label>` +
        `<div>${(u.areas && u.areas.length ? u.areas.map((e) =>
            `<span class="usr-tag">${esc(e.nombre_visible)}</span>`).join(" ")
          : `<span class="field__hint">Sin áreas asignadas.</span>`)}` +
          `<p class="field__hint" style="margin:6px 0 0;">Se asignan en la pestaña Áreas. Sin ellas, la cuenta solo usa las bases desarrollo/producción.</p></div>` +
        (u.editable ?
          `<label>Acceso</label>` +
          `<div><label class="usr-check"><input type="checkbox" data-activo${u.activo === false ? "" : " checked"}> Cuenta activa (puede iniciar sesión)</label></div>`
          : "") +
        (u.editable ?
          `<label>Correo</label>` +
          `<div class="usr-reset">` +
            `<div class="usr-reset__correo">` +
              `<input type="email" data-correo-rec value="${esc(u.correo_recuperacion || "")}" placeholder="correo@ejemplo.cl">` +
              `<button type="button" class="btn btn--ghost" data-guardar-correo>Guardar correo</button>` +
            `</div>` +
            `<button type="button" class="btn btn--primary" data-enviar-reset data-correo-guardado="${esc(u.correo_recuperacion || "")}"${u.correo_recuperacion ? "" : " disabled"}>Activar cambio de contraseña</button>` +
            `<p class="usr-reset__hint" data-reset-hint>` +
              (u.correo_recuperacion
                ? `Se enviará un enlace de cambio de contraseña a <strong>${esc(u.correo_recuperacion)}</strong>.`
                : `Esta cuenta no tiene correo asignado: escribe uno y presiona «Guardar correo» para poder activar el cambio de contraseña.`) +
            `</p>` +
          `</div>`
          : "") +
      `</div>` +
      `<div data-panel="permisos"${panelOculto("permisos")}>` +
        `<div id="permWrap">${permisosCheckboxes(u.rol, u.permisos, u.editable)}</div>` +
      `</div>` +
      `<div data-panel="auditoria"${panelOculto("auditoria")}>` +
        `<div class="usr-card--envios">` +
          `<h4>Envíos realizados</h4>` +
          `<div id="usrEnvios" class="usr-envios__cont">Cargando envíos…</div>` +
        `</div>` +
        `<div class="usr-card--envios" style="margin-top:16px;">` +
          `<h4>Actividad</h4>` +
          `<p style="margin: 0 0 8px; font-size: .84rem; color: var(--texto-suave);">Acciones que hizo esta cuenta (invitaciones, cambios, plantillas y pacientes agregados...).</p>` +
          `<div id="usrAuditoria" class="usr-envios__cont">Cargando actividad…</div>` +
        `</div>` +
      `</div>` +
      `<div class="usr-card__pie">` +
        (bloqueada ? `<span class="usr-card__bloqueo">${esc(u.motivo_bloqueo || "No puedes gestionar esta cuenta.")}</span>` : "") +
        `<span class="usr-card__sep"></span>` +
        (u.editable ? `<button type="button" class="btn btn--danger-ghost" data-borrar>Eliminar</button>` : "") +
        (u.editable ? `<button type="button" class="btn btn--primary" data-guardar>Guardar cambios</button>` : "") +
      `</div>` +
    `</div>`;

  // La auditoría se carga solo al abrir su pestaña (carga diferida).
  const card = detalleEl.querySelector(".usr-card");
  card.addEventListener("change", (e) => {
    if (e.target.matches('[data-perm="envio_manual"], [data-perm="envio_programado"]')) {
      const confirmacion = card.querySelector(`[data-requiere-confirmacion="${e.target.dataset.perm}"]`);
      if (confirmacion) confirmacion.disabled = !e.target.checked;
    }
  });
  posicionarIndicadorTabsUsr();
  if (tabUsr === "auditoria") cargarAuditoriaPanel(card, u.usuario);

  // Al cambiar el rol: si pasa a «usuario», se muestran los permisos con los
  // básicos ya marcados; si pasa a un rol total, se muestra la nota.
  const selRol = detalleEl.querySelector("[data-rol]");
  if (selRol) {
    selRol.addEventListener("change", () => {
      const nuevoRol = selRol.value;
      let permisos = u.permisos || [];
      if (ROLES_TOTALES.indexOf(nuevoRol) === -1 &&
          (ROLES_TOTALES.indexOf(u.rol) !== -1 || (nuevoRol === "usuario" && u.rol !== "usuario"))) {
        permisos = PERMISOS_BASICOS;
      }
      detalleEl.querySelector("#permWrap").innerHTML =
        permisosCheckboxes(nuevoRol, permisos, u.editable);
    });
  }
}

// Carga envíos + actividad una vez por cuenta (se repite si cambia la cuenta).
function cargarAuditoriaPanel(card, correo) {
  if (!card) return;
  const panel = card.querySelector('[data-panel="auditoria"]');
  if (!panel || panel.dataset.cargadoPara === correo) return;
  panel.dataset.cargadoPara = correo;
  cargarEnviosUsuario(correo, card.querySelector("#usrEnvios"));
  cargarAuditoriaUsuario(correo, card.querySelector("#usrAuditoria"));
}

async function guardar(card) {
  const correo = card.dataset.correo;
  const nombre = card.querySelector("[data-nombre]").value.trim();
  const selRol = card.querySelector("[data-rol]");
  const cuerpo = { nombre };
  if (selRol) cuerpo.rol = selRol.value;
  // Solo se envían los permisos cuando hay casillas (rol «usuario»); para un
  // rol total no aplican y no se tocan.
  const casillas = card.querySelectorAll("[data-perm]");
  if (casillas.length) {
    cuerpo.permisos = [...casillas].filter((c) => c.checked).map((c) => c.dataset.perm);
    for (const tipo of ["envio_manual", "envio_programado"]) {
      const crear = card.querySelector(`[data-perm="${tipo}"]`);
      const confirmar = card.querySelector(`[data-requiere-confirmacion="${tipo}"]`);
      if (crear?.checked && confirmar && !confirmar.checked) cuerpo.permisos.push(`${tipo}_directo`);
    }
  }
  const chkActivo = card.querySelector("[data-activo]");
  if (chkActivo) cuerpo.activo = chkActivo.checked;

  const btn = card.querySelector("[data-guardar]");
  btn.disabled = true;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(correo), {
      method: "PUT",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(cuerpo),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "No se pudo guardar.");
    toast("Cuenta actualizada.");
    await cargar();
  } catch (e) {
    console.error("[usuarios.js guardar()]", e);
    toast(e.message, "error");
    btn.disabled = false;
  }
}

async function eliminar() {
  if (!borrarCorreo) return;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(borrarCorreo), {
      method: "DELETE", headers: authHeaders(),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "No se pudo eliminar.");
    toast("Cuenta eliminada.");
    cerrarModal();
    await cargar();
  } catch (e) {
    console.error("[usuarios.js eliminar()]", e);
    toast(e.message, "error");
  }
}

function cerrarModal() {
  $("#modalBorrar").hidden = true;
  borrarCorreo = null;
}

selEl.addEventListener("change", () => {
  seleccion = selEl.value;
  renderDetalle();
});

detalleEl.addEventListener("click", (e) => {
  const card = e.target.closest(".usr-card");
  if (!card) return;
  const tab = e.target.closest("[data-tab]");
  if (tab) {
    const orden = ["cuenta", "permisos", "auditoria"];
    const panelDestino = card.querySelector(`[data-panel="${tab.dataset.tab}"]`);
    panelDestino?.style.setProperty(
      "--usr-panel-entrada-x", orden.indexOf(tab.dataset.tab) > orden.indexOf(tabUsr)
        ? "20px" : "-20px"
    );
    tabUsr = tab.dataset.tab;
    try { localStorage.setItem("snw_tab_usuarios", tabUsr); } catch { /* sin almacenamiento */ }
    card.querySelectorAll(".usr-tab").forEach((t) => t.classList.toggle("activo", t === tab));
    posicionarIndicadorTabsUsr();
    card.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== tabUsr; });
    if (tabUsr === "auditoria") cargarAuditoriaPanel(card, card.dataset.correo);
    return;
  }
  if (e.target.closest("[data-guardar]")) guardar(card);
  if (e.target.closest("[data-borrar]")) {
    borrarCorreo = card.dataset.correo;
    $("#borrarTexto").textContent =
      `Se eliminará la cuenta "${borrarCorreo}" y se cerrarán sus sesiones. Esta acción no se puede deshacer.`;
    $("#modalBorrar").hidden = false;
  }
  if (e.target.closest("[data-guardar-correo]")) guardarCorreoRecuperacion(card);
  if (e.target.closest("[data-enviar-reset]")) abrirModalCambioClave(card);
});

window.addEventListener("resize", posicionarIndicadorTabsUsr);

async function guardarCorreoRecuperacion(card) {
  const correo = card.dataset.correo;
  const inp = card.querySelector("[data-correo-rec]");
  const nuevo = inp.value.trim().toLowerCase();
  if (!_EMAIL_RE.test(nuevo)) {
    toast("Escribe un correo electrónico válido.", "error");
    return;
  }
  const btn = card.querySelector("[data-guardar-correo]");
  btn.disabled = true;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(correo) + "/correo-recuperacion", {
      method: "PUT",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ correo: nuevo }),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "No se pudo guardar el correo.");
    toast("Correo de recuperación guardado.");
    await cargar();
  } catch (ex) {
    console.error("[usuarios.js guardarCorreoRecuperacion()]", ex);
    toast(ex.message, "error");
  } finally {
    btn.disabled = false;
  }
}

const modalCambioClave = $("#modalCambioClave");
let cambioClavePendiente = null;
let enviandoCambioClave = false;

function abrirModalCambioClave(card) {
  const correo = card.dataset.correo;
  const btnReset = card.querySelector("[data-enviar-reset]");
  const correoRec = (btnReset && btnReset.dataset.correoGuardado) || "";
  if (!correoRec) return;
  cambioClavePendiente = { correo, correoRec, btnReset };
  $("#resetCuenta").textContent = correo;
  $("#resetDestino").textContent = correoRec;
  $("#resetModalError").hidden = true;
  $("#resetModalError").textContent = "";
  modalCambioClave.hidden = false;
  $("#btnConfirmarCambioClave").focus();
}

function cerrarModalCambioClave() {
  if (enviandoCambioClave) return;
  modalCambioClave.hidden = true;
  const origen = cambioClavePendiente?.btnReset;
  cambioClavePendiente = null;
  if (origen?.isConnected) origen.focus();
}

async function enviarCambioClave() {
  if (!cambioClavePendiente || enviandoCambioClave) return;
  const { correo, btnReset } = cambioClavePendiente;
  const btnConfirmar = $("#btnConfirmarCambioClave");
  enviandoCambioClave = true;
  btnReset.disabled = true;
  btnConfirmar.disabled = true;
  btnConfirmar.textContent = "Enviando…";
  $("#btnCancelarCambioClave").disabled = true;
  $("#resetModalError").hidden = true;
  try {
    const r = await fetch("api/usuarios/" + encodeURIComponent(correo) + "/enviar-cambio-clave", {
      method: "POST",
      headers: authHeaders(),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "No se pudo enviar el enlace.");
    modalCambioClave.hidden = true;
    cambioClavePendiente = null;
    toast("Enlace de cambio de contraseña enviado a " + data.destino + ".");
  } catch (ex) {
    console.error("[usuarios.js enviarCambioClave()]", ex);
    $("#resetModalError").textContent = ex.message;
    $("#resetModalError").hidden = false;
  } finally {
    enviandoCambioClave = false;
    btnReset.disabled = false;
    btnConfirmar.disabled = false;
    btnConfirmar.textContent = "Enviar enlace";
    $("#btnCancelarCambioClave").disabled = false;
    if (modalCambioClave.hidden && btnReset.isConnected) btnReset.focus();
  }
}

const formInvitar = $("#formInvitar");
const invMsg = $("#invMsg");

formInvitar.addEventListener("submit", async (e) => {
  e.preventDefault();
  const inp = $("#invCorreo");
  const correo = inp.value.trim().toLowerCase();
  invMsg.textContent = "";
  invMsg.className = "usr-intro";
  if (!_EMAIL_RE.test(correo)) {
    invMsg.textContent = "Escribe un correo electrónico válido.";
    return;
  }
  const btn = $("#btnInvitar");
  btn.disabled = true;
  try {
    const r = await fetch("api/usuarios/invitar", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ correo }),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "No se pudo enviar la invitación.");
    toast("Si corresponde, se enviará una invitación a ese correo.");
    inp.value = "";
  } catch (ex) {
    console.error("[usuarios.js enviarCambioClave()]", ex);
    invMsg.textContent = ex.message;
  } finally {
    btn.disabled = false;
  }
});

window.snwConCooldown($("#btnRecargar"), () => cargar(true));
$("#btnCancelarBorrar").addEventListener("click", cerrarModal);
$("#btnConfirmarBorrar").addEventListener("click", eliminar);
$("#modalBorrar").addEventListener("click", (e) => { if (e.target.id === "modalBorrar") cerrarModal(); });
$("#btnCancelarCambioClave").addEventListener("click", cerrarModalCambioClave);
$("#btnConfirmarCambioClave").addEventListener("click", enviarCambioClave);
modalCambioClave.addEventListener("click", (e) => {
  if (e.target === modalCambioClave) cerrarModalCambioClave();
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!modalCambioClave.hidden) cerrarModalCambioClave();
  else if (!$("#modalBorrar").hidden) cerrarModal();
});

cargar();
})();
