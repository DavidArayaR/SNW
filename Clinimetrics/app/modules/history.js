const auditFilters={};
async function historyView(chosen,current){
  const filters=node("form",null,"fields"),state=auditFilters[chosen.id]??={};
  for(const [key,label,type] of [["actor","ID de usuario","number"],["start","Desde · Santiago","datetime-local"],
    ["end","Hasta · Santiago","datetime-local"],["action","Acción o campo","text"],["entity","Módulo","text"],["key","ID del registro","number"]]){
    const input=control(filters,label,key,type,state[key]||"");
    if(type==="number")input.min=1;
    if(type==="datetime-local")input.step=1;
  }
  for(const field of ["entity","action"]){
    const choices=node("datalist");
    choices.id="audit-"+field;filters.elements[field].setAttribute("list",choices.id);
    const values=field==="entity"?["movement","budget","invitation","period","catalog","schedule","membership","import","note"]:["create","update","status","description","cut_amount","payable","move","confirm","reverse","revoke"];
    for(const value of values)choices.append(new Option(displayCode(value),value));
    filters.append(choices);
  }
  filters.append(node("button","Filtrar","primary"));
  const log=node("div",null,"scroll"),table=node("table"),more=button("Ver anteriores",()=>load(last));
  const head=table.createTHead().insertRow();
  for(const label of ["Fecha y hora","Responsable","Registro","Acción","Origen","Detalle"])head.append(node("th",label));
  const body=table.createTBody();
  const layout=node("div",null,"masterDetail"),detail=node("section"),list=node("section");
  list.append(log,more);layout.append(list,detail);
  log.append(table);panel.hidden=false;panel.append(filters,layout);
  const summary=node("div");
  const toggle=button("Filtros",()=>{
    toggle.setAttribute("aria-expanded",String(filters.classList.toggle("showFilters")));
    if(filters.classList.contains("showFilters"))filters.elements.actor.focus();
  });
  toggle.className="auditToggle";toggle.setAttribute("aria-expanded","false");$("#actions").append(toggle);
  function describe(value){
    if(value==null)return "Sin valor anterior";
    if(typeof value!=="object")return String(value);
    const values=[];
    for(const [key,label] of [["cut_amount","Pagado"],["payable","Por pagar"],["amount","Monto"],["status","Estado"],["description","Descripción"]]){
      if(value[key]!=null)values.push(label+" · "+(key==="status"?displayCode(value[key]):value[key]));
    }
    return values.join(" · ")||"Ver cambio para consultar el registro";
  }
  panel.prepend(summary);
  if(!demoMode)action("Exportar bitácora CSV","download",()=>exportVisible(table,"bitacora-"+chosen.code));
  let last=0,revision=0,loaded=[];
  filters.onsubmit=e=>{
    e.preventDefault();Object.assign(state,Object.fromEntries(new FormData(filters)));load(0);
  };
  async function load(before){
    const ticket=++revision;
    const query=new URLSearchParams(Object.entries(state).filter(([,v])=>v));
    if(before)query.set("before",before);
    more.disabled=true;
    try{
      const rows=await get("centers/"+chosen.id+"/history?"+query);
      if(current!==generation||ticket!==revision)return;
      if(!before){body.replaceChildren();detail.replaceChildren();last=0}
      loaded=before?loaded.concat(rows):rows;
      const today=timeCL(Date.now()).slice(0,10);
      const recent=loaded.filter(r=>timeCL(r.time).startsWith(today));
      summary.replaceChildren(viewMetrics([
        ["Eventos hoy",recent.length,"De los resultados visibles"],
        ["Cambios de monto",loaded.filter(r=>["cut_amount","payable"].includes(r.action)).length,"Pagado y por pagar"],
        ["Correcciones",loaded.filter(r=>r.reverses).length,"Operaciones revertidas"],
        ["Usuarios activos hoy",new Set(recent.map(r=>r.actor)).size,chosen.code]
      ]));
      for(const r of rows){
        const line=body.insertRow();
        const date=timeCL(r.time);
        line.onclick=()=>detail.replaceChildren(node("small","AUD-"+r.id),node("h3","Detalle del evento"),
          node("p",r.name+" · "+date),node("p",displayCode(r.entity)+" #"+r.key+" · "+displayCode(r.action)),
          node("h3","Comparativa anterior / nuevo"),node("p",describe(r.before)),node("p",describe(r.after)),
          node("h3","Motivo"),node("p",r.reason||"Sin motivo registrado"));
        if(body.rows.length===1)line.onclick();
        for(const value of [date,r.name+" · "+r.actor,displayCode(r.entity)+" #"+r.key,displayCode(r.action),displayCode(r.source)])line.insertCell().textContent=value;
        line.insertCell().append(button("Ver cambio",()=>dialog("Cambio #"+r.id,
          "Anterior · "+JSON.stringify(r.before)+"\nNuevo · "+JSON.stringify(r.after)+"\nMotivo · "+(r.reason||"Sin motivo registrado")+
          "\nVersión · "+r.version+"\nOperación · "+r.operation+(r.reverses?"\nCorrige el cambio #"+r.reverses:""))));
        last=r.id;
      }
      mobileRows(table);more.hidden=rows.length<100;
      $("#message").textContent=body.rows.length?body.rows.length+" cambios":"Sin resultados.";
    }catch(e){if(current===generation&&ticket===revision)$("#message").textContent=e.message}
    finally{if(ticket===revision)more.disabled=false}
  }
  panel.refresh=()=>load(0);
  await load(0);
}
