async function metaSettings(root){
  const status=node("p"),heading=node("h3","Meta API · Costos de WhatsApp");
  status.setAttribute("role","status");
  root.replaceChildren(heading,status);
  let data;
  try{data=await get("meta")}
  catch{status.textContent="No se pudo cargar Meta API. Comprueba que esté aplicada la migración 013.";return}
  if(!root.isConnected)return;
  const messages={
    STALE_VERSION:"Otro administrador cambió la configuración. Recarga la página.",
    META_TOKEN:"Ingresa un token válido sin espacios para activar las consultas.",
    META_ACCOUNTS:"Vincula al menos una cuenta de una clínica activa.",
    META_KEY:"El servicio no puede acceder al cifrado del token.",
    META_RANGE:"Selecciona un máximo de 31 días.",
    META_BUSY:"Hay otra consulta en curso. Vuelve a probar en un momento.",
    DUPLICATE:"Este WABA ID ya está vinculado.",
    INVALID_INPUT:"Revisa los campos y las fechas.",
    TOKEN:"Token inválido o vencido",
    PERMISSION:"Falta acceso a la cuenta o al permiso de administración",
    ACCOUNT:"Revisa el WABA ID, la versión y los permisos",
    CURRENCY:"Moneda sin confirmar",
    NETWORK:"Meta no respondió correctamente",
    LIMIT:"Límite de consultas o resultados",
    KEY:"No se pudo leer el token",
    FORMAT:"Respuesta incompleta de Meta"
  };
  const outcomes={
    CREATED:"Nuevo gasto",UPDATED:"Actualizado",UNCHANGED:"Sin cambios",ZERO:"Sin cargo",
    NOT_CLP:"Moneda distinta de CLP",CATALOG:"Revisa la categoría y el canal",
    NO_ADMIN:"Revisa los permisos del administrador",CLOSED:"Período cerrado",
    OVERLAP:"Ya hay gastos de otra fuente para este día",REVIEW:"Revisar importe o asociación",
    MAPPING:"Cambió la cuenta vinculada",AMOUNT:"Importe fuera de rango"
  };
  const form=node("form"),fields=node("div",null,"metaControls");
  form.autocomplete="off";
  const token=control(form,"Token del usuario del sistema","meta_token","password");
  token.autocomplete="new-password";token.maxLength=4096;
  const version=control(fields,"Versión de Graph API","meta_version");
  version.required=true;version.pattern="v[1-9][0-9]{0,2}\\.[0-9]{1,2}";
  const hourly=control(fields,"Actualizar la planilla cada hora","meta_enabled","checkbox",false);
  const clear=control(fields,"Eliminar token guardado","meta_clear","checkbox",false);
  const save=node("button","Guardar Meta API","primary"),summary=node("p");
  form.append(fields,save,summary,status);
  const list=node("div"),resultLabel=node("p"),query=node("form",null,"metaControls");
  const today=Object.fromEntries(new Intl.DateTimeFormat("en-CA",{timeZone:"America/Santiago",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts().map(p=>[p.type,p.value]));
  const date=[today.year,today.month,today.day].join("-");
  const start=control(query,"Costos desde","meta_start","date",date);
  const end=control(query,"Hasta","meta_end","date",date);
  start.required=end.required=true;
  start.max=end.max=date;start.min="1971-01-01";
  start.oninput=()=>{end.min=start.value;if(end.value<start.value)end.value=start.value};
  const test=node("button","Probar conexiones");
  const sync=node("button","Actualizar planilla","primary");
  query.append(test,sync);
  const add=node("form",null,"metaControls"),mappingStatus=node("p");
  mappingStatus.setAttribute("role","status");
  const waba=control(add,"WABA ID","waba");
  waba.required=true;waba.pattern="[0-9]{5,32}";waba.inputMode="numeric";waba.maxLength=32;
  const clinic=control(add,"Clínica","clinic","select");
  clinic.required=true;
  for(const c of profile.centers)clinic.add(new Option(c.code,c.id));
  const system=control(add,"Sistema","system","select");
  for(const name of ["CRM","SNW"])system.add(new Option(name,name));
  add.append(node("button","Vincular cuenta"));
  root.append(node("p","La actualización horaria revisa hoy y ayer en Chile. Registra el costo diario de cada cuenta en Por pagar, solo en CLP y sin agregar IVA. Probar conexiones solo consulta. Actualizar planilla aplica el intervalo seleccionado."),
    form,node("h3","Cuentas del portafolio"),node("p","Se consulta la cuenta completa en su moneda original."),
    query,resultLabel,list,add,mappingStatus);
  function render(result){
    list.replaceChildren();
    resultLabel.textContent=result?"Consumo informado por Meta · "+result.start+" a "+result.end:
      data.accounts.length+" cuentas activas · Sin consultar";
    for(const account of data.accounts){
      const line=node("div",null,"metaAccount"),label=node("div"),output=node("output");
      label.append(node("strong",account.clinic+" · "+account.system),node("small","WABA "+account.waba));
      const row=result?.rows.find(r=>r.waba===account.waba&&r.clinic===account.clinic&&r.system===account.system);
      if(row?.error){
        output.dataset.error="true";output.textContent=messages[row.error]||"No disponible";
      }else if(row){
        const value=row.cost===null?"Sin datos":new Intl.NumberFormat("es-CL",{maximumFractionDigits:10}).format(row.cost)+" "+row.currency+" · "+row.volume+" mensajes";
        output.textContent="Conectada · "+value;
        if(row.issue)output.append(node("small",outcomes[row.issue]));
        if(row.changes){
          const entries=Object.entries(row.changes);
          const details=node("details");
          const modified=entries.filter(([,state])=>["CREATED","UPDATED"].includes(state)).length;
          const pending=entries.filter(([,state])=>!["CREATED","UPDATED","UNCHANGED","ZERO"].includes(state)).length;
          details.append(node("summary",modified+" cambios · "+pending+" por revisar"));
          for(const [day,state] of entries)details.append(node("small",day+" · "+outcomes[state]));
          output.append(details);
        }
      }else output.textContent="Sin probar";
      line.append(label,output,button("Desvincular",()=>{
        if(confirm("¿Desvincular "+account.clinic+" · "+account.system+"? Se detendrán las futuras consultas de esta cuenta."))changeAccount("/"+account.waba,"DELETE",{});
      }));
      list.append(line);
    }
  }
  function update(){
    clear.checked=false;clear.disabled=!data.has_token;
    version.value=data.api_version;hourly.checked=data.enabled;hourly.disabled=false;
    token.disabled=false;token.value="";token.placeholder=data.has_token?"Guardado · deja vacío para conservar":"Pega el token de Meta";
    summary.textContent=(data.has_token?"Token guardado":"Sin token")+" · "+(data.enabled?"Consulta horaria activa":"Consulta automática desactivada")
      +(data.last?" · Última consulta "+timeCL(data.last):"")+(data.next?" · Próxima "+timeCL(data.next):"");
    render(data.result);
  }
  clear.onchange=()=>{
    token.disabled=hourly.disabled=clear.checked;
    if(clear.checked){token.value="";hourly.checked=false}
  };
  let busy=false;
  async function perform(target,fn){
    if(busy)return;
    busy=true;
    const inputs=root.querySelectorAll("button:not(:disabled),input:not(:disabled),select:not(:disabled)");
    inputs.forEach(el=>el.disabled=true);
    target.textContent="Procesando…";
    try{await fn()}
    catch(e){target.textContent=messages[e.code]||"No se pudo completar la operación."}
    finally{inputs.forEach(el=>el.disabled=false);clear.disabled=!data.has_token;busy=false}
  }
  form.onsubmit=e=>{
    e.preventDefault();
    if(clear.checked&&!confirm("¿Eliminar el token de Meta y detener las consultas?"))return;
    perform(status,async()=>{
      data=await requestJSON("meta","PUT",{version:data.version,api_version:version.value,token:token.value.trim(),enabled:hourly.checked,clear_token:clear.checked});
      update();status.textContent="Configuración de Meta guardada.";
    });
  };
  query.onsubmit=e=>{
    e.preventDefault();
    if(!data.has_token||token.value||version.value!==data.api_version||clear.checked){
      status.textContent="Guarda el token y la versión antes de probar las conexiones.";return;
    }
    const write=e.submitter===sync;
    perform(status,async()=>{
      const result=await requestJSON(write?"meta/sync":"meta/test","POST",{start:start.value,end:end.value});
      render(result);
      if(write)await panel.refreshSheet?.();
      const changes=result.rows.flatMap(r=>Object.values(r.changes||{}));
      status.textContent=write?"Gastos nuevos "+changes.filter(k=>k==="CREATED").length+" · Actualizados "+changes.filter(k=>k==="UPDATED").length+". Revisa el detalle por cuenta.":
        result.rows.filter(r=>!r.error).length+" de "+result.rows.length+" conexiones correctas.";
    });
  };
  function changeAccount(path,method,payload){
    perform(mappingStatus,async()=>{
      await requestJSON("gmail/accounts"+path,method,payload);
      data.accounts=(await get("meta")).accounts;
      render(null);waba.value="";mappingStatus.textContent="Cuentas actualizadas.";

    });
  }
  add.onsubmit=e=>{
    e.preventDefault();
    changeAccount("","POST",{waba:waba.value,center:+clinic.value,system:system.value});
  };
  update();
}
