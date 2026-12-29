async function budgetView(chosen,current){
  const base="centers/"+chosen.id, monthStart=month.value+"-01";
  const catalog=await get(base+"/catalog");
  if(current!==generation)return;
  const cards=node("div",null,"cards"),warnings=node("section"),form=node("form");
  panel.hidden=false;
  const admin=c=>!demoMode&&c.role==="admin";
  const spans={month:"Mensual",year:"Anual"};
  let ticket=0,selected=null,target=null,loading=false;
  const fields=node("div",null,"fields");
  const cat=control(fields,"Categoría","category","select"),span=control(fields,"Periodo","span","select");

  for(const [k,v] of Object.entries(spans))span.add(new Option(v,k));
  const amount=control(fields,"Presupuesto CLP","amount"),levels=control(fields,"Umbrales % separados por coma","levels","text","75,90,100");
  amount.pattern="[1-9][0-9]{0,18}";amount.required=cat.required=levels.required=true;
  const notify=control(fields,"Recibir avisos en mi correo","notify","checkbox",false);
  const heading=node("h3"),save=node("button","Guardar presupuesto","primary");
  levels.defaultValue=levels.value;
  form.append(heading,fields,save,button("Limpiar",()=>{form.reset();fillSelected()}));
  const modal=profile.centers.some(admin)?viewForm(null,form):null;
  function fillSelected(){
    cat.disabled=span.disabled=!!selected;
    if(!selected)return;
    cat.value=selected.category;span.value=selected.span;
    amount.value=selected.amount;levels.value=selected.levels.join(",");notify.checked=selected.notify;
  }
  async function openBudget(clinic,item=null){
    if(loading||!admin(clinic))return;
    loading=true;
    try{
      const data=await get("centers/"+clinic.id+"/catalog");
      if(current!==generation)return;
      target=clinic;selected=item;
      form.reset();
      cat.replaceChildren();
      options(cat,data.categories.filter(k=>k.active&&data.links.some(l=>l.active&&l.category_id===k.id)));
      heading.textContent=(item?"Editar":"Agregar")+" presupuesto · "+clinic.code+" · "+monthStart.slice(0,7);
      fillSelected();
      modal.open();
      (item?amount:cat).focus();
    }catch(e){$("#notice").textContent=e.message}
    finally{loading=false}
  }
  const summary=node("div"),title=node("h3","Detalle presupuestario por categoría");
  const filterBar=node("div",null,"budgetFilter");
  const filter=control(filterBar,"Clínica del detalle","budgetClinic","select");
  filter.add(new Option("Todas las clínicas","all"));
  for(const c of profile.centers)filter.add(new Option(c.code,c.id));
  filter.value=center.value;
  filter.onchange=()=>refresh().catch(e=>$("#notice").textContent=e.message);
  const clinics=node("div",null,"budgetClinics"),layout=node("div",null,"masterDetail"),detail=node("section");
  detail.append(title,filterBar,cards);layout.append(detail,warnings);
  panel.prepend(summary,clinics,layout);
  const money=n=>clp.format(BigInt(n));
  async function refresh(){
    const seq=++ticket;
    const inSummary=c=>allSelected()||c.id===chosen.id;
    const wanted=c=>filter.value==="all"||filter.value===String(c.id);
    const visible=profile.centers.filter(c=>inSummary(c)||wanted(c));
    const results=await Promise.all(visible.map(async c=>({clinic:c,...await get("centers/"+c.id+"/budgets?month="+monthStart)})));
    const reports=results.filter(r=>inSummary(r.clinic));
    const details=results.filter(r=>wanted(r.clinic));
    if(current!==generation||seq!==ticket)return;
    $("#message").textContent="Control de presupuestos · "+(allSelected()?"Todas las clínicas":chosen.code)+" · "+month.value;
    const monthly=reports.flatMap(g=>g.items.filter(r=>r.span==="month"));
    clinics.replaceChildren();
    for(const {clinic,items} of reports){
      const rows=items.filter(r=>r.span==="month"),used=totalOf(rows,"used"),limit=totalOf(rows,"amount");
      const card=node("article"),header=node("div",null,"row"),id=node("span",clinic.code,"clinicTag");
      id.dataset.code=clinic.code;
      const name=catalog.centers?.find(o=>o.id===clinic.id)?.name||clinicNames[clinic.code]||clinic.code;
      const alert=rows.some(r=>r.alerts.length);
      header.append(id,node("h3",name),node("span",!limit?"Sin asignar":alert?"Alerta":"En rango",!limit?"pill":alert?"pill warn":"pill success"));
      const track=node("progress");
      track.max=100;track.value=limit?Math.min(100,Number(used*1000n/limit)/10):0;
      track.style.accentColor=alert?"#b45309":"#00467d";
      track.setAttribute("aria-label",name);
      const line=node("div",null,"panelHeading");
      line.append(node("span",money(used)+" / "+money(limit)),node("b",sheetPercent(used,limit)));
      card.append(header,line,track,node("small","Disponible · "+money(limit-used)));
      if(rows.length)card.append(node("p",rows.map(r=>r.name+" "+money(r.used)).join(" · ")));
      card.dataset.clinic=clinic.id;
      if(admin(clinic)){
        const add=button("Agregar presupuesto",()=>openBudget(clinic));
        add.className="primary";add.dataset.icon="add";
        card.append(add);
      }
      clinics.append(card);
    }
    const total=totalOf(monthly,"amount"),used=totalOf(monthly,"used");
    summary.replaceChildren(viewMetrics([
      ["Presupuesto total",money(total),reports.length+(reports.length===1?" clínica · ":" clínicas · ")+month.value],
      ["Ejecutado",money(used),sheetPercent(used,total)],
      ["Saldo disponible",money(total-used),"Presupuesto mensual"],
      ["Alertas presupuestarias",monthly.filter(i=>i.alerts.length).length,"Categorías con alertas"]
    ]));
    cards.replaceChildren();
    warnings.replaceChildren(node("h3","Reglas de alerta y control"));
    for(const {clinic,items,warnings:messages} of details){
      for(const message of messages)warnings.append(node("p",clinic.code+" · "+message));
      if(!items.length)cards.append(node("p",clinic.code+" · Sin presupuestos para este periodo."));
      for(const item of items){
        const card=node("article"),bar=node("progress");
        bar.max=100;bar.value=Math.min(100,item.pct);bar.style.width="100%";
        bar.style.accentColor=item.pct>=100?"#ad2831":item.pct>=item.levels[0]?"#ac6504":"#007969";
        bar.setAttribute("aria-label",item.name+" · "+item.pct+" %");
        card.dataset.clinic=clinic.id;
        const code=node("span",clinic.code,"clinicTag");
        code.dataset.code=clinic.code;
        card.append(code,node("h3",item.name+" · "+spans[item.span]),node("strong",money(item.used)+" de "+money(item.amount)),
          node("p",item.pct.toLocaleString("es-CL")+" % utilizado"),bar,
          node("p","Disponible · "+money(item.available)),node("p","Proyección · "+(item.projected===null?"Sin iniciar":money(item.projected))),
          node("p","Umbrales · "+item.levels.join(" %, ")+" %"));
        if(item.alerts.length)card.append(node("b","Alcanzados · "+item.alerts.join(" %, ")+" %"));
        if(admin(clinic))card.append(button("Editar",()=>openBudget(clinic,item)));
        cards.append(card);
      }
    }
    warnings.append(node("small","Proyección según gasto acumulado y días calendario transcurridos."));
  }
  form.onsubmit=async e=>{
    e.preventDefault();
    const list=levels.value.split(",").map(Number).sort((a,b)=>a-b);
    if(new Set(list).size!==list.length||list.length>10||list.some(n=>!Number.isInteger(n)||n<1||n>500)){
      $("#notice").textContent="Usa hasta diez porcentajes distintos entre 1 y 500.";return;
    }
    if(selected?.subscribed&&!selected.notify&&!confirm("Esto reemplazará la suscripción de otro administrador. ¿Continuar?"))return;
    try{
      save.disabled=true;
      await write("centers/"+target.id+"/budgets",{category:+cat.value,month:monthStart,span:span.value,amount:amount.value,levels:list,
        version:selected?.version||0,notify:notify.checked},"PUT");
      modal.close();
      if(filter.value!=="all")filter.value=String(target.id);
      await refresh();
    }catch(e){$("#notice").textContent=e.message}
    finally{save.disabled=false}
  };
  panel.refreshAll=()=>{if(allSelected()||filter.value!==String(chosen.id))return refresh()};
  panel.refresh=refresh;await refresh();
}
