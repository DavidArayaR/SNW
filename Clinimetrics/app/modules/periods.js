const periodNames={open:"Abierto",review:"En revisión",closed:"Cerrado",reopened:"Reabierto"};
function addMove(box,r,chosen){
  const details=node("details"),form=node("form");
  details.append(node("summary","Trasladar movimiento"),form);
  const destination=control(form,"Clínica de destino","target","select");
  for(const c of profile.centers.filter(c=>c.role!=="viewer"))destination.add(new Option(c.code,c.id));
  destination.value=chosen.id;
  const day=control(form,"Fecha de destino","date","date",r.date);
  const reason=control(form,"Motivo del traslado","moveReason");
  day.required=reason.required=true;
  const save=node("button","Confirmar traslado","primary"),error=node("output");
  form.append(error,save);box.append(details);
  form.onsubmit=async e=>{
    e.preventDefault();save.disabled=true;
    try{
      await write("centers/"+chosen.id+"/move/"+r.id,{operation_id:uid(),target:+destination.value,
        day:day.value,version:r.version,reason:reason.value});
      box.close();render();
    }catch(err){save.disabled=false;error.textContent=err.message}
  };
}
async function ledger(chosen,current){
  const base="centers/"+chosen.id;
  if(!month.value)return;
  const all=allSelected(),clinics=all?profile.centers:[chosen];
  const date=month.value+"-01",period=all?null:await get(base+"/days/"+date);
  if(generation!==current)return;
  $("#message").textContent=all?"Todas las clínicas · "+month.value:chosen.code+" · "+month.value+" · "+periodNames[period.state];
  panel.hidden=false;
  if(!demoMode&&!all&&chosen.role==="admin"){
    const form=node("form",null,"row"),state=control(form,"Estado del mes","change","select");
    const targets={open:["review","closed"],review:["open","closed"],closed:["reopened"],reopened:["review","closed"]};
    for(const key of targets[period.state])state.add(new Option(periodNames[key],key));
    const reason=control(form,"Motivo","reason");
    reason.required=period.state==="closed";reason.maxLength=500;
    const save=node("button","Cambiar estado","primary");form.append(save);
    const advanced=node("details");advanced.append(node("summary","Estado del mes · "+periodNames[period.state]),form);
    advanced.className="periodControls";panel.append(advanced);
    form.onsubmit=async e=>{
      e.preventDefault();
      if(!confirm(chosen.code+" · "+month.value+" · ¿Cambiar a "+periodNames[state.value]+"?"))return;
      save.disabled=true;
      try{
        await write(base+"/periods/"+date,{state:state.value,previous:period.state,reason:reason.value},"PUT");
        render();
      }catch{save.disabled=false}
    };
  }
  const layout=node("div",null,"masterDetail"),detail=node("section"),listBox=node("section");
  const heading=node("h3","Movimientos históricos");
  const filters=node("form",null,"fields"),result=node("div",null,"scroll");
  const start=control(filters,"Desde","start","date",date),end=control(filters,"Hasta","end","date",
    new Date(Date.UTC(+date.slice(0,4),+date.slice(5,7),0)).toISOString().slice(0,10));
  const category=control(filters,"Categoría","category");
  const origin=control(filters,"Origen","origin","select");
  for(const [k,v] of Object.entries({"":"Todos",manual:"Manual",snw:"SNW",meta:"Meta API",recurring:"Recurrente",import:"Importado"}))origin.add(new Option(v,k));
  const author=control(filters,"Responsable","user"),description=control(filters,"Descripción","description");
  const status=control(filters,"Estado","status","select");
  for(const [k,v] of Object.entries({"":"Todos",active:"Vigente",void:"Anulado"}))status.add(new Option(v,k));
  filters.append(node("button","Consultar","primary"),button("Año completo",()=>{
    start.value=date.slice(0,4)+"-01-01";end.value=date.slice(0,4)+"-12-31";load();
  }));
  const csv=action("Exportar CSV","download",()=>exportVisible(result.querySelector("table"),"gastos-"+(all?"todas":chosen.code)));
  csv.disabled=true;
  if(demoMode)csv.remove();
  listBox.append(heading,result);layout.append(listBox,detail);panel.append(filters,layout);
  filters.append(button("Limpiar filtros",()=>{filters.reset();start.value=date;end.value=new Date(Date.UTC(+date.slice(0,4),+date.slice(5,7),0)).toISOString().slice(0,10);load()}));
  function show(r){
    detail.replaceChildren(node("small","MOV-"+r.id+" · "+r.clinic.code),node("h3",r.labels.slice(0,2).join(" - ")));
    for(const [label,value] of [["Pagado",BigInt(r.cut_amount)],["Por pagar",BigInt(r.payable)],["Total",BigInt(r.cut_amount)+BigInt(r.payable)]]){
      const line=node("div",null,"setting");line.append(node("span",label),node("b",clp.format(value)));detail.append(line);
    }
    detail.append(node("p",r.author+" · "+r.date.split("-").reverse().join("/")),node("h3","Observación"),
      node("p",r.description||"Sin descripción"),button("Detalle del registro",()=>movementDetail(r,r.clinic)));
  }
  const matches=(s,el)=>s.toLowerCase().includes(el.value.trim().toLowerCase());
  let seq=0;
  async function load(){
    const token=++seq;
    if(!start.value||!end.value||start.value>end.value){csv.disabled=true;detail.replaceChildren();result.textContent="Revisa las fechas.";return}
    const query="/movements?include_void=true&start="+start.value+"&end="+end.value;
    const groups=await Promise.all(clinics.map(async clinic=>
      (await get("centers/"+clinic.id+query)).map(row=>({...row,clinic}))));
    const list=groups.flat().sort((a,b)=>a.date.localeCompare(b.date)||a.id-b.id);
    if(token!==seq||generation!==current)return;
    const table=node("table"),head=table.createTHead().insertRow();
    for(const title of ["Fecha","Clínica","Categoría y canal","Usuario y origen","Total","Estado","Acciones"])head.append(node("th",title));
    const body=table.createTBody();
    detail.replaceChildren();csv.disabled=true;
    for(const r of list){
      if(!matches(r.labels[0],category)||!matches(r.description,description)||!matches(r.author+" "+r.editor,author)||
        (origin.value&&origin.value!==r.origin)||(status.value&&status.value!==r.status))continue;
      const line=body.insertRow();
      if(body.rows.length===1)show(r);
      csv.disabled=false;line.onclick=()=>show(r);
      for(const value of [r.date.split("-").reverse().join("/"),r.labels[2],r.labels.slice(0,2).join(" · "),
        r.author+" · "+displayCode(r.origin),clp.format(BigInt(r.cut_amount)+BigInt(r.payable)),r.status==="active"?"Vigente":"Anulado"])
        line.insertCell().textContent=value;
      line.insertCell().append(button("Detalle",()=>movementDetail(r,r.clinic)));
    }
    mobileRows(table);result.replaceChildren(body.rows.length?table:node("p","No hay movimientos para estos filtros."));
  }
  filters.onsubmit=e=>{e.preventDefault();load()};
  panel.refresh=events=>events.some(e=>e.entity==="period")?render():load();
  if(all)panel.refreshAll=()=>!panel.contains(document.activeElement)&&load();
  await load();
}
