const API_URL = "api/plantillas";
const MAX_MENSAJE = 1024; // límite de caracteres del cuerpo del mensaje (límite de Meta)

// Filtro de seguridad extra (el backend ya descarta esto): nunca renderizar
// una entrada rota, por ejemplo si alguien edita plantillas.json a mano y
// deja un objeto a medias.
const esPlantillaValida = (p) =>
  !!p && typeof p === "object" && p.id != null &&
  !!String(p.nombre ?? "").trim() && !!String(p.texto ?? "").trim();

let plantillas = [];
let activaId = null;
let snapshot = null;
let encabezadoMediaId = null;
let subiendoEncabezado = false;
let urlPreviewMedia = null;
let versionPreviewMedia = 0;
let versionEditor = 0;
let appIdMetaConfigurada = null;
let appIdsMetaPorClinica = null;

function actualizarAppIdMetaClinica() {
  const codigo = inpCentroPlantilla?.value || plantillas.find((p) => p.id === activaId)?.centro_codigo;
  if (appIdsMetaPorClinica) appIdMetaConfigurada = !!(codigo && appIdsMetaPorClinica[codigo]);
  if (encabezadoMediaId) {
    estadoEncabezado.textContent = appIdMetaConfigurada === false
      ? "Configura el App ID de Meta antes de guardar esta plantilla."
      : "Encabezado listo. Puedes quitarlo o reemplazarlo.";
  }
  actualizarEstadoBotonGuardar();
}

// Áreas visibles para la cuenta (Fase 3): todas si es
// privilegiada, solo las asignadas si no. Las plantillas pueden asociarse a
// una (envío solo a su tabla) o quedar globales.
let misAreas = [];

// Usuario actual (para saber si creó cada plantilla: solo el creador la
// edita/elimina; admin/dev, cualquiera; el backend lo exige igual).
let miUsuario = "";
async function cargarMiUsuario() {
  try {
    const res = await fetch("api/auth/me", { headers: authHeaders(), cache: "no-store" });
    if (res.ok) miUsuario = ((await res.json()).usuario || "").toLowerCase();
  } catch { /* sin dato: el backend exige igual */ }
}
const esCreador = (p) => !!p && !!miUsuario && (p.creado_por || "").toLowerCase() === miUsuario;
const puedeEditarEsta = (p) => !p || !!window.snwEsPrivilegiado || esCreador(p);

function nombreArea(id) {
  const e = misAreas.find((x) => x.id === id);
  return e ? e.nombre_visible : null;
}

const $ = (sel) => document.querySelector(sel);

let centrosEmisores = [];
let cuentasPlantillas = [];
let basesReservo = [];
let basesReservoCarga = null;

function idListaReservo(valor) {
  const coincidencia = String(valor || "").match(/^reservo:(\d+)$/);
  return coincidencia ? Number(coincidencia[1]) : null;
}

function codigoCentroCanonico(codigo) {
  const valor = String(codigo || "").trim().toUpperCase();
  return valor === "MVYS" ? "VS" : valor;
}

function opcionesBasesReservo(codigoCentro) {
  if (!window.snwEsPrivilegiado || entornoGlobal !== "produccion" || !codigoCentro) return "";
  const centroCanonico = codigoCentroCanonico(codigoCentro);
  const items = basesReservo.filter((base) =>
    codigoCentroCanonico(base.clinica_codigo) === centroCanonico);
  if (!items.length) return "";
  return `<optgroup label="Bases de datos de la clínica">` + items.map((base) =>
    `<option value="${base.area_id ? `esp:${Number(base.area_id)}` : `reservo:${Number(base.id)}`}">${escaparHtml(base.nombre)}</option>`
  ).join("") + `</optgroup>`;
}

async function cargarBasesReservo() {
  if (!window.snwEsPrivilegiado) return [];
  if (!basesReservoCarga) {
    basesReservoCarga = fetch("api/reservo/bases", { headers: authHeaders(), cache: "no-store" })
      .then(async (res) => {
        if (res.status === 401) { window.snwSesionExpirada(); return []; }
        if (!res.ok) throw new Error("No se pudieron cargar las bases de Reservo.");
        const data = await res.json();
        basesReservo = Array.isArray(data.items) ? data.items : [];
        return basesReservo;
      })
      .catch((error) => {
        console.error("[app.js cargarBasesReservo()]", error);
        basesReservoCarga = null;
        return [];
      });
  }
  return basesReservoCarga;
}

function actualizarSelectoresBasesReservo() {
  if (confPlantillaId) {
    const plantilla = plantillas.find((p) => p.id === confPlantillaId);
    if (plantilla) construirOpcionesBaseConf(plantilla.area_id ?? null);
  }
  if (tplSelId) actualizarProgPlantilla();
}

const cargaInicialBasesReservo = cargarBasesReservo().then(() => {
  actualizarSelectoresBasesReservo();
  return basesReservo;
});

function centroElegido(id) {
  return centrosEmisores.find((c) => c.codigo === $(id)?.value && c.configured) || null;
}
function fijarEmisorDePlantilla(id, plantilla) {
  const selector = $(id);
  if (!selector) return;
  const codigo = plantilla?.centro_codigo || "";
  const centro = centrosEmisores.find((c) => c.codigo === codigo);
  const cuenta = cuentaDePlantilla(codigo);
  const error = $(id === "#selCentroConf" ? "#centroErrorConf" : "#progCentroError");
  selector.replaceChildren(new Option(
    !plantilla ? "— Selecciona una plantilla —" :
      !codigo ? "— Plantilla sin clínica asociada —" :
        centro ? `${centro.nombre} — ${centro.phoneNumber || "número pendiente"}` :
          `${cuenta?.nombre || codigo} — centro no disponible`,
    centro?.configured ? codigo : ""));
  selector.disabled = true;
  selector.dataset.fijo = centro?.configured ? "true" : "false";
  if (error) {
    error.hidden = !plantilla || !!centro?.configured;
    error.textContent = error.hidden ? "" : !codigo
      ? "Esta plantilla no tiene una clínica asociada. Sincronízala desde su clínica antes de enviarla."
      : "El número emisor de esta plantilla no está disponible. Revisa Configuración → Clínicas.";
  }
}
function centroDePlantillaActiva() {
  const codigo = plantillas.find((p) => p.id === activaId)?.centro_codigo;
  return centrosEmisores.find((c) => c.codigo === codigo && c.configured) || null;
}
function cuentaDePlantilla(codigo) {
  return cuentasPlantillas.find((c) => c.codigo === codigo) || null;
}
function descripcionCuentaPlantilla(codigo) {
  if (!codigo) return "Centro emisor sin identificar · sincroniza desde la clínica correcta";
  const cuenta = cuentaDePlantilla(codigo);
  if (!cuenta) return `Centro ${codigo} · número no disponible en Configuración`;
  return `${cuenta.nombre} · ${cuenta.phoneNumber || "número pendiente"}` +
    (cuenta.activa === false ? " · clínica inactiva" : "");
}
function pintarCuentaPlantillaEditor() {
  const aviso = $("#cuentaWhatsappPlantilla");
  if (!aviso) return;
  const codigo = $("#inpCentroPlantilla")?.value ||
    (activaId ? plantillas.find((p) => p.id === activaId)?.centro_codigo : "");
  aviso.textContent = codigo
    ? `Centro emisor asociado: ${descripcionCuentaPlantilla(codigo)}.`
    : activaId
      ? "Centro emisor sin identificar. Sincroniza esta plantilla desde su clínica en Meta."
      : "Selecciona una clínica para identificar el centro emisor.";
  aviso.classList.toggle("tpl-cuenta-editor--pendiente", !codigo || !cuentaDePlantilla(codigo)?.wabaId);
}
function pintarCentrosEmisores() {
  fijarEmisorDePlantilla("#selCentroConf", plantillas.find((p) => p.id === confPlantillaId));
  fijarEmisorDePlantilla("#selProgCentro", plantillas.find((p) => p.id === tplSelId));
  for (const id of ["#inpCentroPlantilla", "#selCentroSync"]) {
    const selector = $(id);
    if (!selector) continue;
    const anterior = selector.value;
    selector.replaceChildren(new Option("— Seleccione clínica —", ""));
    const opciones = id === "#inpCentroPlantilla" ? cuentasPlantillas : centrosEmisores;
    for (const centro of opciones) {
      const opcion = new Option(`${centro.nombre} · ${centro.phoneNumber || "número pendiente"}` +
        (centro.activa === false ? " · inactiva" : ""), centro.codigo);
      opcion.disabled = centro.activa === false;
      selector.add(opcion);
    }
    const elegido = id === "#inpCentroPlantilla" && activaId
      ? plantillas.find((p) => p.id === activaId)?.centro_codigo : anterior;
    selector.value = opciones.some((c) => c.codigo === elegido) ? elegido : "";
  }
  pintarCuentaPlantillaEditor();
  actualizarAppIdMetaClinica();
  actualizarPasosManual();
  actualizarPasosProg();
  actualizarEstadoBotonPrueba();
  if (tabMsg === "envios" && confPlantillaId && baseSeleccionadaConf()) actualizarResumenConf();
  if (tabMsg === "programados" && tplSelId && $("#selProgBase")?.value) cargarCupoProg(true);
}
async function cargarCentrosEmisores() {
  try {
    const res = await fetch("api/whatsapp/centros", { headers: authHeaders(), cache: "no-store" });
    if (!res.ok) throw new Error("No se pudieron consultar los centros emisores.");
    centrosEmisores = await res.json();
    try {
      const historicos = await fetch("api/whatsapp/centros?incluir_inactivas=true", {
        headers: authHeaders(), cache: "no-store",
      });
      cuentasPlantillas = historicos.ok ? await historicos.json() : centrosEmisores;
    } catch {
      cuentasPlantillas = centrosEmisores;
    }
    pintarCentrosEmisores();
    if (plantillas.length) {
      poblarFiltroClinica();
      renderLista(buscadorEl.value);
    }
  } catch (error) {
    for (const id of ["#centroErrorConf", "#progCentroError"]) {
      const aviso = $(id);
      if (aviso) { aviso.hidden = false; aviso.textContent = error.message; }
    }
  }
}
const cargaInicialCentrosEmisores = cargarCentrosEmisores();

const listaEl = $("#listaPlantillas");
const cargandoPlantillasEl = $("#cargandoPlantillas");
const cargandoPlantillasTextoEl = $("#cargandoPlantillasTexto");
let cargasPlantillas = 0;

function iniciarCargaPlantillas(mensaje = "Cargando plantillas…") {
  cargasPlantillas += 1;
  cargandoPlantillasTextoEl.textContent = mensaje;
  cargandoPlantillasEl.hidden = false;
  listaEl.classList.add("is-loading");
  listaEl.setAttribute("aria-busy", "true");
  return performance.now();
}

async function terminarCargaPlantillas(inicio) {
  const restante = 250 - (performance.now() - inicio);
  if (restante > 0) await new Promise((resolver) => setTimeout(resolver, restante));
  cargasPlantillas = Math.max(0, cargasPlantillas - 1);
  if (cargasPlantillas) return;
  cargandoPlantillasEl.hidden = true;
  listaEl.classList.remove("is-loading");
  listaEl.setAttribute("aria-busy", "false");
}
const buscadorEl = $("#buscador");
const selFiltroClinica = $("#selFiltroClinica");
let filtroClinica = localStorage.getItem("snw_filtro_tpl_clinica") || "todas";
const formEl = $("#formPlantilla");
const inpNombre = $("#inpNombre");
const inpMensaje = $("#inpMensaje");
const editorBotones = $("#editorBotones");
const btnAgregarBoton = $("#btnAgregarBoton");
const BOTONES_INICIALES = [
  { tipo: "crm", texto: "Me interesa", crm_mensaje: "" },
  { tipo: "respuesta", texto: "No me interesa", accion: "desinteres" },
  { tipo: "respuesta", texto: "Dar de baja", accion: "baja" },
];

function botonesDelEditor() {
  return [...editorBotones.querySelectorAll(".tpl-boton")].map((fila) => {
    const tipo = fila.querySelector(".tpl-boton__tipo").value;
    if (tipo === "baja") return { tipo: "respuesta", texto: "Dar de baja", accion: "baja" };
    if (tipo === "interes") return { tipo: "respuesta", texto: "Me interesa", accion: "interes" };
    if (tipo === "nointeres") return { tipo: "respuesta", texto: "No me interesa", accion: "desinteres" };
    if (tipo === "reagendar") return { tipo: "respuesta", texto: fila.querySelector(".tpl-boton__texto").value.trim(), accion: "reagendar" };
    const boton = { tipo, texto: fila.querySelector(".tpl-boton__texto").value.trim() };
    if (tipo === "respuesta") {
      boton.accion = fila.querySelector(".tpl-boton__accion").value;
      if (boton.accion === "opciones") boton.opciones = [...fila.querySelectorAll(".tpl-boton__opcion")]
        .map((opcion) => ({ texto: opcion.querySelector(".tpl-boton__opcion-texto").value.trim(),
          mensaje: opcion.querySelector(".tpl-boton__opcion-mensaje").value.trim() }));
    }
    if (tipo === "crm") boton.crm_mensaje = fila.querySelector(".tpl-boton__crm-mensaje").value.trim();
    if (tipo === "url") boton.url = fila.querySelector(".tpl-boton__destino").value.trim();
    if (tipo === "telefono") boton.telefono = fila.querySelector(".tpl-boton__destino").value.trim();
    return boton;
  });
}

function agregarOpcionLista(panel, datos = {}) {
  const lista = panel.querySelector(".tpl-boton__opciones-lista");
  if (lista.children.length >= 10) return;
  const fila = document.createElement("div");
  fila.className = "tpl-boton__opcion";
  fila.innerHTML = `<label class="tpl-boton__campo"><span class="tpl-boton__opcion-numero">Título de la opción</span>
      <input type="text" class="tpl-boton__opcion-texto" maxlength="24" placeholder="Por ejemplo: Conocer precios"></label>
    <label class="tpl-boton__campo"><span>Respuesta que recibirá el paciente</span>
      <textarea class="tpl-boton__opcion-mensaje" maxlength="1024" rows="2" placeholder="Mensaje enviado al elegir esta opción"></textarea></label>
    <button type="button" class="btn btn--ghost tpl-boton__opcion-quitar" aria-label="Quitar opción" title="Quitar opción"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>`;
  lista.appendChild(fila);
  fila.querySelector(".tpl-boton__opcion-texto").value = datos.texto || "";
  fila.querySelector(".tpl-boton__opcion-mensaje").value = datos.mensaje || "";
  fila.querySelectorAll("input, textarea").forEach((control) => control.addEventListener("input", refrescarEditor));
  fila.querySelector(".tpl-boton__opcion-quitar").addEventListener("click", () => {
    fila.remove();
    actualizarBotonAgregar();
    refrescarEditor();
  });
  actualizarBotonAgregar();
}

function agregarFilaBoton(datos = {}) {
  if (editorBotones.children.length >= 3) return;
  const fila = document.createElement("div");
  fila.className = "tpl-boton";
  fila.innerHTML = `<div class="tpl-boton__encabezado"><strong class="tpl-boton__numero">Botón</strong>
      <span class="tpl-boton__ayuda"></span></div>
    <button type="button" class="btn btn--ghost tpl-boton__quitar" aria-label="Quitar botón" title="Quitar botón"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
    <label class="tpl-boton__campo"><span>Tipo de botón</span><select class="tpl-boton__tipo">
      <option value="respuesta">Respuesta rápida</option><option value="crm">Me interesa</option><option value="url">Abrir enlace</option>
      <option value="nointeres">No interesa</option>
      <option value="reagendar">Reagendar</option>
      <option value="baja">Baja</option></select></label>
    <label class="tpl-boton__campo"><span>Texto visible para el paciente</span>
      <input type="text" class="tpl-boton__texto" maxlength="20" placeholder="Texto del botón"></label>
    <label class="tpl-boton__campo tpl-boton__accion-campo"><span>Qué ocurre al pulsarlo</span>
      <select class="tpl-boton__accion">
        <option value="ninguna">Solo responder</option><option value="interes">Interés</option>
        <option value="desinteres">Desinterés</option><option value="consulta">Hablar con callcenter</option>
        <option value="reagendar">Reagendar</option>
        <option value="opciones">Ver opciones (lista)</option>
        <option value="baja">Baja</option></select></label>
    <label class="tpl-boton__campo tpl-boton__destino-campo"><span class="tpl-boton__destino-label">Destino</span>
      <input class="tpl-boton__destino"></label>
    <label class="tpl-boton__campo tpl-boton__crm-campo" hidden><span>Mensaje preparado para call center</span>
      <textarea class="tpl-boton__crm-mensaje" maxlength="500" rows="3" placeholder="Ej.: Hola, quiero saber más sobre la promoción"></textarea>
      <small>Opcional: personaliza el mensaje para esta plantilla. Si queda vacío, se usa el de Configuración → Respuestas del sistema para la clínica.</small></label>
    <button type="button" class="btn tpl-boton__crear-lista"><i class="fa-solid fa-list" aria-hidden="true"></i> Convertir en lista de opciones</button>
    <div class="tpl-boton__opciones" hidden><h4>Opciones de este botón</h4><p class="field__hint">Al tocar «Ver opciones», el paciente recibirá una lista. Agrega hasta 10 opciones y el mensaje de respuesta de cada una.</p>
      <div class="tpl-boton__opciones-lista"></div>
      <button type="button" class="btn btn--ghost tpl-boton__agregar-opcion">+ Agregar opción</button></div>`;
  editorBotones.appendChild(fila);
  const tipo = fila.querySelector(".tpl-boton__tipo");
  const texto = fila.querySelector(".tpl-boton__texto");
  const accion = fila.querySelector(".tpl-boton__accion");
  const destino = fila.querySelector(".tpl-boton__destino");
  const crearLista = fila.querySelector(".tpl-boton__crear-lista");
  const panelOpciones = fila.querySelector(".tpl-boton__opciones");
  // Las llamadas existentes siguen siendo editables, pero ya no pueden
  // elegirse como tipo para botones nuevos.
  if (datos.tipo === "telefono") {
    const opcionExistente = new Option("Llamar (existente)", "telefono");
    opcionExistente.disabled = true;
    tipo.add(opcionExistente);
  }
  tipo.value = datos.tipo === "crm" || datos.crm_mensaje || (datos.tipo === "respuesta" && datos.accion === "interes") ? "crm" : datos.accion === "baja" || datos.tipo === "baja" ? "baja" :
    (datos.tipo === "reagendar" || (datos.tipo === "respuesta" && datos.accion === "reagendar" && ["Si quiero reagendar", "Sí, quiero reagendar"].includes(datos.texto))
      ? "reagendar" :
    (datos.tipo === "interes" || (datos.tipo === "respuesta" && datos.accion === "interes" && datos.texto === "Me interesa")
      ? "interes" : (datos.tipo === "nointeres" ||
        (datos.tipo === "respuesta" && datos.accion === "desinteres" && datos.texto === "No me interesa")
        ? "nointeres" : (["respuesta", "url", "telefono"].includes(datos.tipo) ? datos.tipo : "respuesta"))));
  texto.value = datos.texto || "";
  accion.value = datos.accion || ({ "Me interesa": "interes", "No me interesa": "desinteres",
    "Dar de baja": "baja", "Si quiero reagendar": "reagendar" }[datos.texto] || "ninguna");
  destino.value = datos.url || datos.telefono || "";
  fila.querySelector(".tpl-boton__crm-mensaje").value = datos.crm_mensaje ||
    (tipo.value === "crm" ? BOTONES_INICIALES[0].crm_mensaje : "");
  for (const opcion of datos.opciones || []) agregarOpcionLista(panelOpciones, opcion);
  const sincronizarTipo = () => {
    if (["baja", "interes", "nointeres", "reagendar"].includes(tipo.value)) {
      if (tipo.value !== "reagendar" || !["Si quiero reagendar", "Sí, quiero reagendar"].includes(texto.value))
        texto.value = { baja: "Dar de baja", interes: "Me interesa", nointeres: "No me interesa", reagendar: "Sí, quiero reagendar" }[tipo.value];
      accion.value = { baja: "baja", interes: "interes", nointeres: "desinteres", reagendar: "reagendar" }[tipo.value];
    }
    texto.readOnly = ["baja", "interes", "nointeres", "reagendar"].includes(tipo.value);
    fila.querySelector(".tpl-boton__accion-campo").hidden = tipo.value !== "respuesta";
    fila.querySelector(".tpl-boton__destino-campo").hidden = !["url", "telefono"].includes(tipo.value);
    fila.querySelector(".tpl-boton__crm-campo").hidden = tipo.value !== "crm";
    crearLista.hidden = tipo.value !== "respuesta" || ["baja", "opciones"].includes(accion.value);
    panelOpciones.hidden = tipo.value !== "respuesta" || accion.value !== "opciones";
    if (!panelOpciones.hidden && !panelOpciones.querySelector(".tpl-boton__opcion")) {
      agregarOpcionLista(panelOpciones);
    }
    destino.placeholder = tipo.value === "url" ? "https://ejemplo.cl" : "+56912345678";
    destino.type = tipo.value === "url" ? "url" : "tel";
    fila.querySelector(".tpl-boton__destino-label").textContent = tipo.value === "url" ? "Enlace que abrirá" : "Número al que llamará";
    fila.querySelector(".tpl-boton__ayuda").textContent = ({
      respuesta: "Escribe el texto y elige qué hará el sistema al recibir la respuesta.",
      url: "El paciente abrirá el enlace indicado.",
      crm: "Al pulsar «Me interesa», el paciente recibirá la respuesta con el botón de call center.",
      telefono: "El paciente podrá llamar al número indicado.",
      interes: "Se mostrará «Me interesa» y la respuesta se marcará como interés.",
      nointeres: "Se mostrará «No me interesa» y la respuesta se marcará como desinterés.",
      reagendar: "Se mostrará «Sí, quiero reagendar» y se preparará el mensaje para el CRM de la clínica cuando responda a un reagendamiento.",
      baja: "Se mostrará «Dar de baja» y se solicitará la baja del paciente.",
    })[tipo.value] || "";
    tipo.dataset.tipoAnterior = tipo.value;
  };
  tipo.addEventListener("change", () => {
    if (tipo.dataset.tipoAnterior === "telefono" && tipo.value !== "telefono") {
      tipo.querySelector('option[value="telefono"]')?.remove();
    }
    if (["baja", "interes", "nointeres", "reagendar"].includes(tipo.dataset.tipoAnterior) && tipo.value !== tipo.dataset.tipoAnterior) {
      texto.value = "";
      accion.value = "ninguna";
    }
    if (tipo.value === "crm") {
      for (const otra of [...editorBotones.querySelectorAll(".tpl-boton")]) {
        if (otra !== fila && otra.querySelector(".tpl-boton__tipo").value === "interes") otra.remove();
      }
      if (!texto.value.trim()) texto.value = "Me interesa";
      actualizarBotonAgregar();
    }
    sincronizarTipo();
    refrescarEditor();
  });
  accion.addEventListener("change", () => {
    if (accion.value === "baja") tipo.value = "baja";
    sincronizarTipo();
    refrescarEditor();
  });
  crearLista.addEventListener("click", () => {
    if (crearLista.disabled) return;
    accion.value = "opciones";
    texto.value = "Ver opciones";
    sincronizarTipo();
    actualizarBotonAgregar();
    refrescarEditor();
    panelOpciones.querySelector(".tpl-boton__opcion-texto")?.focus();
  });
  [texto, destino, fila.querySelector(".tpl-boton__crm-mensaje")].forEach((control) => control.addEventListener("input", refrescarEditor));
  panelOpciones.querySelector(".tpl-boton__agregar-opcion").addEventListener("click", () => {
    agregarOpcionLista(panelOpciones);
    refrescarEditor();
  });
  fila.querySelector(".tpl-boton__quitar").addEventListener("click", () => {
    fila.remove();
    actualizarBotonAgregar();
    refrescarEditor();
  });
  sincronizarTipo();
  actualizarBotonAgregar();
}

function actualizarBotonAgregar() {
  editorBotones.querySelectorAll(".tpl-boton").forEach((fila, indice) => {
    fila.querySelector(".tpl-boton__numero").textContent = `Botón ${indice + 1}`;
    fila.querySelector(".tpl-boton__quitar").setAttribute("aria-label", `Quitar botón ${indice + 1}`);
  });
  btnAgregarBoton.disabled = editorBotones.children.length >= 3 ||
    !PUEDE_EDITAR_PLANTILLAS || formEl.querySelector("#inpMensaje")?.disabled;
  editorBotones.querySelectorAll(".tpl-boton__quitar").forEach((b) => {
    b.disabled = !!inpMensaje.disabled;
  });
  editorBotones.querySelectorAll(".tpl-boton__crear-lista").forEach((b) => {
    b.disabled = !!inpMensaje.disabled;
  });
  editorBotones.querySelectorAll(".tpl-boton__opciones").forEach((panel) => {
    panel.querySelectorAll(".tpl-boton__opcion").forEach((fila, indice) => {
      fila.querySelector(".tpl-boton__opcion-numero").textContent = `Opción ${indice + 1}: título visible`;
      fila.querySelector(".tpl-boton__opcion-quitar").setAttribute("aria-label", `Quitar opción ${indice + 1}`);
    });
    panel.querySelector(".tpl-boton__agregar-opcion").disabled = !!inpMensaje.disabled ||
      panel.querySelectorAll(".tpl-boton__opcion").length >= 10;
    panel.querySelectorAll(".tpl-boton__opcion-quitar").forEach((b) => { b.disabled = !!inpMensaje.disabled; });
  });
}

function establecerBotones(botones) {
  editorBotones.replaceChildren();
  for (const boton of botones || BOTONES_INICIALES) agregarFilaBoton(boton);
  actualizarBotonAgregar();
}

$("#btnRestablecerBotones")?.addEventListener("click", () => {
  const actual = botonesDelEditor();
  const crm = actual.find((b) => b.tipo === "crm");
  const reagendar = actual.find((b) => b.accion === "reagendar") ||
    (/\{(?:nombre_paciente|nombre_doc)\}/.test(inpMensaje.value) ? { tipo: "reagendar", texto: "Sí, quiero reagendar", accion: "reagendar" } : null);
  establecerBotones(valTemplateCategoria() === "UTILITY" && !reagendar
    ? [BOTONES_INICIALES[2]]
    : [reagendar || crm || BOTONES_INICIALES[0], BOTONES_INICIALES[1], BOTONES_INICIALES[2]]);
  refrescarEditor();
});

btnAgregarBoton.addEventListener("click", () => {
  agregarFilaBoton({ tipo: "respuesta", texto: "", accion: "ninguna" });
  refrescarEditor();
});
const btnAbrirIA = $("#btnAbrirIA");
const panelIA = $("#panelIA");
const inpInstruccionIA = $("#inpInstruccionIA");
const btnGenerarIA = $("#btnGenerarIA");
const estadoIA = $("#estadoIA");
const resultadoIA = $("#resultadoIA");
const borradorIA = $("#borradorIA");
const btnAceptarIA = $("#btnAceptarIA");
const btnDescartarIA = $("#btnDescartarIA");
let solicitudIA = null;
let cierrePanelIATimer = null;
const inpEncabezadoMedia = $("#inpEncabezadoMedia");
const inpEncabezadoTexto = $("#inpEncabezadoTexto");
const checkEncabezadoMultimedia = $("#checkEncabezadoMultimedia");
const grupoEncabezadoTexto = $("#grupoEncabezadoTexto");
const grupoEncabezadoMedia = $("#grupoEncabezadoMedia");
const inpPieTexto = $("#inpPieTexto");
const btnQuitarEncabezado = $("#btnQuitarEncabezado");
const estadoEncabezado = $("#estadoEncabezado");
const previewMedia = $("#previewMedia");
const previewVideo = $("#previewVideo");
const inpTemplate = $("#inpTemplate");
const inpTemplateLang = $("#inpTemplateLang");
const inpTemplateCategoria = $("#inpTemplateCategoria");
const inpArea = $("#inpArea");
const inpCentroPlantilla = $("#inpCentroPlantilla");
const hayTemplateMeta = !!inpTemplate && !!inpTemplateLang && !!inpTemplateCategoria;
const bloqueEstadoMeta = $("#bloqueEstadoMeta");
const badgeEstadoMeta = $("#badgeEstadoMeta");
const badgeCalidadMeta = $("#badgeCalidadMeta");
const badgeAprobadaReciente = $("#badgeAprobadaReciente");
const motivoRechazoMeta = $("#motivoRechazoMeta");
const btnRevisarTodos = $("#btnRevisarTodos");
const btnSincronizarMeta = $("#btnSincronizarMeta");

const valTemplate = () => (hayTemplateMeta ? inpTemplate.value : "");
const valTemplateLang = () => (hayTemplateMeta ? inpTemplateLang.value : "es");
const valTemplateCategoria = () => (hayTemplateMeta ? inpTemplateCategoria.value : "");
const contadorEl = $("#contador");
const avisoComodines = $("#avisoComodines");
const avisoNombrePermanente = $("#avisoNombrePermanente");
const avisoPendiente = $("#avisoPendiente");
const btnCancelar = $("#btnCancelar");
const hintNombre = $("#hintNombre");
const hintTemplate = $("#hintTemplate");
const infoCreacion = $("#infoCreacion");
const previewTexto = $("#previewTexto");
const previewEncabezadoTexto = $("#previewEncabezadoTexto");
const previewPie = $("#previewPie");
const previewHora = $("#previewHora");
const previewBotones = $("#previewBotones");
const inpEjemploNombre = $("#inpEjemploNombre");
const inpEjemploApellido = $("#inpEjemploApellido");
const inpEjemploNombrePaciente = $("#inpEjemploNombrePaciente");
const inpEjemploNombreDoc = $("#inpEjemploNombreDoc");
const previewValidaciones = $("#previewValidaciones");
const selNumeroPrueba = $("#selNumeroPrueba");
const btnRecargarNumerosPrueba = $("#btnRecargarNumerosPrueba");
const btnEnviarPrueba = $("#btnEnviarPrueba");
const estadoEnvioPrueba = $("#estadoEnvioPrueba");
let erroresPreview = [];
let puedeEnviarPrueba = false;
let enviandoPrueba = false;
let previewTimer = null;
let previewSolicitud = 0;
let validandoPreview = false;
const tituloForm = $("#tituloFormulario");
const estadoVacio = $("#estadoVacio");
const btnEliminar = $("#btnEliminar");
const btnGuardar = $("#btnGuardar");
const btnEnviarActual = $("#btnEnviarActual");
const modalEl = $("#modalEliminar");
const toastEl = $("#toast");

// Solo APPROVED se puede enviar. Meta permite editar una plantilla PAUSED;
// al guardarla vuelve a revisión. La calidad es informativa y no autoriza ni
// bloquea por sí sola el envío.
const ETIQUETAS_ESTADO_META = {
  APPROVED: "Aprobada",
  PENDING: "Pendiente",
  REJECTED: "Rechazada",
  PAUSED: "Pausada",
  DISABLED: "Deshabilitada",
  DESCONOCIDO: "Sin consultar",
};
const ETIQUETAS_CALIDAD_META = {
  GREEN: "Calidad alta",
  YELLOW: "Calidad media",
  RED: "Calidad baja",
  UNKNOWN: "Calidad pendiente",
};
const etiquetaEstadoMeta = (status) => ETIQUETAS_ESTADO_META[status] || ETIQUETAS_ESTADO_META.DESCONOCIDO;
const calidadMeta = (p) => {
  const score = p?.whatsapp_template_quality_score;
  return (typeof score === "string" ? score : score?.score || "").toUpperCase();
};
const etiquetaCalidadMeta = (p) => ETIQUETAS_CALIDAD_META[calidadMeta(p)] || "";
// p == null (plantilla nueva, sin guardar todavía) no tiene restricción.
const esPlantillaAprobada = (p) => !p || p.whatsapp_template_status === "APPROVED";
const esPlantillaRechazada = (p) => !!p && p.whatsapp_template_status === "REJECTED";
const esPlantillaPausada = (p) => !!p && p.whatsapp_template_status === "PAUSED";
const esPlantillaDeshabilitada = (p) => !!p && p.whatsapp_template_status === "DISABLED";
const esRegistroMetaFallido = (p) => !!p && !p.especial && aprobacionPlantilla(p) === "aprobada" &&
  !p.whatsapp_template_id && !p.whatsapp_template_status && !!p.whatsapp_template_error;
// Aprobación interna previa a Meta: el usuario normal crea en "pendiente" y
// solo se registra en Meta cuando un admin/dev/supervisor la aprueba. Las
// antiguas (sin campo) cuentan como "aprobada".
const aprobacionPlantilla = (p) => !p || p.aprobacion_estado || "aprobada";
const puedeAprobarPlantillas = () => !!window.snwEsPrivilegiado || window.snwRol === "supervisor";
// Muestra de Meta (hello_world): no se edita ni elimina desde acá.
const esPlantillaProtegida = (p) =>
  !!p && (p.clave === "hello_world" || p.whatsapp_template === "hello_world");
const esPlantillaEditable = (p) => {
  if (!p) return true;
  if (esPlantillaProtegida(p)) return false;
  if (aprobacionPlantilla(p) !== "aprobada") return true; // aún no existe en Meta
  return esPlantillaAprobada(p) || esPlantillaRechazada(p) || esPlantillaPausada(p) ||
    esPlantillaDeshabilitada(p);
};
// Meta solo permite editar un template una vez cada 24h (ver actualizar_plantilla
// en el backend, que es quien de verdad lo exige). No afecta a Eliminar.
const MS_24H = 24 * 3600 * 1000;
const editadaRecientemente = (p) => !!p && !!p.ultima_edicion && (Date.now() - p.ultima_edicion) < MS_24H;
// Formato "HH:MM" con el tiempo que falta para poder editar de nuevo.
function cuentaRegresivaEditable(p) {
  const restanteMs = Math.max(0, MS_24H - (Date.now() - p.ultima_edicion));
  const horas = Math.floor(restanteMs / 3600000);
  const minutos = Math.floor((restanteMs % 3600000) / 60000);
  return `${String(horas).padStart(2, "0")}:${String(minutos).padStart(2, "0")}`;
}

// El servidor revisa solo (cada `plantillas_revision_minutos`) el estado en
// Meta de las plantillas pendientes y guarda cuándo pasaron a aprobadas
// (whatsapp_template_aprobada_en). Durante estos minutos siguientes se
// destaca con un aviso; después se deja de mostrar (no hace falta borrar
// nada, el cálculo es por tiempo). Valor por defecto hasta que se lea el
// real desde /api/configuracion (clave `plantillas_badge_aprobada_minutos`,
// ver actualizarBadgeMensajeria) — configurable en Configuración → WhatsApp.
let MINUTOS_APROBADA_RECIENTE = 10;
const esRecienAprobada = (p) =>
  !!p &&
  p.whatsapp_template_status === "APPROVED" &&
  !!p.whatsapp_template_aprobada_en &&
  MINUTOS_APROBADA_RECIENTE > 0 &&
  Date.now() - p.whatsapp_template_aprobada_en < MINUTOS_APROBADA_RECIENTE * 60 * 1000;

if (!localStorage.getItem("snw_token")) location.replace("login.html");

// Permiso para crear / editar / eliminar plantillas. Sin él, el panel de
// edición queda de solo lectura: se puede elegir una plantilla y enviarla,
// pero no modificarla.
const PUEDE_EDITAR_PLANTILLAS = !window.snwPuede || window.snwPuede("plantillas_editar");
const PUEDE_ELIMINAR_PLANTILLAS = !window.snwPuede || window.snwPuede("plantillas_eliminar");

function aplicarModoSoloLecturaPlantillas() {
  if (PUEDE_EDITAR_PLANTILLAS) return;
  [btnGuardar, $("#btnCancelar"), $("#btnNuevaEmpty"), avisoNombrePermanente,
   document.querySelector(".field__hint.atajos")].forEach((el) => el && (el.hidden = true));
  document.querySelectorAll(".wildcards, #formatoMensaje").forEach((el) => (el.hidden = true));
}

function authHeaders(extra = {}) {
  return { Authorization: "Bearer " + (localStorage.getItem("snw_token") || ""), ...extra };
}

function seleccionarDefault() {
  const def = plantillas.find((p) => p.clave === "default" || String(p.nombre || "").toLowerCase() === "default");
  if (def) abrir(def.id);
}

async function cargarAreas() {
  try {
    const res = await fetch("api/areas/mias", { headers: authHeaders(), cache: "no-store" });
    if (!res.ok) throw new Error();
    misAreas = await res.json();
  } catch {
    console.error("[app.js cargarAreas()]");
    misAreas = [];
  }
  poblarSelectArea();
  if (tabMsg === "programados") poblarFormProg();
}

function poblarFiltroClinica() {
  if (!selFiltroClinica) return;
  const cuentas = cuentasPlantillas.filter((centro) => centro.activa !== false).map((centro) => ({
    codigo: centro.codigo,
    nombre: centro.nombre,
  }));
  cuentas.sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
  selFiltroClinica.replaceChildren(new Option("Todas", "todas"));
  for (const centro of cuentas) {
    selFiltroClinica.add(new Option(centro.nombre, `centro:${centro.codigo}`));
  }
  const valores = ["todas", ...cuentas.map((centro) => `centro:${centro.codigo}`)];
  if (!valores.includes(filtroClinica)) filtroClinica = "todas";
  selFiltroClinica.value = filtroClinica;
}

if (selFiltroClinica) selFiltroClinica.addEventListener("change", () => {
  filtroClinica = selFiltroClinica.value;
  localStorage.setItem("snw_filtro_tpl_clinica", filtroClinica);
  renderLista(buscadorEl.value);
});

function poblarSelectArea() {
  if (!inpArea) return;
  const actual = inpArea.value;
  // El usuario normal no puede usar plantillas globales: solo sus
  // áreas asignadas (el backend lo exige igual).
  const esUsuario = (window.snwRol || "") === "usuario";
  inpArea.innerHTML =
    (esUsuario ? "" : `<option value="">Global (todas las bases)</option>`) +
    misAreas.map((e) => `<option value="${e.id}">${escaparHtml(e.nombre_visible)}</option>`).join("");
  const vals = [...inpArea.options].map((o) => o.value);
  if (actual && vals.indexOf(actual) === -1) {
    // La plantilla abierta es de un área que no está en la lista (se abrió
    // antes de que cargaran): se conserva su opción para no perder el valor.
    inpArea.add(new Option(nombreArea(Number(actual)) || "Área", actual));
  }
  if (actual && [...inpArea.options].some((o) => o.value === actual)) {
    inpArea.value = actual;
  } else if (!activaId && esUsuario && misAreas.length) {
    // Solo al crear una plantilla nueva: el usuario necesita un área
    // por defecto. Editando una existente no se toca el valor.
    inpArea.value = String(misAreas[0].id);
  }
  refrescarAvisoSinArea();
  // La reconstrucción de la lista no es una edición del usuario: si cambió
  // el valor del select, se re-toma el snapshot para no avisar "cambios sin
  // guardar" falsos al cambiar de plantilla.
  if (snapshot !== null && inpArea.value !== actual) marcarSnapshot();
}

// Sin áreas asignadas el usuario no puede crear plantillas: se le
// indica que pida una a un administrador, en vez de dejar un select vacío.
function refrescarAvisoSinArea() {
  const hint = $("#hintSinArea");
  if (!hint) return;
  const sinAsignadas = (window.snwRol || "") === "usuario" && !misAreas.length;
  hint.hidden = !sinAsignadas;
  const p = activaId ? plantillas.find((x) => x.id === activaId) : null;
  const fueraDeMisAreas = !!p && p.area_id != null &&
    !misAreas.some((area) => Number(area.id) === Number(p.area_id));
  const bloquearPorAlcance = !!p && !window.snwEsPrivilegiado &&
    (!puedeEditarEsta(p) || fueraDeMisAreas);
  if (inpArea) inpArea.disabled = sinAsignadas || bloquearPorAlcance;
}

// Cada opción representa una base de pacientes accesible; las bases de áreas
// conservan su identificador de área para aplicar permisos en el servidor.
// Valores: "desarrollo" | "produccion" | "esp:<id>".
function baseSeleccionadaConf() {
  const sel = $("#selBaseConf");
  return sel?.value || "";
}

function modoAreaConf() {
  return baseSeleccionadaConf().startsWith("esp:");
}

function areaEnvioId() {
  const v = baseSeleccionadaConf();
  if (!v.startsWith("esp:")) return null;
  const id = Number(v.slice(4));
  return Number.isFinite(id) ? id : null;
}

function ambienteEnvioConf() {
  // Las áreas son tablas únicas (sin entorno): se envían como
  // producción (con confirmación del supervisor salvo permiso directo).
  return modoAreaConf() || idListaReservo(baseSeleccionadaConf()) != null
    ? "produccion" : baseSeleccionadaConf();
}

// Reconstruye las opciones del select. Con `forzarEspId` (plantilla de una
// área) deja solo esa base como opción, pero exige seleccionarla.
function construirOpcionesBaseConf(forzarEspId) {
  const sel = $("#selBaseConf");
  if (!sel) return;
  const seleccionAnterior = sel.value;
  const plantilla = plantillas.find((p) => p.id === confPlantillaId);
  // En Desarrollo ningún rol puede escoger producción ni áreas para enviar.
  const restringido = usuarioRestringidoADesarrollo() || (window.snwRol || "") === "usuario";
  let html = "";
  if (plantilla && esPlantillaProtegida(plantilla)) {
    html = window.snwEsPrivilegiado ? `<option value="desarrollo">pacientes_dev</option>` : "";
  } else if (forzarEspId != null) {
    const espForzada = misAreas.find((e) => e.id === forzarEspId);
    html = espForzada ? `<option value="esp:${forzarEspId}"${usuarioRestringidoADesarrollo() ? " disabled" : ""}>${escaparHtml(espForzada.nombre_tabla_base)}${usuarioRestringidoADesarrollo() ? " · No disponible en Desarrollo" : ""}</option>` : "";
  } else {
    html = `<optgroup label="Bases de datos">` +
      (window.snwEsPrivilegiado ? `<option value="desarrollo">pacientes_dev</option>` : "") +
      (restringido ? "" : `<option value="produccion">pacientes_prod</option>`) +
      `</optgroup>`;
    if (misAreas.length && !usuarioRestringidoADesarrollo()) {
      html += `<optgroup label="Bases de datos de áreas">` +
        misAreas.filter((e) => !e.origen_reservo || !window.snwEsPrivilegiado).map((e) => `<option value="esp:${e.id}">${escaparHtml(e.nombre_visible || e.nombre_tabla_base)}</option>`).join("") +
        `</optgroup>`;
    }
  }
  if ($("#checkBasesClinicaConf")?.checked) html = "";
  if (plantilla && !esPlantillaProtegida(plantilla)) html += opcionesBasesReservo(plantilla.centro_codigo);
  sel.innerHTML = `<option value="" selected disabled>— Seleccione base de datos —</option>` + html;
  sel.value = [...sel.options].some((opcion) => opcion.value === seleccionAnterior)
    ? seleccionAnterior : "";
}

async function cargar() {
  const inicioCarga = iniciarCargaPlantillas();
  try {
    for (let intento = 1; intento <= 2; intento++) {
      try {
        const res = await fetch(API_URL, { headers: authHeaders(), cache: "no-store" });
        if (res.status === 401) { window.snwSesionExpirada(); return; }
        if (!res.ok) throw new Error(res.status);
        const datos = await res.json();
        if (!Array.isArray(datos)) throw new Error("formato inválido");
        // Las plantillas de call center se gestionan desde el Historial.
        plantillas = datos.filter((p) => !p.especial && esPlantillaValida(p));
        poblarFiltroClinica();
        renderLista(buscadorEl.value);
        // Restaura la selección guardada (si la plantilla sigue existiendo).
        try {
          const guardada = Number(localStorage.getItem("snw_tpl_sel") || 0) || null;
          if (guardada && plantillas.some((p) => p.id === guardada)) {
            tplSelId = guardada;
            renderLista(buscadorEl.value);
            if (tabMsg === "envios") abrirModalConf(guardada);
            else if (tabMsg === "programados") actualizarProgPlantilla();
          }
        } catch { /* sin almacenamiento */ }
        if (activaId === null) {
          const rest = plantillas.find((p) => p.id === tplSelId);
          if (rest) abrir(rest.id);
          else seleccionarDefault();
        }
        return;
      } catch (err) {
        console.error("[app.js cargar()]", err);
        if (intento === 2) {
          toast("Error al conectar con el servidor.", "error");
        } else {
          await new Promise((r) => setTimeout(r, 900));
        }
      }
    }
  } finally {
    await terminarCargaPlantillas(inicioCarga);
  }
}

// El servidor ya revisa solo el estado en Meta (cron); esto solo hace que la
// pantalla se entere sin que alguien tenga que recargar. Corre cada 30 s,
// en silencio (sin tocar nada si falla), y avisa al aprobar, rechazar, pausar
// o deshabilitar.
async function revisarPlantillasEnSegundoPlano() {
  try {
    const res = await fetch(API_URL, { headers: authHeaders(), cache: "no-store" });
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) return;
    const datos = await res.json();
    if (!Array.isArray(datos)) return;
    const nuevas = datos.filter((p) => !p.especial && esPlantillaValida(p));

    for (const p of nuevas) {
      const previa = plantillas.find((x) => x.id === p.id);
      if (!previa) continue;
      if (!esPlantillaAprobada(previa) && esPlantillaAprobada(p)) {
        toast(`✨ «${p.nombre}» fue aprobada por Meta.`, "ok");
      } else if (!esPlantillaPausada(previa) && esPlantillaPausada(p)) {
        toast(`⏸ «${p.nombre}» fue pausada por Meta y no se puede enviar.`, "error");
      } else if (!esPlantillaDeshabilitada(previa) && esPlantillaDeshabilitada(p)) {
        toast(`«${p.nombre}» fue deshabilitada por Meta.`, "error");
      } else if (!esPlantillaRechazada(previa) && esPlantillaRechazada(p)) {
        toast(`⚠️ «${p.nombre}» fue rechazada por Meta.`, "error");
      }
    }

    plantillas = nuevas;
    poblarFiltroClinica();
    renderLista(buscadorEl.value);
    if (activaId) {
      const actual = plantillas.find((x) => x.id === activaId);
      if (actual) refrescarVistaPlantillaActiva(actual);
    }
  } catch {
    // Sin conexión momentánea: se reintenta en el próximo ciclo.
  }
}

async function crearPlantilla(nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezado_media_id, encabezado_texto, pie_texto, ejemplos, centro, botones) {
  const res = await fetch(API_URL, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ clave: slug(nombre), nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezado_media_id, encabezado_texto, pie_texto, ejemplos, centro, botones }),
  });
  if (res.status === 401) { window.snwSesionExpirada(); return Promise.reject(new Error("Sesión expirada")); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Error ${res.status}`);
  return data;
}

async function actualizarPlantilla(id, nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezado_media_id, encabezado_texto, pie_texto, ejemplos, centro, botones) {
  const res = await fetch(`${API_URL}/${id}`, {
    method: "PUT",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezado_media_id, encabezado_texto, pie_texto, ejemplos, centro, botones }),
  });
  if (res.status === 401) { window.snwSesionExpirada(); return Promise.reject(new Error("Sesión expirada")); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Error ${res.status}`);
  return data;
}

async function eliminarPlantilla(id) {
  const res = await fetch(`${API_URL}/${id}`, { method: "DELETE", headers: authHeaders() });
  if (res.status === 401) { window.snwSesionExpirada(); return Promise.reject(new Error("Sesión expirada")); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Error ${res.status}`);
  return data;
}

function slug(texto) {
  return texto
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40);
}

function escaparHtml(texto) {
  const div = document.createElement("div");
  div.textContent = texto;
  return div.innerHTML;
}

function formatearWhatsAppLinea(html) {
  html = html.replace(/(^|[\s(>])\*(\S(?:[^*\n]*\S)?)\*(?=$|[\s).,!?<])/g, "$1<strong>$2</strong>");
  html = html.replace(/(^|[\s(>])_(\S(?:[^_\n]*\S)?)_(?=$|[\s).,!?<])/g, "$1<em>$2</em>");
  html = html.replace(/(^|[\s(>])~(\S(?:[^~\n]*\S)?)~(?=$|[\s).,!?<])/g, "$1<del>$2</del>");
  return html;
}

function formatearWhatsApp(texto) {
  // El código se escapa y se guarda aparte para que sus marcas y saltos de
  // línea no se procesen como otros formatos.
  const codigos = [];
  const limpio = texto.replace(/\0/g, "\uFFFD").replace(/```([\s\S]+?)```|`([^`\n]+)`/g,
    (_, mono, linea) => "\0" + (codigos.push(escaparHtml(mono ?? linea)) - 1) + "\0");
  return limpio.split("\n").map((linea) => {
    if (linea.startsWith("> ")) {
      return '<span class="wa-cita">' + formatearWhatsAppLinea(escaparHtml(linea.slice(2))) + "</span>";
    }
    return formatearWhatsAppLinea(escaparHtml(linea.replace(/^[-*] /, "• ")));
  }).join("\n").replace(/\0(\d+)\0/g, (_, i) => "<code>" + codigos[Number(i)] + "</code>");
}

const MARCAS_FORMATO_WHATSAPP = { negrita: "*", cursiva: "_", tachado: "~", codigo: "`", mono: "```" };
const PREFIJOS_FORMATO_WHATSAPP = { "viñetas": /^[-*] /, numerada: /^\d+\. /, cita: /^> / };

function editarFormatoWhatsApp(texto, inicio, fin, formato) {
  const marca = MARCAS_FORMATO_WHATSAPP[formato];
  const seleccion = texto.slice(inicio, fin);
  if (marca) {
    const longitud = marca.length;
    if (texto.slice(0, inicio).endsWith(marca) && texto.slice(fin).startsWith(marca) &&
        (formato === "mono" || !seleccion.includes("\n"))) {
      return { inicio: inicio - longitud, fin: fin + longitud, reemplazo: seleccion,
        desde: 0, hasta: seleccion.length };
    }
    if (!seleccion) {
      return { inicio, fin, reemplazo: marca + marca, desde: longitud, hasta: longitud };
    }
    const partes = formato === "mono" ? [seleccion] : seleccion.split("\n");
    const conFormato = (parte) => parte.trim().length > longitud * 2 &&
      parte.trim().startsWith(marca) && parte.trim().endsWith(marca);
    const quitar = partes.filter((parte) => parte.trim()).every(conFormato);
    const reemplazo = partes.map((parte) => parte.replace(/(\S[\s\S]*\S|\S)/, (contenido) =>
      quitar ? contenido.slice(longitud, -longitud) : conFormato(contenido) ? contenido : marca + contenido + marca
    )).join("\n");
    return { inicio, fin, reemplazo, desde: 0, hasta: reemplazo.length };
  }

  const prefijo = PREFIJOS_FORMATO_WHATSAPP[formato];
  if (!prefijo) return null;
  const inicioLinea = inicio === 0 ? 0 : texto.lastIndexOf("\n", inicio - 1) + 1;
  const salto = texto.indexOf("\n", fin > inicio && texto[fin - 1] === "\n" ? fin - 1 : fin);
  const finLinea = salto < 0 ? texto.length : salto;
  const lineas = texto.slice(inicioLinea, finLinea).split("\n");
  const quitar = lineas.some(Boolean) && lineas.filter(Boolean).every((linea) => prefijo.test(linea));
  let numero = 0;
  const reemplazo = lineas.map((linea) => {
    if (!linea && lineas.length > 1) return linea;
    if (quitar) return linea.replace(prefijo, "");
    const marcaLinea = formato === "numerada" ? ++numero + ". " : formato === "cita" ? "> " : "- ";
    return marcaLinea + linea.replace(/^(?:[-*] |>\s|\d+\. )/, "");
  }).join("\n");
  const cursor = Math.max(0, Math.min(reemplazo.length, inicio - inicioLinea + reemplazo.length - (finLinea - inicioLinea)));
  return { inicio: inicioLinea, fin: finLinea, reemplazo,
    desde: seleccion ? 0 : cursor, hasta: seleccion ? reemplazo.length : cursor };
}

function crearItemPlantilla(p) {
  const primeraLinea = String(p.texto ?? "").split("\n")[0] || "(sin contenido)";
  const aprobada = esPlantillaAprobada(p);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "tpl-item" +
    (p.id === tplSelId ? " tpl-item--activa" : "") +
    (aprobada ? "" : " tpl-item--pendiente");
  let estadoTag = "";
  if (esRegistroMetaFallido(p)) {
    estadoTag = ` <span class="tpl-item__estado tpl-item__estado--rechazada">Error al registrar</span>`;
  } else if (esPlantillaRechazada(p)) {
    // Las pendientes de revisión no llevan badge: ya están agrupadas bajo
    // «Plantillas pendientes de aprobación por Meta», el badge era redundante.
    estadoTag = ` <span class="tpl-item__estado tpl-item__estado--rechazada">` +
      `${escaparHtml(etiquetaEstadoMeta(p.whatsapp_template_status))}</span>`;
  } else if (esPlantillaPausada(p)) {
    estadoTag = ` <span class="tpl-item__estado tpl-item__estado--pausada">⏸ ` +
      `${escaparHtml(etiquetaEstadoMeta(p.whatsapp_template_status))}</span>`;
  } else if (esPlantillaDeshabilitada(p)) {
    estadoTag = ` <span class="tpl-item__estado tpl-item__estado--deshabilitada">` +
      `${escaparHtml(etiquetaEstadoMeta(p.whatsapp_template_status))}</span>`;
  } else if (esRecienAprobada(p)) {
    estadoTag = ` <span class="tpl-item__estado tpl-item__estado--nueva">✨ Aprobada</span>`;
  }
  const calidad = calidadMeta(p);
  if (ETIQUETAS_CALIDAD_META[calidad]) {
    const etiquetaCalidad = etiquetaCalidadMeta(p);
    const puntoPendiente = calidad === "UNKNOWN";
    const textoCalidad = puntoPendiente ? "●" : etiquetaCalidad;
    const ayudaCalidad = puntoPendiente
      ? "Calidad de la plantilla pendiente"
      : `Calidad de la plantilla: ${etiquetaCalidad}`;
    estadoTag += ` <span class="tpl-item__estado tpl-item__estado--calidad-${calidad}" ` +
      `title="${escaparHtml(ayudaCalidad)}" aria-label="${escaparHtml(ayudaCalidad)}">` +
      `${escaparHtml(textoCalidad)}</span>`;
  }
  const ap = p.aprobacion_estado || "aprobada";
  if (ap === "pendiente") {
    estadoTag += ` <span class="tpl-item__estado">⏳ Por aprobar</span>`;
  } else if (ap === "rechazada") {
    estadoTag += ` <span class="tpl-item__estado tpl-item__estado--rechazada">Rechazada</span>`;
  }
  if (p.area_id != null) {
    const nombreEsp = nombreArea(p.area_id) || "Área";
    estadoTag += ` <span class="tpl-item__estado">${escaparHtml(nombreEsp)}</span>`;
  }
  const cuentaTexto = descripcionCuentaPlantilla(p.centro_codigo);
  const cuentaPendiente = !p.centro_codigo || !cuentaDePlantilla(p.centro_codigo)?.wabaId;
  btn.innerHTML =
    `<span class="tpl-item__nombre">${escaparHtml(p.nombre ?? "(sin nombre)")}${estadoTag}</span>` +
    `<span class="tpl-item__cuenta${cuentaPendiente ? " tpl-item__cuenta--pendiente" : ""}" ` +
      `title="Cuenta vinculada en SNW según la Configuración actual">` +
      `<i class="fa-brands fa-whatsapp" aria-hidden="true"></i> ${escaparHtml(cuentaTexto)}</span>` +
    `<span class="tpl-item__vista">${escaparHtml(primeraLinea)}</span>`;
  btn.addEventListener("click", () => clicPlantilla(p.id));
  if (p.id !== tplSelId) return btn;
  // Aleta con X en la plantilla seleccionada para deseleccionarla.
  const wrap = document.createElement("div");
  wrap.className = "tpl-item-wrap";
  const x = document.createElement("button");
  x.type = "button";
  x.className = "tpl-quitar";
  x.title = "Quitar selección";
  x.setAttribute("aria-label", "Quitar selección de plantilla");
  x.innerHTML = '<i class="fa-solid fa-xmark"></i>';
  x.addEventListener("click", (ev) => {
    ev.stopPropagation();
    cancelarEdicion();
  });
  wrap.appendChild(btn);
  wrap.appendChild(x);
  return wrap;
}

// Click en la lista según la tab: editor, envío o programar. La selección
// (tplSelId) es única y persiste entre tabs.
function clicPlantilla(id) {
  if (tabMsg === "respuestas") {
    tplSelId = id;
    guardarSelTpl();
    renderLista(buscadorEl.value);
    renderRespuestasPlantilla();
    return;
  }
  if (tabMsg === "envios") {
    tplSelId = id;
    renderLista(buscadorEl.value);
    abrirModalConf(id);
    guardarSelTpl();
    return;
  }
  if (tabMsg === "programados") {
    tplSelId = id;
    seleccionarParaProgramar();
    guardarSelTpl();
    return;
  }
  if (intentarAbrir(id)) tplSelId = id;
  guardarSelTpl();
  renderLista(buscadorEl.value);
}

function seleccionarParaProgramar() {
  actualizarProgPlantilla();
  cargarCupoProg();
  actualizarPasosProg();
  renderLista(buscadorEl.value);
}

function actualizarProgPlantilla() {
  const el = document.getElementById("progPlantillaNombre");
  const p = (plantillas || []).find((x) => x.id === tplSelId);
  if (el) el.textContent = p ? p.nombre : "—";
  fijarEmisorDePlantilla("#selProgCentro", p);
  const sinPlantilla = document.getElementById("progSinPlantilla");
  const formulario = document.getElementById("progForm");
  if (sinPlantilla) sinPlantilla.hidden = !!p;
  if (formulario) formulario.hidden = !p;
  const selBase = document.getElementById("selProgBase");
  if (selBase) {
    const restringido = usuarioRestringidoADesarrollo() || (window.snwRol || "") === "usuario";
    const areas = misAreas || [];
    const esHelloWorld = !!p && esPlantillaProtegida(p);
    const plantillaId = String(p?.id ?? "");
    const seleccionAnterior = selBase.dataset.plantillaId === plantillaId ? selBase.value : "";
    const opcionInicial = `<option value="" selected disabled>— Seleccione base de datos —</option>`;
    if (esHelloWorld) {
      selBase.innerHTML = opcionInicial + (window.snwEsPrivilegiado
        ? `<option value="desarrollo">pacientes_dev</option>` : "");
    } else if (p?.area_id != null) {
      const area = areas.find((item) => Number(item.id) === Number(p.area_id));
      selBase.innerHTML = opcionInicial + (area
        ? `<option value="esp:${area.id}"${usuarioRestringidoADesarrollo() ? " disabled" : ""}>${escaparHtml(area.nombre_tabla_base)}${usuarioRestringidoADesarrollo() ? " · No disponible en Desarrollo" : ""}</option>`
        : "");
    } else {
      selBase.innerHTML =
        opcionInicial +
        `<optgroup label="Bases de datos">` +
          (window.snwEsPrivilegiado ? `<option value="desarrollo">pacientes_dev</option>` : "") +
          (restringido ? "" : `<option value="produccion">pacientes_prod</option>`) +
        `</optgroup>` +
        (areas.length && !usuarioRestringidoADesarrollo()
          ? `<optgroup label="Bases de datos de áreas">` +
              areas.filter((area) => !area.origen_reservo || !window.snwEsPrivilegiado).map((area) => `<option value="esp:${area.id}">${escaparHtml(area.nombre_visible || area.nombre_tabla_base)}</option>`).join("") +
            `</optgroup>`
          : "");
    }
    if ($("#checkBasesClinicaProg")?.checked) selBase.innerHTML = opcionInicial;
    if (p && !esHelloWorld) selBase.innerHTML += opcionesBasesReservo(p.centro_codigo);
    selBase.value = [...selBase.options].some((opcion) => opcion.value === seleccionAnterior)
      ? seleccionAnterior : "";
    selBase.dataset.plantillaId = plantillaId;
  }
  actualizarPasosProg();
}

// Pasos 1-plantilla, 2-área, 3-fecha y 4-límite: cada uno se habilita al
// completar el anterior.
let diaProgSeleccionado = "";
let vistaMesProg = new Date();
let horaProgSeleccionada = "";
let minutoProgSeleccionado = "";
let horaProgElegidaEnApertura = false;
let minutoProgElegidoEnApertura = false;

function fechaProgValida(valor) {
  const fecha = valor ? new Date(valor) : null;
  return !!fecha && Number.isFinite(fecha.getTime()) && fecha.getTime() >= Date.now() + 5 * 60000;
}

function actualizarPasosProg() {
  const p = (plantillas || []).find((x) => x.id === tplSelId);
  const selA = document.getElementById("selProgBase");
  const inpF = document.getElementById("inpProgFecha");
  const inpL = document.getElementById("inpProgLimite");
  const selModo = document.getElementById("selProgLimiteModo");
  const inpPorcentaje = document.getElementById("inpProgPorcentaje");
  const btn = document.getElementById("btnProgramar");
  const paso1 = !!p;
  const paso2 = paso1 && selA && !!selA.value;
  const pasoCentro = !!(paso2 && centroElegido("#selProgCentro"));
  const paso3Listo = !!(pasoCentro && inpF && fechaProgValida(inpF.value));
  const paso4Listo = !!(paso3Listo && limiteProgElegido());
  for (const [id, listo] of [["pasoProg1", paso1], ["pasoProg2", paso2], ["pasoProgCentro", pasoCentro], ["pasoProg3", paso3Listo], ["pasoProg4", paso4Listo]]) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("prog-paso--listo", !!listo);
  }
  if (selA) selA.disabled = !paso1;
  if ($("#checkBasesClinicaProg")) $("#checkBasesClinicaProg").disabled = !paso1 || progCreando;
  if ($("#checkOtrasPlantillasProg")) $("#checkOtrasPlantillasProg").disabled = !paso2 || progCreando;
  $("#selProgCentro").disabled = true;
  if (inpF) inpF.disabled = !pasoCentro;
  const btnDia = document.getElementById("btnProgDia");
  const btnHora = document.getElementById("btnProgHora");
  const inpHora = document.getElementById("inpProgHora");
  if (btnDia) btnDia.disabled = !pasoCentro;
  if (btnHora) btnHora.disabled = !pasoCentro || !diaProgSeleccionado;
  if (inpHora) inpHora.disabled = !pasoCentro || !diaProgSeleccionado;
  const fechaError = document.getElementById("progFechaError");
  if (fechaError) fechaError.hidden = !inpF?.value || paso3Listo || !pasoCentro;
  if (!pasoCentro) cerrarCalendarioProg();
  if (!pasoCentro || !diaProgSeleccionado) cerrarSelectorHoraProg();
  if (selModo) selModo.disabled = !paso3Listo || progSinCupo;
  const modo = selModo?.value || "";
  if (inpPorcentaje) inpPorcentaje.disabled = !paso3Listo || modo !== "porcentaje" || progSinCupo;
  if (inpL) inpL.disabled = !paso3Listo || progSinCupo || !modo || modo === "porcentaje";
  if (btn) btn.disabled = !paso4Listo || progCreando || !progCupo || progSinCupo || !window.snwPuede?.("envio_programado");
  actualizarCostoProg();
}

function actualizarCostoProg() {
  const modo = $("#selProgLimiteModo")?.value || "";
  const cantidad = limiteProgElegido() ? Number($("#inpProgLimite").value) : null;
  const base = $("#selProgBase")?.value || "";
  const fecha = $("#inpProgFecha")?.value || "";
  const costo = base && fecha && progCupoKey === claveCupoProg(base, fecha)
    ? progCupo?.costo : null;
  pintarCostoEstimado(
    "filaCostoProg", "progCosto", "progCostoDetalle", costo, modo, cantidad
  );
}

function limiteProgElegido() {
  const modo = $("#selProgLimiteModo")?.value || "";
  const inpL = $("#inpProgLimite");
  if (!inpL || !["porcentaje", "cantidad"].includes(modo) || inpL.value.trim() === "") return false;
  const cantidad = Number(inpL.value);
  return Number.isInteger(cantidad) && cantidad >= 1 && cantidad <= techoProgLimite();
}

function actualizarLimiteDesdeModo() {
  const modo = $("#selProgLimiteModo")?.value || "";
  const inpL = $("#inpProgLimite");
  const wrap = $("#progPorcentajeWrap");
  const inpPorcentaje = $("#inpProgPorcentaje");
  const salida = $("#progPorcentajeValor");
  const label = $("#labelProgLimite");
  if (!inpL) return;
  if (wrap) wrap.hidden = modo !== "porcentaje";
  if (label) label.textContent = modo === "porcentaje" ? "Cantidad que se programará" : "Cantidad de pacientes";
  inpL.readOnly = modo === "porcentaje";
  if (modo === "porcentaje") {
    const porcentaje = Number(inpPorcentaje?.value) || 1;
    const cantidad = Math.max(1, Math.floor(techoProgLimite() * porcentaje / 100));
    inpL.value = techoProgLimite() > 0 ? String(cantidad) : "";
    if (salida) salida.textContent = `${porcentaje} % (${inpL.value || 0} pacientes)`;
  } else if (modo !== "cantidad") {
    inpL.value = "";
  }
  revisarLimiteProg();
  actualizarPasosProg();
}

function renderLista(filtro = "") {
  const q = filtro.trim().toLowerCase();
  const centroSeleccionado = filtroClinica.startsWith("centro:") ? filtroClinica.slice(7) : "";
  const visibles = [...plantillas]
    .sort((a, b) => (b.actualizada || 0) - (a.actualizada || 0))
    .filter(
      (p) =>
        (filtroClinica === "todas" || p.centro_codigo === centroSeleccionado) &&
        (!q ||
          String(p.nombre || "").toLowerCase().includes(q) ||
          String(p.texto || "").toLowerCase().includes(q) ||
          descripcionCuentaPlantilla(p.centro_codigo).toLowerCase().includes(q))
    );

  listaEl.innerHTML = "";

  if (!visibles.length) {
    const li = document.createElement("li");
    li.className = "tpl-list__vacio";
    li.textContent = q ? "Sin resultados." : "No hay plantillas.";
    listaEl.appendChild(li);
    return;
  }

  // Solo una plantilla APROBADA por Meta se puede usar para enviar. Las
  // rechazadas se pueden editar/eliminar (para corregirlas o descartarlas),
  // por eso van en su propio grupo. La aprobación interna ocurre antes de
  // enviar la plantilla a Meta, por lo que ambas esperas deben distinguirse.
  const estaRechazada = (p) => esPlantillaRechazada(p) || aprobacionPlantilla(p) === "rechazada";
  const fallidasMeta = visibles.filter(esRegistroMetaFallido);
  const aprobadas = visibles.filter((p) => esPlantillaAprobada(p) && !estaRechazada(p));
  const pausadas = visibles.filter((p) => esPlantillaPausada(p) && !estaRechazada(p));
  const deshabilitadas = visibles.filter((p) => esPlantillaDeshabilitada(p) && !estaRechazada(p));
  const rechazadas = visibles.filter(estaRechazada);
  const pendientesInternas = visibles.filter(
    (p) => aprobacionPlantilla(p) === "pendiente" && !estaRechazada(p)
  );
  const pendientesMeta = visibles.filter(
    (p) => aprobacionPlantilla(p) !== "pendiente" && !estaRechazada(p) && !esRegistroMetaFallido(p) &&
      !esPlantillaAprobada(p) && !esPlantillaPausada(p) && !esPlantillaDeshabilitada(p)
  );

  const agregarGrupo = (titulo, lista, tono, icono) => {
    if (!lista.length) return;
    const encabezado = document.createElement("li");
    encabezado.className = `tpl-list__grupo tpl-list__grupo--${tono}`;
    encabezado.innerHTML = `<i class="fa-solid ${icono}"></i> ${escaparHtml(titulo)} (${lista.length})`;
    listaEl.appendChild(encabezado);
    for (const p of lista) listaEl.appendChild(crearItemPlantilla(p));
  };

  agregarGrupo("Plantillas aprobadas por Meta", aprobadas, "ok", "fa-circle-check");
  agregarGrupo("Plantillas pausadas por Meta", pausadas, "danger", "fa-circle-pause");
  agregarGrupo("Plantillas deshabilitadas por Meta", deshabilitadas, "danger", "fa-ban");
  agregarGrupo("Plantillas rechazadas", rechazadas, "danger", "fa-circle-xmark");
  agregarGrupo("Error al registrar en Meta", fallidasMeta, "danger", "fa-triangle-exclamation");
  agregarGrupo("Plantillas pendientes de aprobación", pendientesInternas, "warn", "fa-clock");
  agregarGrupo("Plantillas pendientes de aprobación por Meta", pendientesMeta, "info", "fa-clock");
}

function editorPlantillaVisible() {
  return tabMsg === "plantillas" && formEl.style.display !== "none";
}

function actualizarPreview() {
  clearTimeout(previewTimer);
  previewSolicitud++;
  previewHora.textContent = new Date().toLocaleTimeString("es-CL", {
    hour: "2-digit",
    minute: "2-digit",
  });
  if (!editorPlantillaVisible()) {
    validandoPreview = false;
    return;
  }
  puedeEnviarPrueba = false;
  validandoPreview = true;
  actualizarEstadoBotonGuardar();
  previewTimer = setTimeout(() => consultarPreview(previewSolicitud), 180);
}

function ejemplosPreview() {
  return { nombre: inpEjemploNombre.value.trim(), apellido: inpEjemploApellido.value.trim(),
    nombre_paciente: inpEjemploNombrePaciente.value.trim(), nombre_doc: inpEjemploNombreDoc.value.trim() };
}

function actualizarEstadoBotonPrueba() {
  btnEnviarPrueba.disabled = enviandoPrueba || !puedeEnviarPrueba || !activaId ||
    !selNumeroPrueba.value || !centroDePlantillaActiva() || hayCambios() || subiendoEncabezado;
}

function mostrarValidaciones(errores, avisos) {
  previewValidaciones.replaceChildren();
  for (const [lista, tipo] of [[errores, "error"], [avisos, "aviso"]]) {
    for (const mensaje of lista) {
      const nodo = document.createElement("p");
      nodo.className = `preview-validaciones__item preview-validaciones__item--${tipo}`;
      nodo.textContent = mensaje;
      previewValidaciones.appendChild(nodo);
    }
  }
}

function mostrarPreviewServidor(data) {
  previewTexto.innerHTML = formatearWhatsApp(data.cuerpo || "Aquí verás cómo llega el mensaje al paciente...");
  previewTexto.parentElement.classList.toggle("bubble--vacia", !data.cuerpo);
  previewEncabezadoTexto.textContent = data.encabezado?.tipo === "texto" ? data.encabezado.texto : "";
  previewEncabezadoTexto.hidden = !previewEncabezadoTexto.textContent;
  previewPie.textContent = data.pie || "";
  previewPie.hidden = !previewPie.textContent;
  previewBotones.replaceChildren();
  for (const boton of data.botones || []) {
    const nodo = document.createElement("div");
    nodo.className = "bubble__boton";
    const icono = document.createElement("i");
    icono.className = `fa-solid ${boton.tipo === "url" ? "fa-arrow-up-right-from-square" :
      boton.tipo === "telefono" ? "fa-phone" : boton.accion === "opciones" ? "fa-list" : "fa-reply"}`;
    nodo.append(icono, document.createTextNode(` ${boton.texto}`));
    previewBotones.appendChild(nodo);
    if (boton.accion === "opciones" && boton.opciones?.length) {
      const lista = document.createElement("div");
      lista.className = "bubble__opciones-preview";
      lista.textContent = `Al tocarlo: ${boton.opciones.map((o) => o.texto).join(" · ")}`;
      previewBotones.appendChild(lista);
    }
  }
  erroresPreview = data.errores || [];
  puedeEnviarPrueba = !!data.puede_enviar_prueba;
  mostrarValidaciones(erroresPreview, data.avisos || []);
  actualizarEstadoBotonGuardar();
  actualizarEstadoBotonPrueba();
}

async function consultarPreview(solicitud) {
  if (!editorPlantillaVisible()) return null;
  try {
    const res = await fetch(`${API_URL}/previsualizar`, {
      method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ plantilla_id: activaId, centro: inpCentroPlantilla?.value || null, texto: inpMensaje.value,
        whatsapp_template_categoria: valTemplateCategoria(),
        encabezado_media_id: encabezadoMediaActivo(),
        encabezado_texto: encabezadoTextoActivo(),
        pie_texto: inpPieTexto.value.trim(), ejemplos: ejemplosPreview(), botones: botonesDelEditor() }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    if (solicitud !== previewSolicitud) return null;
    validandoPreview = false;
    mostrarPreviewServidor(data);
    return data;
  } catch (err) {
    if (solicitud === previewSolicitud) {
      validandoPreview = false;
      erroresPreview = ["No se pudo validar la vista previa. Revisa la conexión."];
      puedeEnviarPrueba = false;
      mostrarValidaciones(erroresPreview, []);
      actualizarEstadoBotonGuardar();
      actualizarEstadoBotonPrueba();
    }
    return null;
  }
}

async function cargarDestinatariosPrueba() {
  btnRecargarNumerosPrueba.disabled = true;
  try {
    const res = await fetch(`${API_URL}/prueba/destinatarios`, {
      headers: authHeaders(), cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const anterior = selNumeroPrueba.value;
    selNumeroPrueba.replaceChildren(new Option("— Seleccione número de prueba —", ""));
    for (const telefono of data.telefonos || []) selNumeroPrueba.add(new Option(telefono, telefono));
    if ([...selNumeroPrueba.options].some((o) => o.value === anterior)) selNumeroPrueba.value = anterior;
    if (!(data.telefonos || []).length) {
      estadoEnvioPrueba.textContent = "Configura un número de prueba para este entorno antes de enviar.";
    } else {
      estadoEnvioPrueba.textContent = `Números autorizados en ${data.ambiente}: ${data.telefonos.length}. La prueba envía un solo mensaje.`;
    }
    actualizarEstadoBotonPrueba();
  } catch (err) {
    estadoEnvioPrueba.textContent = "No se pudieron cargar los números de prueba. Pulsa «Actualizar números».";
    console.error("[app.js cargarDestinatariosPrueba()]", err);
  } finally {
    btnRecargarNumerosPrueba.disabled = false;
  }
}

inpEjemploNombre.addEventListener("input", actualizarPreview);
inpEjemploApellido.addEventListener("input", actualizarPreview);
inpEjemploNombrePaciente.addEventListener("input", actualizarPreview);
inpEjemploNombreDoc.addEventListener("input", actualizarPreview);
selNumeroPrueba.addEventListener("change", actualizarEstadoBotonPrueba);
btnRecargarNumerosPrueba.addEventListener("click", cargarDestinatariosPrueba);
btnEnviarPrueba.addEventListener("click", async () => {
  if (!activaId || enviandoPrueba) return;
  clearTimeout(previewTimer);
  const vista = await consultarPreview(++previewSolicitud);
  if (!vista?.puede_enviar_prueba || hayCambios()) {
    return toast("Corrige la vista previa y guarda la plantilla antes de probarla.", "error");
  }
  const telefono = selNumeroPrueba.value;
  const centro = centroDePlantillaActiva();
  if (!telefono || !centro || !confirm(`¿Enviar una sola prueba de «${inpNombre.value}» desde ${centro.nombre} (${centro.phoneNumber}) a ${telefono}?`)) return;
  enviandoPrueba = true;
  estadoEnvioPrueba.textContent = "Enviando prueba a Meta…";
  actualizarEstadoBotonPrueba();
  try {
    const res = await fetch(`${API_URL}/${activaId}/prueba`, {
      method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ telefono, ejemplos: ejemplosPreview() }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    estadoEnvioPrueba.textContent = data.mensaje;
    toast(data.mensaje, ["held_for_quality_assessment", "paused"].includes(data.estado_meta) ? "info" : "ok");
  } catch (err) {
    estadoEnvioPrueba.textContent = `No se pudo enviar la prueba: ${err.message}`;
    toast(err.message, "error");
  } finally {
    enviandoPrueba = false;
    actualizarEstadoBotonPrueba();
  }
});
cargarDestinatariosPrueba();

function limpiarVistaEncabezado() {
  versionPreviewMedia++;
  if (urlPreviewMedia) URL.revokeObjectURL(urlPreviewMedia);
  urlPreviewMedia = null;
  previewMedia.removeAttribute("src");
  previewMedia.hidden = true;
  previewVideo.pause();
  previewVideo.removeAttribute("src");
  previewVideo.load();
  previewVideo.hidden = true;
}

function encabezadoMediaActivo() {
  return checkEncabezadoMultimedia.checked ? encabezadoMediaId : null;
}

function encabezadoTextoActivo() {
  return checkEncabezadoMultimedia.checked ? "" : inpEncabezadoTexto.value;
}

function actualizarTipoEncabezado() {
  grupoEncabezadoTexto.hidden = checkEncabezadoMultimedia.checked;
  grupoEncabezadoMedia.hidden = !checkEncabezadoMultimedia.checked;
  mostrarEncabezadoGuardado(encabezadoMediaActivo());
  actualizarBloqueoCampos();
  refrescarEditor();
}

async function mostrarEncabezadoGuardado(mediaId) {
  limpiarVistaEncabezado();
  if (!mediaId) return;
  const version = versionPreviewMedia;
  try {
    const res = await fetch(`${API_URL}/media/${mediaId}`, { headers: authHeaders(), cache: "no-store" });
    if (!res.ok) return;
    const blob = await res.blob();
    if (version !== versionPreviewMedia || encabezadoMediaActivo() !== mediaId) return;
    urlPreviewMedia = URL.createObjectURL(blob);
    const vista = blob.type === "video/mp4" ? previewVideo : previewMedia;
    vista.src = urlPreviewMedia;
    vista.hidden = false;
  } catch { /* El editor sigue disponible aunque falle la vista previa. */ }
}

function establecerEncabezado(mediaId) {
  encabezadoMediaId = mediaId || null;
  inpEncabezadoMedia.value = "";
  btnQuitarEncabezado.hidden = !encabezadoMediaId;
  estadoEncabezado.textContent = encabezadoMediaId
    ? (appIdMetaConfigurada === false
      ? "Configura el App ID de Meta antes de guardar esta plantilla."
      : "Encabezado listo. Puedes quitarlo o reemplazarlo.")
    : "JPG, PNG o GIF, máximo 3,5 MB. Los GIF se convierten a video para Meta.";
  mostrarEncabezadoGuardado(encabezadoMediaActivo());
  if (formEl.style.display !== "none") actualizarBloqueoCampos();
  actualizarEstadoBotonGuardar();
  actualizarPreview();
}

checkEncabezadoMultimedia.addEventListener("change", actualizarTipoEncabezado);

inpEncabezadoTexto.addEventListener("input", () => {
  actualizarBloqueoCampos();
  refrescarEditor();
});
inpPieTexto.addEventListener("input", refrescarEditor);

inpEncabezadoMedia.addEventListener("change", async () => {
  const archivo = inpEncabezadoMedia.files[0];
  const editorAlIniciar = versionEditor;
  if (!archivo) return;
  if (archivo.size > 3500000 || archivo.size === 0) {
    inpEncabezadoMedia.value = "";
    return toast("El encabezado debe pesar como máximo 3,5 MB.", "error");
  }
  subiendoEncabezado = true;
  checkEncabezadoMultimedia.disabled = true;
  btnQuitarEncabezado.disabled = true;
  estadoEncabezado.textContent = "Preparando encabezado…";
  actualizarEstadoBotonGuardar();
  try {
    const cuerpo = new FormData();
    cuerpo.append("archivo", archivo);
    const res = await fetch(`${API_URL}/media`, { method: "POST", headers: authHeaders(), body: cuerpo });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    if (editorAlIniciar !== versionEditor) return;
    establecerEncabezado(data.id);
    if (appIdMetaConfigurada !== false) {
      estadoEncabezado.textContent = data.tipo === "gif"
        ? "GIF convertido a video para Meta. Vista previa animada disponible."
        : "Imagen lista para el encabezado.";
    }
  } catch (err) {
    if (editorAlIniciar !== versionEditor) return;
    estadoEncabezado.textContent = err.message;
    toast(err.message, "error");
  } finally {
    subiendoEncabezado = false;
    actualizarBloqueoCampos();
    inpEncabezadoMedia.value = "";
    actualizarEstadoBotonGuardar();
  }
});

btnQuitarEncabezado.addEventListener("click", () => establecerEncabezado(null));

function actualizarContador() {
  const largo = inpMensaje.value.length;
  contadorEl.textContent = `${largo} / ${MAX_MENSAJE}`;
  contadorEl.classList.toggle("char-count--limite", largo > MAX_MENSAJE);
}

function validarComodines() {
  const desconocidos = [...inpMensaje.value.matchAll(/\{([^{}]+)\}/g)]
    .map((m) => m[1].trim())
    .filter((t) => !["nombre", "apellido", "nombre_paciente", "nombre_doc"].includes(t));

  if (desconocidos.length) {
    const unicos = [...new Set(desconocidos)].map((t) => `{${t}}`).join(", ");
    avisoComodines.textContent =
      `Atención: ${unicos} no ${desconocidos.length > 1 ? "son datos reconocidos" : "es un dato reconocido"}. Revisa los botones disponibles arriba.`;
    avisoComodines.hidden = false;
  } else {
    avisoComodines.hidden = true;
  }
}

let avisoCanalInsertado = null;

function telefonoAtencion() {
  const centro = cuentaDePlantilla(inpCentroPlantilla.value);
  const numero = centro?.crmPhoneNumber || "";
  return centro?.activa !== false && /^\+?[1-9]\d{7,14}$/.test(numero)
    ? "+" + numero.replace(/^\+/, "") : "";
}

function mostrarCategoria() {
  const utilidad = valTemplateCategoria() === "UTILITY";
  const p = activaId && plantillas.find((x) => x.id === activaId);
  $("#hintCategoria").textContent = p?.whatsapp_template_id
    ? "La categoría ya está registrada en Meta. Para cambiarla, crea una nueva plantilla."
    : utilidad ? "Para avisos de servicio sin promociones. Meta revisará la categoría solicitada."
      : "Para promociones, descuentos y campañas comerciales.";
  $("#hintBotonesMarketing").hidden = utilidad;
  $("#hintBotonesUtilidad").hidden = !utilidad;
  $("#avisoCanalUtilidad").hidden = !utilidad || inpMensaje.disabled || !!inpMensaje.value.trim();
  if (!$("#avisoCanalUtilidad").hidden) {
    const numero = telefonoAtencion();
    $("#btnAvisoCanal").disabled = !numero;
    $("#hintAvisoCanal").textContent = numero
      ? `El aviso incluirá el número de atención ${numero} como texto fijo.`
      : inpCentroPlantilla.value ? "Configura el número de WhatsApp del CRM en Configuración → Clínicas."
        : "Selecciona una clínica para usar su número de atención.";
  }
}

$("#btnAvisoCanal").addEventListener("click", () => {
  const numero = telefonoAtencion();
  if (inpMensaje.disabled || inpMensaje.value.trim() || !numero || valTemplateCategoria() !== "UTILITY") return;
  const centro = cuentaDePlantilla(inpCentroPlantilla.value);
  avisoCanalInsertado = { codigo: centro.codigo, numero };
  inpMensaje.value = `Hola, {nombre}. Esperamos que estés bien. 😊\n\nTe informamos que el nuevo número de atención por WhatsApp de ${centro.nombre} es *${numero}*.\n\nGuarda este contacto para comunicarte con nuestro equipo cuando lo necesites.`;
  refrescarEditor();
  inpMensaje.focus();
});

function refrescarEditor() {
  mostrarCategoria();
  actualizarContador();
  validarComodines();
  actualizarPreview();
  actualizarEstadoBotonGuardar();
}

if (inpArea) inpArea.addEventListener("change", refrescarEditor);
inpCentroPlantilla?.addEventListener("change", () => {
  if (avisoCanalInsertado && inpMensaje.value.includes(avisoCanalInsertado.numero)
      && inpCentroPlantilla.value !== avisoCanalInsertado.codigo) {
    inpCentroPlantilla.value = avisoCanalInsertado.codigo;
    return toast("Quita el número del aviso antes de cambiar de clínica.", "error");
  }
  pintarCuentaPlantillaEditor();
  actualizarAppIdMetaClinica();
  refrescarEditor();
});

function estadoActualEditor() {
  return JSON.stringify([inpNombre.value, inpMensaje.value, valTemplate(), valTemplateLang(), valTemplateCategoria(), inpArea ? inpArea.value : "", encabezadoMediaActivo(), encabezadoTextoActivo(), inpPieTexto.value, inpCentroPlantilla?.value || "", botonesDelEditor()]);
}

function marcarSnapshot() {
  snapshot = estadoActualEditor();
  actualizarEstadoBotonGuardar();
}

function hayCambios() {
  return snapshot !== null && snapshot !== estadoActualEditor();
}

function soloCambioArea() {
  if (!activaId || snapshot === null || !hayCambios()) return false;
  const antes = JSON.parse(snapshot);
  const ahora = JSON.parse(estadoActualEditor());
  const botonesSinMensaje = (botones) => botones.map(({ crm_mensaje, ...resto }) => resto);
  const soloMensaje = antes.every((valor, i) => i === 10
    ? JSON.stringify(botonesSinMensaje(valor)) === JSON.stringify(botonesSinMensaje(ahora[i]))
    : JSON.stringify(valor) === JSON.stringify(ahora[i]));
  const soloArea = antes[5] !== ahora[5] && antes.every((valor, i) =>
    i === 5 || JSON.stringify(valor) === JSON.stringify(ahora[i]));
  return soloMensaje || soloArea;
}

// El botón «Guardar» solo se habilita si hubo algún cambio desde que se abrió
// la plantilla (o desde el último guardado) Y están completos nombre, mensaje
// y área (al usuario normal se le exige área: no puede usar
// globales; para el resto, global es válido). Evita guardados vacíos/no-op.
function actualizarEstadoBotonGuardar() {
  if (!btnGuardar) return;
  const incompleto = !inpNombre.value.trim() || !inpMensaje.value.trim() ||
    ((window.snwRol || "") === "usuario" && !(inpArea && inpArea.value));
  btnGuardar.disabled = !hayCambios() || incompleto || subiendoEncabezado ||
    (!soloCambioArea() && ((!!encabezadoMediaActivo() && appIdMetaConfigurada === false) || validandoPreview || !!erroresPreview.length));
  actualizarEstadoBotonPrueba();
}

function renderEstadoMeta(p) {
  if (!bloqueEstadoMeta) return;

  const tieneTemplate = !!(p && p.whatsapp_template);
  bloqueEstadoMeta.hidden = !tieneTemplate;
  if (!tieneTemplate) return;

  const status = p.whatsapp_template_status || "DESCONOCIDO";
  badgeEstadoMeta.textContent = esRegistroMetaFallido(p) ? "Error al registrar" : etiquetaEstadoMeta(status);
  badgeEstadoMeta.className = "estado-badge estado-" + (esRegistroMetaFallido(p) ? "REJECTED" :
    (ETIQUETAS_ESTADO_META[status] ? status : "DESCONOCIDO"));
  if (badgeAprobadaReciente) badgeAprobadaReciente.hidden = !esRecienAprobada(p);

  const motivo = status === "PAUSED"
    ? p.whatsapp_template_error
    : p.whatsapp_template_rejected_reason || p.whatsapp_template_error;
  if (motivo && status !== "APPROVED") {
    motivoRechazoMeta.textContent = motivo;
    motivoRechazoMeta.hidden = false;
  } else {
    motivoRechazoMeta.hidden = true;
  }
  if (badgeCalidadMeta) {
    const calidad = calidadMeta(p);
    const etiqueta = etiquetaCalidadMeta(p);
    badgeCalidadMeta.hidden = !etiqueta;
    const pendiente = calidad === "UNKNOWN";
    badgeCalidadMeta.textContent = pendiente ? "●" : etiqueta;
    badgeCalidadMeta.setAttribute(
      "aria-label", pendiente ? "Calidad de la plantilla pendiente" : `Calidad de la plantilla: ${etiqueta}`
    );
    badgeCalidadMeta.className = "estado-badge estado-calidad-" +
      (ETIQUETAS_CALIDAD_META[calidad] ? calidad : "UNKNOWN");
    badgeCalidadMeta.title = pendiente
      ? "Calidad de la plantilla pendiente"
      : calidad === "RED"
        ? "Calidad baja: el template aún se puede enviar mientras su estado sea Aprobada; puede ser pausado o deshabilitado."
      : calidad === "YELLOW"
        ? "Calidad media: aún se puede enviar mientras su estado sea Aprobada."
        : "La calificación de calidad no cambia el estado de aprobación.";
    const fechaScore = Number(p.whatsapp_template_quality_score?.date);
    if (Number.isFinite(fechaScore) && fechaScore > 0) {
      const fechaMs = fechaScore > 1e12 ? fechaScore : fechaScore * 1000;
      badgeCalidadMeta.title += ` Última actualización: ${new Date(fechaMs).toLocaleString("es-CL")}.`;
    }
  }
}

// El nombre del template de Meta NO se elige a mano: se genera a partir del
// nombre de la plantilla (Meta solo admite minúsculas, números y "_"). El
// campo está siempre bloqueado. Si la plantilla ya tiene un template
// registrado en Meta, se muestra ese valor tal cual (es inmutable).
function sincronizarTemplateConNombre() {
  if (!hayTemplateMeta) return;
  const p = activaId ? plantillas.find((x) => x.id === activaId) : null;
  inpTemplate.value = p && p.whatsapp_template ? p.whatsapp_template : slug(inpNombre.value);
}

// Botones de acción (Guardar / Cancelar / Eliminar / Enviar mensaje) según el
// permiso de la cuenta Y el estado en Meta:
// - APPROVED: todo disponible, como siempre.
// - REJECTED: se puede editar/guardar/eliminar (para corregirla y volver a
//   mandarla a revisión, o descartarla), pero NO enviar.
// - PAUSED/DISABLED: Meta permite editar/guardar/eliminar, pero no enviar;
//   editarla la vuelve a mandar a revisión.
// - pendiente de revisión (recién creada o PENDING): de solo lectura, sin
//   ningún botón, aunque la cuenta tenga permiso de edición.
let _timerEnfriamiento = null;

function pararCuentaRegresiva() {
  if (_timerEnfriamiento) { clearInterval(_timerEnfriamiento); _timerEnfriamiento = null; }
}

function textoEnfriamiento(p) {
  return `El contenido se podrá editar en ${cuentaRegresivaEditable(p)} (Meta permite una edición al día). ` +
    "Puedes cambiar el área o eliminar la plantilla mientras tanto.";
}

// Actualiza el aviso cada 30s mientras dure el enfriamiento; al llegar a
// 00:00 refresca los botones/campos solo, sin que haga falta recargar.
function iniciarCuentaRegresiva(p) {
  pararCuentaRegresiva();
  _timerEnfriamiento = setInterval(() => {
    if (!editadaRecientemente(p)) {
      pararCuentaRegresiva();
      actualizarBotonesSegunEstado(p);
      actualizarBloqueoCampos();
      return;
    }
    if (avisoPendiente) avisoPendiente.textContent = textoEnfriamiento(p);
  }, 30000);
}

function actualizarBotonesSegunEstado(p) {
  const aprobada = esPlantillaAprobada(p);
  const editable = esPlantillaEditable(p);
  const enEnfriamiento = editable && editadaRecientemente(p);
  const ap = aprobacionPlantilla(p);
  // Solo se puede enviar lo aprobado por Meta Y por la revisión interna.
  const enviable = p && aprobada && ap === "aprobada";
  // Meta limita la edición a una vez cada 24h, pero no el borrado: Eliminar
  // sigue disponible aunque Guardar esté bloqueado por el enfriamiento.
  // Además solo el creador edita/elimina las suyas (admin/dev, cualquiera).
  const puedeGuardar = PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(p) && editable && !enEnfriamiento && !esPlantillaProtegida(p);
  const btnRestablecer = $("#btnRestablecerBotones");
  if (btnRestablecer) btnRestablecer.hidden = !puedeGuardar;
  const puedeEliminar = PUEDE_ELIMINAR_PLANTILLAS && puedeEditarEsta(p) &&
    (editable || esRegistroMetaFallido(p)) && !esPlantillaProtegida(p);
  const puedeRevisar = p && ap === "pendiente" && puedeAprobarPlantillas();
  document.querySelectorAll(".wildcards, #formatoMensaje").forEach((el) => { el.hidden = !puedeGuardar; });
  const puedeGuardarArea = p && PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(p) &&
    !esPlantillaProtegida(p);
  btnGuardar.hidden = !(puedeGuardar || puedeGuardarArea);
  const btnAprobar = $("#btnAprobar");
  const btnRechazar = $("#btnRechazar");
  if (btnAprobar) btnAprobar.hidden = !puedeRevisar;
  const btnReintentarMeta = $("#btnReintentarMeta");
  if (btnReintentarMeta) btnReintentarMeta.hidden = !(p && esRegistroMetaFallido(p) &&
    PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(p));
  if (btnRechazar) btnRechazar.hidden = !(p && ap === "pendiente" && puedeAprobarPlantillas());
  // Cancelar no guarda nada, solo deselecciona: debe poder usarse para salir
  // de una plantilla aunque Guardar esté bloqueado (en enfriamiento, pendiente
  // de revisión, etc.) y también al estar creando una plantilla nueva
  // (activaId es null igual que en el estado vacío, así que lo que
  // distingue "creando" de "nada seleccionado" es si el formulario está
  // visible, no si hay un `p`).
  if (btnCancelar) btnCancelar.hidden = formEl.style.display === "none";
  // Eliminar solo aplica si ya existe (tiene id) y se puede gestionar.
  btnEliminar.hidden = !(p && puedeEliminar);
  if (btnEnviarActual) btnEnviarActual.hidden = !(p && enviable);
  if (avisoPendiente) {
    avisoPendiente.classList.toggle(
      "aviso-rechazo",
      !!(p && (ap === "rechazada" || esPlantillaRechazada(p) || esPlantillaPausada(p) ||
        esPlantillaDeshabilitada(p)))
    );
    if (p && esPlantillaProtegida(p)) {
      pararCuentaRegresiva();
      avisoPendiente.textContent =
        "La plantilla Hello World es una muestra de Meta: no se puede editar ni eliminar, solo usar para enviar mensajes.";
      avisoPendiente.hidden = false;
    } else if (p && ap === "pendiente") {
      pararCuentaRegresiva();
      avisoPendiente.textContent =
        "Esta plantilla está pendiente de aprobación interna: todavía no se envió a Meta " +
        "y no se puede usar para enviar mensajes hasta que un administrador o supervisor la apruebe.";
      avisoPendiente.hidden = false;
    } else if (p && ap === "rechazada") {
      pararCuentaRegresiva();
      avisoPendiente.textContent =
        "Esta plantilla fue rechazada en la revisión interna" +
        (p.rechazo_motivo ? `: «${p.rechazo_motivo}».` : ".") +
        " Corrígela y guárdala para pedir revisión de nuevo.";
      avisoPendiente.hidden = false;
    } else if (p && esRegistroMetaFallido(p)) {
      pararCuentaRegresiva();
      avisoPendiente.textContent = "Esta plantilla no llegó a Meta. Corrige el App ID o el token de la clínica y reintenta el registro; también puedes eliminar esta copia local.";
      avisoPendiente.hidden = false;
    } else if (p && !editable) {
      pararCuentaRegresiva();
      avisoPendiente.textContent = p.whatsapp_template_status === "PENDING"
        ? "Esta plantilla está pendiente de aprobación por Meta: no se puede editar, guardar, eliminar ni usar para enviar mensajes hasta que se apruebe."
        : `Esta plantilla está ${etiquetaEstadoMeta(p.whatsapp_template_status).toLowerCase()} en Meta: ` +
          "no se puede editar, guardar, eliminar ni usar para enviar mensajes hasta que se resuelva.";
      avisoPendiente.hidden = false;
    } else if (p && esPlantillaDeshabilitada(p)) {
      pararCuentaRegresiva();
      avisoPendiente.textContent =
        "Meta deshabilitó esta plantilla: no se puede enviar ni programar. Puedes editarla y " +
        "guardarla para reenviarla a revisión; volverá a estar disponible solo cuando Meta la apruebe.";
      avisoPendiente.hidden = false;
    } else if (p && esPlantillaPausada(p)) {
      avisoPendiente.textContent =
        "Meta pausó esta plantilla: no se puede enviar ni programar. Puedes editarla y guardarla " +
        "para reenviarla a revisión; solo volverá a estar disponible cuando Meta la active. " +
        "Si fue pausada por Template Pacing, debe reanudarse manualmente en WhatsApp Manager." +
        (enEnfriamiento ? ` ${textoEnfriamiento(p)}` : "");
      avisoPendiente.hidden = false;
      if (enEnfriamiento) iniciarCuentaRegresiva(p);
      else pararCuentaRegresiva();
    } else if (p && enEnfriamiento) {
      avisoPendiente.textContent = textoEnfriamiento(p);
      avisoPendiente.hidden = false;
      iniciarCuentaRegresiva(p);
    } else if (p && editable && !aprobada) {
      pararCuentaRegresiva();
      avisoPendiente.textContent =
        "Esta plantilla fue rechazada por Meta: se puede editar y guardar para mandarla de nuevo " +
        "a revisión, o eliminarla. No se puede usar para enviar mensajes hasta que se apruebe.";
      avisoPendiente.hidden = false;
    } else {
      pararCuentaRegresiva();
      avisoPendiente.hidden = true;
    }
  }
}

// El nombre de la plantilla es permanente: una vez creada solo puede
// cambiarse borrando la plantilla y creando otra (la clave interna se
// deriva del nombre al crear y no se recalcula al editar).
//
// El idioma y la categoría del template son inmutables una vez creados
// (Meta no permite cambiarlos). Por eso solo se pueden elegir al crear una
// plantilla nueva; una vez que la plantilla ya tiene un template registrado
// en Meta, quedan bloqueados. Las plantillas antiguas sin template todavía
// pueden completarlos. El nombre del template está SIEMPRE bloqueado.
//
// Durante el enfriamiento se bloquea el contenido, pero el área local sigue
// disponible para las cuentas que pueden editar esta plantilla.
function actualizarBloqueoCampos() {
  const p = activaId ? plantillas.find((x) => x.id === activaId) : null;
  // El aviso de "nombre permanente" y su texto de ayuda dependen solo de
  // si se está creando (sin activaId) o editando una plantilla que ya
  // existe — no de si además se puede guardar en este momento. Por eso se
  // calculan antes del return de la rama bloqueada: si no, se quedaban
  // con el valor por defecto del HTML (visible) apenas se abría una
  // plantilla existente que estuviera en enfriamiento o de solo lectura.
  const esExistente = !!activaId;
  if (avisoNombrePermanente) avisoNombrePermanente.hidden = esExistente;
  if (hintNombre) hintNombre.hidden = esExistente;

  if (!PUEDE_EDITAR_PLANTILLAS || (p && (!esPlantillaEditable(p) || editadaRecientemente(p) || !puedeEditarEsta(p)))) {
    formEl.querySelectorAll("input, textarea, select").forEach((el) => { el.disabled = true; });
    if (p && PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(p) && !esPlantillaProtegida(p)) {
      editorBotones.querySelectorAll(".tpl-boton").forEach((fila) => {
        if (fila.querySelector(".tpl-boton__tipo")?.value === "crm")
          fila.querySelector(".tpl-boton__crm-mensaje").disabled = false;
      });
    }
    // La revisión y la prueba son independientes de editar la plantilla.
    // Una plantilla aprobada puede estar en solo lectura y aun así probarse.
    inpEjemploNombre.disabled = false;
    inpEjemploApellido.disabled = false;
    inpEjemploNombrePaciente.disabled = false;
    inpEjemploNombreDoc.disabled = false;
    selNumeroPrueba.disabled = false;
    btnQuitarEncabezado.disabled = true;
    btnAbrirIA.hidden = true;
    cerrarPanelIA(true);
    actualizarBotonAgregar();
    if (p && PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(p) &&
        esPlantillaEditable(p) && !esPlantillaProtegida(p)) {
      refrescarAvisoSinArea();
    }
    return;
  }
  // El mensaje se deja sin disabled explícito acá arriba: solo se pone
  // en true en la rama bloqueada de más arriba, nunca se revierte a
  // false al pasar a una plantilla sí editable — quedaba pegado en
  // disabled para siempre después de abrir la primera no editable.
  inpMensaje.disabled = false;
  inpCentroPlantilla.disabled = esExistente;
  editorBotones.querySelectorAll("input, select, textarea").forEach((el) => { el.disabled = false; });
  actualizarBotonAgregar();
  btnAbrirIA.hidden = false;
  inpInstruccionIA.disabled = false;
  inpEjemploNombre.disabled = false;
  inpEjemploApellido.disabled = false;
  inpEjemploNombrePaciente.disabled = false;
  inpEjemploNombreDoc.disabled = false;
  selNumeroPrueba.disabled = false;
  checkEncabezadoMultimedia.disabled = subiendoEncabezado;
  inpEncabezadoTexto.disabled = checkEncabezadoMultimedia.checked;
  inpPieTexto.disabled = false;
  inpEncabezadoMedia.disabled = !checkEncabezadoMultimedia.checked;
  btnQuitarEncabezado.disabled = !checkEncabezadoMultimedia.checked;
  inpNombre.disabled = esExistente;
  inpNombre.title = esExistente
    ? "El nombre es permanente y no se puede cambiar. Para usar otro nombre, elimina la plantilla y crea una nueva."
    : "";

  if (!hayTemplateMeta) return;
  // «Ya registrado en Meta»: solo si el template existe realmente allá
  // (whatsapp_template_id). Mientras no se haya podido registrar, el idioma y
  // la categoría se pueden seguir corrigiendo.
  const yaTieneTemplate = !!(p && p.whatsapp_template_id);
  // El nombre del template SIEMPRE está bloqueado (se genera desde el nombre).
  inpTemplate.disabled = true;
  inpTemplateLang.disabled = yaTieneTemplate;
  inpTemplateCategoria.disabled = yaTieneTemplate;
  sincronizarTemplateConNombre();
  // La ayuda del nombre del template solo se muestra al crear una plantilla
  // nueva; en una ya guardada no aporta (el campo es automático e inmutable).
  if (hintTemplate) hintTemplate.hidden = esExistente;
  inpTemplate.title = esExistente
    ? "El nombre del template de Meta es definitivo y no se puede cambiar."
    : "Se genera automáticamente a partir del nombre de la plantilla.";
  inpTemplateLang.title = yaTieneTemplate
    ? "El idioma del template es definitivo y no se puede cambiar una vez creado."
    : "";
  inpTemplateCategoria.title = yaTieneTemplate
    ? "La categoría está registrada en Meta."
    : "";
}

function abrir(id) {
  const p = plantillas.find((x) => x.id === id);
  if (!p) return;
  versionEditor++;
  limpiarAsistenteIA();
  activaId = id;
  tplSelId = id;
  guardarSelTpl();
  estadoVacio.style.display = "none";
  formEl.style.display = "";
  tituloForm.textContent = (PUEDE_EDITAR_PLANTILLAS && esPlantillaEditable(p)) ? `Editando: ${p.nombre}` : p.nombre;
  inpNombre.value = p.nombre;
  avisoCanalInsertado = null;
  inpMensaje.value = p.texto;
  inpEncabezadoTexto.value = p.encabezado_texto || "";
  inpPieTexto.value = p.pie_texto || "";
  checkEncabezadoMultimedia.checked = !!p.encabezado_media_id;
  grupoEncabezadoTexto.hidden = checkEncabezadoMultimedia.checked;
  grupoEncabezadoMedia.hidden = !checkEncabezadoMultimedia.checked;
  establecerBotones(p.botones || (esPlantillaProtegida(p) ? [] : null));
  inpEjemploNombre.value = "David";
  inpEjemploApellido.value = "Araya";
  inpEjemploNombrePaciente.value = "David Araya";
  inpEjemploNombreDoc.value = "Dra. Elena Soto";
  establecerEncabezado(p.encabezado_media_id);
  if (inpArea) {
    const espVal = p.area_id != null ? String(p.area_id) : "";
    if (espVal && ![...inpArea.options].some((o) => o.value === espVal)) {
      const nombreEsp = nombreArea(p.area_id) || "Área";
      inpArea.add(new Option(nombreEsp, espVal));
    }
    inpArea.value = espVal;
  }
  if (inpCentroPlantilla) inpCentroPlantilla.value = p.centro_codigo || "";
  actualizarAppIdMetaClinica();
  pintarCuentaPlantillaEditor();
  if (hayTemplateMeta) {
    inpTemplateLang.value = p.whatsapp_template_lang || "es";
    inpTemplateCategoria.value = p.whatsapp_template_categoria || "MARKETING";
  }
  renderEstadoMeta(p);
  actualizarBotonesSegunEstado(p);
  actualizarInfoCreacion(p);
  inpNombre.classList.remove("invalido");
  inpMensaje.classList.remove("invalido");
  if (hayTemplateMeta) { inpTemplate.classList.remove("invalido"); inpTemplateCategoria.classList.remove("invalido"); }
  actualizarBloqueoCampos();
  refrescarAvisoSinArea();
  refrescarEditor();
  marcarSnapshot();
  renderLista(buscadorEl.value);
}

// Quién y cuándo creó la plantilla (trazabilidad); las plantillas sincronizadas
// desde Meta o creadas antes de este campo no tienen `creado_por`.
function actualizarInfoCreacion(p) {
  if (!infoCreacion) return;
  if (!p || !p.creado_por) {
    infoCreacion.hidden = true;
    return;
  }
  const fecha = p.creada_en
    ? new Date(p.creada_en).toLocaleString("es-CL", { dateStyle: "short", timeStyle: "short" })
    : null;
  infoCreacion.textContent = fecha
    ? `Creada por ${p.creado_por} el ${fecha}.`
    : `Creada por ${p.creado_por}.`;
  infoCreacion.hidden = false;
}

function modoNueva() {
  versionEditor++;
  limpiarAsistenteIA();
  activaId = null;
  estadoVacio.style.display = "none";
  formEl.style.display = "";
  tituloForm.textContent = "Nueva plantilla";
  inpNombre.value = "";
  avisoCanalInsertado = null;
  inpMensaje.value = "";
  inpEncabezadoTexto.value = "";
  inpPieTexto.value = "";
  checkEncabezadoMultimedia.checked = false;
  grupoEncabezadoTexto.hidden = false;
  grupoEncabezadoMedia.hidden = true;
  establecerBotones(null);
  inpEjemploNombre.value = "David";
  inpEjemploApellido.value = "Araya";
  inpEjemploNombrePaciente.value = "David Araya";
  inpEjemploNombreDoc.value = "Dra. Elena Soto";
  establecerEncabezado(null);
  if (inpArea) inpArea.value = "";
  if (inpCentroPlantilla) inpCentroPlantilla.value = "";
  actualizarAppIdMetaClinica();
  pintarCuentaPlantillaEditor();
  if (hayTemplateMeta) {
    inpTemplateLang.value = "es";
    inpTemplateCategoria.value = "MARKETING";
  }
  actualizarInfoCreacion(null);
  if (bloqueEstadoMeta) bloqueEstadoMeta.hidden = true;
  actualizarBotonesSegunEstado(null);
  inpNombre.classList.remove("invalido");
  inpMensaje.classList.remove("invalido");
  if (hayTemplateMeta) { inpTemplate.classList.remove("invalido"); inpTemplateCategoria.classList.remove("invalido"); }
  actualizarBloqueoCampos();
  refrescarAvisoSinArea();
  refrescarEditor();
  marcarSnapshot();
  renderLista(buscadorEl.value);
  inpNombre.focus();
}

function modoVacia() {
  versionEditor++;
  limpiarAsistenteIA();
  activaId = null;
  tplSelId = null;
  snapshot = null;
  clearTimeout(previewTimer);
  previewSolicitud++;
  erroresPreview = [];
  puedeEnviarPrueba = false;
  validandoPreview = false;
  formEl.style.display = "none";
  checkEncabezadoMultimedia.checked = false;
  grupoEncabezadoTexto.hidden = false;
  grupoEncabezadoMedia.hidden = true;
  establecerEncabezado(null);
  estadoVacio.style.display = "flex";
  tituloForm.textContent = "Plantillas";
  if (tabMsg === "respuestas") renderRespuestasPlantilla();
  actualizarBotonesSegunEstado(null);
  renderLista(buscadorEl.value);
}

function limpiarAsistenteIA() {
  if (solicitudIA) solicitudIA.abort();
  solicitudIA = null;
  btnGenerarIA.disabled = false;
  inpInstruccionIA.value = "";
  borradorIA.textContent = "";
  estadoIA.textContent = "";
  resultadoIA.hidden = true;
  cerrarPanelIA(true);
}

function cerrarPanelIA(inmediato = false, devolverFoco = false) {
  clearTimeout(cierrePanelIATimer);
  cierrePanelIATimer = null;
  if (devolverFoco && panelIA.contains(document.activeElement)) btnAbrirIA.focus();
  panelIA.classList.remove("tpl-ia--visible");
  panelIA.inert = true;
  panelIA.setAttribute("aria-hidden", "true");
  btnAbrirIA.setAttribute("aria-expanded", "false");
  if (inmediato || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    panelIA.hidden = true;
  } else {
    cierrePanelIATimer = setTimeout(() => { panelIA.hidden = true; cierrePanelIATimer = null; }, 200);
  }
}

function ajustarPanelIA() {
  const campo = panelIA.parentElement.getBoundingClientRect();
  const boton = btnAbrirIA.getBoundingClientRect();
  const espacioAbajo = Math.max(0, window.innerHeight - boton.bottom - 20);
  const espacioArriba = Math.max(0, boton.top - 20);
  const arriba = espacioAbajo < Math.min(panelIA.scrollHeight, 300) && espacioArriba > espacioAbajo;
  panelIA.style.top = arriba ? "auto" : `${boton.bottom - campo.top + 8}px`;
  panelIA.style.bottom = arriba ? `${campo.bottom - boton.top + 8}px` : "auto";
  panelIA.style.maxHeight = `${Math.max(120, Math.min(700, arriba ? espacioArriba : espacioAbajo))}px`;
}

function abrirPanelIA() {
  clearTimeout(cierrePanelIATimer);
  cierrePanelIATimer = null;
  panelIA.hidden = false;
  panelIA.inert = false;
  panelIA.setAttribute("aria-hidden", "false");
  ajustarPanelIA();
  // Fuerza el estado inicial antes de animar la entrada del panel flotante.
  void panelIA.offsetWidth;
  panelIA.classList.add("tpl-ia--visible");
  btnAbrirIA.setAttribute("aria-expanded", "true");
  inpInstruccionIA.focus();
}

window.addEventListener("resize", () => {
  if (btnAbrirIA.getAttribute("aria-expanded") === "true") ajustarPanelIA();
});

btnAbrirIA.addEventListener("click", () => {
  if (btnAbrirIA.getAttribute("aria-expanded") === "true") cerrarPanelIA(false, true);
  else abrirPanelIA();
});

document.addEventListener("click", (evento) => {
  if (btnAbrirIA.getAttribute("aria-expanded") !== "true") return;
  if (!panelIA.contains(evento.target) && !btnAbrirIA.contains(evento.target)) cerrarPanelIA();
});
document.addEventListener("keydown", (evento) => {
  if (evento.key === "Escape" && btnAbrirIA.getAttribute("aria-expanded") === "true") {
    cerrarPanelIA(false, true);
  }
});

btnGenerarIA.addEventListener("click", async () => {
  const instruccion = inpInstruccionIA.value.trim();
  if (!instruccion) {
    estadoIA.textContent = "Escribe una instrucción general.";
    inpInstruccionIA.focus();
    return;
  }
  if (solicitudIA) solicitudIA.abort();
  const control = new AbortController();
  solicitudIA = control;
  const version = versionEditor;
  btnGenerarIA.disabled = true;
  estadoIA.textContent = "Generando borrador…";
  resultadoIA.hidden = true;
  try {
    const res = await fetch("api/plantillas/generar-con-ia", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ instruccion }),
      signal: control.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "No se pudo generar el borrador.");
    if (control.signal.aborted || version !== versionEditor) return;
    borradorIA.textContent = data.borrador || "";
    resultadoIA.hidden = false;
    estadoIA.textContent = "Borrador listo para revisar.";
    ajustarPanelIA();
    panelIA.scrollTop = panelIA.scrollHeight;
  } catch (err) {
    if (err.name !== "AbortError" && version === versionEditor) {
      estadoIA.textContent = err.message || "Groq no está disponible. Inténtalo más tarde.";
    }
  } finally {
    if (solicitudIA === control) {
      solicitudIA = null;
      btnGenerarIA.disabled = false;
    }
  }
});

btnAceptarIA.addEventListener("click", () => {
  const borrador = borradorIA.textContent.trim();
  if (inpMensaje.disabled) return;
  const elegido = window.snwElegirBorradorIA(borrador);
  if (elegido === null) return;
  inpMensaje.value = elegido;
  inpMensaje.dispatchEvent(new Event("input", { bubbles: true }));
  resultadoIA.hidden = true;
  estadoIA.textContent = "Borrador copiado. Revísalo y edítalo antes de guardar.";
  inpMensaje.focus();
});

btnDescartarIA.addEventListener("click", () => {
  borradorIA.textContent = "";
  resultadoIA.hidden = true;
  estadoIA.textContent = "Borrador descartado.";
});

function intentarAbrir(id) {
  if (id === activaId) return true;
  if (hayCambios() && !confirm("Tienes cambios sin guardar. ¿Deseas descartarlos?")) {
    return false;
  }
  abrir(id);
  return true;
}

function intentarNueva() {
  if (hayCambios() && !confirm("Tienes cambios sin guardar. ¿Deseas descartarlos?")) {
    return;
  }
  modoNueva();
}

function confirmarDescarteEditor() {
  return !hayCambios() || confirm("¿Descartar los cambios?");
}

function cancelarEdicion() {
  if (!confirmarDescarteEditor()) return false;
  // La selección es compartida por las tres pestañas: limpiar todas las vistas.
  resetearCardEnvio();
  return true;
}

formEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (subiendoEncabezado) return toast("Espera a que termine la carga del encabezado.", "error");
  if (!soloCambioArea() && encabezadoMediaActivo() && appIdMetaConfigurada === false) {
    return toast("Configura el App ID de Meta antes de guardar esta plantilla.", "error");
  }
  if (!PUEDE_EDITAR_PLANTILLAS) return;
  // El enfriamiento de Meta bloquea cambios de contenido, incluso mediante
  // Ctrl+S/Enter. Un cambio exclusivo de área se guarda localmente.
  if (activaId) {
    const activa = plantillas.find((x) => x.id === activaId);
    if ((!esPlantillaEditable(activa) || editadaRecientemente(activa)) && !soloCambioArea()) return;
    if (!puedeEditarEsta(activa)) return toast("Solo puedes editar las plantillas que tú creaste.", "error");
  }

  const nombre = inpNombre.value.trim();
  const texto = inpMensaje.value.trim();
  const whatsapp_template = valTemplate().trim();
  const whatsapp_template_lang = valTemplateLang() || "es";
  const whatsapp_template_categoria = valTemplateCategoria().trim();
  const centroPlantilla = inpCentroPlantilla?.value || null;

  inpNombre.classList.toggle("invalido", !nombre);
  inpMensaje.classList.toggle("invalido", !texto);
  // whatsapp_template se genera desde el nombre; solo puede quedar vacío si el
  // nombre no tiene ninguna letra ni número.
  if (hayTemplateMeta) {
    inpNombre.classList.toggle("invalido", !nombre || !/^[a-z0-9_]+$/.test(whatsapp_template));
  }

  if (!nombre) return toast("Falta el nombre.", "error");
  if (!texto) return toast("El mensaje está vacío.", "error");
  if (!activaId && !centroPlantilla) return toast("Selecciona la clínica de Meta para esta plantilla.", "error");
  if (inpMensaje.value.length > MAX_MENSAJE) {
    inpMensaje.classList.add("invalido");
    return toast(
      `El mensaje tiene ${inpMensaje.value.length} caracteres y el máximo es ${MAX_MENSAJE}. Acórtalo para poder guardar.`,
      "error"
    );
  }
  if (hayTemplateMeta && !whatsapp_template_categoria) {
    inpTemplateCategoria.classList.add("invalido");
    return toast("Selecciona Marketing o Utilidad para guardar la plantilla.", "error");
  }
  if (hayTemplateMeta && !/^[a-z0-9_]+$/.test(whatsapp_template)) {
    return toast("El nombre de la plantilla debe tener al menos una letra o número (se usa para el template de Meta).", "error");
  }

  const duplicada = plantillas.some(
    (p) =>
      p.nombre.toLowerCase() === nombre.toLowerCase() &&
      p.id !== activaId
  );
  if (duplicada) {
    inpNombre.classList.add("invalido");
    return toast("Ya existe una plantilla con ese nombre.", "error");
  }

  const claveNueva = slug(nombre);
  const choqueClave = plantillas.find(
    (p) => p.clave === claveNueva && p.id !== activaId
  );
  if (choqueClave) {
    inpNombre.classList.add("invalido");
    return toast(
      `Ese nombre genera la clave "${claveNueva}", que ya usa "${choqueClave.nombre}". Elige otro nombre.`,
      "error"
    );
  }

  if (!soloCambioArea()) {
    const vistaPrevia = await consultarPreview(++previewSolicitud);
    if (!vistaPrevia || vistaPrevia.errores?.length) {
      const errorTitulo = vistaPrevia?.errores?.find((error) => error.startsWith("El título del mensaje"));
      return toast(errorTitulo || vistaPrevia?.errores?.[0] || "No se pudo validar la plantilla. Inténtalo de nuevo.", "error");
    }
  }

  setGuardando(true);

  try {
    const area_id = inpArea && inpArea.value ? Number(inpArea.value) : null;
    if ((window.snwRol || "") === "usuario" && area_id == null) {
      return toast("Debes asociar la plantilla a una de tus áreas asignadas.", "error");
    }
    let fila;
    if (activaId) {
      fila = await actualizarPlantilla(activaId, nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezadoMediaActivo(), encabezadoTextoActivo(), inpPieTexto.value.trim(), ejemplosPreview(), centroPlantilla, botonesDelEditor());
      const i = plantillas.findIndex((x) => x.id === activaId);
      if (i >= 0) plantillas[i] = fila;
    } else {
      fila = await crearPlantilla(nombre, texto, whatsapp_template_lang, whatsapp_template_categoria, area_id, encabezadoMediaActivo(), encabezadoTextoActivo(), inpPieTexto.value.trim(), ejemplosPreview(), centroPlantilla, botonesDelEditor());
      plantillas.push(fila);
    }
    poblarFiltroClinica();
    setGuardando(false);

    // Mensaje según el estado del template en Meta
    const accion = activaId ? "actualizada" : "creada";
    const tplStatus = fila.whatsapp_template_status;
    const tplError = fila.whatsapp_template_error;
    if (tplError) {
      toast(`Plantilla ${accion}, pero el template en Meta falló: ${tplError}`, "error");
    } else if (tplStatus) {
      toast(`Plantilla ${accion}. Template en Meta: ${tplStatus}.`, "ok");
    } else {
      toast(`Plantilla ${accion}.`, "ok");
    }

    abrir(fila.id);
  } catch (err) {
    console.error("[app.js:991]", err);
    setGuardando(false);
    toast(err.message === "Ya existe una plantilla con esa clave"
      ? "Ya existe una plantilla similar."
      : `Error al guardar: ${err.message}`, "error");
  }
});

btnEliminar.addEventListener("click", () => {
  const p = plantillas.find((x) => x.id === activaId);
  if (!p) return;
  $("#modalNombre").textContent = p.nombre;
  modalEl.hidden = false;
});

$("#btnReintentarMeta")?.addEventListener("click", async () => {
  const id = activaId;
  const p = plantillas.find((item) => item.id === id);
  if (!p || !esRegistroMetaFallido(p)) return;
  const boton = $("#btnReintentarMeta");
  boton.disabled = true;
  try {
    const res = await fetch(`${API_URL}/${id}/reintentar-meta`, {
      method: "POST", headers: authHeaders(),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    const indice = plantillas.findIndex((item) => item.id === id);
    if (indice >= 0) plantillas[indice] = data;
    renderLista(buscadorEl.value);
    abrir(id);
    toast("Meta recibió la plantilla. Ahora espera su revisión.", "ok");
  } catch (err) {
    const actual = plantillas.find((item) => item.id === id);
    if (actual) actual.whatsapp_template_error = err.message;
    renderLista(buscadorEl.value);
    renderEstadoMeta(actual);
    toast(`No se pudo registrar en Meta: ${err.message}`, "error");
  } finally {
    boton.disabled = false;
  }
});

$("#btnModalCancelar").addEventListener("click", () => (modalEl.hidden = true));

$("#btnModalConfirmar").addEventListener("click", async () => {
  const btnConfirmar = $("#btnModalConfirmar");
  setConsultandoEstado(true, btnConfirmar, "Eliminando plantilla...");
  try {
    const data = await eliminarPlantilla(activaId);
    plantillas = plantillas.filter((x) => x.id !== activaId);
    poblarFiltroClinica();
    modalEl.hidden = true;
    if (data && data.meta_advertencia) {
      toast(`Plantilla eliminada, pero en Meta: ${data.meta_advertencia}`, "error");
    } else if (data && data.meta_borrado) {
      toast("Plantilla eliminada (también en Meta).", "ok");
    } else {
      toast("Plantilla eliminada.", "ok");
    }
    modoVacia();
  } catch (err) {
    console.error("[app.js:1023]", err);
    modalEl.hidden = true;
    toast(`Error al eliminar: ${err.message}`, "error");
  } finally {
    setConsultandoEstado(false, btnConfirmar);
  }
});

$("#btnCancelar").addEventListener("click", cancelarEdicion);

async function aprobarPlantillaActiva() {
  if (!activaId || revisionEnCurso) return;
  revisionEnCurso = true;
  bloquearBotonesRevision(true);
  try {
    const res = await fetch(`${API_URL}/${activaId}/aprobar`, {
      method: "POST", headers: authHeaders(),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Error ${res.status}`);
    const i = plantillas.findIndex((x) => x.id === activaId);
    if (i >= 0) plantillas[i] = data;
    toast("Plantilla aprobada: ahora va a Meta para su revisión.", "ok");
    abrir(activaId);
  } catch (err) {
    console.error("[app.js aprobarPlantillaActiva()]", err);
    toast(`No se pudo aprobar: ${err.message}`, "error");
  } finally {
    revisionEnCurso = false;
    bloquearBotonesRevision(false);
  }
}

async function rechazarPlantillaActiva(motivo) {
  if (!activaId || revisionEnCurso) return;
  revisionEnCurso = true;
  bloquearBotonesRevision(true);
  try {
    const res = await fetch(`${API_URL}/${activaId}/rechazar`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ motivo }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Error ${res.status}`);
    const i = plantillas.findIndex((x) => x.id === activaId);
    if (i >= 0) plantillas[i] = data;
    toast("Plantilla rechazada: no irá a Meta.", "ok");
    abrir(activaId);
  } catch (err) {
    console.error("[app.js rechazarPlantillaActiva()]", err);
    toast(`No se pudo rechazar: ${err.message}`, "error");
  } finally {
    revisionEnCurso = false;
    bloquearBotonesRevision(false);
  }
}

// Mientras aprobar/rechazar está en curso se bloquean ambos botones (y sus
// confirmaciones en los modales) para que no se disparen las dos acciones
// a la vez ni se pulse dos veces la misma.
let revisionEnCurso = false;
function bloquearBotonesRevision(bloquear) {
  for (const id of ["btnAprobar", "btnRechazar", "btnConfirmarAprobar", "btnConfirmarRechazar"]) {
    const b = document.getElementById(id);
    if (b) b.disabled = bloquear;
  }
}

const _btnAprobar = $("#btnAprobar");
const _modalAprobar = $("#modalAprobar");
if (_btnAprobar) _btnAprobar.addEventListener("click", () => {
  if (!activaId) return;
  const p = plantillas.find((x) => x.id === activaId);
  $("#aprobarNombre").textContent = p?.nombre ?? "";
  _modalAprobar.hidden = false;
});
const _btnRechazar = $("#btnRechazar");
const _modalRechazar = $("#modalRechazar");
if (_btnRechazar) _btnRechazar.addEventListener("click", () => {
  if (!activaId) return;
  const p = plantillas.find((x) => x.id === activaId);
  $("#rechazarNombre").textContent = p?.nombre ?? "";
  $("#rechazoMotivo").value = "";
  _modalRechazar.hidden = false;
  $("#rechazoMotivo").focus();
});
$("#btnCancelarAprobar").addEventListener("click", () => (_modalAprobar.hidden = true));
_modalAprobar.addEventListener("click", (e) => { if (e.target === _modalAprobar) _modalAprobar.hidden = true; });
$("#btnCancelarRechazar").addEventListener("click", () => (_modalRechazar.hidden = true));
_modalRechazar.addEventListener("click", (e) => { if (e.target === _modalRechazar) _modalRechazar.hidden = true; });
$("#btnConfirmarAprobar").addEventListener("click", () => {
  _modalAprobar.hidden = true;
  aprobarPlantillaActiva();
});
$("#btnConfirmarRechazar").addEventListener("click", () => {
  const motivo = $("#rechazoMotivo").value.trim();
  _modalRechazar.hidden = true;
  rechazarPlantillaActiva(motivo);
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    const token = chip.dataset.wc;
    const pos = inpMensaje.selectionStart ?? inpMensaje.value.length;
    const antes = inpMensaje.value.slice(0, pos);
    const despues = inpMensaje.value.slice(inpMensaje.selectionEnd ?? pos);
    inpMensaje.value = antes + token + despues;
    const nuevaPos = pos + token.length;
    inpMensaje.focus();
    inpMensaje.setSelectionRange(nuevaPos, nuevaPos);
    refrescarEditor();
  });
});

$("#formatoMensaje")?.addEventListener("click", (evento) => {
  const boton = evento.target.closest("button[data-formato]");
  if (!boton || inpMensaje.disabled || inpMensaje.readOnly) return;
  const cambio = editarFormatoWhatsApp(inpMensaje.value, inpMensaje.selectionStart,
    inpMensaje.selectionEnd, boton.dataset.formato);
  if (!cambio) return;
  inpMensaje.setRangeText(cambio.reemplazo, cambio.inicio, cambio.fin);
  inpMensaje.focus();
  inpMensaje.setSelectionRange(cambio.inicio + cambio.desde, cambio.inicio + cambio.hasta);
  inpMensaje.dispatchEvent(new Event("input", { bubbles: true }));
});

inpNombre.addEventListener("input", () => {
  inpNombre.classList.remove("invalido");
  // El nombre del template de Meta refleja el nombre de la plantilla en vivo.
  sincronizarTemplateConNombre();
  if (hayTemplateMeta) inpTemplate.classList.remove("invalido");
  actualizarEstadoBotonGuardar();
});
inpMensaje.addEventListener("input", refrescarEditor);
if (hayTemplateMeta) {
  inpTemplateLang.addEventListener("change", actualizarEstadoBotonGuardar);
  inpTemplateCategoria.addEventListener("change", () => {
    const actuales = JSON.stringify(botonesDelEditor());
    const baja = [BOTONES_INICIALES[2]];
    // No descartar botones personalizados ni mensajes de CRM al cambiar de categoría.
    if (valTemplateCategoria() === "UTILITY" && actuales === JSON.stringify(BOTONES_INICIALES)
        && !/\{(?:nombre_paciente|nombre_doc)\}/.test(inpMensaje.value)) {
      establecerBotones(baja);
    } else if (valTemplateCategoria() === "MARKETING" && actuales === JSON.stringify(baja)) {
      establecerBotones(BOTONES_INICIALES);
    }
    refrescarEditor();
  });
}

buscadorEl.addEventListener("input", () => renderLista(buscadorEl.value));
$("#btnNueva")?.addEventListener("click", intentarNueva);
$("#btnNuevaEmpty")?.addEventListener("click", intentarNueva);

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (formEl.style.display !== "none") formEl.requestSubmit();
  }
  if (e.key === "Escape" && modalEl.hidden && formEl.style.display !== "none") {
    cancelarEdicion();
  }
});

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

// Bloquea/desbloquea toda la interfaz (botones, inputs, selects, textareas).
function bloquearInterfaz(bloquear) {
  document.querySelectorAll("button, input, select, textarea").forEach((el) => {
    el.disabled = bloquear;
  });
  // Al desbloquear, el nombre y los campos de Meta de una plantilla ya
  // guardada deben seguir bloqueados (no los reactivamos con el resto).
  if (!bloquear) actualizarBloqueoCampos();
}

// Bloquea toda la interfaz durante el guardado y muestra el estado
// en el botón Guardar (con spinner).
function setGuardando(guardando) {
  bloquearInterfaz(guardando);
  if (btnGuardar) {
    btnGuardar.innerHTML = guardando
      ? '<span class="spinner"></span> Guardando...'
      : "Guardar";
  }
}

// Bloquea toda la interfaz mientras se consulta el estado de un template en
// Meta (individual o "Actualizar estados"), igual que al guardar.
function setConsultandoEstado(consultando, boton, textoConsultando) {
  bloquearInterfaz(consultando);
  if (!boton) return;
  if (consultando) {
    boton.dataset.textoOriginal = boton.dataset.textoOriginal ?? boton.textContent;
    boton.innerHTML = `<span class="spinner"></span> ${textoConsultando}`;
  } else {
    boton.textContent = boton.dataset.textoOriginal ?? boton.textContent;
  }
}

let ambienteConf = localStorage.getItem("snw_ambiente_admin") || localStorage.getItem("snw_ambiente") || "desarrollo";
let entornoGlobal = null;
// Motor de envío global (api_oficial | simulado), leído de /api/configuracion.
// Se muestra en la tarjeta de envío manual para distinguirlo explícitamente.
let motorEnvio = null;
const etiquetaMotor = () =>
  motorEnvio === "api_oficial" ? "API oficial" : motorEnvio === "simulado" ? "Simulado" : null;
// Muestra el motor activo junto al resumen de costos del envío manual.
function pintarMotorEnvio() {
  const el = $("#confMotor");
  if (!el) return;
  const etiqueta = etiquetaMotor();
  if (!etiqueta) { el.hidden = true; return; }
  el.innerHTML = `<i class="fa-solid fa-gauge-high"></i> Motor de envío: <strong>${etiqueta}</strong>` +
    (motorEnvio === "simulado" ? " (los mensajes no salen a WhatsApp real)" : "");
  el.hidden = false;
}
let timerPollingConf = null;
let progresoMsConf = 5000;
let envioEnCursoConf = false;
let jobIdActualConf = null;
let totalActualConf = 0;
let hechosActualConf = 0;
let jobPausadoConf = false;
let pausaPendienteConf = false;
let pausadoAntesDeCancelarConf = false;

function actualizarBotonPausaConf() {
  const boton = $("#btnPausarConf");
  boton.hidden = !envioEnCursoConf || !jobIdActualConf || !window.snwPuede?.("envios_cancelar");
  boton.disabled = pausaPendienteConf || !$("#modalCancelarConf").hidden;
  boton.textContent = jobPausadoConf ? "Reanudar" : "Pausar";
}

let confPlantillaId = null; // plantilla de la card de envío (puede diferir del editor)
let maxManualConf = 0;
let disponiblesBaseManualConf = 0;
let disponiblesMetaManualConf = null;
let tarifaCostoManualConf = null;
let consultaManualConf = 0;

// Solo se bloquean los controles de envío de la card: el resto (tabs, lista,
// programar, otras bases) sigue usable para lanzar otro envío en paralelo.
const CONTROLES_ENVIO_CONF = ["btnLanzarConf", "selBaseConf", "checkBasesClinicaConf", "checkOtrasPlantillasConf", "selCentroConf", "selLimiteModoConf", "limiteRangeConf", "limiteNumConf"];
function setBloqueoEnvioConf(bloquear) {
  envioEnCursoConf = bloquear;
  actualizarBotonPausaConf();
  CONTROLES_ENVIO_CONF.forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.disabled = bloquear;
  });
  // Limpiar sigue disponible; cancelar un envío activo requiere permiso propio.
  ["btnCancelarConf", "btnCerrarConf"].forEach((id) => {
    const b = document.getElementById(id);
    if (b) b.disabled = id === "btnCancelarConf" && bloquear && !window.snwPuede?.("envios_cancelar");
  });
  if (!bloquear) actualizarBloqueoCampos();
  actualizarPasosManual();
}

// Sincronizar con el entorno global de la configuración: si cambió a produccion/desarrollo, actualizar la selección
fetch("api/configuracion", { headers: authHeaders(), cache: "no-store" })
  .then((r) => (r.ok ? r.json() : null))
  .then((cfg) => {
    if (cfg?.progreso_segundos) progresoMsConf = cfg.progreso_segundos * 1000;
    if (cfg && cfg.app_id_meta_por_clinica) {
      appIdsMetaPorClinica = cfg.app_id_meta_por_clinica;
      actualizarAppIdMetaClinica();
    }
    if (cfg && cfg.entorno) {
      entornoGlobal = cfg.entorno;
    }
    if (cfg && cfg.metodo_envio) {
      motorEnvio = cfg.metodo_envio;
      pintarMotorEnvio();
    }
    if (cfg && cfg.entorno && cfg.entorno !== ambienteConf) {
      ambienteConf = cfg.entorno;
      localStorage.setItem("snw_ambiente_admin", ambienteConf);
      localStorage.setItem("snw_ambiente", ambienteConf);
      actualizarBadgeMensajeria();
    }
    actualizarSelectoresBasesReservo();
  })
  .catch(() => {});

async function actualizarBadgeMensajeria() {
  try {
    const r = await fetch(`api/configuracion?ambiente=${ambienteConf}`, { headers: authHeaders(), cache: "no-store" });
    if (!r.ok) return;
    const cfg = await r.json();
    if (typeof cfg.plantillas_badge_aprobada_minutos === "number") {
      MINUTOS_APROBADA_RECIENTE = cfg.plantillas_badge_aprobada_minutos;
    }
  } catch {}
}

// Si nunca se eligió base de datos, adoptar el entorno global del servidor
if (!localStorage.getItem("snw_ambiente_admin") && !localStorage.getItem("snw_ambiente")) {
  fetch("api/configuracion", { headers: authHeaders(), cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((cfg) => {
      if (cfg && cfg.entorno) {
        entornoGlobal = cfg.entorno;
      }
      if (cfg && cfg.entorno && cfg.entorno !== ambienteConf) {
        ambienteConf = cfg.entorno;
        localStorage.setItem("snw_ambiente_admin", ambienteConf);
        localStorage.setItem("snw_ambiente", ambienteConf);
        actualizarBadgeMensajeria();
      }
      actualizarSelectoresBasesReservo();
    })
    .catch(() => {});
}
actualizarBadgeMensajeria();

// Desarrollo bloquea producción y áreas para todos los roles; el permiso de
// envío directo solo elimina la confirmación en producción cuando esa está activa.
function usuarioRestringidoADesarrollo() {
  return entornoGlobal === "desarrollo";
}

// Aplica la restricción de base de datos en la card de envío.
function aplicarRestriccionAmbiente() {
  // Las opciones se reconstruyen al abrir el modal (construirOpcionesBaseConf
  // ya omite producción si hay restricción); acá solo se corrige la variable
  // si había quedado en un valor no permitido.
  const restringido = usuarioRestringidoADesarrollo();

  if (restringido && ambienteConf === "produccion") {
    ambienteConf = "desarrollo";
    localStorage.setItem("snw_ambiente", ambienteConf);
    localStorage.setItem("snw_ambiente_admin", ambienteConf);
    actualizarBadgeMensajeria();
  }
}

function abrirModalConf(id = tplSelId) {
  const p = plantillas.find((x) => x.id === id);
  if (!p) return;
  tplSelId = id;
  confPlantillaId = id;
  $("#checkOtrasPlantillasConf").checked = false;
  maxManualConf = 0;
  disponiblesBaseManualConf = 0;
  disponiblesMetaManualConf = null;
  tarifaCostoManualConf = null;
  $("#selLimiteModoConf").value = "";
  $("#limiteNumConf").value = "";
  $("#confNombre").textContent = p?.nombre ?? "";
  fijarEmisorDePlantilla("#selCentroConf", p);

  aplicarRestriccionAmbiente();
  // Si la plantilla es de un área, el select ofrece solo esa base;
  // en todos los casos el usuario debe elegirla explícitamente.
  construirOpcionesBaseConf(p?.area_id ?? null);
  refrescarAvisoDevConf();
  refrescarAvisoAdminConf();
  actualizarResumenConf();

  $("#confProgreso").hidden = true;
  $("#listaRechazadosConf").innerHTML = "";
  $("#listaRechazadosConf").hidden = true;
  $("#btnCerrarConf").disabled = false;
  $("#btnLanzarConf").disabled = true;
  $("#btnLanzarConf").hidden = false;
  $("#envioSinPlantilla").hidden = true;
  $("#envioContenido").hidden = false;
  actualizarPasosManual();

  cambiarTabMsg("envios");
  renderLista(buscadorEl.value);
}

// La card de envío es persistente (no un modal): "cerrar" la devuelve a su
// estado inicial sin selección.
function resetearCardEnvio() {
  clearInterval(timerPollingConf);
  consultaManualConf += 1;
  confPlantillaId = null;
  maxManualConf = 0;
  disponiblesBaseManualConf = 0;
  disponiblesMetaManualConf = null;
  tarifaCostoManualConf = null;
  $("#selLimiteModoConf").value = "";
  fijarEmisorDePlantilla("#selCentroConf", null);
  $("#limiteNumConf").value = "";
  modoVacia();
  guardarSelTpl();
  actualizarProgPlantilla();
  $("#confProgreso").hidden = true;
  $("#listaRechazadosConf").innerHTML = "";
  $("#listaRechazadosConf").hidden = true;
  $("#btnCerrarConf").disabled = false;
  $("#btnLanzarConf").disabled = true;
  $("#btnLanzarConf").hidden = false;
  const sinP = $("#envioSinPlantilla");
  const conP = $("#envioContenido");
  if (sinP) sinP.hidden = false;
  if (conP) conP.hidden = true;
  actualizarPasosManual();
}

$("#btnEnviarActual").addEventListener("click", () => {
  if (!activaId) return toast("Guarda la plantilla antes de enviarla.", "error");
  if (hayCambios()) {
    return toast("Hay cambios sin guardar. Presiona Guardar primero (Ctrl+S).", "error");
  }
  abrirModalConf(activaId);
});

const selBaseConfEl = $("#selBaseConf");
if (selBaseConfEl) selBaseConfEl.addEventListener("change", () => {
  const v = selBaseConfEl.value;
  if (idListaReservo(v) != null) {
    // Las listas Reservo siempre son producción y no modifican la base global
    // elegida por el usuario para el resto de Mensajería.
  } else if (v.startsWith("esp:")) {
    localStorage.setItem("snw_modo_conf", "area");
    localStorage.setItem("snw_esp_mensajeria", v.slice(4));
  } else {
    ambienteConf = v;
    localStorage.setItem("snw_ambiente", ambienteConf);
    localStorage.setItem("snw_ambiente_admin", ambienteConf);
    localStorage.setItem("snw_modo_conf", "base");
    actualizarBadgeMensajeria();
  }
  refrescarAvisoDevConf();
  refrescarAvisoAdminConf();
  actualizarResumenConf();
});

$("#checkBasesClinicaConf")?.addEventListener("change", () => {
  const anterior = selBaseConfEl?.value || "";
  const plantilla = plantillas.find((p) => p.id === confPlantillaId);
  construirOpcionesBaseConf(plantilla?.area_id ?? null);
  if ((selBaseConfEl?.value || "") !== anterior) actualizarResumenConf();
  actualizarPasosManual();
});

function refrescarAvisoDevConf() {
  const box = $("#confAvisoDev");
  const entornoDesarrollo = entornoGlobal === "desarrollo";
  box.hidden = !entornoDesarrollo;
  if (!entornoDesarrollo) return;
  if (!window.snwEsPrivilegiado) {
    box.textContent = "El sistema está en Desarrollo: esta base y sus envíos son exclusivos de administradores y desarrolladores.";
    return;
  }
  fetch("api/configuracion?ambiente=desarrollo", { headers: authHeaders() })
    .then((r) => (r.ok ? r.json() : {}))
    .then((cfg) => {
      const nums = (cfg.numeros_autorizados ?? []).join(", ") || "ninguno";
      box.textContent =
        `El sistema está en Desarrollo: los envíos masivos solo se permiten desde pacientes_dev y a números de prueba (${nums}).`;
    })
    .catch(() => {});
}

// Aviso rojo: en producción esta cuenta envía directo, sin confirmación de supervisor.
function refrescarAvisoAdminConf() {
  const box = $("#confAvisoAdmin");
  if (!window.snwPuede?.("envio_manual")) {
    box.hidden = false;
    box.textContent = "No tienes permiso para crear envíos manuales.";
    return;
  }
  const puedeProd = window.snwPuede && window.snwPuede("envio_manual_directo");
  const modoEsp = modoAreaConf();
  const destinoProd = baseSeleccionadaConf() === "produccion" || modoEsp ||
    idListaReservo(baseSeleccionadaConf()) != null;
  const esAdminProduccion = puedeProd && destinoProd;
  const requiereConf = !puedeProd && destinoProd;
  box.hidden = !(esAdminProduccion || requiereConf);
  if (esAdminProduccion) {
    box.textContent =
      "Este envío saldrá directamente, sin confirmación del supervisor.";
  } else if (requiereConf) {
    box.textContent = modoEsp
      ? "Este envío pedirá confirmación por correo al supervisor."
      : "Este envío pedirá confirmación por correo al supervisor.";
  }
}

// El paso 3 permite elegir un porcentaje del máximo disponible o una cantidad
// exacta. En ambos casos se envía al servidor la cantidad final de pacientes.
function erroresExcesoCupo(cantidad, disponiblesBase, disponiblesMeta) {
  const errores = [];
  if (cantidad > disponiblesBase) errores.push("No puede excederse la cantidad de pacientes disponibles");
  if (disponiblesMeta != null && cantidad > disponiblesMeta) {
    errores.push("No debe excederse el límite diario de Meta");
  }
  return errores;
}

function limiteEnvioConf() {
  const modo = $("#selLimiteModoConf")?.value || "";
  const numEl = $("#limiteNumConf");
  if (!modo || !numEl || numEl.value.trim() === "") return null;
  const n = Number(numEl.value);
  return Number.isInteger(n) && n >= 1 && n <= maxManualConf ? n : null;
}

function actualizarPasosManual() {
  const plantilla = plantillas.find((p) => p.id === confPlantillaId);
  const base = $("#selBaseConf")?.value || "";
  const modo = $("#selLimiteModoConf")?.value || "";
  const listo1 = !!plantilla;
  const listo2 = listo1 && !!base;
  const listoCentro = !!(listo2 && centroElegido("#selCentroConf"));
  const puedeElegirLimite = listoCentro && maxManualConf > 0;
  const listo3 = puedeElegirLimite && limiteEnvioConf() != null;
  for (const [id, listo] of [["pasoManual1", listo1], ["pasoManual2", listo2], ["pasoManualCentro", listoCentro], ["filaLimiteConf", listo3]]) {
    const paso = document.getElementById(id);
    if (paso) paso.classList.toggle("prog-paso--listo", listo);
  }
  const selBase = $("#selBaseConf");
  if (selBase) selBase.disabled = !listo1 || envioEnCursoConf;
  if ($("#checkBasesClinicaConf")) $("#checkBasesClinicaConf").disabled = !listo1 || envioEnCursoConf;
  $("#selCentroConf").disabled = true;
  $("#selLimiteModoConf").disabled = !puedeElegirLimite || envioEnCursoConf;
  $("#limiteRangeConf").disabled = !puedeElegirLimite || modo !== "porcentaje" || envioEnCursoConf;
  $("#limiteNumConf").disabled = !puedeElegirLimite || modo !== "cantidad" || envioEnCursoConf;
  $("#btnLanzarConf").disabled = !listo3 || envioEnCursoConf || !window.snwPuede?.("envio_manual");
}

function actualizarCostoManual() {
  pintarCostoEstimado(
    "filaCostoConf", "confCosto", "confCostoDetalle", tarifaCostoManualConf,
    $("#selLimiteModoConf").value, limiteEnvioConf()
  );
}

function pintarCostoEstimado(filaId, montoId, detalleId, tarifa, modo, cantidad) {
  const fila = document.getElementById(filaId);
  const rate = Number(tarifa?.rate);
  if (!tarifa || !["porcentaje", "cantidad"].includes(modo) ||
      tarifa.rate == null || !Number.isFinite(rate) || rate < 0) {
    fila.hidden = true;
    return;
  }
  fila.hidden = false;
  if (cantidad == null) {
    document.getElementById(montoId).textContent = "—";
    document.getElementById(detalleId).textContent = "Indica una cantidad válida para estimar el costo.";
    return;
  }
  // Igual que el servidor: redondear hacia arriba el costo total.
  document.getElementById(montoId).textContent = fmtMoneda(Math.ceil(rate * cantidad), tarifa.moneda);
  document.getElementById(detalleId).textContent =
    `${new Intl.NumberFormat("es-CL").format(cantidad)} mensajes × ` +
    `${fmtMoneda(rate, tarifa.moneda)} por mensaje · categoría ${tarifa.categoria}`;
}

function actualizarCantidadManual() {
  const modo = $("#selLimiteModoConf").value;
  const num = $("#limiteNumConf");
  const range = $("#limiteRangeConf");
  $("#porcentajeConfWrap").hidden = modo !== "porcentaje";
  $("#labelLimiteConf").textContent = modo === "porcentaje" ? "Cantidad que se enviará" : "Cantidad de pacientes";
  num.readOnly = modo === "porcentaje";
  if (modo === "porcentaje") {
    const porcentaje = Number(range.value);
    num.value = maxManualConf > 0 ? String(Math.max(1, Math.floor(maxManualConf * porcentaje / 100))) : "";
    $("#limitePorcentajeConf").textContent = `${porcentaje} % (${num.value || 0} pacientes)`;
  } else if (modo !== "cantidad") {
    num.value = "";
  }
  const bruto = num.value.trim();
  const cantidad = Number(bruto);
  const errores = modo === "cantidad" && bruto !== ""
    ? (!Number.isInteger(cantidad) || cantidad < 1
      ? ["Ingresa una cantidad válida de pacientes"]
      : erroresExcesoCupo(cantidad, disponiblesBaseManualConf, disponiblesMetaManualConf))
    : [];
  const error = $("#limiteErrorConf");
  error.hidden = errores.length === 0;
  error.textContent = errores.join("\n");
  num.classList.toggle("invalido", errores.length > 0);
  num.setAttribute("aria-invalid", errores.length > 0 ? "true" : "false");
  actualizarCostoManual();
  actualizarPasosManual();
}

// El máximo es el menor entre los elegibles de la base (en Desarrollo incluye
// todos los estados) y el cupo restante de Meta cuando corresponda.
function configurarLimiteConf(pendientes, lim) {
  const nota = $("#limiteNotaConf");
  const disponibles = (lim && lim.disponibles != null) ? lim.disponibles : pendientes;
  disponiblesBaseManualConf = pendientes;
  disponiblesMetaManualConf = lim && lim.disponibles != null ? Number(lim.disponibles) : null;
  maxManualConf = Math.max(0, Math.min(pendientes, disponibles));
  $("#limiteMaxConf").textContent = new Intl.NumberFormat("es-CL").format(maxManualConf);
  $("#limiteNumConf").max = String(Math.max(1, maxManualConf));
  $("#selLimiteModoConf").value = "";
  $("#limiteNumConf").value = "";
  $("#limiteRangeConf").value = "50";
  $("#limitePorcentajeConf").textContent = "50 %";

  if (nota) {
    if (lim && lim.tier) {
      nota.hidden = false;
      const numero = new Intl.NumberFormat("es-CL");
      nota.innerHTML = `<strong>Límite diario de Meta:</strong> ${numero.format(lim.tier)} ` +
        `(${numero.format(Math.max(0, lim.disponibles))} disponibles)`;
      const porcentaje = Math.max(0, Number(lim.disponibles) || 0) / Number(lim.tier) * 100;
      nota.classList.remove("prog-limite-nota--ok", "prog-limite-nota--warn", "prog-limite-nota--danger");
      nota.classList.add(porcentaje > 50 ? "prog-limite-nota--ok" : porcentaje >= 20 ? "prog-limite-nota--warn" : "prog-limite-nota--danger");
    } else {
      nota.hidden = true;
    }
  }
  actualizarCantidadManual();
}

$("#selLimiteModoConf").addEventListener("change", actualizarCantidadManual);
$("#limiteRangeConf").addEventListener("input", actualizarCantidadManual);
$("#limiteNumConf").addEventListener("input", actualizarCantidadManual);

function fmtMoneda(monto, moneda) {
  const entero = Number.isInteger(monto);
  const s = monto.toLocaleString("de-DE", {
    minimumFractionDigits: entero ? 0 : 2,
    maximumFractionDigits: entero ? 0 : 2,
  });
  return `${s} ${moneda}`;
}

// Aviso del límite diario de WhatsApp cuando aplica al envío manual.
function mostrarAvisoLimiteConf(lim) {
  const box = $("#confAvisoLimite");
  if (!box) return;
  if (!lim || lim.disponibles > 0) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.textContent =
    `Límite diario de WhatsApp alcanzado: en las últimas 24 h ya se contactó a ` +
    `${lim.usados_24h} usuarios únicos (límite ${lim.tier}).`;
}

function tratamientosEnvio(selector, base) {
  const panel = $(selector);
  if (!panel) return [];
  if (panel.dataset.base !== base) {
    panel.dataset.base = base;
    panel.hidden = true;
    panel.open = false;
    panel.querySelector("div").replaceChildren();
  }
  return [...panel.querySelectorAll("input:checked")].map((campo) => campo.value);
}

function mostrarTratamientosEnvio(selector, base, nombres, actualizar) {
  const panel = $(selector);
  if (!panel) return;
  const seleccionados = new Set(tratamientosEnvio(selector, base));
  nombres = [...new Set([...nombres, ...seleccionados])];
  panel.hidden = !nombres.length;
  const actuales = [...panel.querySelectorAll("input")];
  if (actuales.length === nombres.length && actuales.every((campo, indice) => campo.value === nombres[indice])) {
    return;
  }
  const opciones = nombres.map((nombre) => {
    const fila = document.createElement("div");
    const etiqueta = document.createElement("label");
    const campo = document.createElement("input");
    campo.type = "checkbox";
    campo.value = nombre;
    campo.checked = seleccionados.has(nombre);
    campo.addEventListener("change", () => {
      if (tratamientosEnvio(selector, base).length > 50) {
        campo.checked = false;
        return;
      }
      actualizar();
    });
    etiqueta.append(campo, document.createTextNode(` ${nombre}`));
    fila.append(etiqueta);
    return fila;
  });
  panel.querySelector("div").replaceChildren(...opciones);
}

function incluirOtrasPlantillasConf() {
  return ambienteEnvioConf() === "produccion" && $("#checkOtrasPlantillasConf").checked;
}

$("#checkOtrasPlantillasConf").addEventListener("change", actualizarResumenConf);

// Compartir únicamente solicitudes idénticas que todavía están en curso.
const consultasDisponibles = new Map();
function consultarDisponibilidad(cuerpo) {
  const body = JSON.stringify(cuerpo);
  if (!consultasDisponibles.has(body)) {
    const consulta = fetch("api/notificaciones/destinatarios", {
      method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body,
    }).then(res => {
      if (res.status === 401) { window.snwSesionExpirada(); return null; }
      if (!res.ok) throw new Error("No se pudieron contar los pacientes.");
      return res.json();
    }).finally(() => consultasDisponibles.delete(body));
    consultasDisponibles.set(body, consulta);
  }
  return consultasDisponibles.get(body);
}

async function actualizarResumenConf() {
  const dd = $("#confDestinatarios");
  const filaCosto = $("#filaCostoConf");
  const consulta = ++consultaManualConf;
  const base = baseSeleccionadaConf();
  const otras = $("#checkOtrasPlantillasConf");
  $("#opcionOtrasPlantillasConf").hidden = !confPlantillaId || ambienteEnvioConf() !== "produccion";
  if (otras.dataset.base !== base) otras.checked = false;
  otras.dataset.base = base;
  const tratamientos = tratamientosEnvio("#tratamientosConf", base);
  dd.textContent = "Contando pacientes...";
  filaCosto.hidden = true;
  maxManualConf = 0;
  disponiblesBaseManualConf = 0;
  disponiblesMetaManualConf = null;
  tarifaCostoManualConf = null;
  $("#limiteNotaConf").hidden = true;
  $("#selLimiteModoConf").value = "";
  $("#limiteNumConf").value = "";
  actualizarCantidadManual();
  if (!baseSeleccionadaConf()) {
    dd.hidden = true;
    configurarLimiteConf(0);
    mostrarAvisoLimiteConf(null);
    return;
  }
  dd.hidden = false;

  try {
    const espId = areaEnvioId();
    const cuerpoEnvio = { plantilla_id: confPlantillaId, ambiente: ambienteEnvioConf(), tratamientos };
    cuerpoEnvio.incluir_otras_plantillas = incluirOtrasPlantillasConf();
    cuerpoEnvio.centro = $("#selCentroConf")?.value || null;
    if (espId != null) cuerpoEnvio.area_id = espId;
    const listaReservoId = idListaReservo(baseSeleccionadaConf());
    if (listaReservoId != null) {
      cuerpoEnvio.reservo_lista_id = listaReservoId;
    }
    if (tratamientos.length) {
      await new Promise(resolve => setTimeout(resolve, 150));
      if (consulta !== consultaManualConf) return;
    }
    const data = await consultarDisponibilidad(cuerpoEnvio);
    if (!data || consulta !== consultaManualConf) return;
    mostrarTratamientosEnvio("#tratamientosConf", base, data.tratamientos || [], actualizarResumenConf);
    const lim = data.limite_mensajeria || null;
    const esProd = baseSeleccionadaConf() === "produccion" || espId != null || listaReservoId != null;
    const limAplicable = esProd ? lim : null;
    const libres = Number(data.libres) || 0;
    dd.textContent = textoDisponiblesBase(libres, Number(data.reservados) || 0);
    configurarLimiteConf(libres, limAplicable);
    mostrarAvisoLimiteConf(limAplicable);

    tarifaCostoManualConf = data.costo || null;
    actualizarCostoManual();
  } catch {
    if (consulta !== consultaManualConf) return;
    console.error("[app.js actualizarResumenConf()]");
    dd.textContent = "No se pudieron contar.";
    configurarLimiteConf(0);
    mostrarAvisoLimiteConf(null);
  }
}

$("#btnPausarConf").addEventListener("click", async () => {
  if (!jobIdActualConf || pausaPendienteConf) return;
  const jobId = jobIdActualConf;
  const pausar = !jobPausadoConf;
  pausaPendienteConf = true;
  actualizarBotonPausaConf();
  try {
    const estado = await cambiarPausaJobConf(jobId, pausar);
    if (jobIdActualConf === jobId) {
      jobPausadoConf = estado === "pausado";
      $("#progresoTextoConf").textContent = jobPausadoConf ? "Envío pausado." : "Enviando mensajes...";
      toast(jobPausadoConf ? "Envío pausado." : "Envío reanudado.", "ok");
    }
  } catch (err) {
    toast(err.message || "No se pudo cambiar el estado del envío.", "error");
  } finally {
    pausaPendienteConf = false;
    actualizarBotonPausaConf();
  }
});

$("#btnCancelarConf").addEventListener("click", async () => {
  const enProgreso = envioEnCursoConf && jobIdActualConf;
  if (enProgreso) {
    clearInterval(timerPollingConf);
    pausadoAntesDeCancelarConf = jobPausadoConf;
    if (!jobPausadoConf) {
      try {
        await cambiarPausaJobConf(jobIdActualConf, true);
        jobPausadoConf = true;
      } catch (err) {
        toast(err.message || "No se pudo pausar el envío.", "error");
        seguirProgresoConf(jobIdActualConf, totalActualConf);
        return;
      }
    }
    const restantes = Math.max(0, totalActualConf - hechosActualConf);
    $("#mensajeCancelarConf").textContent =
      `¿Seguro que quieres cancelar el envío de ${restantes} mensaje(s) restante(s)?`;
    $("#btnNoCancelarConf").disabled = false;
    $("#btnNoCancelarConf").textContent = pausadoAntesDeCancelarConf ? "No, mantener pausado" : "No, continuar";
    $("#btnConfirmarCancelarConf").disabled = false;
    $("#modalCancelarConf").hidden = false;
    actualizarBotonPausaConf();
    return;
  }
  // Sin envío en curso: se comporta como limpiar la card.
  cancelarEdicion();
});
$("#btnNoCancelarConf").addEventListener("click", async () => {
  $("#modalCancelarConf").hidden = true;
  if (jobIdActualConf) {
    if (!pausadoAntesDeCancelarConf) {
      try {
        await cambiarPausaJobConf(jobIdActualConf, false);
        jobPausadoConf = false;
      } catch (err) {
        toast(err.message || "No se pudo reanudar el envío.", "error");
      }
    }
    actualizarBotonPausaConf();
    seguirProgresoConf(jobIdActualConf, totalActualConf);
  }
});
$("#btnConfirmarCancelarConf").addEventListener("click", async () => {
  if (!confirmarDescarteEditor()) return;
  const accion = await (async () => {
    try {
      const res = await fetch(`api/notificaciones/jobs/${jobIdActualConf}/cancelar`, {
        method: "POST",
        headers: authHeaders(),
      });
      if (res.status === 401) { window.snwSesionExpirada(); return false; }
      return res.ok;
    } catch {
      console.error("[app.js:1592]");
      return false;
    }
  })();
  $("#modalCancelarConf").hidden = true;
  if (accion) {
    finalizarConf("Envío cancelado por el usuario.", true);
    setBloqueoEnvioConf(false);
    jobIdActualConf = null;
    totalActualConf = 0;
    hechosActualConf = 0;
    resetearCardEnvio();
  } else {
    toast("No se pudo cancelar el envío.", "error");
    if (jobIdActualConf) {
      if (!pausadoAntesDeCancelarConf) {
        try {
          await cambiarPausaJobConf(jobIdActualConf, false);
          jobPausadoConf = false;
        } catch (err) {
          toast(err.message || "El envío quedó pausado. Puedes reanudarlo.", "error");
        }
      }
      actualizarBotonPausaConf();
      seguirProgresoConf(jobIdActualConf, totalActualConf);
    }
  }
});
$("#btnCerrarConf").addEventListener("click", () => {
  if (!confirmarDescarteEditor()) return;
  clearInterval(timerPollingConf);
  // Si había un envío en curso, el trabajo sigue en el servidor (se ve en Historial).
  if (envioEnCursoConf) setBloqueoEnvioConf(false);
  jobIdActualConf = null;
  jobPausadoConf = false;
  actualizarBotonPausaConf();
  resetearCardEnvio();
});
$("#btnCerrarRechazoConf").addEventListener("click", () => ($("#modalRechazadoConf").hidden = true));
const modalRechazadoConfEl = $("#modalRechazadoConf");
modalRechazadoConfEl.addEventListener("click", (e) => {
  if (e.target === modalRechazadoConfEl) modalRechazadoConfEl.hidden = true;
});

$("#btnLanzarConf").addEventListener("click", () => {
  if (!window.snwPuede?.("envio_manual")) return;
  const nombre = $("#confNombre").textContent || "plantilla";
  const dest = limiteEnvioConf();
  if (dest == null) return;
  const centro = centroElegido("#selCentroConf");
  if (!centro) { toast("Selecciona un centro emisor configurado.", "error"); return; }
  const baseEl = $("#selBaseConf");
  const base = baseEl && baseEl.selectedOptions.length
    ? baseEl.selectedOptions[0].textContent : "";
  $("#mensajeIniciarConf").textContent =
    `¿Iniciar el envío de "${nombre}" para hasta ${dest} paciente(s)${base ? ` de ${base}` : ""} desde ${centro.nombre} (${centro.phoneNumber})?`;
  if (incluirOtrasPlantillasConf()) {
    $("#mensajeIniciarConf").textContent += " Se incluirán también pacientes en estado «Enviado» que recibieron otras plantillas de esta clínica.";
  }
  $("#modalIniciarConf").hidden = false;
});
$("#btnNoIniciarConf").addEventListener("click", () => {
  $("#modalIniciarConf").hidden = true;
});
$("#modalIniciarConf").addEventListener("click", (e) => {
  if (e.target.id === "modalIniciarConf") $("#modalIniciarConf").hidden = true;
});
$("#btnConfirmarIniciarConf").addEventListener("click", async () => {
  if (!window.snwPuede?.("envio_manual")) return;
  const limiteSeleccionado = limiteEnvioConf();
  if (limiteSeleccionado == null) {
    $("#modalIniciarConf").hidden = true;
    toast("Elige cuántos pacientes quieres incluir en el envío.", "error");
    return;
  }
  $("#modalIniciarConf").hidden = true;
  // Se puede lanzar otro envío aunque se siga uno en la card (el anterior
  // sigue en el servidor y se ve en Historial); la base ocupada la rechaza el backend.
  $("#btnLanzarConf").hidden = true;
  setBloqueoEnvioConf(true);
  const espera = document.getElementById("modalEspera");
  const mensajeEspera = document.getElementById("mensajeEsperaConf");
  const requiereSupervisorPrevisto = ambienteEnvioConf() === "produccion" &&
    !(window.snwPuede && window.snwPuede("envio_manual_directo"));
  if (requiereSupervisorPrevisto && espera) {
    if (mensajeEspera) mensajeEspera.textContent = "Enviando la solicitud al supervisor...";
    espera.hidden = false;
  }

  try {
    if (!confPlantillaId) throw new Error("Elige una plantilla primero.");
    const centro = centroElegido("#selCentroConf");
    if (!centro) throw new Error("Selecciona un centro emisor configurado.");
    const cuerpo = { plantilla_id: confPlantillaId, ambiente: ambienteEnvioConf(), centro: centro.codigo };
    const espIdLanzar = areaEnvioId();
    if (espIdLanzar != null) cuerpo.area_id = espIdLanzar;
    const listaReservoLanzar = idListaReservo(baseSeleccionadaConf());
    if (listaReservoLanzar != null) {
      cuerpo.lista_reservo_id = listaReservoLanzar;
    }
    cuerpo.incluir_otras_plantillas = incluirOtrasPlantillasConf();
    cuerpo.tratamientos = tratamientosEnvio("#tratamientosConf", baseSeleccionadaConf());
    cuerpo.limite = limiteSeleccionado;
    const res = await fetch("api/notificaciones/enviar", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(cuerpo),
    });
    if (res.status === 401) {
      if (espera) espera.hidden = true;
      window.snwSesionExpirada();
      setBloqueoEnvioConf(false);
      return;
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail ?? `Error ${res.status}`);

    pintarRechazadosConf(data.rechazados ?? []);

    if (data.aviso_limite_mensajeria) {
      toast(data.aviso_limite_mensajeria, "error");
    }

    if (data.requiere_confirmacion) {
      if (mensajeEspera) mensajeEspera.textContent = data.correo_enviado === false
        ? "El envío quedó pendiente, pero no se pudo enviar el correo de confirmación."
        : "Se envió un correo al supervisor para confirmar el envío.";
      espera.hidden = false;
      const beforeUnload = (e) => { e.preventDefault(); e.returnValue = ""; return ""; };
      window.addEventListener("beforeunload", beforeUnload);
      let consultando = false;
      const poll = setInterval(async () => {
        if (consultando || document.hidden) return;
        consultando = true;
        try {
          const r2 = await fetch(`api/notificaciones/solicitud/${data.solicitud_id}`, { headers: authHeaders(), cache: "no-store", signal: AbortSignal.timeout(15000) });
          if (window._pollEsperaMsg !== poll) return;
          if (!r2.ok) return;
          const s = await r2.json();
          if (s.estado === "confirmado" && s.job_id) {
            clearInterval(poll);
            window.removeEventListener("beforeunload", beforeUnload);
            espera.hidden = true;
            toast("Envío confirmado por supervisor", "ok");
            await new Promise((res) => setTimeout(res, 1500));
            cambiarTabMsg("envios");
            $("#confProgreso").hidden = false;
            jobIdActualConf = s.job_id;
            totalActualConf = s.total;
            seguirProgresoConf(s.job_id, s.total);
          } else if (s.estado === "rechazado") {
            clearInterval(poll);
            window.removeEventListener("beforeunload", beforeUnload);
            espera.hidden = true;
            const comentario = s.comentario?.trim()
              ? s.comentario
              : "(El supervisor no dejó comentario.)";
            $("#comentarioRechazoConf").textContent = comentario;
            $("#modalRechazadoConf").hidden = false;
            setBloqueoEnvioConf(false);
          }
        } catch {} finally { consultando = false; }
      }, progresoMsConf);
      window._pollEsperaMsg = poll;
      window._beforeUnloadEsperaMsg = beforeUnload;
      return;
    }

    if (espera) espera.hidden = true;
    if (!data.iniciado) {
      setBloqueoEnvioConf(false);
      finalizarConf(`Ningún destinatario válido en la base ${data.ambiente}.`, true);
      return;
    }

    $("#confProgreso").hidden = false;
    jobIdActualConf = data.job_id;
    totalActualConf = data.total;
    seguirProgresoConf(data.job_id, data.total);
  } catch (err) {
    console.error("[app.js:1708]", err);
    if (espera) espera.hidden = true;
    toast(`Error al iniciar el envío: ${err.message}`, "error");
    setBloqueoEnvioConf(false);
    $("#btnLanzarConf").hidden = false;
  }
});

function pintarRechazadosConf(rechazados) {
  const ul = $("#listaRechazadosConf");
  ul.innerHTML = "";
  const base = baseSeleccionadaConf();
  const esDev = base === "desarrollo" && !modoAreaConf();
  if (esDev) {
    ul.hidden = true;
    return;
  }
  // El filtro de números autorizados solo corresponde a la base desarrollo.
  // No arrastrar un rechazo de una selección anterior a producción/áreas.
  const visibles = rechazados.filter((r) =>
    !/número no autorizado en base desarrollo/i.test(String(r.motivo || "")));
  for (const r of visibles) {
    const li = document.createElement("li");
    li.textContent = `${r.nombre} (${r.telefono || "sin teléfono"}): ${r.motivo}`;
    ul.appendChild(li);
  }
  ul.hidden = visibles.length === 0;
}

async function cambiarPausaJobConf(jobId, pausar) {
  const accion = pausar ? "pausa" : "reanudar";
  const res = await fetch(`api/notificaciones/jobs/${encodeURIComponent(jobId)}/${accion}`, {
    method: "POST", headers: authHeaders(),
  });
  if (res.status === 401) { window.snwSesionExpirada(); throw new Error("Sesión expirada."); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok) throw new Error(data.detail || "No se pudo cambiar el estado del envío.");
  return data.estado;
}

function seguirProgresoConf(jobId, total) {
  actualizarBotonPausaConf();
  clearInterval(timerPollingConf);
  let ocupado = false;
  let reintentarDesde = 0;
  let errores = 0;
  const timer = timerPollingConf = setInterval(async () => {
    if (ocupado || document.hidden || Date.now() < reintentarDesde) return;
    ocupado = true;
    try {
      const res = await fetch(`api/notificaciones/jobs/${jobId}`, {
        headers: authHeaders(),
        cache: "no-store", signal: AbortSignal.timeout(15000),
      });
      if (timer !== timerPollingConf || jobIdActualConf !== jobId) return;
      if (res.status === 404 || res.status === 403) {
        clearInterval(timer);
        finalizarConf("No se pudo consultar el envío. Revisa el historial antes de repetirlo.", true);
        return;
      }
      if (res.status === 401) { window.snwSesionExpirada(); return; }
      if (!res.ok) throw new Error();
      const job = await res.json();
      if (timer !== timerPollingConf || jobIdActualConf !== jobId) return;
      errores = 0;
      if (!pausaPendienteConf && $("#modalCancelarConf").hidden) {
        jobPausadoConf = !!job.pausado || job.estado === "pausado";
        actualizarBotonPausaConf();
      }

      const hechos = job.enviados + job.fallidos;
      hechosActualConf = hechos;
      $("#barraFillConf").style.width = `${total ? Math.round((hechos / total) * 100) : 100}%`;
      $("#progresoNumerosConf").textContent = `${hechos} / ${total}`;
      const rendimiento = job.velocidad_mps > 0
        ? ` · ${job.velocidad_mps} mensajes/s` +
          (job.eta_segundos != null ? ` · ~${Math.ceil(job.eta_segundos / 60)} min restantes` : "")
        : "";
      $("#progresoTextoConf").textContent =
        job.estado === "completado"
          ? "Envío finalizado."
          : jobPausadoConf ? `Envío pausado (${hechos}/${total}).` : `Enviando mensajes... (${hechos}/${total})${rendimiento}`;

      if (job.estado === "completado" || job.estado === "error" || job.estado === "cancelado") {
        clearInterval(timerPollingConf);
        const msg = job.estado === "error"
          ? `Error del canal: ${job.detalle}`
          : job.estado === "cancelado"
            ? "Envío cancelado por el usuario."
            : `Envío completado: ${job.enviados} enviado(s), ${job.fallidos} fallido(s).`;
        finalizarConf(msg, job.estado !== "completado");
        setBloqueoEnvioConf(false);
        jobIdActualConf = null;
        jobPausadoConf = false;
        actualizarBotonPausaConf();
        totalActualConf = 0;
        hechosActualConf = 0;
        cargar();
      }
    } catch {
      if (timer !== timerPollingConf || jobIdActualConf !== jobId) return;
      reintentarDesde = Date.now() + Math.min(30000, progresoMsConf * 2 ** ++errores);
      $("#progresoTextoConf").textContent = "Reconectando para consultar el avance del envío…";
    } finally {
      ocupado = false;
    }
  }, progresoMsConf);
}

function finalizarConf(mensaje, esError) {
  $("#progresoTextoConf").textContent = mensaje;
  // Terminó el envío: ya no hay nada que iniciar ni que cancelar.
  $("#btnCerrarConf").disabled = false;
  $("#btnLanzarConf").hidden = true;
  setBloqueoEnvioConf(false);
  jobPausadoConf = false;
  actualizarBotonPausaConf();
  toast(mensaje, esError ? "error" : "ok");
}

// Tras consultar/actualizar/sincronizar el estado en Meta, la plantilla que se
// está viendo puede haber pasado de pendiente a aprobada (o viceversa): hay
// que refrescar también los botones y el bloqueo de campos, no solo el badge.
function refrescarVistaPlantillaActiva(p) {
  renderEstadoMeta(p);
  actualizarBotonesSegunEstado(p);
  actualizarBloqueoCampos();
  actualizarPreview();
}

if (btnRevisarTodos) {
  btnRevisarTodos.addEventListener("click", async () => {
    const inicioCarga = iniciarCargaPlantillas("Actualizando plantillas…");
    setConsultandoEstado(true, btnRevisarTodos, "Actualizando...");
    try {
      const res = await fetch(`${API_URL}/estado-meta/actualizar`, {
        method: "POST",
        headers: authHeaders(),
      });
      if (res.status === 401) { window.snwSesionExpirada(); return; }
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail ?? `Error ${res.status}`);
      // Las plantillas de call center se gestionan desde el Historial.
      plantillas = data.filter((p) => !p.especial && esPlantillaValida(p));
      poblarFiltroClinica();
      renderLista(buscadorEl.value);
      if (activaId) {
        const actual = plantillas.find((x) => x.id === activaId);
        if (actual) refrescarVistaPlantillaActiva(actual);
      }
      toast("Estados actualizados.", "ok");
    } catch (err) {
      console.error("[app.js refrescarVistaPlantillaActiva()]", err);
      toast(`No se pudieron actualizar los estados: ${err.message}`, "error");
    } finally {
      await terminarCargaPlantillas(inicioCarga);
      setConsultandoEstado(false, btnRevisarTodos);
      window.snwCooldownBoton(btnRevisarTodos);
    }
  });
}

// Meta es la fuente de verdad para los templates (esta cuenta no puede
// crearlos/editarlos por API): trae el estado real de los que ya se conocen
// e importa como plantilla nueva los que existan en Meta y falten aquí.
if (btnSincronizarMeta) {
  const modalSync = $("#modalSincronizar");
  const selCentroSync = $("#selCentroSync");
  const areasSync = $("#areasSincronizar");
  const confirmarSync = $("#confirmarSincronizar");
  let sincronizando = false;
  let eliminadasSync = [];
  let puedeEliminarSync = false;
  selCentroSync.addEventListener("change", () => {
    areasSync.replaceChildren();
    confirmarSync.disabled = true;
    if (selCentroSync.value) btnSincronizarMeta.click();
  });
  btnSincronizarMeta.addEventListener("click", async () => {
    if (sincronizando) return;
    modalSync.hidden = false;
    confirmarSync.disabled = true;
    if (!selCentroSync.value) {
      selCentroSync.focus();
      return;
    }
    sincronizando = true;
    const centroSync = selCentroSync.value;
    selCentroSync.disabled = true;
    const inicioCarga = iniciarCargaPlantillas("Consultando plantillas…");
    setConsultandoEstado(true, btnSincronizarMeta, "Consultando...");
    try {
      const res = await fetch(`${API_URL}/sincronizar-meta?centro=${encodeURIComponent(centroSync)}`, { headers: authHeaders(), cache: "no-store" });
      if (res.status === 401) { window.snwSesionExpirada(); return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail ?? `Error ${res.status}`);
      eliminadasSync = data.eliminadas || [];
      puedeEliminarSync = !!data.puede_eliminar;
      const esUsuario = (window.snwRol || "") === "usuario";
      const opciones = '<option value="">— Seleccione área —</option>' +
        (esUsuario ? "" : '<option value="global">Global (todas las bases)</option>') +
        misAreas.map((area) => `<option value="${area.id}">${escaparHtml(area.nombre_visible)}</option>`).join("");
      areasSync.replaceChildren();
      data.nuevas.forEach((plantilla, indice) => {
        const campo = document.createElement("div");
        campo.className = "field";
        const etiqueta = document.createElement("label");
        etiqueta.htmlFor = `areaSync${indice}`;
        etiqueta.textContent = `${plantilla.nombre} (${plantilla.idioma})`;
        const selector = document.createElement("select");
        selector.id = etiqueta.htmlFor;
        selector.dataset.metaId = plantilla.id;
        selector.innerHTML = opciones;
        campo.append(etiqueta, selector);
        areasSync.append(campo);
      });
      if (!data.nuevas.length) {
        const aviso = document.createElement("p");
        aviso.className = "field__hint";
        aviso.textContent = "No hay plantillas nuevas. Se actualizarán los estados y el contenido de las existentes.";
        areasSync.append(aviso);
      }
      if (eliminadasSync.length) {
        const aviso = document.createElement("div");
        aviso.className = "tpl-sync-eliminadas";
        const titulo = document.createElement("strong");
        titulo.textContent = `${eliminadasSync.length} plantilla(s) ya no aparecen en Meta y se quitarán del listado local:`;
        const lista = document.createElement("ul");
        eliminadasSync.forEach((p) => {
          const item = document.createElement("li");
          item.textContent = p.nombre;
          lista.append(item);
        });
        aviso.append(titulo, lista);
        if (!puedeEliminarSync) {
          const permiso = document.createElement("p");
          permiso.textContent = "Solo un administrador o desarrollador puede confirmar esta limpieza.";
          aviso.append(permiso);
        }
        areasSync.append(aviso);
      }
      confirmarSync.disabled = data.nuevas.length > 0;
      modalSync.hidden = false;
      (areasSync.querySelector("select") || confirmarSync).focus();
    } catch (err) {
      console.error("[app.js preparar sincronización]", err);
      toast(`No se pudo consultar Meta: ${err.message}`, "error");
    } finally {
      await terminarCargaPlantillas(inicioCarga);
      sincronizando = false;
      selCentroSync.disabled = false;
      setConsultandoEstado(false, btnSincronizarMeta);
    }
  });
  areasSync.addEventListener("change", () => {
    confirmarSync.disabled = [...areasSync.querySelectorAll("select")].some((selector) => !selector.value);
  });
  $("#cancelarSincronizar").addEventListener("click", () => { modalSync.hidden = true; });
  modalSync.addEventListener("keydown", (event) => {
    if (event.key === "Escape") modalSync.hidden = true;
  });
  confirmarSync.addEventListener("click", async () => {
    const selectores = [...areasSync.querySelectorAll("select")];
    if (sincronizando || selectores.some((selector) => !selector.value)) return;
    sincronizando = true;
    const asignaciones = Object.fromEntries(selectores.map((selector) => [
      selector.dataset.metaId, selector.value === "global" ? null : Number(selector.value),
    ]));
    modalSync.hidden = true;
    const inicioCarga = iniciarCargaPlantillas("Sincronizando plantillas…");
    setConsultandoEstado(true, btnSincronizarMeta, "Sincronizando...");
    try {
      const res = await fetch(`${API_URL}/sincronizar-meta`, {
        method: "POST",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ centro: selCentroSync.value, asignaciones,
          eliminadas: puedeEliminarSync ? eliminadasSync.map((p) => p.id) : [] }),
      });
      if (res.status === 401) { window.snwSesionExpirada(); return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail ?? `Error ${res.status}`);
      // Las plantillas de call center se gestionan desde el Historial.
      plantillas = data.plantillas.filter((p) => !p.especial && esPlantillaValida(p));
      poblarFiltroClinica();
      if ((activaId && !plantillas.some((p) => p.id === activaId)) ||
          (tplSelId && !plantillas.some((p) => p.id === tplSelId))) resetearCardEnvio();
      renderLista(buscadorEl.value);
      if (activaId) {
        const actual = plantillas.find((x) => x.id === activaId);
        if (actual) refrescarVistaPlantillaActiva(actual);
      }
      toast(
        `Sincronizado con Meta: ${data.creadas} nueva(s), ${data.actualizadas} actualizada(s), ${data.eliminadas} eliminada(s)` +
          ` de ${data.total_meta} template(s) en Meta.`,
        "ok"
      );
    } catch (err) {
      console.error("[app.js refrescarVistaPlantillaActiva()]", err);
      toast(`No se pudo sincronizar con Meta: ${err.message}`, "error");
    } finally {
      await terminarCargaPlantillas(inicioCarga);
      sincronizando = false;
      setConsultandoEstado(false, btnSincronizarMeta);
      window.snwCooldownBoton(btnSincronizarMeta);
    }
  });
}

/* ---------- Tabs de Mensajería ---------- */
let tabMsg = localStorage.getItem("snw_tab_msg") || "plantillas";
if (["plantillas", "envios", "programados", "respuestas"].indexOf(tabMsg) === -1) tabMsg = "plantillas";
// Deep-link desde la sidebar: ?tab= tiene prioridad sobre lo recordado.
const tabUrl = new URLSearchParams(location.search).get("tab");
if (tabUrl && ["plantillas", "envios", "programados", "respuestas"].indexOf(tabUrl) !== -1) {
  tabMsg = tabUrl;
  try { localStorage.setItem("snw_tab_msg", tabMsg); } catch { /* sin almacenamiento */ }
}
let tplSelId = null; // plantilla seleccionada (persiste entre tabs y recargas)

function guardarSelTpl() {
  try {
    if (tplSelId) localStorage.setItem("snw_tpl_sel", String(tplSelId));
    else localStorage.removeItem("snw_tpl_sel");
  } catch { /* sin almacenamiento */ }
}

function posicionarIndicadorTabsMsg() {
  const barraTabs = document.querySelector(".app-topbar .msg-tabs");
  const tabActiva = barraTabs?.querySelector(".msg-tab.activo");
  if (!barraTabs || !tabActiva) return;
  const rectBarra = barraTabs.getBoundingClientRect();
  const rectTab = tabActiva.getBoundingClientRect();
  barraTabs.style.setProperty("--msg-indicador-x", `${rectTab.left - rectBarra.left - barraTabs.clientLeft}px`);
  barraTabs.style.setProperty("--msg-indicador-ancho", `${rectTab.width}px`);
}

function pintarTabsMsg() {
  const avisoProg = $("#progConfirmacionAviso");
  if (avisoProg) avisoProg.textContent = !window.snwPuede?.("envio_programado")
    ? "No tienes permiso para crear envíos programados."
    : window.snwPuede?.("envio_programado_directo")
      ? "El envío se ejecutará en la fecha indicada, sin aprobación previa."
      : "El envío quedará pendiente de confirmación del supervisor antes de ejecutarse.";
  document.querySelectorAll("[data-msgtab]").forEach((b) =>
    b.classList.toggle("activo", b.dataset.msgtab === tabMsg));
  posicionarIndicadorTabsMsg();
  const enPlantillas = tabMsg === "plantillas";
  $("#accionesPlantillas").hidden = !enPlantillas;
  $("#avisoSincronizarMeta").hidden = !enPlantillas;
  // La lista queda fija siempre en el mismo lugar; solo se alterna el panel
  // derecho (editor / envío / columna de programados).
  const pE = $("#panelEditor");
  const pV = $("#panelEnvio");
  const pG = $("#progColumna");
  if (pE) pE.hidden = !enPlantillas;
  if (pV) pV.hidden = tabMsg !== "envios";
  if (pG) pG.hidden = tabMsg !== "programados";
  const pR = $("#panelRespuestasPlantilla");
  if (pR) pR.hidden = tabMsg !== "respuestas";
  if (tabMsg === "respuestas") renderRespuestasPlantilla();
}

function renderRespuestasPlantilla() {
  const contenedor = $("#contenidoRespuestasPlantilla");
  if (!contenedor) return;
  contenedor.replaceChildren();
  const plantilla = plantillas.find((p) => p.id === tplSelId);
  if (!plantilla) {
    const vacio = document.createElement("p");
    vacio.className = "field__hint";
    vacio.textContent = "Selecciona una plantilla de la lista. Puedes filtrarla por clínica.";
    contenedor.append(vacio);
    return;
  }
  const titulo = document.createElement("h3");
  titulo.textContent = plantilla.nombre;
  const cuenta = document.createElement("p");
  cuenta.className = "field__hint";
  cuenta.textContent = descripcionCuentaPlantilla(plantilla.centro_codigo);
  contenedor.append(titulo, cuenta);
  const botones = plantilla.botones || (esPlantillaProtegida(plantilla) ? [] : BOTONES_INICIALES);
  if (!botones.length) {
    const vacio = document.createElement("p"); vacio.textContent = "Esta plantilla no tiene botones configurados.";
    contenedor.append(vacio); return;
  }
  for (const boton of botones) {
    const bloque = document.createElement("article"); bloque.className = "respuesta-plantilla-boton";
    const nombre = document.createElement("strong"); nombre.textContent = boton.texto || "Botón";
    const detalle = document.createElement("p"); detalle.className = "field__hint";
    const tipo = boton.accion === "interes" || boton.tipo === "crm" ? "interes"
      : boton.accion === "reagendar" ? "reagendar" : "";
    detalle.textContent = tipo === "interes" ? "Al responder, recibirá el botón de call center."
      : tipo === "reagendar" ? "Al responder, recibirá el botón de call center para reagendar."
      : boton.accion === "baja" ? "Se usa la respuesta de baja configurada para la clínica."
      : boton.accion === "desinteres" ? "Registra que al paciente no le interesa."
      : boton.tipo === "url" ? "Abre un enlace configurado en Meta."
      : "Este botón no tiene un mensaje preparado para call center.";
    bloque.append(nombre, detalle);
    if (tipo) {
      const etiqueta = document.createElement("label"); etiqueta.textContent = "Mensaje preparado para call center";
      const area = document.createElement("textarea"); area.rows = 3; area.maxLength = 500;
      area.value = tipo === "interes" ? (boton.crm_mensaje || "") : (plantilla.mensaje_preparado_reagendar || "");
      let anterior = area.value;
      area.placeholder = "Vacío: usar el mensaje configurado para la clínica";
      const ayuda = document.createElement("p"); ayuda.className = "field__hint";
      ayuda.textContent = tipo === "reagendar" ? "Incluye {paciente_nombre}, {doctor_nombre} y {clinica_nombre}. Vacío: usa el texto de la clínica."
        : "Vacío: usa el texto de la clínica. Este mensaje no modifica la plantilla de Meta.";
      const guardar = document.createElement("button"); guardar.type = "button"; guardar.className = "btn btn--primary";
      guardar.textContent = "Guardar mensaje"; guardar.disabled = true;
      const estado = document.createElement("p"); estado.className = "field__hint"; estado.setAttribute("role", "status");
      const puedeEditar = PUEDE_EDITAR_PLANTILLAS && puedeEditarEsta(plantilla) && !esPlantillaProtegida(plantilla);
      area.disabled = !puedeEditar;
      area.addEventListener("input", () => { guardar.disabled = !puedeEditar || area.value.trim() === anterior; });
      guardar.addEventListener("click", async () => {
        guardar.disabled = true; estado.textContent = "Guardando…";
        try {
          const res = await fetch(`${API_URL}/${plantilla.id}/mensaje-preparado`, {
            method: "PUT", headers: authHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({ tipo, mensaje: area.value, anterior }),
          });
          const datos = await res.json().catch(() => ({}));
          if (res.status === 401) { window.snwSesionExpirada(); return; }
          if (!res.ok) throw new Error(datos.detail || "No se pudo guardar el mensaje.");
          anterior = datos.mensaje; area.value = anterior;
          const indice = plantillas.findIndex((p) => p.id === plantilla.id);
          if (indice >= 0) plantillas[indice] = datos.plantilla;
          if (activaId === plantilla.id && !hayCambios()) abrir(plantilla.id);
          estado.textContent = "Mensaje guardado. No requiere revisión de Meta.";
        } catch (error) { estado.textContent = error.message; }
        finally { guardar.disabled = !puedeEditar || area.value.trim() === anterior; }
      });
      etiqueta.append(area); bloque.append(etiqueta, ayuda, guardar, estado);
    }
    contenedor.append(bloque);
  }
}

window.addEventListener("resize", posicionarIndicadorTabsMsg);

function cambiarTabMsg(t) {
  const orden = { plantillas: 0, envios: 1, programados: 2, respuestas: 3 };
  const panelDestino = {
    plantillas: "#panelEditor", envios: "#panelEnvio", programados: "#progColumna", respuestas: "#panelRespuestasPlantilla",
  }[t];
  document.querySelector(panelDestino)?.style.setProperty(
    "--msg-panel-entrada-x", orden[t] > orden[tabMsg] ? "20px" : "-20px"
  );
  tabMsg = t;
  if (tabMsg !== "plantillas") {
    clearTimeout(previewTimer);
    previewSolicitud++;
    validandoPreview = false;
  }
  programarProgs();
  try { localStorage.setItem("snw_tab_msg", tabMsg); } catch { /* sin almacenamiento */ }
  pintarTabsMsg();
  // Cada tab parte desde arriba: si no, el scroll heredado de la tab
  // anterior (más larga) deja las cards en posiciones distintas, y la
  // lista (sticky) queda pegada donde no corresponde.
  window.scrollTo(0, 0);
  renderLista(buscadorEl.value);
  if (tabMsg === "programados") {
    cargarProgramados().then(() => {
      if (tabMsg === "programados") revisarProgs();
    });
    actualizarProgPlantilla();
  } else if (tabMsg === "envios") {
    // Si se eligió otra plantilla desde otra tab, actualiza la card manual
    // aunque ya estuviera abierta; si no cambió, conserva su estado actual.
    const vacia = document.getElementById("envioContenido");
    if (tplSelId && vacia && (vacia.hidden || confPlantillaId !== tplSelId)) {
      abrirModalConf(tplSelId);
    }
  } else if (tabMsg === "plantillas") {
    // El editor sigue a la selección: si se eligió en otra tab, se abre acá
    // (con el resguardo de cambios sin guardar; si se cancela, se vuelve a
    // resaltar lo que está abierto).
    if (tplSelId && tplSelId !== activaId) {
      if (!(plantillas || []).some((x) => x.id === tplSelId)) {
        tplSelId = null;
        renderLista(buscadorEl.value);
      } else if (!intentarAbrir(tplSelId)) {
        tplSelId = activaId;
        renderLista(buscadorEl.value);
      }
    }
    if (editorPlantillaVisible()) actualizarPreview();
  }
}

document.querySelectorAll("[data-msgtab]").forEach((b) =>
  b.addEventListener("click", () => cambiarTabMsg(b.dataset.msgtab))
);
let programados = [];
let progCreando = false; // candado anti doble-click/abuso
let progRechazarId = null;
// Cupo de hoy para el envío programado: pendientes de la base y lo que deja el
// límite diario de Meta. El límite del formulario nunca puede pasar ese techo.
let progCupo = null; // {pendientes, disponibles, tier, usados, costo}
let progCupoKey = ""; // base, fecha y plantilla ya consultadas
let progCupoConsulta = 0;
let progSinCupo = false;



function poblarFormProg(forzarCupo = false) {
  const selBase = $("#selProgBase");
  if (!selBase) return Promise.resolve();
  actualizarProgPlantilla();
  // Al refrescar la lista se fuerza la consulta: cancelar o crear un
  // programado cambia libres/reservados en tiempo real.
  const cupo = cargarCupoProg(forzarCupo);
  return cupo;
}

// Tope real del límite programado: el menor entre los pacientes LIBRES de la
// base (los que ya tienen otro programado activo no cuentan) y los usuarios que
// aún permite contactar el límite diario de Meta. Sin límite de Meta
// configurado, el tope son los libres.
function techoProgLimite() {
  const c = progCupo;
  if (!c) return 0;
  const enBase = (c.libres != null) ? c.libres : (c.pendientes || 0);
  const disponibles = (c.disponibles != null) ? c.disponibles : enBase;
  return Math.max(0, Math.min(enBase, disponibles));
}

// Revisa el campo: lo pinta en rojo mientras no se pueda enviar (pasa el tope
// real, no es entero o es menor a 1) y devuelve si el valor es válido. Sin cupo
// (techo 0) no se compara nada: el campo queda deshabilitado y la nota explica.
function revisarLimiteProg(avisar = false) {
  const inpL = $("#inpProgLimite");
  if (!inpL) return true;
  const bruto = inpL.value.trim();
  const modo = $("#selProgLimiteModo")?.value || "";
  const techo = techoProgLimite();
  const errores = [];
  if (!modo) {
    errores.push("Elige un porcentaje o una cantidad exacta para continuar.");
  } else if (modo === "cantidad" && bruto === "") {
    errores.push("Indica cuántos pacientes quieres programar.");
  } else if (bruto !== "" && techo > 0) {
    const v = Number(bruto);
    if (!Number.isInteger(v) || v < 1) {
      errores.push("Ingresa una cantidad válida de pacientes.");
    } else {
      const c = progCupo || {};
      const disponiblesBase = c.libres != null ? c.libres : (c.pendientes || 0);
      errores.push(...erroresExcesoCupo(v, disponiblesBase, c.disponibles));
    }
  }
  // "invalido" es la clase del tema para pintar el borde en rojo.
  const mostrarError = errores.length > 0 && (avisar || (!!modo && bruto !== ""));
  const error = $("#progLimiteError");
  if (error) {
    error.hidden = !mostrarError;
    error.textContent = mostrarError ? errores.join("\n") : "";
  }
  inpL.classList.toggle("invalido", mostrarError);
  inpL.setAttribute("aria-invalid", mostrarError ? "true" : "false");
  if (errores.length && avisar) {
    toast(errores.join(" "), "error");
    inpL.focus();
  }
  return errores.length === 0;
}

function textoDisponiblesBase(libres, reservados) {
  const formato = new Intl.NumberFormat("es-CL");
  return `Disponibles en esta base: ${formato.format(libres)} pacientes.` +
    (reservados ? ` Programados: ${formato.format(reservados)}.` : "");
}

function aplicarCupoProg() {
  const inpL = $("#inpProgLimite");
  const nota = $("#progLimiteNota");
  const disponiblesBase = $("#progDisponiblesBase");
  if (!inpL) return;
  const c = progCupo;
  if (disponiblesBase) {
    disponiblesBase.hidden = !c;
    if (c) {
      const libres = Number(c.libres ?? c.pendientes) || 0;
      disponiblesBase.textContent = textoDisponiblesBase(libres, c.reservados);
    }
  }
  if (nota) {
    nota.classList.remove("prog-limite-nota--ok", "prog-limite-nota--warn", "prog-limite-nota--danger");
    if (c?.tier && c.disponibles != null) {
      const porcentaje = (Math.max(0, Number(c.disponibles) || 0) / Number(c.tier)) * 100;
      nota.classList.add(porcentaje > 50 ? "prog-limite-nota--ok" : porcentaje >= 20 ? "prog-limite-nota--warn" : "prog-limite-nota--danger");
    }
  }
  if (!c) {
    inpL.removeAttribute("max");
    progSinCupo = false;
    inpL.classList.remove("invalido");
    inpL.removeAttribute("aria-invalid");
    const error = $("#progLimiteError");
    if (error) { error.hidden = true; error.textContent = ""; }
    if (nota) nota.hidden = true;
    return;
  }
  const techo = techoProgLimite();
  progSinCupo = techo <= 0;
  if ($("#selProgLimiteModo")?.value === "porcentaje") {
    const porcentaje = Number($("#inpProgPorcentaje")?.value) || 1;
    inpL.value = techo > 0 ? String(Math.max(1, Math.floor(techo * porcentaje / 100))) : "";
    const salida = $("#progPorcentajeValor");
    if (salida) salida.textContent = `${porcentaje} % (${inpL.value || 0} pacientes)`;
  }
  if (techo > 0) inpL.max = String(techo);
  else inpL.removeAttribute("max");
  // No se recorta el valor: si quedó mayor al tope se marca en rojo para que
  // quien programa vea el conflicto y lo corrija (el backend lo rechaza igual).
  revisarLimiteProg();
  if (nota) {
    if (!c.tier || c.disponibles == null) {
      nota.hidden = true;
    } else {
      nota.hidden = false;
      const numero = new Intl.NumberFormat("es-CL");
      const limiteMeta = numero.format(c.tier);
      const quedanMeta = numero.format(Math.max(0, c.disponibles));
      nota.innerHTML = `<strong>Límite diario de Meta:</strong> ${limiteMeta} (${quedanMeta} disponibles)`;
    }
  }
}

// Se consulta al elegir área (o al abrir la pestaña con una ya elegida). Una
// sola vez por área: los refrescos de la lista no vuelven a preguntar.
function incluirOtrasPlantillasProg() {
  return !$("#opcionOtrasPlantillasProg").hidden && $("#checkOtrasPlantillasProg").checked;
}

function claveCupoProg(base, fechaHora, tratamientos = tratamientosEnvio("#tratamientosProg", base)) {
  // La cuota se calcula por día y emisor, independientemente de la hora.
  return JSON.stringify([base, fechaHora.slice(0, 10), tplSelId, $("#selProgCentro")?.value,
    incluirOtrasPlantillasProg(), tratamientos]);
}

async function cargarCupoProg(forzar = false) {
  const selBase = $("#selProgBase");
  if (!selBase) return;
  const base = selBase.value || "";
  const tratamientos = tratamientosEnvio("#tratamientosProg", base);
  const listaReservoId = idListaReservo(base);
  const areaId = base.startsWith("esp:") ? Number(base.slice(4)) : "";
  const ambiente = areaId || listaReservoId != null ? "produccion" : base;
  const otras = $("#checkOtrasPlantillasProg");
  const seleccion = JSON.stringify([base, tplSelId]);
  $("#opcionOtrasPlantillasProg").hidden = !tplSelId || ambiente !== "produccion";
  if (otras.dataset.seleccion !== seleccion) otras.checked = false;
  otras.dataset.seleccion = seleccion;
  const incluir = incluirOtrasPlantillasProg();
  const fechaHora = $("#inpProgFecha")?.value || "";
  const fecha = fechaHora.slice(0, 10);
  const key = claveCupoProg(base, fechaHora, tratamientos);
  if (!forzar && key === progCupoKey) { aplicarCupoProg(); return; }
  const consulta = ++progCupoConsulta;
  progCupoKey = key;
  progCupo = null;
  aplicarCupoProg();
  actualizarPasosProg();
  if (!base) return;
  try {
    const cuerpo = { ambiente, prevision_programado: true, tratamientos, incluir_otras_plantillas: incluir };
    cuerpo.centro = $("#selProgCentro")?.value || null;
    if (areaId) cuerpo.area_id = areaId;
    if (listaReservoId != null) {
      cuerpo.reservo_lista_id = listaReservoId;
    }
    if (fecha) cuerpo.fecha = fecha;
    if (fechaHora && fechaHora.length >= 16) cuerpo.programado_para = fechaHora.slice(0, 16);
    if (tplSelId) cuerpo.plantilla_id = tplSelId;
    if (tratamientos.length) {
      await new Promise(resolve => setTimeout(resolve, 150));
      if (consulta !== progCupoConsulta) return;
    }
    const d = await consultarDisponibilidad(cuerpo);
    if (!d || consulta !== progCupoConsulta) return;
    mostrarTratamientosEnvio("#tratamientosProg", base, d.tratamientos || [], () => cargarCupoProg(true));
    const lim = d.limite_mensajeria || null;
    progCupo = {
      pendientes: Number(d.pendientes) || 0,
      // Los que ya tienen otro programado activo no se pueden preelegir otra vez.
      reservados: Number(d.reservados) || 0,
      libres: Number(d.libres) || 0,
      disponibles: lim ? Number(lim.disponibles) : null,
      tier: lim ? lim.tier : 0,
      usados: lim ? lim.usados_24h : 0,
      enviados: lim && lim.enviados_dia != null ? Number(lim.enviados_dia) : null,
      programados: lim && lim.reservados_dia != null ? Number(lim.reservados_dia) : null,
      fecha: lim && lim.fecha ? lim.fecha : "",
      costo: d.costo || null,
    };
  } catch {
    if (consulta !== progCupoConsulta) return;
    console.error("[app.js cargarCupoProg()]");
    progCupoKey = "";
    progCupo = null;
  }
  aplicarCupoProg();
  actualizarPasosProg();
}

const mesesCalendarioProg = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
  "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const fechaLocalProg = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function cerrarCalendarioProg(devolverFoco = false) {
  const cal = $("#calendarioProg");
  const boton = $("#btnProgDia");
  if (!cal || !boton) return;
  cal.hidden = true;
  boton.setAttribute("aria-expanded", "false");
  if (devolverFoco && !boton.disabled) boton.focus();
}

function cerrarSelectorHoraProg(devolverFoco = false) {
  const selector = $("#selectorHoraProg");
  const boton = $("#btnProgHora");
  if (!selector || !boton) return;
  selector.hidden = true;
  boton.setAttribute("aria-expanded", "false");
  if (devolverFoco && !boton.disabled) boton.focus();
}

function horaProgDisponible(hora, minuto) {
  if (!diaProgSeleccionado) return false;
  const valor = new Date(`${diaProgSeleccionado}T${hora}:${minuto}`);
  // El selector solo ofrece minutos completos; se redondea hacia arriba la
  // anticipación mínima para que ninguno falle después en la validación.
  const minimo = Math.ceil((Date.now() + 5 * 60000) / 60000) * 60000;
  return Number.isFinite(valor.getTime()) && valor.getTime() >= minimo;
}

function renderSelectorHoraProg() {
  const horas = $("#progHorasGrid");
  const minutos = $("#progMinutosGrid");
  if (!horas || !minutos) return;
  const dosDigitos = (n) => String(n).padStart(2, "0");
  horas.innerHTML = Array.from({ length: 24 }, (_, n) => {
    const valor = dosDigitos(n);
    return `<button type="button" data-prog-hora="${valor}" aria-pressed="${valor === horaProgSeleccionada}" ` +
      `aria-label="${valor} horas"${horaProgDisponible(valor, "59") ? "" : " disabled"}>${valor}</button>`;
  }).join("");
  minutos.innerHTML = Array.from({ length: 60 }, (_, n) => {
    const valor = dosDigitos(n);
    const disponible = !horaProgSeleccionada || horaProgDisponible(horaProgSeleccionada, valor);
    return `<button type="button" data-prog-minuto="${valor}" aria-pressed="${valor === minutoProgSeleccionado}" ` +
      `aria-label="${valor} minutos"${disponible ? "" : " disabled"}>${valor}</button>`;
  }).join("");
}

function aplicarHoraProg() {
  const hora = horaProgSeleccionada && minutoProgSeleccionado
    ? `${horaProgSeleccionada}:${minutoProgSeleccionado}` : "";
  $("#inpProgHora").value = hora;
  $("#progHoraTexto").textContent = hora ||
    (horaProgSeleccionada || minutoProgSeleccionado
      ? `${horaProgSeleccionada || "--"}:${minutoProgSeleccionado || "--"}` : "Elegir hora");
  sincronizarFechaHoraProg();
}

function renderCalendarioProg() {
  const grid = $("#calendarioProgGrid");
  if (!grid) return;
  const anio = vistaMesProg.getFullYear();
  const mes = vistaMesProg.getMonth();
  $("#calendarioProgTitulo").textContent = `${mesesCalendarioProg[mes]} ${anio}`;
  const minimo = fechaLocalProg(new Date(Date.now() + 5 * 60000));
  const hoy = fechaLocalProg(new Date());
  const botones = ["Lu", "Ma", "Mi", "Ju", "Vi", "Sá", "Do"].map((dia) =>
    `<span class="costos-calendario__semana">${dia}</span>`);
  const huecos = (new Date(anio, mes, 1).getDay() + 6) % 7;
  for (let i = 0; i < huecos; i++) botones.push('<span aria-hidden="true"></span>');
  const ultimo = new Date(anio, mes + 1, 0).getDate();
  for (let dia = 1; dia <= ultimo; dia++) {
    const valor = `${anio}-${String(mes + 1).padStart(2, "0")}-${String(dia).padStart(2, "0")}`;
    botones.push(`<button type="button" data-prog-cal-dia="${valor}" ` +
      `aria-label="${dia} de ${mesesCalendarioProg[mes]} de ${anio}" ` +
      `aria-pressed="${valor === diaProgSeleccionado}" data-hoy="${valor === hoy}"` +
      `${valor < minimo ? " disabled" : ""}>${dia}</button>`);
  }
  grid.innerHTML = botones.join("");
  const anterior = $("#calendarioProg [data-prog-cal-nav='-1']");
  if (anterior) anterior.disabled = fechaLocalProg(new Date(anio, mes, 0)) < minimo;
}

function sincronizarFechaHoraProg() {
  const inp = $("#inpProgFecha");
  const hora = $("#inpProgHora")?.value || "";
  if (!inp) return;
  const nuevo = diaProgSeleccionado && hora ? `${diaProgSeleccionado}T${hora}` : "";
  if (inp.value !== nuevo) {
    inp.value = nuevo;
    inp.dispatchEvent(new Event("input", { bubbles: true }));
  } else actualizarPasosProg();
}

const btnProgDia = $("#btnProgDia");
if (btnProgDia) btnProgDia.addEventListener("click", () => {
  const cal = $("#calendarioProg");
  if (!cal || btnProgDia.disabled) return;
  cerrarSelectorHoraProg();
  cal.hidden = !cal.hidden;
  btnProgDia.setAttribute("aria-expanded", String(!cal.hidden));
  if (!cal.hidden) {
    const d = diaProgSeleccionado
      ? new Date(`${diaProgSeleccionado}T12:00:00`)
      : new Date(Date.now() + 5 * 60000);
    vistaMesProg = new Date(d.getFullYear(), d.getMonth(), 1);
    renderCalendarioProg();
    cal.querySelector(".costos-calendario__nav button:not(:disabled)")?.focus();
  }
});
document.querySelectorAll("#calendarioProg [data-prog-cal-nav]").forEach((b) =>
  b.addEventListener("click", () => {
    vistaMesProg = new Date(vistaMesProg.getFullYear(),
      vistaMesProg.getMonth() + Number(b.dataset.progCalNav), 1);
    renderCalendarioProg();
  })
);
const gridProg = $("#calendarioProgGrid");
if (gridProg) gridProg.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-prog-cal-dia]");
  if (!b || b.disabled) return;
  diaProgSeleccionado = b.dataset.progCalDia;
  const d = new Date(`${diaProgSeleccionado}T12:00:00`);
  $("#progDiaTexto").textContent = new Intl.DateTimeFormat("es-CL",
    { day: "numeric", month: "long", year: "numeric" }).format(d);
  cerrarCalendarioProg();
  if (horaProgSeleccionada && !horaProgDisponible(horaProgSeleccionada, minutoProgSeleccionado || "59")) {
    horaProgSeleccionada = "";
    minutoProgSeleccionado = "";
  }
  aplicarHoraProg();
  $("#btnProgHora")?.focus();
});
const btnProgHora = $("#btnProgHora");
if (btnProgHora) btnProgHora.addEventListener("click", () => {
  const selector = $("#selectorHoraProg");
  if (!selector || btnProgHora.disabled) return;
  cerrarCalendarioProg();
  selector.hidden = !selector.hidden;
  btnProgHora.setAttribute("aria-expanded", String(!selector.hidden));
  if (!selector.hidden) {
    horaProgElegidaEnApertura = false;
    minutoProgElegidoEnApertura = false;
    if (horaProgSeleccionada && !horaProgDisponible(horaProgSeleccionada, minutoProgSeleccionado || "59")) {
      horaProgSeleccionada = "";
      minutoProgSeleccionado = "";
      aplicarHoraProg();
    }
    renderSelectorHoraProg();
    const horas = selector.querySelector("#progHorasGrid");
    const minutos = selector.querySelector("#progMinutosGrid");
    if (horaProgSeleccionada) horas.scrollTop = Math.max(0, Math.floor(Number(horaProgSeleccionada) / 3) * 40 - 80);
    if (minutoProgSeleccionado) minutos.scrollTop = Math.max(0, Math.floor(Number(minutoProgSeleccionado) / 3) * 40 - 80);
    (horas.querySelector("button[aria-pressed='true']") || horas.querySelector("button"))?.focus();
  }
});
const selectorHoraProg = $("#selectorHoraProg");
function refrescarDisponibilidadHoraProg() {
  if (!selectorHoraProg || selectorHoraProg.hidden) return;
  selectorHoraProg.querySelectorAll("button[data-prog-hora]").forEach((b) => {
    b.disabled = !horaProgDisponible(b.dataset.progHora, "59");
  });
  selectorHoraProg.querySelectorAll("button[data-prog-minuto]").forEach((b) => {
    b.disabled = !!horaProgSeleccionada && !horaProgDisponible(horaProgSeleccionada, b.dataset.progMinuto);
  });
}
setInterval(() => {
  if (document.hidden) return;
  refrescarDisponibilidadHoraProg();
  if ($("#inpProgFecha")?.value) actualizarPasosProg();
}, 30000);
if (selectorHoraProg) selectorHoraProg.addEventListener("click", (e) => {
  // El render reemplaza el botón pulsado antes de que termine el evento.
  // Si el clic llega al documento, ese botón ya no está dentro del selector
  // y el manejador de clic externo lo cerraría prematuramente.
  e.stopPropagation();
  const boton = e.target.closest("button[data-prog-hora], button[data-prog-minuto]");
  if (!boton || boton.disabled) return;
  const esHora = boton.dataset.progHora !== undefined;
  if (esHora) {
    if (!horaProgDisponible(boton.dataset.progHora, "59")) { renderSelectorHoraProg(); return; }
    horaProgSeleccionada = boton.dataset.progHora;
    horaProgElegidaEnApertura = true;
    if (minutoProgSeleccionado && !horaProgDisponible(horaProgSeleccionada, minutoProgSeleccionado)) {
      minutoProgSeleccionado = "";
      minutoProgElegidoEnApertura = false;
    }
  } else {
    if (horaProgSeleccionada && !horaProgDisponible(horaProgSeleccionada, boton.dataset.progMinuto)) {
      renderSelectorHoraProg();
      return;
    }
    minutoProgSeleccionado = boton.dataset.progMinuto;
    minutoProgElegidoEnApertura = true;
  }
  renderSelectorHoraProg();
  aplicarHoraProg();
  if (horaProgElegidaEnApertura && minutoProgElegidoEnApertura && horaProgSeleccionada && minutoProgSeleccionado)
    cerrarSelectorHoraProg(true);
  else {
    const lista = selectorHoraProg.querySelector(esHora ? "#progMinutosGrid" : "#progHorasGrid");
    (lista?.querySelector("button[aria-pressed='true']") || lista?.querySelector("button"))?.focus();
  }
});
document.addEventListener("click", (e) => {
  const cal = $("#calendarioProg");
  if (cal && !cal.hidden && !cal.contains(e.target) && !btnProgDia?.contains(e.target))
    cerrarCalendarioProg();
  if (selectorHoraProg && !selectorHoraProg.hidden &&
      !e.composedPath().includes(selectorHoraProg) && !btnProgHora?.contains(e.target))
    cerrarSelectorHoraProg();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("#calendarioProg")?.hidden) cerrarCalendarioProg(true);
  if (e.key === "Escape" && !$("#selectorHoraProg")?.hidden) cerrarSelectorHoraProg(true);
});

const selProgBaseEl = $("#selProgBase");
$("#checkOtrasPlantillasProg")?.addEventListener("change", () => cargarCupoProg(true));
if (selProgBaseEl) selProgBaseEl.addEventListener("change", () => {
  cargarCupoProg();
  actualizarPasosProg();
});
$("#checkBasesClinicaProg")?.addEventListener("change", () => {
  const anterior = selProgBaseEl?.value || "";
  actualizarProgPlantilla();
  if ((selProgBaseEl?.value || "") !== anterior) cargarCupoProg();
});
const inpProgFechaEl = $("#inpProgFecha");
if (inpProgFechaEl) inpProgFechaEl.addEventListener("input", () => {
  cargarCupoProg();
  actualizarPasosProg();
});
const inpProgLimiteEl = $("#inpProgLimite");
if (inpProgLimiteEl) {
  // Mientras se escribe se va marcando en rojo; al salir del campo, el aviso.
  inpProgLimiteEl.addEventListener("input", () => {
    revisarLimiteProg();
    actualizarPasosProg();
  });
  inpProgLimiteEl.addEventListener("change", () => revisarLimiteProg(true));
  inpProgLimiteEl.addEventListener("blur", () => revisarLimiteProg(false));
}
const selProgLimiteModoEl = $("#selProgLimiteModo");
if (selProgLimiteModoEl) selProgLimiteModoEl.addEventListener("change", actualizarLimiteDesdeModo);
const inpProgPorcentajeEl = $("#inpProgPorcentaje");
if (inpProgPorcentajeEl) inpProgPorcentajeEl.addEventListener("input", actualizarLimiteDesdeModo);

async function cargarProgramados(mostrarFeedback = false) {
  const lista = $("#listaProgramados");
  if (!lista) return;
  // Si ya hay datos, se conservan visibles mientras se actualiza (con
  // animación); solo se muestra "Cargando…" la primera vez.
  const primera = !programados.length && !lista.querySelector(".prog-item");
  if (primera) lista.innerHTML = `<p class="field__hint">Cargando…</p>`;
  else marcarProgsActualizando(true);
  try {
    const res = await fetch("api/notificaciones/programados", {
      headers: authHeaders(), cache: "no-store", signal: AbortSignal.timeout(15000),
    });
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error();
    programados = await res.json();
    progsPrev = new Map(programados.map((p) => [p.id, p.estado]));
    renderProgramados();
    if (mostrarFeedback) toast("Envíos programados actualizados correctamente.");
  } catch (error) {
    console.error("[app.js cargarProgramados()]", error);
    marcarProgsActualizando(false);
    if (primera) lista.innerHTML = `<p class="field__hint">No se pudieron cargar. Pulsa Actualizar para reintentar.</p>`;
  } finally {
    if (tabMsg === "programados") poblarFormProg(true);
  }
}

/* ---------- Actualización automática de la lista de programados ----------
   Un envío por aprobar, aprobado o rechazado se refleja solo en pantalla:
   el navegador compara una foto liviana (id + estado) y, si algo cambió,
   recarga la lista y avisa. Así también se detectan las decisiones tomadas
   por otro supervisor o desde el enlace del correo, no solo las del propio
   usuario. La cadencia es rápida mientras hay algo por aprobar y se relaja
   cuando no hay nada pendiente. */
const INTERVALO_PROG_VIVO = 3000;
const INTERVALO_PROG_LATIDO = 10000;
let timerProgs = null;
let hayProgsPendientes = false;
let cargandoResumenProgs = false;
let progsPrev = null; // Map id -> estado de la última foto conocida
let progsDecididoPropio = new Map(); // id -> cuándo decidió este usuario

function programarProgs() {
  if (timerProgs) clearInterval(timerProgs);
  timerProgs = null;
  if (tabMsg !== "programados") return;
  timerProgs = setInterval(() => {
    if (!document.hidden && tabMsg === "programados") revisarProgs();
  }, hayProgsPendientes ? INTERVALO_PROG_VIVO : INTERVALO_PROG_LATIDO);
}

// Qué cambió respecto de la foto anterior: altas nuevas y cambios de estado.
function diffProgs(items) {
  const nuevos = [], cambiados = [];
  for (const [id, estado] of items) {
    if (!progsPrev.has(id)) nuevos.push([id, estado]);
    else if (progsPrev.get(id) !== estado) cambiados.push([id, estado]);
  }
  return { nuevos, cambiados };
}

// Aviso de lo que cambió por fuera. Los estados técnicos del envío
// (enviando/enviado/error) actualizan la lista sin molestar con un aviso, y
// las decisiones que acaba de tomar este usuario ya tienen su propio aviso
// (no se duplica).
function avisarCambioProgs(nuevos, cambiados) {
  const porId = new Map(programados.map((p) => [p.id, p]));
  const nombre = (id) => (porId.get(id) || {}).plantilla || "Envío programado";
  const quien = (id) => (porId.get(id) || {}).decidido_por || "";
  const conQuien = (id) => (quien(id) ? ` por ${quien(id)}` : "");
  const propia = (id) => (Date.now() - (progsDecididoPropio.get(id) || 0)) < 15000;
  const msgs = [];
  const errores = [];
  const porAprobar = nuevos.filter(([, e]) => e === "pendiente");
  if (porAprobar.length) {
    msgs.push(`Hay ${porAprobar.length} envío${porAprobar.length === 1 ? "" : "s"} ` +
      `programado${porAprobar.length === 1 ? "" : "s"} por aprobar`);
  }
  for (const [id, estado] of cambiados) {
    if (propia(id)) continue;
    const fila = porId.get(id) || {};
    if (estado === "aprobado") msgs.push(`"${nombre(id)}" aprobado${conQuien(id)}`);
    else if (estado === "rechazado") msgs.push(`"${nombre(id)}" rechazado${conQuien(id)}`);
    else if (estado === "cancelado") msgs.push(`"${nombre(id)}" cancelado${conQuien(id)}`);
    else if (estado === "error") {
      // Caso habitual: se agotó el cupo de Meta ese día. Se avisa en pantalla
      // con el motivo (indica los disponibles de ese día).
      errores.push(`"${nombre(id)}" no se envió${fila.motivo ? `: ${fila.motivo}` : ""}`);
    }
  }
  if (msgs.length) toast(msgs.join(" · "), "ok");
  if (errores.length) toast(errores.join(" · "), "error");
}

async function revisarProgs() {
  if (tabMsg !== "programados" || document.hidden) return;
  if (cargandoResumenProgs) return; // no apilar sondeos si uno quedó colgado
  cargandoResumenProgs = true;
  let data;
  try {
    const res = await fetch("api/notificaciones/programados/resumen", {
      headers: authHeaders(), cache: "no-store",
    });
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error();
    data = await res.json();
  } catch {
    console.error("[app.js revisarProgs()]");
    return;
  } finally {
    cargandoResumenProgs = false;
  }
  if (tabMsg !== "programados") return;
  const items = data.items || [];
  // La primera foto solo deja registrada la base de comparación: todavía no
  // hay nada que avisar.
  if (progsPrev !== null) {
    const { nuevos, cambiados } = diffProgs(items);
    if (nuevos.length || cambiados.length) {
      await cargarProgramados();
      avisarCambioProgs(nuevos, cambiados);
    } else {
      progsPrev = new Map(items);
    }
  } else {
    progsPrev = new Map(items);
  }
  // La cadencia sigue a la lista: rápida con algo por aprobar, lenta si no.
  const pendientes = Number(data.pendientes) || 0;
  if (hayProgsPendientes !== pendientes > 0) {
    hayProgsPendientes = pendientes > 0;
    programarProgs();
  }
  // El registro de decisiones propias solo sirve unos segundos: se poda.
  if (progsDecididoPropio.size) {
    const ahora = Date.now();
    progsDecididoPropio = new Map(
      [...progsDecididoPropio].filter(([, t]) => ahora - t < 60000));
  }
}

// Feedback mientras se actualiza: las filas visibles pulsan (igual que en
// Base de datos). Al redibujar la lista la clase desaparece sola.
function marcarProgsActualizando(on) {
  document.querySelectorAll("#listaProgramados .prog-item").forEach((el) =>
    el.classList.toggle("actualizando", on));
}

const ESTADO_PROG_LABEL = {
  pendiente: "Pendiente de aprobación", aprobado: "Programado", rechazado: "Rechazado",
  cancelado: "Cancelado", enviando: "Enviando", enviado: "Enviado", error: "Error",
};

function progItemHtml(p) {
  const motivo = (p.estado === "rechazado" || p.estado === "error") && p.motivo
    ? `<div class="prog-item__motivo">${escaparHtml(p.motivo)}</div>` : "";
  const costo = p.costo && p.puede_ver_costo
    ? `<div class="costo-resumen prog-item__costo" title="Cuando se realice el envío se cobrará la tarifa vigente por ${escaparHtml(String(p.costo.elegibles))} mensajes.">` +
        `<span class="costo-resumen__icono" aria-hidden="true"><i class="fa-solid fa-coins"></i></span>` +
        `<div class="costo-resumen__contenido">` +
          `<span class="costo-resumen__etiqueta">Costo aproximado</span>` +
          `<strong class="costo-resumen__monto">${escaparHtml(fmtMoneda(p.costo.costo, p.costo.moneda))}</strong>` +
          `<span class="costo-resumen__detalle">Se cobra al realizarse el envío.</span>` +
        `</div></div>` : "";
  const decided = p.decidido_por && (p.estado === "aprobado" || p.estado === "rechazado" || p.estado === "cancelado")
    ? ` · decidido por ${escaparHtml(p.decidido_por)}` : "";
  const baseDatos = p.tabla || (p.ambiente === "desarrollo" ? "pacientes_dev" : "pacientes_prod");
  const etiquetaBase = p.area
    ? `${escaparHtml(p.area)} (${escaparHtml(baseDatos)})`
    : escaparHtml(baseDatos);
  // Junto al nombre va la fecha para la que quedó programado; en la línea de
  // detalle, cuándo se creó.
  const fechaProg = p.programado_para
    ? `<span class="prog-item__fecha"><i class="fa-regular fa-clock"></i>` +
      `para el día ${escaparHtml(p.programado_para)}</span>` : "";
  const botones =
    (p.puede_decidir
      ? `<button type="button" class="btn btn--sm btn--primary" data-prog-aprobar="${p.id}">Aprobar</button>` +
        `<button type="button" class="btn btn--sm btn--danger" data-prog-rechazar="${p.id}">Rechazar</button>` : "") +
    (p.puede_cancelar
      ? `<button type="button" class="btn btn--sm btn--ghost" data-prog-cancelar="${p.id}">Cancelar</button>` : "");
  // Solo se puede revisar la lista preelegida de la base de desarrollo.
  const listaDest = (p.puede_ver_preelegidos && p.ambiente === "desarrollo" &&
    p.area_id == null && p.preelegidos != null)
    ? `<div class="prog-item__dest">` +
      `<button type="button" class="prog-item__dest-btn" data-prog-dest="${p.id}">` +
      `Ver ${p.preelegidos} preelegido${p.preelegidos === 1 ? "" : "s"}</button>` +
      `<div class="prog-item__dest-lista" data-prog-dest-lista="${p.id}" hidden></div></div>` : "";
  return `<div class="prog-item" data-prog="${p.id}">` +
    `<div class="prog-item__cab"><span class="prog-estado prog-estado--${p.estado}">${ESTADO_PROG_LABEL[p.estado] || p.estado}</span>` +
    `<span>${escaparHtml(p.plantilla || "-")} · Base: ${etiquetaBase}</span>${fechaProg}</div>` +
    `<div class="prog-item__meta">` +
    (p.creado ? `Creado ${escaparHtml(p.creado)}` : "") +
    ` · Emisor: ${escaparHtml(p.centro || "Emisor histórico no identificado")}` +
    (p.numero_emisor ? ` (${escaparHtml(p.numero_emisor)})` : "") +
    (p.limite ? ` · límite ${p.limite}` : "") +
    (p.incluir_otras_plantillas ? " · Incluye pacientes que recibieron otras plantillas" : "") +
    (p.creador_nombre ? ` · por ${escaparHtml(p.creador_nombre)}` : "") + decided + `</div>` +
    motivo + costo + listaDest +
    (botones ? `<div class="prog-item__acciones">${botones}</div>` : "") +
    `</div>`;
}

// Carga y muestra (u oculta) la lista de pacientes que quedaron preelegidos.
async function toggleDestinatariosProg(id, btn) {
  const caja = document.querySelector(`[data-prog-dest-lista="${id}"]`);
  if (!caja) return;
  if (!caja.hidden) { caja.hidden = true; return; }
  caja.hidden = false;
  caja.innerHTML = `<p class="field__hint">Cargando…</p>`;
  try {
    const res = await fetch(`api/notificaciones/programados/${id}/destinatarios`, {
      headers: authHeaders(), cache: "no-store",
    });
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error();
    const d = await res.json();
    const items = (d.destinatarios || []).map((x) =>
      `<li>${escaparHtml(x.nombre || "Sin nombre")} · ${escaparHtml(x.telefono || "sin teléfono")}</li>`).join("");
    caja.innerHTML = d.total
      ? `<ul class="prog-item__dest-ul">${items}</ul>`
      : `<p class="field__hint">Este envío no tiene una lista preseleccionada porque se creó antes de que existiera.</p>`;
  } catch {
    console.error("[app.js toggleDestinatariosProg()]");
    caja.innerHTML = `<p class="field__hint">No se pudo cargar la lista.</p>`;
  }
}

// Paginador de 3 por página + scroll.
function renderProgramados() {
  const lista = $("#listaProgramados");
  if (!lista) return;
  if (!programados.length) {
    lista.innerHTML =
      `<div class="prog-vacio"><i class="fa-solid fa-calendar-check"></i>` +
      `<p>No hay envíos programados.</p></div>`;
    return;
  }
  const total = programados.length;
  const pageSize = 3;
  const paginas = Math.max(1, Math.ceil(total / pageSize));
  let pagina = lista._pagina || 1;
  if (pagina > paginas) pagina = paginas;
  if (pagina < 1) pagina = 1;
  lista._pagina = pagina;
  const parte = programados.slice((pagina - 1) * pageSize, pagina * pageSize);
  lista.innerHTML =
    `<div class="pag-grupo">` +
      `<span class="pag-info">Página ${pagina} de ${paginas} · ${total} envío${total === 1 ? "" : "s"}</span>` +
      `<span class="pag-fila pag-navegacion">` +
        `<button type="button" class="btn btn--ghost" data-pag="prim" title="Primera página" aria-label="Primera página"${pagina <= 1 ? " disabled" : ""}><i class="fa-solid fa-angles-left" aria-hidden="true"></i></button>` +
        `<button type="button" class="btn btn--ghost" data-pag="ant" title="Página anterior" aria-label="Página anterior"${pagina <= 1 ? " disabled" : ""}><i class="fa-solid fa-angle-left" aria-hidden="true"></i></button>` +
        `<input class="pag-ir" data-pag-ir type="number" min="1" max="${paginas}" step="1" inputmode="numeric" placeholder="..." value="${pagina}" aria-label="Ir a la página, de 1 a ${paginas}"${paginas === 1 ? " disabled" : ""}>` +
        `<button type="button" class="btn btn--ghost" data-pag="sig" title="Página siguiente" aria-label="Página siguiente"${pagina >= paginas ? " disabled" : ""}><i class="fa-solid fa-angle-right" aria-hidden="true"></i></button>` +
        `<button type="button" class="btn btn--ghost" data-pag="ult" title="Última página" aria-label="Última página"${pagina >= paginas ? " disabled" : ""}><i class="fa-solid fa-angles-right" aria-hidden="true"></i></button>` +
      `</span>` +
    `</div>` +
    `<div class="prog-lista-scroll">${parte.map(progItemHtml).join("")}</div>`;
}

function bloquearFilaProg(id, bloquear) {
  const item = document.querySelector(`.prog-item[data-prog="${id}"]`);
  if (!item) return;
  item.querySelectorAll("button").forEach((b) => { b.disabled = bloquear; });
}

async function programarEnvio() {
  if (!window.snwPuede?.("envio_programado")) return;
  if (progCreando) return;
  const selBase = $("#selProgBase");
  const inpF = $("#inpProgFecha");
  const inpL = $("#inpProgLimite");
  const base = selBase && selBase.value ? selBase.value : "";
  const listaReservoId = idListaReservo(base);
  const areaId = base.startsWith("esp:") ? Number(base.slice(4)) : null;
  const ambiente = areaId != null || listaReservoId != null ? "produccion" : base;
  const tpl = (plantillas || []).find((x) => x.id === tplSelId);
  if (!base) { toast("Elige la base de datos.", "error"); return; }
  const centro = centroElegido("#selProgCentro");
  if (!centro) { toast("Selecciona un centro emisor configurado.", "error"); return; }
  if (!tpl) { toast("Elige una plantilla de la lista de la izquierda.", "error"); return; }
  if (!inpF || !inpF.value) { toast("Elige fecha y hora.", "error"); return; }
  if (!fechaProgValida(inpF.value)) {
    toast("La fecha y hora deben ser al menos 5 minutos posteriores a la hora actual.", "error");
    actualizarPasosProg();
    return;
  }
  if (progSinCupo) { toast("Hoy no hay cupo disponible para programar este envío.", "error"); return; }
  // Campo en rojo + aviso si el límite pasa los pendientes de la base o el cupo
  // de Meta (o no es un entero válido).
  if (!revisarLimiteProg(true) || !limiteProgElegido()) return;
  const limite = Number(inpL.value);
  const btn = $("#btnProgramar");
  if (btn && btn.disabled && !progCreando) return;
  progCreando = true;
  actualizarPasosProg();
  try {
    const res = await fetch("api/notificaciones/programados", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ ambiente, ...(areaId != null ? { area_id: areaId } : {}),
        ...(listaReservoId != null ? { reservo_lista_id: listaReservoId } : {}),
        tratamientos: tratamientosEnvio("#tratamientosProg", base),
        incluir_otras_plantillas: incluirOtrasPlantillasProg(),
        plantilla_id: tpl.id, centro: centro.codigo, programado_para: inpF.value, limite }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error(data.detail || "No se pudo programar.");
    // El sistema ya dejó reservado el grupo: se informa para que quede claro
    // que el envío va a esos pacientes y no a quien aparezca pendiente después.
    const cuantos = Number(data.preelegidos) || 0;
    toast(data.estado === "pendiente"
      ? `Envío programado: ${cuantos} paciente(s) preelegidos, pendiente de aprobación de un superior.`
      : `Envío programado: ${cuantos} paciente(s) preelegidos.`, "ok");
    inpF.value = "";
    $("#checkOtrasPlantillasProg").checked = false;
    diaProgSeleccionado = "";
    horaProgSeleccionada = "";
    minutoProgSeleccionado = "";
    $("#inpProgHora").value = "";
    $("#progDiaTexto").textContent = "Elegir día";
    $("#progHoraTexto").textContent = "Elegir hora";
    cerrarCalendarioProg();
    cerrarSelectorHoraProg();
    if (inpL) inpL.value = "";
    const selModo = $("#selProgLimiteModo");
    if (selModo) selModo.value = "";
    actualizarLimiteDesdeModo();
    await cargarProgramados();
  } catch (err) {
    console.error("[app.js programarEnvio()]", err);
    toast(err.message || "No se pudo programar.", "error");
  } finally {
    progCreando = false;
    actualizarPasosProg();
  }
}

const btnProgramarEl = $("#btnProgramar");
if (btnProgramarEl) btnProgramarEl.addEventListener("click", programarEnvio);
const btnActualizarProgEl = $("#btnActualizarProg");
if (btnActualizarProgEl) window.snwConCooldown(btnActualizarProgEl, () => cargarProgramados(true));

async function decidirProg(id, accion, motivo) {
  bloquearFilaProg(id, true);
  try {
    const res = await fetch(`api/notificaciones/programados/${id}/${accion}`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(accion === "rechazar" ? { motivo: motivo || "" } : {}),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) { window.snwSesionExpirada(); return; }
    if (!res.ok) throw new Error(data.detail || "No se pudo registrar la decisión.");
    progsDecididoPropio.set(id, Date.now());
    toast(accion === "aprobar" ? "Envío aprobado." : accion === "rechazar" ? "Envío rechazado." : "Envío cancelado.", "ok");
    await cargarProgramados();
  } catch (err) {
    console.error("[app.js decidirProg()]", err);
    toast(err.message || "No se pudo completar.", "error");
    bloquearFilaProg(id, false);
  }
}

const listaProgEl = $("#listaProgramados");
if (listaProgEl) listaProgEl.addEventListener("click", (e) => {
  const bPag = e.target.closest("[data-pag]");
  if (bPag) {
    const lista = $("#listaProgramados");
    const paginas = Math.max(1, Math.ceil(programados.length / 3));
    const pagina = lista._pagina || 1;
    const destino = { prim: 1, ant: pagina - 1, sig: pagina + 1, ult: paginas }[bPag.dataset.pag];
    lista._pagina = Math.max(1, Math.min(paginas, destino || pagina));
    renderProgramados();
    return;
  }
  const bAp = e.target.closest("[data-prog-aprobar]");
  const bRe = e.target.closest("[data-prog-rechazar]");
  const bCa = e.target.closest("[data-prog-cancelar]");
  const bDe = e.target.closest("[data-prog-dest]");
  if (bDe) toggleDestinatariosProg(Number(bDe.dataset.progDest), bDe);
  else if (bAp) decidirProg(Number(bAp.dataset.progAprobar), "aprobar");
  else if (bCa) decidirProg(Number(bCa.dataset.progCancelar), "cancelar");
  else if (bRe) {
    progRechazarId = Number(bRe.dataset.progRechazar);
    const p = programados.find((x) => x.id === progRechazarId);
    $("#progRechazarTexto").textContent =
      `Vas a rechazar "${p ? p.plantilla : ""}" programado para ${p ? p.programado_para : ""}.`;
    $("#progRechazoMotivo").value = "";
    $("#modalProgRechazar").hidden = false;
    $("#progRechazoMotivo").focus();
  }
});

function confirmarPaginaProgramados() {
  const campo = listaProgEl.querySelector("[data-pag-ir]");
  if (!campo) return;
  const paginas = Math.max(1, Math.ceil(programados.length / 3));
  const destino = Number(campo.value);
  if (!Number.isSafeInteger(destino) || destino < 1) {
    campo.value = String(listaProgEl._pagina || 1);
    return;
  }
  listaProgEl._pagina = Math.min(paginas, destino);
  renderProgramados();
}
if (listaProgEl) {
  listaProgEl.addEventListener("focusin", (e) => {
    if (e.target.matches("[data-pag-ir]")) e.target.select();
  });
  listaProgEl.addEventListener("change", (e) => {
    if (e.target.matches("[data-pag-ir]")) confirmarPaginaProgramados();
  });
  listaProgEl.addEventListener("keydown", (e) => {
    if (e.target.matches("[data-pag-ir]") && e.key === "Enter") {
      e.preventDefault();
      confirmarPaginaProgramados();
    }
  });
}

$("#btnCancelarProgRechazar").addEventListener("click", () => {
  progRechazarId = null;
  $("#modalProgRechazar").hidden = true;
});
$("#modalProgRechazar").addEventListener("click", (e) => {
  if (e.target.id === "modalProgRechazar") {
    progRechazarId = null;
    $("#modalProgRechazar").hidden = true;
  }
});
$("#btnConfirmarProgRechazar").addEventListener("click", () => {
  const id = progRechazarId;
  const motivo = $("#progRechazoMotivo").value.trim();
  progRechazarId = null;
  $("#modalProgRechazar").hidden = true;
  if (id) decidirProg(id, "rechazar", motivo);
});

// Al volver a la pestaña se revisa de inmediato: si en otra pantalla se
// aprobó, rechazó o creó un envío, la lista ya está al día al mirarla.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && tabMsg === "programados") revisarProgs();
});
programarProgs();

pintarTabsMsg();

aplicarModoSoloLecturaPlantillas();
modoVacia();
cargarMiUsuario();
// Las áreas primero: la restauración de la plantilla seleccionada necesita
// misAreas (card de envío / formulario de programar).
const inicioCargaInicialPlantillas = iniciarCargaPlantillas();
const cargaInicialPlantillas = cargarAreas().then(cargar)
  .finally(() => terminarCargaPlantillas(inicioCargaInicialPlantillas));
Promise.all([cargaInicialCentrosEmisores, cargaInicialPlantillas]).then(() => {
  const parametros = new URLSearchParams(location.search);
  if (parametros.get("crear") !== "reagendar") return;
  const codigo = parametros.get("centro") || "";
  const centro = cuentasPlantillas.find((c) => c.codigo === codigo && c.activa !== false);
  if (!PUEDE_EDITAR_PLANTILLAS || !centro) {
    toast("No se pudo abrir el borrador para esa clínica.", "error");
    return;
  }
  modoNueva();
  inpCentroPlantilla.value = codigo;
  inpNombre.value = `Reagendamiento ${centro.nombre}`;
  inpMensaje.value = "¡Hola, {nombre_paciente}! 😊\n\nEsperamos que se encuentre bien. Queremos saber cómo le fue en su atención reciente con {nombre_doc} y si le indicaron un nuevo control.\n\nSi desea que le ayudemos a coordinar su próxima cita, pulse «Sí, quiero reagendar». Le enviaremos un botón para abrir el chat de atención de su clínica con un mensaje preparado para que lo envíe allí. 💚\n\nSi por ahora no necesita agendar, puede elegir «No me interesa». Si no desea recibir más notificaciones, elija «Dar de baja».";
  establecerBotones([
    { tipo: "respuesta", texto: "Sí, quiero reagendar", accion: "reagendar" },
    { tipo: "respuesta", texto: "No me interesa", accion: "desinteres" },
    { tipo: "respuesta", texto: "Dar de baja", accion: "baja" },
  ]);
  sincronizarTemplateConNombre();
  pintarCuentaPlantillaEditor();
  refrescarEditor();
  // El enlace crea solo un borrador local: guardar y obtener aprobación en Meta
  // siguen siendo pasos explícitos antes de poder asignarlo a reagendamiento.
  parametros.delete("crear");
  parametros.delete("centro");
  history.replaceState(null, "", `${location.pathname}?${parametros.toString()}`);
});
if (tabMsg === "programados") {
  cargarProgramados().then(() => {
    if (tabMsg === "programados") revisarProgs();
  });
}
setInterval(revisarPlantillasEnSegundoPlano, 30000);
