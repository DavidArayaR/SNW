let selectedDay="",filterCategory="",filterChannel="";
function restore(select,value){
  if(!value)return;
  if(!Array.from(select.options).some(o=>o.value===value)){
    const stale=new Option("Selección desactivada · "+value,value);
    stale.disabled=true;select.add(stale);
  }
  select.value=value;
}
function expenseAmount(el){
  el.required=true;
  el.inputMode="numeric";
  el.placeholder=clp.format(0);
  const digits=s=>s.replace(/\D/g,"");
  function format(event){
    const text=el.value;
    const raw=digits(text).replace(/^0+(?=\d)/,"");
    const pasted=!event||event.inputType==="insertFromPaste"||event.inputType==="insertFromDrop"||event.data?.length>1;
    const valid=/^\s*\$?\s*[\d.]*\s*$/.test(text)&&raw.length<=19
      &&(!pasted||!text.includes(".")||/^\s*\$?\s*\d{1,3}(\.\d{3})+\s*$/.test(text));
    el.setCustomValidity(valid?"":"Ingresa pesos enteros sin decimales, con un máximo de 19 dígitos.");
    if(!valid){
      el.dataset.amount=text;
      return;
    }
    el.dataset.amount=raw;
    const right=digits(text.slice(el.selectionStart)).length;
    el.value=raw?clp.format(BigInt(raw)):"";
    let pos=el.value.length;
    for(let n=0;pos>0&&n<right;)if(/\d/.test(el.value[--pos]))n++;
    el.setSelectionRange(pos,pos);
  }
  el.onbeforeinput=e=>{
    const pos=el.selectionStart;
    if(pos!==el.selectionEnd)return;
    if(e.inputType==="deleteContentBackward"&&el.value[pos-1]===".")el.setSelectionRange(pos-2,pos);
    if(e.inputType==="deleteContentForward"&&el.value[pos]===".")el.setSelectionRange(pos,pos+2);
  };
  el.oninput=format;
  format();
}
function expenseForm(data,chosen,day,clinic){
  const key=chosen?[profile.id,chosen.id,day].join("/"):null;
  const draft={...(drafts.get(key)||{})};
  const form=node("form"),fields=node("div",null,"fields");
  // La restauración depende de la cuenta, clínica y fecha, no del historial del navegador.
  form.autocomplete="off";
  form.dataset.day=day;
  form.dataset.center=chosen?.id??'';
  const cat=control(fields,"Categoría","category_id","select");
  const channel=control(fields,"Canal","channel_id","select");
  const sub=control(fields,"Subcategoría","subcategory_id","select");
  let active=data.links.filter(l=>l.active&&data.channels.some(c=>c.active&&c.id===l.channel_id));
  options(cat,data.categories.filter(c=>c.active&&!c.snw_only&&active.some(l=>l.category_id===c.id)),"Seleccionar");
  cat.required=channel.required=true;
  restore(cat,draft.category_id);
  function populate(){
    channel.replaceChildren();sub.replaceChildren();
    options(channel,data.channels.filter(c=>c.active&&active.some(l=>l.category_id===+cat.value&&l.channel_id===c.id)),"Seleccionar");
    options(sub,data.subcategories.filter(c=>c.active&&c.category_id===+cat.value),"Sin subcategoría");
  }
  populate();restore(channel,draft.channel_id);restore(sub,draft.subcategory_id);
  for(const [name,label] of [["cut_amount","Pagado"],["payable","Por pagar"]]){
    expenseAmount(control(fields,label,name,"text",draft[name]??""));
  }
  control(fields,"Descripción","description","text",draft.description||"").maxLength=2000;
  const save=node("button","Guardar gasto","primary"),warning=node("p");
  form.append(fields,warning,save);
  if(!chosen){
    for(const el of form.elements)el.disabled=true;
    form.onsubmit=e=>e.preventDefault();
    return form;
  }
  let closed=false;
  form.setClosed=value=>{
    closed=value;
    for(const el of fields.querySelectorAll("select,input"))el.disabled=closed;
    validate();
  };
  function validate(){
    if(closed){
      save.disabled=true;
      warning.textContent="Periodo cerrado en "+chosen.code+". Elige otra clínica o fecha.";
      return;
    }
    const stale=[cat,channel,sub].some(s=>s.selectedOptions[0]?.disabled);
    save.disabled=stale||clinic.disabled;
    warning.textContent=stale?"El catálogo cambió. Conservamos tu borrador. Revisa las opciones desactivadas.":"";
  }
  function remember(){
    for(const el of fields.querySelectorAll("select,input"))draft[el.name]=el.dataset.amount??el.value;
    draft.operation_id=crypto.randomUUID();
    const id=draft.operation_id;
    state("Guardando borrador local…");
    localDraft(key,draft).then(()=>{
      if(form.isConnected&&draft.operation_id===id)state("Borrador sin guardar");
    }).catch(()=>{});
    validate();
  }
  cat.onchange=()=>{populate();remember()};
  form.oninput=remember;
  form.onsubmit=async e=>{
    e.preventDefault();if(save.disabled)return;
    if(!draft.operation_id)remember();
    const payload={...draft,center_id:chosen.id,effective_date:day,category_id:+cat.value,
      channel_id:+channel.value,subcategory_id:+sub.value||null};
    save.disabled=clinic.disabled=true;
    try{
      await submitLocal("movements","POST",payload,[key]);
      if(drafts.get(key)?.operation_id===payload.operation_id)drafts.delete(key);
      state("Guardado · "+chosen.code);
      if(!allSelected()&&center.value!==String(chosen.id)){
        center.value=String(chosen.id);
        await center.onchange();
      }else render();
    }catch{warning.textContent=$("#notice").textContent||"No se pudo guardar el gasto.";save.disabled=clinic.disabled=false}
  };
  form.refreshCatalog=next=>{
    const selected=[cat.value,channel.value,sub.value];
    data=next;
    active=data.links.filter(l=>l.active&&data.channels.some(c=>c.active&&c.id===l.channel_id));
    options(cat,data.categories.filter(c=>c.active&&!c.snw_only&&active.some(l=>l.category_id===c.id)),"Seleccionar");
    restore(cat,selected[0]);populate();restore(channel,selected[1]);restore(sub,selected[2]);validate();
  };
  validate();
  if(drafts.has(key))$("#sync").textContent="Borrador sin guardar";
  return form;
}
function movementDetail(r,chosen,initialField){
  const box=node("dialog"),content=node("div");
  const title=r.status==="void"?"Movimiento anulado":"Movimiento";
  box.append(node("h2",title+" #"+r.id),node("p",r.labels.filter(Boolean).join(" · ")),
    node("p",displayCode(r.origin)+" · "+r.date.split("-").reverse().join("/")+" · Versión "+r.version),node("p",r.description||"Sin descripción"));
  box.append(node("p","Creado por "+r.author+" · Último cambio de "+r.editor+" · "+timeCL(r.updated)));
  if(r.reference)box.append(node("p","Referencia · "+r.reference));
  box.append(content,button("Cerrar",()=>box.close()));
  box.onclose=()=>box.remove();document.body.append(box);
  if(chosen.role==="admin"){
    box.append(button("Historial",()=>{
      auditFilters[chosen.id]={entity:"movement",key:r.id};
      box.close();
      if(chosen.id!==+center.value){center.value=String(chosen.id);center.onchange()}
      location.hash=encodeURIComponent("Historial de cambios");
    }));
  }
  if(!demoMode&&chosen.role!=="viewer"&&["manual","import"].includes(r.origin)&&(r.status==="active"||chosen.role==="admin")){
    if(r.origin==="manual"&&r.status==="active")addMove(box,r,chosen);
    const form=node("form"),field=control(form,"Campo","field","select");
    const actions=r.status==="void"?[["Restaurar","status"]]:[["Observaciones","description"],["Pagado","cut_amount"],["Por pagar","payable"],["Anular","status"]];
    for(const [label,id] of actions)field.add(new Option(label,id));
    const value=control(form,"Valor","value"),reason=control(form,"Motivo","reason");
    reason.maxLength=500;
    const save=node("button","Guardar","primary"),error=node("output");
    field.onchange=()=>{
      const status=field.value==="status";
      reason.required=status;value.disabled=status;value.parentElement.hidden=status;
      value.value=status?(r.status==="void"?"active":"void"):r[field.value];
      save.textContent=status?"Confirmar "+(r.status==="void"?"restauración":"anulación"):"Guardar";
    };
    if(initialField)field.value=initialField;
    field.onchange();form.append(error,save);content.append(form);
    form.onsubmit=async e=>{
      e.preventDefault();save.disabled=true;
      try{
        await write("movements/"+r.id,{operation_id:crypto.randomUUID(),center_id:chosen.id,
          version:r.version,field:field.value,value:value.value,reason:reason.value||null},"PATCH");
        box.close();render();
      }catch(err){error.textContent=err.message;save.disabled=false}
    };
  }
  box.showModal();
  if(initialField)box.querySelector(initialField==="status"?"[name=reason]":"[name=value]")?.focus();
}
async function daily(data,chosen,base,current){
  const today=(await get("health")).date;
  if(generation!==current)return;
  if(!selectedDay.startsWith(month.value+"-"))selectedDay=today.startsWith(month.value)?today:month.value+"-01";
  const date=selectedDay,[start,end]=sheetDates(date),dailyMode=sheetMode==="day";
  const clinics=(allSelected()?profile.centers:[chosen]).map(c=>({...c,name:data.centers?.find(o=>o.id===c.id)?.name||clinicNames[c.code]||c.code}));
  const query=dailyMode?"day="+date:"start="+start+"&end="+end;
  async function fetchEntries(){
    const parts=await Promise.all(clinics.map(async c=>{
      const list=await get("centers/"+c.id+"/movements?include_void=true&"+query);
      return list.map(r=>({...r,clinic:c}));
    }));
    return parts.flat().sort((a,b)=>a.date.localeCompare(b.date)||a.id-b.id);
  }
  let entries=await fetchEntries();
  if(generation!==current)return;
  const title={day:"Registro diario de gastos",month:"Registro mensual de gastos",year:"Registro anual de gastos"}[sheetMode];
  $("#heading").textContent=title;
  $("#heading").dataset.short=title.replace(" de gastos","");
  const toolbar=node("div",null,"sheetBar"),day=control(toolbar,"Fecha","day","date",date);
  day.onchange=()=>{if(day.value){selectedDay=day.value;month.value=selectedDay.slice(0,7);render()}};
  const cat=control(toolbar,"Categoría","filterCategory","select");
  const channel=control(toolbar,"Plataforma","filterChannel","select");
  function filterOptions(){
    const available=(list,key,pos)=>{
      const items=new Map(list.filter(c=>c.active&&data.links.some(l=>l.active&&l[key]===c.id)).map(c=>[c.id,c]));
      for(const r of entries)if(!items.has(r[key]))items.set(r[key],{id:r[key],name:r.labels[pos]});
      return [...items.values()];
    };
    options(cat,available(data.categories,"category_id",0),"Todas las categorías");
    options(channel,available(data.channels,"channel_id",1),"Todas las plataformas");
    cat.value=filterCategory;channel.value=filterChannel;
    if(!cat.value)cat.value=filterCategory="";
    if(!channel.value)channel.value=filterChannel="";
  }
  filterOptions();
  const nav=node("div",null,"dateNav"),switcher=node("div",null,"daySwitch");
  function step(n){
    return sheetIcon(n<0?"chevron_left":"chevron_right",n<0?"Día anterior":"Día siguiente",()=>{
      const d=new Date(date);
      if(dailyMode)d.setUTCDate(d.getUTCDate()+n);
      else{d.setUTCDate(1);d.setUTCMonth(d.getUTCMonth()+n*(sheetMode==="year"?12:1))}
      day.value=d.toISOString().slice(0,10);day.onchange();
    });
  }
  day.setAttribute("aria-label","Fecha");day.parentElement.remove();
  switcher.append(step(-1),day,step(1));
  nav.append(switcher,button("Hoy",()=>{day.value=today;day.onchange()}));
  $("#heading").after(nav);
  const writable=profile.centers.filter(c=>["admin","editor"].includes(c.role));
  let modal,form;
  if(!demoMode&&writable.length){
    modal=node("dialog",null,"expenseModal");
    const heading=node("div",null,"panelHeading");
    heading.append(node("h3","Registrar gasto"),sheetIcon("close","Cerrar",()=>modal.close()));
    const destination=node("div",null,"fields");
    const clinic=control(destination,"Clínica","center_id","select");
    clinic.required=true;
    options(clinic,writable.map(c=>({id:c.id,name:c.code+" · "+(data.centers?.find(o=>o.id===c.id)?.name||clinicNames[c.code]||c.code)})),"Selecciona una clínica");
    const initial=allSelected()?null:writable.find(c=>c.id===chosen.id);
    clinic.value=initial?.id??"";
    form=expenseForm(data,initial,date,clinic);
    modal.append(heading,node("p",date.split("-").reverse().join("/")),destination,form);
    function showForm(target,catalog=data){
      const next=expenseForm(catalog,target,date,clinic);
      form.replaceWith(next);
      form=next;
    }
    clinic.onchange=async()=>{
      const target=writable.find(c=>c.id===+clinic.value);
      showForm(null);
      if(!target)return;
      clinic.disabled=true;
      try{
        const path="centers/"+target.id;
        const [catalog,dayInfo]=await Promise.all([get(path+"/catalog"),get(path+"/days/"+date),recover(target.id)]);
        if(current!==generation)return;
        clinic.disabled=false;
        showForm(target,catalog);
        form.setClosed(dayInfo.state==="closed");
      }catch{
        clinic.value="";
        form.append(node("p","No se pudo cargar la clínica. Vuelve a seleccionarla."));
      }finally{clinic.disabled=false}
    };
    action("Registrar gasto","add",()=>modal.showModal(),true);
  }
  for(const [field,label] of [[cat,"Categoría"],[channel,"Plataforma"]]){
    field.setAttribute("aria-label",label);field.parentElement.replaceWith(field);
  }
  clinicOptions(toolbar);periodOptions(toolbar);
  $("#sheetFilters").append(toolbar);
  const box=node("section",null,"sheetBox"),head=node("div",null,"sheetHead");
  const wrap=node("div",null,"scroll"),table=node("table");table.id="daily";
  const voided=control(head,"Ver anulados","void","checkbox",false);
  voided.setAttribute("aria-label","Ver anulados");
  voided.parentElement.title="Incluir movimientos anulados";
  head.prepend(node("h3","Detalle por clínica y categoría"),$("#status"));
  wrap.append(table);box.append(head,wrap);panel.append(box);
  const headers=["Clínica","Categoría y canal","Pagado","Por pagar","Total","Porcentaje","Acciones"];
  const tr=table.createTHead().insertRow();
  for(const label of headers)tr.append(node("th",label));
  const body=table.createTBody(),foot=table.createTFoot().insertRow();
  foot.insertCell().colSpan=2;
  for(let i=0;i<5;i++)foot.insertCell();
  const grid=demoMode||chosen.role==="viewer"||!dailyMode?null:installGrid(table,chosen,date,()=>entries);
  const totalName={day:"Total del día",month:"Total del mes",year:"Total del año"}[sheetMode];
  $("#summary article:last-child span").textContent=totalName;
  $("#summary article:last-child span").dataset.short=totalName.replace(" del "," ");
  const blank=node("div",null,"noRows");
  blank.append($("#message"));box.append(blank);
  if(modal)panel.append(modal);
  const updateTools=dailyTools(chosen,date,base,cat,channel);
  function draw(){
    filterCategory=cat.value;filterChannel=channel.value;
    const rows=entries.filter(r=>(voided.checked||r.status==="active")&&(!cat.value||r.category_id===+cat.value)&&(!channel.value||r.channel_id===+channel.value));
    const sum=k=>rows.filter(r=>r.status==="active").reduce((n,r)=>n+BigInt(r[k]),0n);
    const cut=sum("cut_amount"),due=sum("payable"),total=cut+due;
    $("#summary").hidden=false;
    document.querySelectorAll("#summary strong").forEach((n,i)=>n.textContent=clp.format([cut,due,total][i]));
    blank.hidden=!!rows.length;
    $("#message").textContent=rows.length?"":"Sin movimientos para esta selección.";
    const lines=new Map(Array.from(body.rows,line=>[+line.dataset.id,line]));
    const visibleIds=new Set(rows.map(r=>r.id));
    for(const [id,line] of lines)if(!visibleIds.has(id)&&!line.contains(grid?.active()||null))line.remove();
    for(const [pos,r] of rows.entries()){
      const line=lines.get(r.id)||body.insertRow(Math.min(pos,body.rows.length));
      line.dataset.id=r.id;
      const amount=BigInt(r.cut_amount)+BigInt(r.payable);
      const percent=r.status==="active"?sheetPercent(amount,total):"—";
      const values=["","",clp.format(BigInt(r.cut_amount)),clp.format(BigInt(r.payable)),clp.format(amount),percent,""];
      const inline=!!grid&&r.clinic.id===chosen.id&&r.status==="active"&&["manual","import"].includes(r.origin);
      values.forEach((v,i)=>{
        const td=line.cells[i]||line.insertCell();td.dataset.label=headers[i];
        if(i<2||i===6)return;
        if(!td.querySelector("input")&&td.textContent!==v)td.textContent=v;
        if((i===2||i===3)&&inline)grid.mark(td,r,amountFields[i-2]);
        else if(td.dataset.field&&!td.querySelector("input")){delete td.dataset.field;td.removeAttribute("tabindex")}
      });
      line.cells[2].dataset.mobile="Pagado";
      line.cells[3].dataset.mobile="Por pagar";
      line.cells[4].dataset.mobile="Total ("+percent+")";
      line.classList.toggle("voided",r.status==="void");
      sheetLabel(line,r);rowActions(line,r,grid,inline);
    }
    ["Total consolidado visible",clp.format(cut),clp.format(due),clp.format(total),sheetPercent(total,total),""].forEach((v,i)=>foot.cells[i].textContent=v);
    foot.cells[0].dataset.mobile="Total general ("+rows.length+(rows.length===1?" fila)":" filas)");
    distribution(rows,total,clinics,date);paintLocks();
  }
  voided.onchange=draw;
  cat.onchange=channel.onchange=()=>{draw();updateTools()};
  draw();
  let tick=0;
  async function refresh(changed=false){
    const request=++tick;
    const [list,next]=await Promise.all([fetchEntries(),changed?get(base+"/catalog"):null]);
    if(generation!==current||tick!==request)return;
    entries=list;
    if(next){
      data=next;
      if(form?.dataset.center===String(chosen.id))form.refreshCatalog(data);
    }
    filterOptions();
    const x=window.scrollX,y=window.scrollY,left=wrap.scrollLeft;
    draw();wrap.scrollLeft=left;window.scrollTo(x,y);
  }
  panel.refreshSheet=()=>refresh();
  const refreshReport=panel.refreshAll;
  panel.refreshAll=async()=>{
    if(clinics.length>1)await refresh();
    await refreshReport?.();
  };
  panel.refresh=async events=>{
    updateTools();
    const changed=events.some(e=>["centers","categories","subcategories","catalog","channels"].includes(e.entity));
    if(changed||events.some(e=>e.entity==="movement"&&e.period.slice(0,7)>=start.slice(0,7)&&e.period.slice(0,7)<=end.slice(0,7)))await refresh(changed);
  };
}
