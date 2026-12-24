window.montarCliniMetrics = function (panel, authHeaders, toast) {
  const $ = s => panel.querySelector(s);
  const campo = (titulo, nombre, tipo = "text", attrs = "") =>
    `<label class="config-campo">${titulo}<input name="${nombre}" type="${tipo}" ${attrs}></label>`;
  const boton = (accion, texto, clase = "ghost") =>
    `<button type="button" class="btn btn--${clase}" data-cm="${accion}">${texto}</button>`;
  const estados = {pendiente:"Pendiente", procesando:"En proceso", sincronizado:"Sincronizado",
    reintento:"Reintento programado", error:"Error", revision:"Requiere revisión"};
  panel.innerHTML = `
    <section class="panel config-seccion">
      <div class="panel__head"><h2>Integración CliniMetrics</h2><strong id="cmActivo"></strong></div>
      <fieldset disabled>
        <label><input name="activo" type="checkbox"> Sincronizar gastos automáticamente</label>
        <div class="cm-grid">
          ${campo("URL de CliniMetrics","url","url",'placeholder="https://finanzas.ejemplo.cl"')}
          ${campo("Token de integración","token","password",'autocomplete="new-password" maxlength="4096"')}
          ${campo("Frecuencia en minutos","minutos","number",'min="1" max="1440" required')}
          ${campo("Inicio del histórico","desde","date")}
          ${campo("Pesos por dólar (solo USD)","cambio","number",'step="0.000001" min="0.000001"')}
        </div>
        <h3>Referencias de clínicas</h3>
        <p class="field__hint">Usa la referencia SNW de cada centro en CliniMetrics. Deja vacías las que quieras revisar antes de enviar.</p>
        <div id="cmMapa" class="cm-grid"></div>
        <div class="cm-fila">${boton("guardar","Guardar integración","primary")}${boton("probar","Probar conexión")}
          <small>La prueba usa la URL guardada y solo verifica la ruta HTTPS.</small></div>
      </fieldset>
    </section>
    <section class="panel config-seccion">
      <div class="panel__head"><h2>Gastos de WhatsApp según Meta</h2>${boton("actualizar","Actualizar")}</div>
      <div class="cm-cuerpo">
        <p class="field__hint">Cada día se suma todo el gasto del número de la clínica, incluidas pruebas y mensajes externos a SNW. El costo unitario es el promedio diario. Meta puede actualizar los importes.</p>
        <div id="cmControl" class="cm-fila" role="status">Cargando…</div>
        <div class="cm-grid" id="cmFiltros">
          <label class="config-campo">Clínica<select name="centro"><option value="">Todas</option></select></label>
          <label class="config-campo">Estado<select name="estado"><option value="">Todos</option></select></label>
          ${campo("Desde","inicio","date")}${campo("Hasta","hasta","date")}
        </div>
        <div class="cm-fila">${boton("manual","Sincronizar ahora","primary")}${boton("historico","Sincronizar histórico")}${boton("reintentar","Reintentar errores")}</div>
        <p class="field__hint">Se procesan la clínica y fechas elegidas. Sin fechas se usa hoy o, para el histórico, la fecha inicial guardada. El estado solo filtra la vista. Reintentar abarca todas las clínicas.</p>
        <div id="cmResumen" class="cm-grid"></div>
        <div class="cm-tabla"><table><thead><tr><th>Fecha</th><th>Clínica</th><th>Origen</th><th>Categoría</th><th>Mensajes</th><th>Promedio CLP</th><th>Total CLP</th><th>Estado</th><th>Rev.</th><th>Última sincronización</th><th>Acciones</th></tr></thead><tbody></tbody></table></div>
        <div class="cm-fila">${boton("anterior","Anterior")}<span id="cmPagina"></span>${boton("siguiente","Siguiente")}</div>
        <details><summary>Historial de procesos y mensajes sin movimiento · Todas las clínicas</summary><div id="cmTareas"></div></details>
      </div>
    </section>
    <dialog class="panel"><div class="panel__head"><h2></h2>${boton("cerrar","Cerrar")}</div><div class="cm-cuerpo"></div></dialog>`;
  const input = nombre => $('[name="'+nombre+'"]');
  const btn = accion => $('[data-cm="'+accion+'"]');
  const dialog = $("dialog");
  const crear = (padre, tipo, texto) => {
    const e = document.createElement(tipo);
    e.textContent = texto ?? "—";
    padre.append(e);
    return e;
  };
  const fecha = iso => iso ? new Date(iso+"Z").toLocaleString("es-CL",{timeZone:"America/Santiago"}) : "—";
  const pesos = n => "$"+BigInt(n || 0).toLocaleString("es-CL");
  let pagina = 1, config, timer, turno = 0;
  for (const [k,v] of Object.entries(estados)) input("estado").add(new Option(v,k));

  async function pedir(path, body, method = "POST") {
    const r = await fetch("api/clinimetrics/"+path,{method:body ? method : "GET",
      headers:authHeaders({"Content-Type":"application/json"}),cache:"no-store",
      body:body ? JSON.stringify(body) : undefined});
    const data = await r.json().catch(()=>null);
    if (!r.ok || !data) throw Error(typeof data?.detail==="string" ? data.detail : "No se pudo completar la operación de CliniMetrics.");
    return data;
  }
  async function cargar() {
    config = await pedir("config");
    for (const k of ["url","minutos","desde","cambio"]) input(k).value = config[k] ?? "";
    input("activo").checked = config.activo;
    $("#cmActivo").textContent = config.activo ? "Activa" : "Desactivada";
    input("token").placeholder = config.token_guardado ? "Guardado · dejar vacío para conservar" : "Sin token";
    $("#cmMapa").replaceChildren();
    const seleccion = input("centro").value;
    input("centro").length = 1;
    for (const [k,v] of Object.entries(config.centros)) {
      const label = crear($("#cmMapa"),"label",v+" ("+k+")");
      label.className = "config-campo";
      const el = crear(label,"input","");
      el.type = "text";
      el.dataset.codigo = k;
      el.value = config.clinicas[k] || "";
      input("centro").add(new Option(v,k));
    }
    input("centro").value = seleccion;
    $("fieldset").disabled = false;
  }
  function rango() {
    return {centro:input("centro").value || null,desde:input("inicio").value || null,hasta:input("hasta").value || null};
  }
  async function actualizar() {
    clearTimeout(timer);
    const id = ++turno;
    if (!config) await cargar();
    const q = new URLSearchParams({pagina});
    for (const [k,v] of Object.entries({...rango(),estado:input("estado").value})) if (v) q.set(k,v);
    const {resumen:s,control:c,grupos,tareas,motivos} = await pedir("estado?"+q);
    if (id!==turno) return;
    $("#cmControl").textContent = [c.error || c.conexion || "Sin comprobar","Último movimiento aceptado · "+fecha(c.ultima),
      "Próxima consulta · "+fecha(config.activo && c.proxima)].join("   /   ");
    const resumen = $("#cmResumen");
    resumen.replaceChildren();
    for (const [titulo,n] of Object.entries({"Sincronizados":s.sincronizados,"Pendientes":s.pendientes,"Errores":s.errores,
      "En revisión":s.revision,"Mensajes contabilizados":s.mensajes,"Sincronizado":pesos(s.importe),"Saldo por sincronizar":pesos(s.por_enviar)}))
      crear(crear(resumen,"div",titulo),"strong",n || 0);
    const tabla = $("tbody");
    tabla.replaceChildren();
    if (!grupos.length) crear(crear(tabla,"tr",""),"td","Sin movimientos para estos filtros.").colSpan=11;
    for (const g of grupos) {
      const fila = crear(tabla,"tr","");
      for (const x of [g.fecha,g.centro,g.origen,g.categoria,g.cantidad,g.unitario.replace(/\.?0+$/,""),pesos(g.total),
        g.error==="HISTORICO_LOCAL" ? "Revisar gasto local anterior" : estados[g.estado],g.revision,fecha(g.sincronizado)]) crear(fila,"td",x);
      const celda = crear(fila,"td","");
      celda.dataset.ref = g.referencia;
      celda.innerHTML = boton("detalle","Ver detalle")+boton("historial","Ver historial")+
        (g.origen==="Meta" && ["error","revision","reintento"].includes(g.estado) && g.revision ? boton("reintentar","Reintentar") : "");
    }
    $("#cmPagina").textContent = "Página "+pagina+" de "+Math.max(1,Math.ceil(s.total/25));
    btn("anterior").disabled = pagina===1;
    btn("siguiente").disabled = pagina*25>=s.total;
    const t = $("#cmTareas");
    t.replaceChildren();
    for (const m of motivos) crear(t,"p",[m.centro,m.motivo,m.cantidad+" mensajes"].join(" · "));
    for (const j of tareas) crear(t,"p",["#"+j.id,j.tipo,j.centro,j.desde,j.hasta,j.estado,j.error,j.revisados+" mensajes"].filter(Boolean).join(" · "));
    if (config.activo && panel.isConnected && !panel.hidden)
      timer=setTimeout(()=>{if (panel.isConnected && !panel.hidden) panel.abrir();},15000);
  }
  panel.abrir = () => actualizar().catch(e=>{ $("#cmControl").textContent=e.message; toast(e.message,"error"); });
  $("#cmFiltros").onchange=()=>{ pagina=1; panel.abrir(); };
  panel.addEventListener("click",async e=>{
    const b = e.target.closest("[data-cm]");
    if (!b) return;
    const a = b.dataset.cm, ref = b.parentNode.dataset.ref;
    if (a==="cerrar") return dialog.close();
    b.disabled = true;
    try {
      if (a==="guardar") {
        if (![...$("fieldset").querySelectorAll("input")].every(x=>x.reportValidity())) return;
        const clinicas = {};
        for (const x of panel.querySelectorAll("[data-codigo]")) if(x.value.trim()) clinicas[x.dataset.codigo]=x.value.trim();
        const token = input("token").value;
        input("token").value="";
        await pedir("config",{activo:input("activo").checked,url:input("url").value.trim(),minutos:Number(input("minutos").value),
          desde:input("desde").value || null,cambio:input("cambio").value || null,clinicas,token},"PUT");
        await cargar();
        toast("Integración guardada.");
      } else if (a==="probar") toast((await pedir("probar",{})).mensaje);
      else if (a==="manual" || a==="historico") toast("Proceso en cola #"+(await pedir("sincronizar",{tipo:a,...rango()})).id);
      else if (a==="reintentar") {
        const r=await pedir("reintentar"+(ref?"?referencia="+encodeURIComponent(ref):""),{});
        toast(r.actualizado || !ref ? "Reintento solicitado." : "Requiere revisión manual.");
      } else if (a==="detalle" || a==="historial") {
        const d=await pedir("grupos/"+encodeURIComponent(ref));
        const cuerpo=$("dialog .cm-cuerpo");
        $("dialog h2").textContent=b.textContent;
        cuerpo.replaceChildren();
        crear(cuerpo,"p",ref);
        if (a==="detalle") {
          for (const [k,v] of Object.entries(d.grupo)) crear(cuerpo,"p",k+" · "+(v ?? "—"));
          if (d.grupo.origen==="Meta") crear(cuerpo,"p","El importe original es el total diario comunicado por Meta en la moneda de la cuenta.");
          else crear(cuerpo,"p","Registros locales (primeros 100) · "+d.registros.join(", "));
        } else for (const h of d.historial) {
          crear(cuerpo,"strong","Revisión "+h.revision+" · "+estados[h.estado]+" · "+h.intentos+" intentos");
          crear(cuerpo,"p",[h.error,"Último intento "+fecha(h.intento),"Próximo "+fecha(h.proximo)].filter(Boolean).join(" · "));
          crear(cuerpo,"pre",JSON.stringify(JSON.parse(h.contenido),null,2));
        }
        dialog.showModal();
        return;
      } else if (a==="anterior") pagina--;
      else if (a==="siguiente") pagina++;
      await actualizar();
    } catch(err) { toast(err.message,"error"); }
    finally { if (!["anterior","siguiente"].includes(a)) b.disabled=false; }
  });
};
