(function () {
  const $ = (selector) => document.querySelector(selector);
  const token = () => localStorage.getItem("snw_token") || "";
  const headers = (extra = {}) => ({ Authorization: `Bearer ${token()}`, ...extra });
  async function descargarCsv(ruta, archivo) {
    const respuesta = await fetch(ruta, { headers: headers(), cache: "no-store" });
    if (respuesta.status === 401) {
      window.snwSesionExpirada();
      throw new Error("La sesión expiró.");
    }
    if (!respuesta.ok) {
      const detalle = await respuesta.json().catch(() => ({}));
      throw new Error(detalle.detail || "No se pudo descargar el CSV.");
    }
    const url = URL.createObjectURL(await respuesta.blob());
    const enlace = document.createElement("a");
    enlace.href = url;
    enlace.download = archivo;
    document.body.appendChild(enlace);
    enlace.click();
    enlace.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  const escapar = (valor) => {
    const nodo = document.createElement("span");
    nodo.textContent = valor == null ? "" : String(valor);
    return nodo.innerHTML;
  };

  const ui = {
    clinic: $("#reservoClinica"), from: $("#reservoDesde"), to: $("#reservoHasta"),
    form: $("#formSincronizarReservo"), searchTreatments: $("#btnBuscarTratamientos"),
    treatments: $("#reservoTratamientos"), start: $("#btnIniciarReservo"), notice: $("#reservoAviso"),
    tools: $("#reservoHerramientas"), treatmentSearch: $("#reservoBuscarTratamiento"),
    selectedCount: $("#reservoSeleccionados"), selectAll: $("#reservoSeleccionarTodos"),
    clearSelection: $("#reservoLimpiarSeleccion"),
    syncs: $("#reservoSincronizaciones"), patients: $("#reservoPacientes"), total: $("#reservoTotal"),
    modal: $("#reservoModalBase"), modalName: $("#reservoNombrePersonalizado"),
    modalPreview: $("#reservoPreviewBase"), modalSave: $("#reservoModalGuardar"),
    currentQuery: $("#reservoFiltroConsulta"), showAll: $("#reservoMostrarTodos"),
    clinicFilter: $("#filtroReservoClinica"), treatmentFilter: $("#filtroReservoTratamiento"),
    fromFilter: $("#filtroReservoDesde"), toFilter: $("#filtroReservoHasta"), search: $("#filtroReservoBuscar"),
    pageSize: $("#reservoPorPagina"), page: $("#reservoPaginaIr"), pageInfo: $("#reservoPaginaInfo"),
    syncPageSize: $("#reservoHistPorPagina"), syncPage: $("#reservoHistPaginaIr"),
    syncPageInfo: $("#reservoHistPaginaInfo"),
  };
  let clinics = [];
  let page = 1;
  let pages = 1;
  let syncPage = 1;
  let syncPages = 1;
  let syncRequest = 0;
  let selectedSyncId = null;
  let pollTimer = null;
  let searchTimer = null;
  let confirmacionActiva = null;
  let treatmentsByUuid = new Map();
  let loadingTreatments = false;
  let busqueda = null;
  let consultaActiva = null;
  const rutaBusqueda = "api/reservo/tratamientos/busquedas";
  let guardarJobId = null;
  let previewTimer = null;
  let previewVersion = 0;

  async function request(url, options = {}) {
    const response = await fetch(url, { ...options, headers: headers(options.headers || {}), cache: "no-store" });
    const cuerpo = await response.text().catch(() => "");
    let data = {};
    try { data = cuerpo ? JSON.parse(cuerpo) : {}; } catch { /* Respuesta no JSON, como una página de proxy. */ }
    if (response.status === 401) { window.snwSesionExpirada(); throw new Error("La sesión expiró."); }
    if (!response.ok) {
      const detalle = typeof data.detail === "string" ? data.detail
        : Array.isArray(data.detail) ? data.detail.map((item) => item.msg || "").filter(Boolean).join("; ")
        : typeof data.message === "string" ? data.message : "";
      const estado = `HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ""}`;
      const respaldo = [502, 503, 504].includes(response.status)
        ? `El servidor o el proxy interrumpió la solicitud (${estado}). Revisa los logs del backend.`
        : `SNW respondió con un error (${estado}).`;
      throw new Error(detalle || respaldo);
    }
    return data;
  }

  function mostrarAviso(texto, tipo = "info") {
    ui.notice.textContent = texto;
    ui.notice.className = `reservo-aviso reservo-aviso--${tipo}`;
  }

  function actualizarClinica() {
    const clinic = clinics.find((item) => item.codigo === ui.clinic.value);
    const seleccionados = ui.treatments.querySelectorAll("[data-tratamiento]:checked").length;
    const estadoListo = clinic?.estado_atendido_codigo && clinic?.estado_atendido_verificado;
    ui.selectedCount.textContent = `${seleccionados} seleccionado${seleccionados === 1 ? "" : "s"}`;
    ui.searchTreatments.disabled = loadingTreatments || !clinic?.token_disponible || !ui.from.value || !ui.to.value;
    ui.start.disabled = !!consultaActiva || loadingTreatments || !clinic?.token_disponible || !estadoListo || !seleccionados;
    if (loadingTreatments) {
      mostrarAviso("Buscando tratamientos en segundo plano…");
    } else if (!clinic?.token_disponible) {
      mostrarAviso("Configura el token API de esta clínica en Configuración → Integraciones.", "warning");
    } else if (!estadoListo) {
      mostrarAviso("Sincronización bloqueada: primero confirma el código «Atendido» a partir de una cita real en Configuración → Integraciones.", "warning");
    } else if (!seleccionados) {
      mostrarAviso("Consulta los tratamientos del rango y selecciona uno o varios por nombre.", "info");
    } else {
      mostrarAviso(`${seleccionados} tratamiento(s) seleccionado(s). Se consultarán las citas con el estado verificado.`, "info");
    }
  }

  function limpiarTratamientos(mensaje = "Selecciona la clínica y el rango, luego consulta los tratamientos.") {
    treatmentsByUuid = new Map();
    ui.tools.hidden = true;
    ui.treatmentSearch.value = "";
    ui.treatments.classList.remove("reservo-tratamientos--cargando");
    ui.treatments.textContent = mensaje;
    actualizarClinica();
  }

  async function detenerBusqueda() {
    const anterior = busqueda;
    if (!anterior) return;
    busqueda = null;
    loadingTreatments = false;
    $("#cancelarBusqueda").hidden = true;
    limpiarTratamientos("Búsqueda cancelada.");
    try {
      const { id } = await anterior;
      await request(`${rutaBusqueda}/${id}/cancelar`, { method: "POST" });
    } catch (error) {
      if (!busqueda) mostrarAviso("No se pudo confirmar la cancelación. " + error.message, "error");
      return false;
    }
    return true;
  }

  async function consultarTratamientos(reiniciar = false) {
    if (busqueda || ui.searchTreatments.disabled) return;
    loadingTreatments = true;
    limpiarTratamientos("Consultando tratamientos en Reservo…");
    $("#controlesBusqueda").hidden = false;
    $("#cancelarBusqueda").hidden = false;
    ui.treatments.classList.add("reservo-tratamientos--cargando");
    const actual = request(rutaBusqueda + (reiniciar ? "?actualizar=true" : ""), {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clinica_codigo: ui.clinic.value,
        fecha_desde: ui.from.value, fecha_hasta: ui.to.value }),
    });
    busqueda = actual;
    try {
      const { id } = await actual;
      let data;
      while (actual === busqueda) {
        data = await request(`${rutaBusqueda}/${id}`);
        if (actual !== busqueda) return;
        if (data.estado === "completado") break;
        if (data.estado !== "ejecutando") throw new Error(data.detalle || "Búsqueda cancelada.");
        ui.treatments.textContent = `Búsqueda #${id} en curso · ${data.paginas} páginas revisadas`;
        await new Promise(resolve => setTimeout(resolve, 2500));
      }
      if (actual !== busqueda) return;
      const tratamientos = data.items || [];
      if (!tratamientos.length) {
        limpiarTratamientos("Reservo no devolvió tratamientos para ese rango.");
        return;
      }
      treatmentsByUuid = new Map(tratamientos.map((item) => [String(item.uuid), String(item.nombre)]));
      ui.treatments.classList.remove("reservo-tratamientos--cargando");
      ui.tools.hidden = false;
      ui.treatments.innerHTML = tratamientos.map((item) =>
        `<label class="reservo-tratamiento"><input type="checkbox" data-tratamiento ` +
        `value="${escapar(item.uuid)}">` +
        `<span>${escapar(item.nombre)}</span></label>`).join("");
      actualizarClinica();
    } catch (error) {
      if (actual === busqueda) limpiarTratamientos(error.message || "No se pudieron consultar los tratamientos.");
    } finally {
      if (actual === busqueda) {
        busqueda = null;
        loadingTreatments = false;
        $("#cancelarBusqueda").hidden = true;
        actualizarClinica();
      }
    }
  }

  function tratamientosSeleccionados() {
    return [...ui.treatments.querySelectorAll("[data-tratamiento]:checked")]
      .map((entrada) => ({ uuid: entrada.value, nombre: treatmentsByUuid.get(entrada.value) || "" }));
  }

  async function cargarConfiguracion() {
    const data = await request("api/reservo/configuracion");
    clinics = data.clinicas || [];
    const anterior = ui.clinic.value;
    ui.clinic.replaceChildren(...clinics.map((item) => new Option(`${item.nombre} (${item.codigo})`, item.codigo)));
    ui.clinicFilter.replaceChildren(new Option("Todas", ""), ...clinics.map((item) => new Option(item.nombre, item.codigo)));
    if (clinics.some((item) => item.codigo === anterior)) ui.clinic.value = anterior;
    actualizarClinica();
  }

  function formatoFecha(valor, soloFecha = false) {
    if (!valor) return "—";
    const fecha = new Date(String(valor).replace(" ", "T") + (String(valor).includes("Z") ? "" : "Z"));
    return Number.isNaN(fecha.getTime()) ? String(valor) : fecha.toLocaleString("es-CL", {
      dateStyle: "short", ...(soloFecha ? {} : { timeStyle: "short" }), timeZone: "America/Santiago",
    });
  }

  function estadoClase(estado) {
    if (estado === "completado") return "reservo-estado--ok";
    if (estado === "completado_con_advertencias") return "reservo-estado--warning";
    if (estado === "error") return "reservo-estado--error";
    if (estado === "deshecho") return "reservo-estado--deshecho";
    return "reservo-estado--proceso";
  }

  function estadoTexto(estado) {
    return ({ pendiente: "Pendiente", ejecutando: "En curso", completado: "Completado",
      completado_con_advertencias: "Con advertencias", error: "Error",
      cancelado: "Cancelado", deshecho: "Deshecho" })[estado] || estado || "—";
  }

  function ubicarConfirmacion() {
    if (!confirmacionActiva) return;
    const { panel, boton } = confirmacionActiva;
    if (!boton.isConnected) { cerrarConfirmacion(false); return; }
    const origen = boton.getBoundingClientRect();
    const ancho = panel.getBoundingClientRect().width;
    const alto = panel.getBoundingClientRect().height;
    const margen = 12;
    const arriba = origen.bottom + alto + margen > window.innerHeight && origen.top > alto + margen;
    const posicionVertical = arriba ? origen.top - alto - 8 : origen.bottom + 8;
    panel.style.left = `${Math.max(margen, Math.min(origen.left, window.innerWidth - ancho - margen))}px`;
    panel.style.top = `${Math.max(margen, Math.min(posicionVertical, window.innerHeight - alto - margen))}px`;
  }

  function cerrarConfirmacion(restaurarFoco = true) {
    if (!confirmacionActiva) return;
    const { panel, boton } = confirmacionActiva;
    document.removeEventListener("pointerdown", cerrarConfirmacionExterior);
    document.removeEventListener("keydown", cerrarConfirmacionEscape);
    window.removeEventListener("scroll", ubicarConfirmacion, true);
    window.removeEventListener("resize", ubicarConfirmacion);
    panel.remove();
    confirmacionActiva = null;
    if (restaurarFoco && boton.isConnected) boton.focus();
  }

  function cerrarConfirmacionExterior(evento) {
    if (confirmacionActiva && !confirmacionActiva.panel.contains(evento.target) &&
        !confirmacionActiva.boton.contains(evento.target)) cerrarConfirmacion(false);
  }

  function cerrarConfirmacionEscape(evento) {
    if (evento.key === "Escape") cerrarConfirmacion();
  }

  function mostrarConfirmacion(boton, { titulo, mensaje, accion, confirmarAccion }) {
    if (confirmacionActiva?.boton === boton) { cerrarConfirmacion(); return; }
    cerrarConfirmacion(false);
    const panel = document.createElement("div");
    panel.className = "reservo-confirmacion";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-labelledby", "reservoConfirmarTitulo");
    panel.innerHTML = '<strong id="reservoConfirmarTitulo"></strong><p></p>' +
      '<div class="reservo-confirmacion__acciones">' +
      '<button type="button" class="btn btn--ghost" data-volver>Volver</button>' +
      '<button type="button" class="btn btn--danger" data-confirmar></button></div>';
    panel.querySelector("strong").textContent = titulo;
    panel.querySelector("p").textContent = mensaje;
    document.body.append(panel);
    confirmacionActiva = { panel, boton };
    ubicarConfirmacion();
    document.addEventListener("pointerdown", cerrarConfirmacionExterior);
    document.addEventListener("keydown", cerrarConfirmacionEscape);
    window.addEventListener("scroll", ubicarConfirmacion, true);
    window.addEventListener("resize", ubicarConfirmacion);
    panel.querySelector("[data-volver]").addEventListener("click", () => cerrarConfirmacion());
    const confirmar = panel.querySelector("[data-confirmar]");
    confirmar.textContent = accion;
    confirmar.addEventListener("click", () => confirmarAccion(confirmar));
    confirmar.focus();
  }

  async function deshacer(id, boton) {
    boton.disabled = true;
    try {
      const resultado = await request(`api/reservo/sincronizaciones/${id}/deshacer`, { method: "POST" });
      mostrarAviso(`Búsqueda deshecha: ${Number(resultado.pacientes_eliminados || 0)} pacientes exclusivos quitados. Los compartidos con otras búsquedas se conservaron.`, "success");
      cerrarConfirmacion(false);
      await Promise.all([cargarSincronizaciones(), cargarPacientes()]);
    } catch (error) {
      mostrarAviso(error.message || "No se pudo deshacer la búsqueda.", "error");
      boton.disabled = false;
    }
  }

  function seleccionarConsulta(id) {
    selectedSyncId = Number(id) || null;
    ui.currentQuery.hidden = !selectedSyncId;
    ui.clinicFilter.value = "";
    ui.treatmentFilter.value = "";
    ui.fromFilter.value = "";
    ui.toFilter.value = "";
    ui.search.value = "";
    page = 1;
    syncPage = 1;
  }

  function mostrarConsulta(item) {
    consultaActiva = item && ["pendiente", "ejecutando"].includes(item.estado) ? item.id : null;
    $("#controlesConsulta").hidden = !consultaActiva;
    $("#consultaActual").textContent = consultaActiva ? `Consulta #${consultaActiva} · ${item.clinica_codigo}` : "";
    ui.start.hidden = !!consultaActiva;
    if (!consultaActiva && ui.start.disabled && !loadingTreatments) actualizarClinica();
  }

  let cambiandoConsulta = false;
  async function controlarConsulta(id, cancelar, reiniciar) {
    if (!id || cambiandoConsulta) return;
    cambiandoConsulta = true;
    const ruta = `api/reservo/sincronizaciones/${id}`;
    try {
      if (cancelar) {
        await request(ruta + "/cancelar", { method: "POST" });
        if (Number(consultaActiva) === Number(id)) mostrarConsulta(null);
      }
      if (reiniciar) {
        const nueva = await request(ruta + "/reintentar", { method: "POST" });
        mostrarConsulta(nueva);
        seleccionarConsulta(nueva.id);
        iniciarSondeo();
      }
      await cargarSincronizaciones();
      await cargarPacientes();
      mostrarAviso(reiniciar ? "Consulta reiniciada desde el principio con los mismos tratamientos."
        : "Consulta cancelada. Se conservaron las páginas guardadas. Puedes quitarlas con «Deshacer búsqueda».", "success");
    } catch (error) {
      mostrarAviso(error.message, "error");
      cargarSincronizaciones().catch(() => {});
    } finally {
      cambiandoConsulta = false;
    }
  }
  $("#cancelarConsulta").addEventListener("click", () => controlarConsulta(consultaActiva, true, false));
  $("#reiniciarConsulta").addEventListener("click", () => controlarConsulta(consultaActiva, true, true));

  async function prepararVistaPreviaBase() {
    const version = ++previewVersion;
    const nombre = ui.modalName.value.trim();
    ui.modalSave.disabled = true;
    if (!guardarJobId || !nombre) {
      ui.modalPreview.textContent = "Escribe un nombre para preparar la vista previa.";
      return;
    }
    ui.modalPreview.innerHTML = '<span class="reservo-cargando-punto" aria-hidden="true"></span> Preparando vista previa…';
    try {
      const data = await request(`api/reservo/sincronizaciones/${guardarJobId}/bases/previsualizar`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre_personalizado: nombre }),
      });
      if (version !== previewVersion) return;
      ui.modalPreview.innerHTML =
        `<strong class="reservo-preview__nombre">${escapar(data.nombre)}</strong>` +
        `<dl><div><dt>Clínica</dt><dd>${escapar(data.clinica_nombre)} (${escapar(data.clinica_codigo)})</dd></div>` +
        `<div><dt>Tratamiento</dt><dd>${escapar(data.tratamiento_nombre)}</dd></div>` +
        `<div><dt>Período consultado</dt><dd>${escapar(data.fecha_desde)} – ${escapar(data.fecha_hasta)}</dd></div>` +
        `<div><dt>Pacientes en la consulta</dt><dd>${Number(data.total).toLocaleString("es-CL")}</dd></div>` +
        `<div><dt>Pacientes que se guardarán</dt><dd>${Number(data.para_guardar).toLocaleString("es-CL")}</dd></div>` +
        `<div><dt>Excluidos por baja o bloqueo</dt><dd>${Number(data.bloqueados).toLocaleString("es-CL")}</dd></div>` +
        `<div><dt>Sin teléfono</dt><dd>${Number(data.sin_telefono).toLocaleString("es-CL")}</dd></div>` +
        `<div><dt>Teléfono no válido para Chile</dt><dd>${Number(data.telefonos_invalidos).toLocaleString("es-CL")}</dd></div></dl>`;
      ui.modalSave.disabled = !Number(data.para_guardar);
    } catch (error) {
      if (version !== previewVersion) return;
      ui.modalPreview.innerHTML = `<span class="reservo-vacio--error">${escapar(error.message)}</span>`;
    }
  }

  function abrirModalGuardar(jobId) {
    guardarJobId = Number(jobId);
    ui.modal.hidden = false;
    ui.modalName.value = "pacientes_tratamiento";
    ui.modalPreview.textContent = "Escribe un nombre para preparar la vista previa.";
    ui.modalSave.disabled = true;
    prepararVistaPreviaBase();
    ui.modalName.focus();
  }

  function cerrarModalGuardar() {
    ui.modal.hidden = true;
    guardarJobId = null;
    previewVersion++;
  }

  async function guardarBaseReservo() {
    if (!guardarJobId || !ui.modalName.value.trim()) return;
    ui.modalSave.disabled = true;
    try {
      const creada = await request(`api/reservo/sincronizaciones/${guardarJobId}/bases`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre_personalizado: ui.modalName.value.trim() }),
      });
      cerrarModalGuardar();
      const omitidos = Number(creada.telefonos_excluidos || 0);
      mostrarAviso(`Base «${creada.nombre}» · ${Number(creada.total).toLocaleString("es-CL")} guardados · ${Number(creada.bloqueados).toLocaleString("es-CL")} excluidos por baja o bloqueo · ${omitidos.toLocaleString("es-CL")} sin teléfono válido.`, "success");
    } catch (error) {
      ui.modalPreview.innerHTML = `<span class="reservo-vacio--error">${escapar(error.message)}</span>`;
      ui.modalSave.disabled = false;
    }
  }

  async function cargarSincronizaciones() {
    const secuencia = ++syncRequest;
    const params = new URLSearchParams({ pagina: String(syncPage), limite: ui.syncPageSize.value });
    const data = await request(`api/reservo/sincronizaciones?${params}`);
    if (secuencia !== syncRequest) return null;
    syncPage = data.pagina;
    syncPages = data.paginas;
    if (document.activeElement !== ui.syncPage) ui.syncPage.value = String(syncPage);
    ui.syncPage.max = String(syncPages);
    const primero = (syncPage - 1) * data.por_pagina + 1;
    const ultimo = Math.min(syncPage * data.por_pagina, data.total);
    const info = data.total ? `${primero}–${ultimo} de ${data.total.toLocaleString("es-CL")}` : "Sin sincronizaciones";
    if (ui.syncPageInfo.textContent !== info) ui.syncPageInfo.textContent = info;
    $("#reservoHistPrimera").disabled = $("#reservoHistAnterior").disabled = syncPage <= 1;
    $("#reservoHistSiguiente").disabled = $("#reservoHistUltima").disabled = syncPage >= syncPages;
    if (data.activo) iniciarSondeo();
    cerrarConfirmacion(false);
    const filas = data.items || [];
    if (consultaActiva) {
      const actual = filas.find(item => Number(item.id) === Number(consultaActiva));
      if (actual || !data.activo) mostrarConsulta(actual);
    }
    if (!filas.length) {
      ui.syncs.innerHTML = '<tr><td colspan="6" class="reservo-vacio">Todavía no hay sincronizaciones.</td></tr>';
      return data.activo;
    }
    ui.syncs.innerHTML = filas.map((item) => {
      const periodo = `${escapar(item.fecha_desde)} – ${escapar(item.fecha_hasta)}`;
      const conteos = `${Number(item.periodos_completados || 0)}/${Number(item.periodos_total || 0)} tramos · ${Number(item.paginas_consultadas || 0)} páginas · ${Number(item.citas_recibidas || 0)} citas`;
      const progreso = item.estado === "completado" || item.estado === "completado_con_advertencias"
        ? 100 : Math.min(100, Math.round(100 * Number(item.periodos_completados || 0) / Math.max(1, Number(item.periodos_total || 0))));
      const pacientes = `${Number(item.pacientes_unicos || 0)} únicos · ${Number(item.pacientes_nuevos || 0)} nuevos · ${Number(item.pacientes_actualizados || 0)} actualizados`;
      const activa = ["pendiente", "ejecutando"].includes(item.estado);
      const reintentarBoton = (activa || (item.tratamientos || []).some(t => t.nombre))
        ? `<button type="button" class="btn btn--ghost" data-reiniciar="${Number(item.id)}" data-activa="${activa}">Reiniciar consulta</button>` +
          (activa ? `<button type="button" class="btn btn--danger-ghost" data-cancelar="${Number(item.id)}">Cancelar consulta</button>` : "") : "";
      const deshacerBoton = ["completado", "completado_con_advertencias", "error", "cancelado"].includes(item.estado)
        ? `<button type="button" class="btn btn--danger-ghost" data-deshacer="${Number(item.id)}"><i class="fa-solid fa-rotate-left" aria-hidden="true"></i> Deshacer búsqueda</button>` : "";
      const accion = item.estado === "deshecho"
        ? `<small>${Number(item.pacientes_revertidos || 0)} pacientes quitados</small>`
        : `<div class="reservo-acciones">${["completado", "completado_con_advertencias"].includes(item.estado)
          ? `<button type="button" class="btn btn--primary" data-guardar-base="${Number(item.id)}"><i class="fa-solid fa-database" aria-hidden="true"></i> Guardar como base</button>` +
            `<button type="button" class="btn btn--ghost" data-descargar-csv="${Number(item.id)}"><i class="fa-solid fa-download" aria-hidden="true"></i> Descargar CSV</button>` : ""}${reintentarBoton}${deshacerBoton}</div>`;
      return `<tr><td><strong>${escapar(item.clinica_nombre)}</strong><br><small>${periodo}</small></td>` +
        `<td>${escapar(item.tratamiento_nombre || "Tratamiento histórico")}</td>` +
        `<td><span class="reservo-estado ${estadoClase(item.estado)}">${estadoTexto(item.estado)}</span></td>` +
        `<td><div class="reservo-progreso" role="progressbar" aria-label="Tramos completados" aria-valuenow="${progreso}" aria-valuemin="0" aria-valuemax="100"><span style="width:${progreso}%"></span></div><small>${conteos}</small>${item.ultimo_error ? `<p class="reservo-error-detalle">${escapar(item.ultimo_error)}</p>` : ""}</td>` +
        `<td><strong>${pacientes}</strong><br><small>${Number(item.citas_atendidas || 0)} atendidas · ${Number(item.citas_tratamiento || 0)} con tratamiento · ${Number(item.pacientes_duplicados || 0)} duplicados</small></td>` +
        `<td>${accion}</td></tr>`;
    }).join("");
    ui.syncs.querySelectorAll("[data-reiniciar]").forEach(boton =>
      boton.addEventListener("click", () => controlarConsulta(boton.dataset.reiniciar, boton.dataset.activa === "true", true)));
    ui.syncs.querySelectorAll("[data-cancelar]").forEach(boton =>
      boton.addEventListener("click", () => controlarConsulta(boton.dataset.cancelar, true, false)));
    ui.syncs.querySelectorAll("[data-deshacer]").forEach((boton) =>
      boton.addEventListener("click", () => mostrarConfirmacion(boton, {
        titulo: "¿Deshacer esta búsqueda?",
        mensaje: "Se quitarán los pacientes exclusivos de las búsquedas deshechas. Los de búsquedas vigentes se conservarán.",
        accion: "Confirmar deshacer",
        confirmarAccion: (confirmar) => deshacer(boton.dataset.deshacer, confirmar),
      })));
    ui.syncs.querySelectorAll("[data-guardar-base]").forEach((boton) =>
      boton.addEventListener("click", () => abrirModalGuardar(boton.dataset.guardarBase)));
    ui.syncs.querySelectorAll("[data-descargar-csv]").forEach((boton) =>
      boton.addEventListener("click", async () => {
        const id = Number(boton.dataset.descargarCsv);
        boton.disabled = true;
        try {
          await descargarCsv(`api/reservo/sincronizaciones/${id}/pacientes.csv`, `reservo-consulta-${id}.csv`);
          mostrarAviso("CSV descargado con los pacientes que tienen teléfono chileno válido.", "success");
        } catch (error) {
          mostrarAviso(error.message || "No se pudo descargar el CSV.", "error");
        } finally {
          boton.disabled = false;
        }
      }));
    return data.activo;
  }

  function irPaginaHistorial(destino) {
    syncPage = destino;
    ui.syncPage.value = String(destino);
    cargarSincronizaciones().catch((error) => mostrarAviso(error.message, "error"));
  }

  function iniciarSondeo() {
    if (pollTimer) return;
    let actualizando = false;
    pollTimer = setInterval(async () => {
      if (document.hidden || actualizando) return;
      actualizando = true;
      try {
        const activo = await cargarSincronizaciones();
        if (activo === false) {
          clearInterval(pollTimer);
          pollTimer = null;
          await cargarPacientes();
        }
      } catch (error) {
        console.error("[pacientes-reservo.js sondeo]", error);
      } finally {
        actualizando = false;
      }
    }, 5000);
  }

  function parametrosPacientes() {
    const params = new URLSearchParams({ pagina: String(page), por_pagina: ui.pageSize.value });
    if (selectedSyncId) params.set("sincronizacion_id", String(selectedSyncId));
    if (ui.clinicFilter.value) params.set("clinica", ui.clinicFilter.value);
    if (ui.treatmentFilter.value.trim()) params.set("tratamiento", ui.treatmentFilter.value.trim());
    if (ui.fromFilter.value) params.set("desde", ui.fromFilter.value);
    if (ui.toFilter.value) params.set("hasta", ui.toFilter.value);
    if (ui.search.value.trim()) params.set("q", ui.search.value.trim());
    return params;
  }

  async function cargarPacientes() {
    ui.patients.innerHTML = '<tr><td colspan="8" class="reservo-vacio">Cargando pacientes…</td></tr>';
    try {
      const data = await request(`api/reservo/pacientes?${parametrosPacientes()}`);
      pages = Math.max(1, Number(data.paginas || 1));
      page = Math.min(page, pages);
      ui.total.textContent = `${Number(data.total || 0).toLocaleString("es-CL")} paciente(s)`;
      ui.pageInfo.textContent = data.total
        ? `${(page - 1) * Number(data.por_pagina) + 1}–${Math.min(page * Number(data.por_pagina), data.total)} de ${Number(data.total).toLocaleString("es-CL")}`
        : "Sin resultados";
      ui.page.value = String(page);
      ["reservoPrimera", "reservoAnterior"].forEach((id) => { $(`#${id}`).disabled = page <= 1; });
      ["reservoSiguiente", "reservoUltima"].forEach((id) => { $(`#${id}`).disabled = page >= pages; });
      if (!(data.items || []).length) {
        const mensaje = selectedSyncId && ui.syncs.querySelector(".reservo-estado--proceso")
          ? "La consulta está en curso. Los pacientes aparecerán aquí conforme se procesen los tramos."
          : "No hay pacientes para estos filtros.";
        ui.patients.innerHTML = `<tr><td colspan="8" class="reservo-vacio">${mensaje}</td></tr>`;
        return;
      }
      ui.patients.innerHTML = data.items.map((item) =>
        `<tr><td><strong>${escapar(item.paciente_nombre || "—")}</strong></td>` +
        `<td>${escapar(item.paciente_apellido || "—")}</td>` +
        `<td>${escapar(item.paciente_telefono || "—")}</td><td>${escapar(item.clinica_nombre)}</td>` +
        `<td><code>${escapar(item.cliente_uuid_parcial)}</code></td>` +
        `<td>${escapar(item.tratamientos_nombre || "—")}</td>` +
        `<td>${escapar(formatoFecha(item.fecha_ultima_atencion, true))}</td>` +
        `<td>${escapar(formatoFecha(item.ultima_sincronizacion_en))}</td></tr>`).join("");
    } catch (error) {
      ui.patients.innerHTML = `<tr><td colspan="8" class="reservo-vacio reservo-vacio--error">${escapar(error.message)}</td></tr>`;
    }
  }

  [ui.clinic, ui.from, ui.to].forEach(campo => campo.addEventListener("change", () => {
    detenerBusqueda();
    $("#controlesBusqueda").hidden = true;
    mostrarConsulta(null);
    limpiarTratamientos();
  }));
  $("#cancelarBusqueda").addEventListener("click", () => detenerBusqueda());
  $("#reiniciarBusqueda").addEventListener("click", async () => {
    const boton = $("#reiniciarBusqueda");
    boton.disabled = true;
    try {
      if (await detenerBusqueda() !== false && !$("#controlesBusqueda").hidden) consultarTratamientos(true);
    } finally { boton.disabled = false; }
  });
  ui.treatments.addEventListener("change", (evento) => {
    if (evento.target.matches("[data-tratamiento]") &&
        ui.treatments.querySelectorAll("[data-tratamiento]:checked").length > 50) {
      evento.target.checked = false;
      actualizarClinica();
      mostrarAviso("Puedes seleccionar hasta 50 tratamientos por consulta.", "warning");
      return;
    }
    actualizarClinica();
  });
  ui.treatmentSearch.addEventListener("input", () => {
    const query = ui.treatmentSearch.value.trim().toLocaleLowerCase("es");
    ui.treatments.querySelectorAll(".reservo-tratamiento").forEach((row) => {
      row.hidden = !row.textContent.toLocaleLowerCase("es").includes(query);
    });
  });
  ui.selectAll.addEventListener("click", () => {
    const entries = [...ui.treatments.querySelectorAll("[data-tratamiento]")];
    entries.forEach((entry, index) => { entry.checked = index < 50; });
    actualizarClinica();
    if (entries.length > 50) mostrarAviso("Puedes seleccionar hasta 50 tratamientos por consulta.", "warning");
  });
  ui.clearSelection.addEventListener("click", () => {
    ui.treatments.querySelectorAll("[data-tratamiento]").forEach((entry) => { entry.checked = false; });
    actualizarClinica();
  });
  ui.searchTreatments.addEventListener("click", () => consultarTratamientos());
  ui.form.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    if (ui.start.disabled) return;
    ui.start.disabled = true;
    try {
      const trabajo = await request("api/reservo/sincronizaciones", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clinica_codigo: ui.clinic.value, fecha_desde: ui.from.value,
          fecha_hasta: ui.to.value, tratamientos: tratamientosSeleccionados() }),
      });
      mostrarConsulta(trabajo);
      seleccionarConsulta(trabajo.id);
      await cargarSincronizaciones();
      await cargarPacientes();
      mostrarAviso("Consulta iniciada. El progreso se actualizará aquí; no se enviará ningún WhatsApp.", "success");
      iniciarSondeo();
    } catch (error) {
      mostrarAviso(error.message, "error");
    } finally {
      actualizarClinica();
    }
  });
  ui.showAll.addEventListener("click", () => {
    selectedSyncId = null;
    ui.currentQuery.hidden = true;
    page = 1;
    cargarPacientes();
  });
  $("#btnActualizarReservo").addEventListener("click", async () => {
    try { await Promise.all([cargarConfiguracion(), cargarSincronizaciones(), cargarPacientes()]); }
    catch (error) { mostrarAviso(error.message, "error"); }
  });
  $("#btnFiltrarReservo").addEventListener("click", () => { page = 1; cargarPacientes(); });
  ui.search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { page = 1; cargarPacientes(); }, 350);
  });
  ui.pageSize.addEventListener("change", () => { page = 1; cargarPacientes(); });
  ui.syncPageSize.addEventListener("change", () => irPaginaHistorial(1));
  $("#reservoHistPrimera").addEventListener("click", () => irPaginaHistorial(1));
  $("#reservoHistAnterior").addEventListener("click", () => irPaginaHistorial(Math.max(1, syncPage - 1)));
  $("#reservoHistSiguiente").addEventListener("click", () => irPaginaHistorial(Math.min(syncPages, syncPage + 1)));
  $("#reservoHistUltima").addEventListener("click", () => irPaginaHistorial(syncPages));
  ui.syncPage.addEventListener("change", () => {
    const destino = Number.parseInt(ui.syncPage.value, 10);
    irPaginaHistorial(Number.isFinite(destino) ? Math.min(syncPages, Math.max(1, destino)) : syncPage);
  });
  $("#reservoPrimera").addEventListener("click", () => { page = 1; cargarPacientes(); });
  $("#reservoAnterior").addEventListener("click", () => { page = Math.max(1, page - 1); cargarPacientes(); });
  $("#reservoSiguiente").addEventListener("click", () => { page = Math.min(pages, page + 1); cargarPacientes(); });
  $("#reservoUltima").addEventListener("click", () => { page = pages; cargarPacientes(); });
  ui.page.addEventListener("change", () => {
    const destino = Number.parseInt(ui.page.value, 10);
    if (Number.isFinite(destino)) { page = Math.min(pages, Math.max(1, destino)); cargarPacientes(); }
  });
  ui.modalName.addEventListener("input", () => {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(prepararVistaPreviaBase, 300);
  });
  ui.modalSave.addEventListener("click", guardarBaseReservo);
  $("#reservoModalCerrar").addEventListener("click", cerrarModalGuardar);
  $("#reservoModalCancelar").addEventListener("click", cerrarModalGuardar);
  ui.modal.addEventListener("click", (evento) => {
    if (evento.target === ui.modal) cerrarModalGuardar();
  });
  document.addEventListener("keydown", (evento) => {
    if (evento.key === "Escape" && !ui.modal.hidden) cerrarModalGuardar();
  });
  function iniciarRecuperacion() {
    const ruta = "api/v1/recuperacion-pacientes";
    const form = $("#formRecuperacion");
    const clinica = $("#recuperacionClinica");
    const anio = $("#recuperacionAnio");
    const mes = $("#recuperacionMes");
    const consultarTratamientosRec = $("#recuperacionConsultarTratamientos");
    const tratamientosRec = $("#recuperacionTratamientos");
    const herramientasRec = $("#recuperacionTratamientosHerramientas");
    const buscarTratamientoRec = $("#recuperacionBuscarTratamiento");
    const procesar = $("#recuperacionProcesar");
    const aviso = $("#recuperacionAviso");
    const historial = $("#recuperacionSolicitudes");
    const anterior = $("#recuperacionAnterior");
    const siguiente = $("#recuperacionSiguiente");
    const detalle = $("#recuperacionDetalle");
    const titulo = $("#recuperacionDetalleTitulo");
    const estado = $("#recuperacionEstado");
    const revisar = $("#recuperacionRevisar");
    const comparacion = $("#recuperacionComparacion");
    const modoComparacion = $("#recuperacionModoComparacion");
    const panelBasesComparacion = $("#recuperacionBasesComparacion");
    const basesComparacion = $("#recuperacionListaBases");
    const coincidencias = $("#recuperacionCoincidencias");
    const publicar = $("#recuperacionPublicar");
    const abrirBase = $("#recuperacionAbrirBase");
    const descargarBase = $("#recuperacionDescargarCsv");
    const contactoAviso = $("#recuperacionContactosAviso");
    const nombresMes = new Intl.DateTimeFormat("es-CL", { month: "long", timeZone: "UTC" });
    const meses = Array.from({ length: 12 }, (_, i) => nombresMes.format(new Date(Date.UTC(2000, i, 1))));
    const etiquetas = { PENDIENTE: "Pendiente", PROCESANDO: "Procesando", ANALIZADA: "Analizada",
      COMPLETADA: "Completada", SIN_RESULTADOS: "Sin resultados", ERROR: "Error", CANCELADA: "Cancelada" };
    let centros = [];
    let cursores = [null];
    let cursorSiguiente = null;
    let consultaHistorial = 0;
    let enviando = false;
    let consultandoTratamientos = false;
    let tratamientosConsultados = false;
    let versionTratamientos = 0;
    let seleccion = null;
    let codigoSolicitud;
    let secuencia = 0;
    let temporizador;
    const intentos = new Map();

    function periodoActual() {
      const partes = new Intl.DateTimeFormat("en-CA", {
        year: "numeric", month: "numeric", timeZone: "America/Santiago",
      }).formatToParts(new Date());
      return Number(partes.find((p) => p.type === "year").value) * 12
        + Number(partes.find((p) => p.type === "month").value);
    }

    const ultimo = periodoActual() - 1;
    anio.value = String(Math.floor((ultimo - 1) / 12));
    anio.max = String(Math.floor((periodoActual() - 1) / 12));
    mes.replaceChildren(...meses.map((nombre, i) => new Option(nombre, String(i + 1))));
    mes.value = String((ultimo - 1) % 12 + 1);
    const nombreClinica = (codigo) => centros.find((c) => c.clinica_codigo === codigo)?.nombre || codigo;
    const periodo = (fila) => `${meses[fila.mes - 1]} de ${fila.anio}`;
    const criterio = (fila) => fila.meses_inactividad
      ? `Umbral de ${Number(fila.meses_inactividad)} meses`
      : `Sin nueva cita hasta el ${fila.fecha_referencia.split("-").reverse().join("-")}`;
    const activa = (valor) => ["PENDIENTE", "PROCESANDO"].includes(valor);
    const avisar = (texto, tipo = "info") => {
      aviso.textContent = texto;
      aviso.className = `reservo-aviso reservo-aviso--${tipo}`;
    };

    function validarFormulario() {
      const centro = centros.find((c) => c.clinica_codigo === clinica.value);
      const historico = anio.checkValidity() && Number(anio.value) * 12 + Number(mes.value) < periodoActual();
      $("#recuperacionPeriodo").textContent = !historico ? "Selecciona un mes histórico completo."
        : `Se incluirán pacientes atendidos en ${meses[mes.value - 1]} de ${anio.value} sin otra cita posterior hasta el momento de crear la solicitud.`;
      const criteriosValidos = historico && centro;
      const cantidad = tratamientosElegidos().length;
      consultarTratamientosRec.disabled = enviando || consultandoTratamientos || !criteriosValidos;
      procesar.disabled = enviando || consultandoTratamientos || !tratamientosConsultados || !criteriosValidos
        || cantidad > 50;
      $("#recuperacionTratamientosSeleccion").textContent = tratamientosConsultados
        ? (cantidad ? `${cantidad} seleccionados` : "Todos los tratamientos") : "";
      $("#recuperacionSiguientePaso").textContent = !criteriosValidos ? "Completa los datos del paso 1."
        : consultandoTratamientos ? "Esperando la consulta de Reservo."
        : !tratamientosConsultados ? "Consulta los tratamientos para continuar."
        : cantidad > 50 ? "Selecciona como máximo 50 tratamientos."
        : "Cuando termine el análisis podrás revisar cuántos pacientes se pueden publicar.";
    }

    function tratamientosElegidos() {
      return [...tratamientosRec.querySelectorAll("input:checked")].map((opcion) => opcion.value);
    }

    for (const campo of [clinica, anio, mes]) {
      campo.addEventListener("input", () => {
        versionTratamientos++;
        consultandoTratamientos = false;
        tratamientosConsultados = false;
        herramientasRec.hidden = true;
        buscarTratamientoRec.value = "";
        tratamientosRec.textContent = "Consulta los tratamientos nuevamente.";
      });
    }

    consultarTratamientosRec.addEventListener("click", async () => {
      const version = ++versionTratamientos;
      const elegidos = new Set(tratamientosElegidos());
      consultandoTratamientos = true;
      tratamientosConsultados = false;
      herramientasRec.hidden = true;
      buscarTratamientoRec.value = "";
      validarFormulario();
      tratamientosRec.textContent = "Consultando tratamientos en Reservo…";
      try {
        const consulta = await request(`${ruta}/tratamientos`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ clinica_codigo: clinica.value, anio: Number(anio.value), mes: Number(mes.value) }),
        });
        let data;
        while (version === versionTratamientos) {
          data = await request(`${ruta}/tratamientos/${encodeURIComponent(consulta.id)}`);
          if (version !== versionTratamientos) return;
          if (data.estado === "ERROR") throw new Error(data.error || "La consulta de tratamientos falló.");
          if (data.estado === "COMPLETADA") break;
          tratamientosRec.textContent = data.estado === "PENDIENTE" ? "Consulta en cola…"
            : `Consultando Reservo · ${data.paginas} páginas revisadas`;
          await new Promise((resolver) => setTimeout(resolver, 3000));
        }
        if (version !== versionTratamientos) return;
        const opciones = (data.items || []).map((item) => {
          const etiqueta = document.createElement("label");
          etiqueta.className = "reservo-tratamiento";
          const casilla = document.createElement("input");
          casilla.type = "checkbox";
          casilla.value = item.uuid;
          casilla.checked = elegidos.has(item.uuid);
          etiqueta.append(casilla, document.createTextNode(item.nombre));
          return etiqueta;
        });
        tratamientosRec.replaceChildren(...opciones);
        tratamientosConsultados = true;
        herramientasRec.hidden = !opciones.length;
        if (!opciones.length) tratamientosRec.textContent = "No hay tratamientos para este período.";
      } catch (error) {
        if (version === versionTratamientos) tratamientosRec.textContent = error.message;
      } finally {
        if (version === versionTratamientos) {
          consultandoTratamientos = false;
          validarFormulario();
        }
      }
    });

    buscarTratamientoRec.addEventListener("input", () => {
      const termino = buscarTratamientoRec.value.trim().toLocaleLowerCase("es");
      for (const opcion of tratamientosRec.querySelectorAll("label")) {
        opcion.hidden = !opcion.textContent.toLocaleLowerCase("es").includes(termino);
      }
    });
    $("#recuperacionLimpiarTratamientos").addEventListener("click", () => {
      for (const casilla of tratamientosRec.querySelectorAll("input:checked")) casilla.checked = false;
      validarFormulario();
    });

    function conteos(id, datos, campos) {
      $(id).replaceChildren(...Object.entries(campos).filter(([clave]) => datos?.[clave] != null)
        .map(([clave, nombre]) => {
          const li = document.createElement("li");
          li.textContent = `${nombre}: ${Number(datos[clave]).toLocaleString("es-CL")}`;
          return li;
        }));
    }

    async function cargarHistorial(navegacion = cursores) {
      const consulta = ++consultaHistorial;
      anterior.disabled = siguiente.disabled = true;
      try {
        const params = new URLSearchParams({ limite: "10" });
        if (navegacion.at(-1)) params.set("cursor", navegacion.at(-1));
        const data = await request(`${ruta}/solicitudes?${params}`);
        if (consulta !== consultaHistorial) return;
        if (!data.items?.length && navegacion.length > 1) {
          return await cargarHistorial(navegacion.slice(0, -1));
        }
        if (confirmacionActiva && historial.contains(confirmacionActiva.boton)) cerrarConfirmacion(false);
        cursores = navegacion;
        cursorSiguiente = data.siguiente_cursor;
        $("#recuperacionPagina").textContent = `Página ${cursores.length}`;
        historial.innerHTML = (data.items || []).map((fila) =>
          `<tr><td>${escapar(nombreClinica(fila.clinica_codigo))}</td><td>${escapar(periodo(fila))}</td>` +
          `<td>${escapar(criterio(fila))}</td><td data-rec-estado>${escapar(etiquetas[fila.estado] || fila.estado)}</td>` +
          `<td><div class="reservo-acciones"><button class="btn btn--ghost" type="button" data-rec-id="${escapar(fila.solicitud_id)}">Ver detalle</button>` +
          `<button class="btn btn--danger" type="button" data-rec-borrar="${escapar(fila.solicitud_id)}"${activa(fila.estado) ? " disabled" : ""}>Borrar análisis</button></div></td></tr>`
        ).join("") || '<tr><td colspan="5" class="reservo-vacio">Todavía no hay solicitudes.</td></tr>';
      } catch (error) {
        if (consulta === consultaHistorial) avisar(error.message, "error");
      } finally {
        if (consulta === consultaHistorial) {
          anterior.disabled = cursores.length < 2;
          siguiente.disabled = !cursorSiguiente;
        }
      }
    }

    async function consultarDetalle(id, enfocar = false, reintentos = 0) {
      const version = secuencia;
      const url = `${ruta}/solicitudes/${encodeURIComponent(id)}`;
      try {
        const fila = await request(url);
        if (version !== secuencia) return;
        titulo.textContent = `${nombreClinica(fila.clinica_codigo)} · ${periodo(fila)}`;
        codigoSolicitud = fila.clinica_codigo;
        if (enfocar) titulo.focus();
        const avance = fila.progreso;
        const resumen = `${etiquetas[fila.estado] || fila.estado} · ${criterio(fila)}`
          + (avance ? ` · ${avance.tramos} tramos y ${avance.paginas} páginas revisadas` : "");
        if (estado.textContent !== resumen) estado.textContent = resumen;
        for (const boton of historial.querySelectorAll("[data-rec-id]")) {
          if (boton.dataset.recId !== id) continue;
          const filaHistorial = boton.closest("tr");
          filaHistorial.querySelector("[data-rec-estado]").textContent = etiquetas[fila.estado] || fila.estado;
          const borrar = filaHistorial.querySelector("[data-rec-borrar]");
          if (!borrar.dataset.borrando) borrar.disabled = activa(fila.estado);
        }
        if (activa(fila.estado)) {
          temporizador = setTimeout(() => consultarDetalle(id, false), 5000);
          return;
        }
        const resultado = await request(`${url}/resultado`);
        if (version !== secuencia) return;
        if (resultado.error?.detalle) estado.textContent = resultado.error.detalle;
        conteos("#recuperacionConteos", resultado.conteos, { pacientes_analizados: "Pacientes analizados",
          pacientes_inactivos: "Pacientes inactivos", citas_sin_uuid: "Citas sin identificador" });
        revisar.hidden = fila.estado !== "ANALIZADA";
        comparacion.hidden = revisar.hidden;
        descargarBase.hidden = true;
        if (resultado.publicacion_pendiente) {
          abrirBase.hidden = true;
          publicar.hidden = false;
          publicar.textContent = "Reintentar publicación";
          contactoAviso.textContent = "La lista se guardó y falta habilitarla en Base de datos.";
        } else if (resultado.lista_generada_id) {
          publicar.hidden = true;
          abrirBase.href = `pacientes.html?base_reservo=${encodeURIComponent(resultado.lista_generada_id)}`;
          abrirBase.hidden = false;
          descargarBase.dataset.baseId = resultado.lista_generada_id;
          descargarBase.hidden = false;
          contactoAviso.textContent = `Base publicada con ${Number(resultado.contactos_publicados).toLocaleString("es-CL")} pacientes.`;
        } else if (fila.estado === "COMPLETADA") {
          contactoAviso.textContent = "La base publicada ya no está disponible.";
        }
      } catch (error) {
        if (version !== secuencia) return;
        estado.textContent = error.message;
        if (!enfocar && reintentos < 3 && error.message !== "La sesión expiró.") {
          temporizador = setTimeout(() => consultarDetalle(id, false, reintentos + 1),
            5000 * 2 ** (reintentos + 1));
        }
      }
    }

    function abrirSolicitud(id) {
      clearTimeout(temporizador);
      secuencia++;
      seleccion = id;
      detalle.hidden = false;
      titulo.textContent = "Detalle de recuperación";
      estado.textContent = "Consultando solicitud…";
      contactoAviso.textContent = "";
      $("#recuperacionConteos").replaceChildren();
      $("#recuperacionContactos").replaceChildren();
      coincidencias.replaceChildren();
      comparacion.hidden = true;
      comparacion.disabled = false;
      modoComparacion.value = "clinica";
      panelBasesComparacion.hidden = true;
      basesComparacion.replaceChildren();
      revisar.hidden = true;
      revisar.disabled = false;
      publicar.hidden = true;
      publicar.textContent = "Publicar base de pacientes";
      publicar.disabled = false;
      abrirBase.hidden = true;
      abrirBase.removeAttribute("href");
      descargarBase.hidden = true;
      descargarBase.disabled = false;
      consultarDetalle(id, true);
    }

    descargarBase.addEventListener("click", async () => {
      if (!seleccion || descargarBase.hidden || descargarBase.disabled) return;
      const version = secuencia;
      descargarBase.disabled = true;
      try {
        await descargarCsv(`${ruta}/solicitudes/${encodeURIComponent(seleccion)}/pacientes.csv`,
          `recuperacion-base-${descargarBase.dataset.baseId}.csv`);
        avisar("CSV de recuperación descargado.", "success");
      } catch (error) {
        avisar(error.message, "error");
      } finally {
        if (version === secuencia) descargarBase.disabled = false;
      }
    });

    function mostrarBases(bases, marcadas = new Set()) {
      basesComparacion.replaceChildren();
      if (!bases.length) basesComparacion.textContent = "No hay bases disponibles.";
      for (const asignada of [true, false]) {
        const grupo = bases.filter(base => Boolean(base.clinica_codigo) === asignada);
        if (!grupo.length) continue;
        const encabezado = document.createElement("strong");
        encabezado.textContent = `${asignada ? nombreClinica(codigoSolicitud) : "Sin clínica asignada"} (${grupo.length})`;
        basesComparacion.append(encabezado);
        for (const base of grupo) {
          const fila = document.createElement("div");
          fila.className = "reservo-base-comparable";
          const etiqueta = document.createElement("label");
          etiqueta.className = "reservo-tratamiento";
          const opcion = document.createElement("input");
          opcion.type = "checkbox";
          opcion.value = base.id;
          opcion.checked = marcadas.has(opcion.value);
          const nombre = document.createElement("span");
          nombre.textContent = base.nombre;
          etiqueta.append(opcion, nombre);
          fila.append(etiqueta);
          if (!asignada) {
            const boton = document.createElement("button");
            boton.type = "button";
            boton.className = "btn btn--ghost";
            boton.textContent = `Asignar a ${codigoSolicitud}`;
            boton.addEventListener("click", () => mostrarConfirmacion(boton, {
              titulo: "Asignar clínica",
              mensaje: `«${base.nombre}» se incluirá en las comparaciones de ${nombreClinica(codigoSolicitud)} y dejará de aparecer en las demás clínicas.`,
              accion: "Asignar clínica",
              confirmarAccion: async () => {
                cerrarConfirmacion();
                if (!boton.isConnected || comparacion.disabled || panelBasesComparacion.hidden) return;
                const version = secuencia;
                comparacion.disabled = revisar.disabled = true;
                try {
                  const resultado = await request(`${ruta}/solicitudes/${encodeURIComponent(seleccion)}/bases-comparacion/${base.id}/clinica`, { method: "PUT" });
                  if (version !== secuencia) return;
                  base.clinica_codigo = resultado.clinica_codigo;
                  mostrarBases(bases, new Set([...basesComparacion.querySelectorAll("input:checked")].map(i => i.value)));
                  avisar("Clínica asignada a la base.", "success");
                } catch (error) {
                  if (version === secuencia) avisar(error.message, "error");
                } finally {
                  if (version === secuencia) comparacion.disabled = revisar.disabled = false;
                }
              },
            }));
            fila.append(boton);
          }
          basesComparacion.append(fila);
        }
      }
    }

    let cargaBases = 0;
    modoComparacion.addEventListener("change", async () => {
      const carga = ++cargaBases;
      coincidencias.replaceChildren();
      publicar.hidden = true;
      panelBasesComparacion.hidden = modoComparacion.value !== "seleccion";
      if (panelBasesComparacion.hidden) return;
      const version = secuencia;
      basesComparacion.textContent = "Cargando bases…";
      try {
        const bases = await request(`${ruta}/solicitudes/${encodeURIComponent(seleccion)}/bases-comparacion`);
        if (version !== secuencia || carga !== cargaBases) return;
        mostrarBases(bases);
      } catch (error) {
        if (version === secuencia && carga === cargaBases) basesComparacion.textContent = error.message;
      }
    });
    basesComparacion.addEventListener("change", () => {
      coincidencias.replaceChildren();
      publicar.hidden = true;
    });

    async function revisarContactos() {
      if (revisar.disabled || !seleccion) return;
      const version = secuencia;
      const modo = modoComparacion.value;
      const areas = modo === "seleccion"
        ? [...basesComparacion.querySelectorAll("input:checked")].map(input => Number(input.value)) : [];
      if (modo === "seleccion" && !areas.length) {
        contactoAviso.textContent = "Selecciona al menos una base para comparar.";
        return;
      }
      revisar.disabled = true;
      comparacion.disabled = true;
      publicar.hidden = true;
      contactoAviso.textContent = "Revisando contactos…";
      $("#recuperacionContactos").replaceChildren();
      coincidencias.replaceChildren();
      try {
        const url = `${ruta}/solicitudes/${encodeURIComponent(seleccion)}/revision-contactos`;
        let revision = await request(url, { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ modo, areas }) });
        while (version === secuencia && ["PENDIENTE", "PROCESANDO"].includes(revision.estado)) {
          contactoAviso.textContent = revision.estado === "PENDIENTE"
            ? "Comprobación en cola…" : "Comprobando contactos y completando fichas de Reservo…";
          await new Promise(resolve => setTimeout(resolve, 3000));
          if (version !== secuencia) return;
          revision = await request(url);
        }
        if (version !== secuencia) return;
        if (!revision.resultado) throw new Error(revision.error || "No se pudieron comprobar los contactos.");
        const datos = revision.resultado;
        publicar.hidden = !datos.publicacion_disponible;
        contactoAviso.textContent = datos.publicacion_disponible
          ? `Puedes publicar ${Number(datos.conteos.contactos_publicables).toLocaleString("es-CL")} pacientes en ${datos.nombre_propuesto}.`
          : datos.conteos.excluidos_por_bases
            ? "Todos los contactos sin bloqueo figuran como Enviado en las bases comparadas."
            : "No hay contactos disponibles para publicar.";
        conteos("#recuperacionContactos", datos.conteos, { pacientes_inactivos: "Pacientes inactivos",
          sin_ficha_local: "Sin ficha local", telefonos_invalidos: "Teléfonos inválidos",
          atenciones_recientes: "Con una atención más reciente",
          telefonos_compartidos: "Contactos con teléfono compartido", bloqueados: "Bloqueados",
          contactos_sin_bloqueo: "Disponibles antes de comparar",
          excluidos_por_bases: "Excluidos por figurar como Enviado en otras bases",
          contactos_publicables: "Pacientes para publicar" });
        if (datos.comparacion) {
          const { total, bases } = datos.comparacion;
          const resumen = document.createElement("li");
          resumen.textContent = bases.length
            ? `${total.toLocaleString("es-CL")} contactos figuran como Enviado en las bases comparadas.`
            : "No hay bases asociadas a esta clínica para comparar.";
          coincidencias.append(resumen);
          for (const base of bases) {
            const fila = document.createElement("li");
            fila.textContent = `${base.nombre} · ${base.coincidencias.toLocaleString("es-CL")} coincidencias con estado Enviado`;
            coincidencias.append(fila);
          }
        }
      } catch (error) {
        if (version === secuencia) contactoAviso.textContent = error.message;
      } finally {
        if (version === secuencia) revisar.disabled = comparacion.disabled = false;
      }
    }
    revisar.addEventListener("click", revisarContactos);

    publicar.addEventListener("click", async () => {
      if (!seleccion || publicar.disabled) return;
      const id = seleccion;
      const version = secuencia;
      publicar.disabled = revisar.disabled = true;
      contactoAviso.textContent = "Publicando base…";
      try {
        await request(`${ruta}/solicitudes/${encodeURIComponent(id)}/publicar`, { method: "POST" });
        if (version !== secuencia) return;
        abrirSolicitud(id);
        cargarHistorial();
      } catch (error) {
        if (version !== secuencia) return;
        contactoAviso.textContent = error.message;
        publicar.disabled = revisar.disabled = false;
      }
    });

    form.addEventListener("input", validarFormulario);
    form.addEventListener("submit", async (evento) => {
      evento.preventDefault();
      validarFormulario();
      if (procesar.disabled) return;
      const body = JSON.stringify({ clinica_codigo: clinica.value, anio: Number(anio.value),
        mes: Number(mes.value),
        tratamientos: tratamientosElegidos() });
      if (!intentos.has(body)) {
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        intentos.set(body, Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(""));
      }
      enviando = true;
      validarFormulario();
      avisar("Registrando solicitud…");
      try {
        const fila = await request(`${ruta}/solicitudes`, { method: "POST", body,
          headers: { "Content-Type": "application/json", "Idempotency-Key": intentos.get(body) } });
        intentos.delete(body);
        avisar("Solicitud registrada.", "success");
        abrirSolicitud(fila.solicitud_id);
        await cargarHistorial([null]);
      } catch (error) {
        avisar(error.message, "error");
      } finally {
        enviando = false;
        validarFormulario();
      }
    });
    async function borrarAnalisis(boton) {
      const id = boton.dataset.recBorrar;
      boton.disabled = true;
      boton.dataset.borrando = "true";
      cerrarConfirmacion(false);
      try {
        await request(`${ruta}/solicitudes/${encodeURIComponent(id)}`, { method: "DELETE" });
        if (seleccion === id) {
          clearTimeout(temporizador);
          secuencia++;
          seleccion = null;
          detalle.hidden = true;
        }
        avisar("Análisis borrado.", "success");
        await cargarHistorial();
      } catch (error) {
        delete boton.dataset.borrando;
        boton.disabled = false;
        boton.focus();
        avisar(error.message, "error");
      }
    }

    historial.addEventListener("click", (evento) => {
      const borrar = evento.target.closest("[data-rec-borrar]");
      if (borrar && !borrar.disabled) {
        mostrarConfirmacion(borrar, {
          titulo: "¿Borrar este análisis?",
          mensaje: "Se eliminarán el análisis y su resultado del historial. La base publicada se conserva.",
          accion: "Confirmar borrado",
          confirmarAccion: () => borrarAnalisis(borrar),
        });
        return;
      }
      const boton = evento.target.closest("[data-rec-id]");
      if (boton) abrirSolicitud(boton.dataset.recId);
    });
    anterior.addEventListener("click", () => cargarHistorial(cursores.slice(0, -1)));
    siguiente.addEventListener("click", () => cargarHistorial([...cursores, cursorSiguiente]));
    $("#recuperacionActualizar").addEventListener("click", () => {
      cargarHistorial(cursores);
      if (seleccion) abrirSolicitud(seleccion);
    });
    request(`${ruta}/clinicas`).then((data) => {
      centros = data.items || [];
      clinica.replaceChildren(new Option("Selecciona una clínica", ""),
        ...centros.map((c) => new Option(c.nombre, c.clinica_codigo)));
      validarFormulario();
      return cargarHistorial();
    }).catch((error) => {
      avisar(error.message, "error");
      historial.innerHTML = '<tr><td colspan="5" class="reservo-vacio">No se pudo cargar el historial.</td></tr>';
    });
  }

  iniciarRecuperacion();
  (async function iniciar() {
    try {
      await cargarConfiguracion();
      await Promise.all([cargarSincronizaciones(), cargarPacientes()]);
    } catch (error) {
      mostrarAviso(error.message || "No se pudo cargar Pacientes Reservo.", "error");
    }
  })();
})();
