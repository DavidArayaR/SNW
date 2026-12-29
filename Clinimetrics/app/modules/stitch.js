const views={
  "Planilla de gastos":["table_chart","Registro diario de gastos"],
  "Reportes":["summarize","Reportes"],
  "Historial de cambios":["history","Historial de cambios",true],
  "Categorías":["category","Categorías",true],
  "Usuarios e invitaciones":["group","Usuarios e invitaciones",true],
  "Configuración":["settings","Configuración",true]
};
function action(label,icon,fn,primary=false){
  const b=button(label,fn);
  b.dataset.icon=icon;
  const compact={"Nueva regla de envío":"Regla","Agregar centro":"Centro","Nuevo gasto recurrente":"Nueva","Invitar usuario":"Invitar","Nueva categoría":"Nueva","Guardar cambios":"Guardar","Exportar bitácora CSV":"CSV","Actualizar registros":"Actualizar"};
  if(compact[label])b.dataset.short=compact[label];
  if(primary)b.className="primary";
  $("#actions").append(b);return b;
}
function timeCL(value){
  return new Date(value).toLocaleString("es-CL",{timeZone:"America/Santiago",hour12:false,
    year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"}).replaceAll("-","/");
}
function teamView(chosen,current){
  const base="centers/"+chosen.id;
  panel.hidden=false;
  let revision=0;
  function makeTable(title,fields){
    const card=node("section"),wrap=node("div",null,"scroll"),table=node("table");
    const header=table.createTHead().insertRow();
    for(const label of fields)header.append(node("th",label));
    wrap.append(table);card.append(node("h3",title),wrap);
    return {card,body:table.createTBody()};
  }
  async function load(){
    const ticket=++revision;
    try{
      const data=await get(base+"/team");
      if(current!==generation||ticket!==revision)return;
      const members=makeTable("Miembros del equipo · "+chosen.code,["Nombre","Correo","Rol","Estado","Acciones"]);
      for(const user of data.members){
        const row=members.body.insertRow();
        for(const val of [user.name,user.email,roles[user.role]])row.insertCell().textContent=val;
        row.insertCell().append(node("span",user.active?"Activo":"Inactivo",user.active?"pill success":"pill"));
        const actions=row.insertCell();
        if(demoMode)actions.textContent="—";
        else if(user.id===profile.id)actions.textContent="Mi cuenta";
        else actions.append(button("Revocar acceso",async()=>{
          if(!confirm("¿Revocar el acceso de "+user.name+" a "+chosen.code+"?"))return;
          try{await write(base+"/members/"+user.id,undefined,"DELETE");await load()}catch{}
        }));
      }
      const pending=makeTable("Invitaciones pendientes",["Correo","Rol","Vencimiento","Estado","Acciones"]);
      for(const invite of data.invitations){
        const row=pending.body.insertRow();
        for(const val of [invite.email,roles[invite.role],timeCL(invite.expires)])row.insertCell().textContent=val;
        row.insertCell().append(node("span",invite.expired?"Vencida":"Pendiente","pill warn"));
        const actions=row.insertCell();
        if(!demoMode)for(const [name,verb] of [["Reenviar","resend"],["Cancelar","cancel"]]){
          actions.append(button(name,async()=>{
            if(!confirm("¿"+name+" la invitación de "+invite.email+" para todas sus clínicas?"))return;
            try{await write("invitations/"+invite.id+"/"+verb,{});await load()}catch{}
          }));
        }
      }
      if(!data.invitations.length)pending.card.append(node("p","No hay invitaciones pendientes."));
      mobileRows(members.body.parentElement);mobileRows(pending.body.parentElement);
      const active=data.members.filter(u=>u.active);
      const layout=node("div",null,"masterDetail");
      layout.append(members.card,pending.card);
      panel.replaceChildren(viewMetrics([
        ["Usuarios activos",active.length,chosen.code],
        ["Invitaciones pendientes",data.invitations.filter(i=>!i.expired).length,"Vigencia de 48 horas"],
        ["Administradores",active.filter(u=>u.role==="admin").length,"Acceso administrativo"],
        ["Editores",active.filter(u=>u.role==="editor").length,"Edición de planilla"]
      ]),layout);
    }catch{
      if(current===generation)panel.textContent="No se pudo consultar el equipo. Comprueba la versión del servidor.";
    }
  }
  panel.refresh=load;
  load();
}

function mobileRows(table){
  const labels=Array.from(table.tHead.rows[0].cells,cell=>cell.textContent);
  table.classList.add("responsiveTable");
  for(const row of table.tBodies[0].rows){
    for(const cell of row.cells)cell.dataset.label=labels[cell.cellIndex]||"Acciones";
  }
}

function displayCode(value){
  const names={
    manual:"Manual",import:"Importación",recurring:"Recurrente",snw:"SNW",meta:"Meta API",admin:"Administración",
    catalog:"Catálogo",categories:"Categorías",channels:"Canales",subcategories:"Subcategorías",
    centers:"Clínicas",schedule:"Programación",movement:"Movimiento",invitation:"Invitación",
    membership:"Acceso",period:"Periodo",note:"Nota",budget:"Presupuesto",recurrence:"Recurrencia",
    create:"Creación",update:"Actualización",status:"Estado",description:"Descripción",move:"Traslado",
    arrival:"Recepción",invite:"Invitación",cancel:"Cancelación",resend:"Reenvío",revoke:"Revocación",
    cut_amount:"Pagado",payable:"Por pagar",confirm:"Confirmación",estimate:"Estimación",
    configure:"Configuración",reverse:"Reversión",toggle:"Cambio de estado",activate:"Activación",
    sent:"Enviado",sending:"En proceso",failed:"Fallido",uncertain:"Entrega por verificar"
  };
  return Object.hasOwn(names,value)?names[value]:value;
}

function settingsView(chosen){
  panel.hidden=false;panel.className="settingsGrid";
  $("#message").textContent="Parámetros regionales de Chile, comportamiento de la planilla colaborativa y seguridad";
  const region=node("section"),sheet=node("section"),security=node("section");
  region.append(node("h3","Configuración regional"));
  sheet.append(node("h3","Planilla diaria y colaboración"));
  security.append(node("h3","Seguridad y retención de auditoría"));
  const item=(box,label,value)=>{
    const line=node("div",null,"setting");
    line.append(node("span",label),node("b",value));box.append(line);
  };
  const appearance=control(region,"Tema de la interfaz","appearance","select");
  for(const [key,name] of [["system","Según el sistema"],["light","Claro"],["dark","Oscuro"]])appearance.add(new Option(name,key));
  appearance.value=financeTheme.preference;
  appearance.onchange=()=>financeTheme.choose(appearance.value);
  item(region,"Idioma","Español de Chile (es-CL)");
  item(region,"Moneda","CLP · Peso chileno");
  item(region,"Zona horaria","America/Santiago");
  item(region,"Formato de fecha","DD/MM/AAAA");
  item(sheet,"Clínica seleccionada",chosen.code);
  item(sheet,"Bloqueo por celda","30 segundos");
  item(sheet,"Renovación automática","Cada 10 segundos");
  const compact=control(sheet,"Filas compactas","compact","checkbox",document.body.classList.contains("compact"));
  if(!demoMode)action("Guardar cambios","fact_check",async()=>{
    try{await savePreferences();$("#message").textContent="Preferencias guardadas en tu cuenta."}
    catch{$("#notice").textContent="No se pudieron guardar las preferencias."}
  },true);
  compact.onchange=()=>document.body.classList.toggle("compact",compact.checked);
  item(security,"Duración de sesión","8 horas");
  item(security,"Vigencia de invitaciones","48 horas");
  item(security,"Permiso actual",roles[chosen.role]);
  security.append(button("Ver historial de cambios",()=>location.hash="Historial de cambios"));
  panel.append(region,sheet,security);
  if(demoMode)panel.append(examples.densitySample(chosen.id));
  else if(profile.global_admin){
    const system=node("section");
    panel.append(system);
    systemSettings(system);
  }
}
