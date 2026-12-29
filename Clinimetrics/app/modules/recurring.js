async function recurringView(chosen,current){
  const base="centers/"+chosen.id,path=base+"/recurrences";
  const [items,data,health]=await Promise.all([get(path),get(base+"/catalog"),get("health")]);
  if(current!==generation)return;
  $("#message").textContent="Cargos programados · "+chosen.code;
  panel.hidden=false;
  const actionsByRule=[];
  const frequencies={daily:"Diaria",weekly:"Semanal",monthly:"Mensual",yearly:"Anual"};
  for(const item of items){
    const card=node("div",null,"row");
    async function update(action){
      try{
        const result=await write(path+"/"+item.id+"/"+action+"?version="+item.version,{});
        if(action==="run")$("#notice").textContent=result.generated?"Cargo generado.":"Sin cargos vencidos.";
        render();
      }catch{}
    }
    card.append(button(item.active?"Pausar":"Reactivar",()=>update(item.active?"pause":"resume")));
    if(item.active)card.append(button("Generar vencimiento",()=>update("run")));
    actionsByRule.push(demoMode?"—":card);
  }
  const upcoming=node("section");
  upcoming.append(node("h3","Próximos cargos (7 días)"));
  const end=new Date(Date.parse(health.date)+6*86400000).toISOString().slice(0,10);
  const scheduled=items.filter(item=>item.active&&item.next>=health.date&&item.next<=end).sort((a,b)=>a.next.localeCompare(b.next));
  for(const item of scheduled){
    const line=node("div",null,"setting");
    line.append(node("span",item.next.split("-").reverse().join("/")+" · "+item.rule.description),node("b",clp.format(BigInt(item.rule.amount))));
    upcoming.append(line);
  }
  if(!scheduled.length)upcoming.append(node("p","No hay cargos programados para los próximos siete días."));
  const layout=node("div",null,"masterDetail");
  const rules=actionsByRule.map((actions,i)=>{
    const item=items[i];
    return [item.rule.description,profile.centers.filter(c=>item.rule.shares[c.id]).map(c=>c.code+" "+item.rule.shares[c.id]/100+"%").join(" · "),
      frequencies[item.rule.frequency],item.next.split("-").reverse().join("/"),clp.format(BigInt(item.rule.amount)),
      node("span",item.active?"Activo":"Pausado",item.active?"pill success":"pill"),actions];
  });
  const frequency=node("select"),status=node("select"),filters=node("div",null,"sheetBar");
  frequency.setAttribute("aria-label","Filtrar frecuencia");status.setAttribute("aria-label","Filtrar estado");
  frequency.add(new Option("Todas las frecuencias",""));
  for(const [k,label] of Object.entries(frequencies))frequency.add(new Option(label,k));
  for(const [key,text] of [["","Todos los estados"],["active","Activas"],["paused","Pausadas"]])status.add(new Option(text,key));
  const list=viewTable("Reglas configuradas",["Descripción","Clínica","Frecuencia","Próximo cargo","Monto","Estado","Acciones"],rules);
  const count=node("small");
  frequency.onchange=status.onchange=()=>{
    let visible=0;
    list.querySelectorAll("tbody tr").forEach((tr,i)=>{
      tr.hidden=!!((frequency.value&&frequency.value!==items[i].rule.frequency)||(status.value&&(status.value==="active")!==items[i].active));
      if(!tr.hidden)visible++;
    });
    count.textContent=visible+" reglas";
  };
  frequency.onchange();filters.append(frequency,status,count);
  layout.append(list,upcoming);panel.append(filters,layout);
  const form=node("form"),fields=node("div",null,"fields"),parts=node("div",null,"fields");
  const name=control(fields,"Descripción","description");name.required=true;name.maxLength=250;
  const amount=control(fields,"Monto CLP","amount");amount.required=true;amount.pattern="[1-9][0-9]{0,18}";
  const freq=control(fields,"Frecuencia","frequency","select");
  for(const [key,label] of Object.entries(frequencies))freq.add(new Option(label,key));
  freq.value="monthly";
  control(fields,"Primer cargo","start","date").required=true;
  control(fields,"Término opcional","end","date");
  const bucket=control(fields,"Imputar a","bucket","select");
  bucket.add(new Option("Pagado","cut_amount"));bucket.add(new Option("Por pagar","payable"));
  const cat=control(fields,"Categoría","category","select"),channel=control(fields,"Canal","channel","select");
  options(cat,data.categories.filter(c=>c.active&&!c.snw_only));
  cat.onchange=()=>options(channel,data.channels.filter(h=>h.active&&data.links.some(l=>l.active&&l.channel_id===h.id&&l.category_id===+cat.value)));
  cat.onchange();cat.required=channel.required=true;
  for(const c of profile.centers.filter(c=>c.role==="admin")){
    const input=control(parts,c.code+" %","part"+c.id,"number",c.id===chosen.id?100:0);
    input.min=0;input.max=100;input.step=0.01;input.dataset.clinic=c.id;
  }
  const save=node("button","Crear recurrencia","primary");
  form.append(node("h3","Nuevo gasto recurrente"),fields,node("h3","Distribución por clínica"),parts,
    node("p","El primer cargo determina el día de cobro. Si ese día no existe se usa el último del mes. Al reactivar se omiten las fechas pausadas."),save);
  if(!demoMode)viewForm("Nuevo gasto recurrente",form);
  const active=items.filter(i=>i.active);
  const ruleAmount=group=>clp.format(totalOf(group.map(i=>i.rule),"amount"));
  panel.prepend(viewMetrics([
    ["Comprometido mensual",ruleAmount(active.filter(i=>i.rule.frequency==="monthly")),"Reglas mensuales activas"],
    ["Próximos 7 días",ruleAmount(scheduled),scheduled.length+" próximos vencimientos"],
    ["Reglas activas",active.length,chosen.code],
    ["Reglas pausadas",items.length-active.length,"Sin generación automática"]
  ]));
  form.onsubmit=async e=>{
    e.preventDefault();save.disabled=true;
    const rule=Object.fromEntries(new FormData(form));rule.shares={};
    for(const el of parts.querySelectorAll("input")){
      if(+el.value)rule.shares[el.dataset.clinic]=Math.round(+el.value*100);
      delete rule[el.name];
    }
    if(!rule.end)rule.end=null;
    if(Object.values(rule.shares).reduce((a,b)=>a+b,0)!==10000||!rule.shares[chosen.id]){
      $("#notice").textContent="La distribución debe sumar 100 % e incluir la clínica seleccionada.";save.disabled=false;return;
    }
    try{await write(path,rule);render()}catch{save.disabled=false}
  };
  panel.refresh=async()=>{if(!form.contains(document.activeElement)&&!name.value)await render()};
}
