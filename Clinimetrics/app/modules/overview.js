let rangeMode="day";
function dailyTools(chosen,day,base,cat,channel) {
  const key=domain(chosen.id)+day+"/note";
  const overview=node("section"),note=node("section"),text=node("textarea"),author=node("p");
  const tabs=node("div",null,"row"),report=node("div",null,"scroll");
  const edit=!demoMode&&chosen.role!=="viewer";
  let version=0,serial=0;
  note.className="sheetNote";
  const heading=node("div",null,"panelHeading");
  heading.append(node("h3","Notas del día"),node("small",chosen.code));
  const label=node("label","Observaciones generales del día");
  label.append(text);
  note.append(heading,label,author);
  text.setAttribute("aria-label","Nota diaria");text.maxLength=8000;text.disabled=true;
  const save=button("Guardar nota",async()=>{
    if(!drafts.has(key))return;
    save.disabled=true;
    const draft=drafts.get(key);
    try{
      const result=await submitLocal(base+"/days/"+day,"PUT",draft,[key],[author.dataset.original]);
      version=result.version;
      if(drafts.has(key)){
        const newer=drafts.get(key);
        await localDraft(key,{...newer,version});
      }
      await info();
    }catch{}finally{save.disabled=false}
  });
  if(edit){save.className="saveNote";note.append(save)}
  text.oninput=()=>{localDraft(key,{body:text.value,operation_id:uid(),version}).catch(()=>{});state("Nota sin guardar")};
  async function info(){
    const n=await get(base+"/days/"+day);
    if(!note.isConnected)return;
    const draft=drafts.get(key);
    if(!draft||text.disabled){
      version=draft?.version??n.version;
      text.value=draft?.body??n.body;
      author.dataset.original=n.body;
    }
    text.disabled=!edit||n.state==="closed";save.disabled=text.disabled;
    author.textContent=n.author?n.author+" · "+timeCL(n.time):"Sin nota guardada";
    panel.dataset.closed=String(n.state==="closed");
    const movement=panel.querySelector(".expenseModal form");
    if(movement?.dataset.center===String(chosen.id))movement.setClosed(n.state==="closed");
    if(n.state==="closed"){
      author.textContent+=" · Periodo cerrado";
      $("#notice").textContent="Periodo cerrado · Solo lectura. Se conservan los borradores.";
      panel.freeze?.();
    }else if($("#notice").textContent.startsWith("Periodo cerrado"))$("#notice").textContent="";
    if(draft&&version!==n.version)author.textContent+=" · Hay una versión más reciente";
    if(!draft&&document.activeElement!==text)text.value=n.body;
  }
  const labels={day:"Día",week:"Semana",month:"Mes",year:"Año"};
  for(const [mode,label] of Object.entries(labels)){
    const b=button(label,()=>{rangeMode=mode;refresh()});
    b.dataset.mode=mode;tabs.append(b);
  }
  const allCenters=allSelected();
  const details=node("details");
  details.append(node("summary","Desglose por periodo"),tabs,report);
  const chart=node("div");chart.id="distribution";
  overview.append(chart,details);
  const split=node("div",null,"split");split.append(overview,note);panel.append(split);
  async function refresh(){
    const current=++serial;
    for(const b of tabs.querySelectorAll("button"))b.classList.toggle("primary",b.dataset.mode===rangeMode);
    const q=new URLSearchParams({day,mode:rangeMode,all_centers:allCenters});
    if(cat.value)q.set("category",cat.value);
    if(channel.value)q.set("channel",channel.value);
    const data=await get(base+"/summary?"+q);
    if(!report.isConnected||serial!==current)return;
    const table=node("table"),head=table.createTHead().insertRow();
    for(const label of [rangeMode==="year"?"Mes":"Fecha","Clínica","Categoría","Pagado","Por pagar","Total"])head.append(node("th",label));
    const body=table.createTBody();
    for(const r of data.groups){
      const tr=body.insertRow(),period=r.period.split("-").reverse().join("/");
      tr.insertCell().append(button(period,()=>{
        selectedDay=r.period.length===7?r.period+"-01":r.period;
        month.value=selectedDay.slice(0,7);
        center.value=String(r.center);
        rangeMode=r.period.length===7?"month":"day";center.onchange();
      }));
      const cut=BigInt(r.cut),due=BigInt(r.due);
      for(const value of [r.clinic,r.category,clp.format(cut),clp.format(due),clp.format(cut+due)])tr.insertCell().textContent=value;
    }
    const confirmed=BigInt(data.confirmed),estimated=BigInt(data.estimated),total=confirmed+estimated;
    const message=node("p","Confirmado "+clp.format(confirmed)+" · Estimado pendiente "+clp.format(estimated)+" · Total "+clp.format(total));
    const avg=data.days?clp.format((total+BigInt(Math.floor(data.days/2)))/BigInt(data.days)):"—";
    mobileRows(table);report.replaceChildren(message,node("p","Promedio diario "+avg+" · "+data.days+" de "+data.calendar_days+" días con registros"),table);
  }
  function update(){
    Promise.all([info(),refresh()]).catch(()=>{if(report.isConnected)report.textContent="No se pudo actualizar el resumen."});
  }
  panel.refreshAll=()=>allCenters&&details.open&&report.isConnected&&!report.contains(document.activeElement)?refresh():null;
  update();return update;
}
