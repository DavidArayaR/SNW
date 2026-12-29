async function mailView(chosen,current){
  const path="centers/"+chosen.id+"/schedules";
  const [data,catalog]=await Promise.all([get(path),get("centers/"+chosen.id+"/catalog")]);
  if(current!==generation)return;
  panel.hidden=false;
  $("#message").textContent=data.enabled?"Horario de Santiago · Envíos sujetos al proceso programado":"Envío desactivado · Puedes preparar reglas y ver ejemplos.";
  const rules=node("div",null,"cards");
  const labels={daily:"Ayer",weekly:"Semana anterior",monthly:"Mes anterior"};
  for(const item of data.rules){
    const r=item.rule,card=node("article");
    card.append(node("h3",r.name),node("p",r.email),node("p",labels[r.frequency]+" · "+r.clock+" · "+r.fmt.toUpperCase()),
      node("p",item.last?"Último intento · "+displayCode(item.last):"Sin envíos"),
      button(item.active?"Pausar":"Activar",async()=>{
        if(!item.active&&!confirm("¿Activar la entrega a "+r.email+" para "+chosen.code+"?"))return;
        try{await write(path+"/"+item.id+"?active="+!item.active,{},"PUT");render()}catch{}
      }));
    if(demoMode)card.querySelector("button").remove();
    rules.append(card);
  }
  const form=node("form"),fields=node("div",null,"fields");
  control(fields,"Nombre","name").required=true;
  control(fields,"Destinatario","email","email").required=true;
  const freq=control(fields,"Periodo","frequency","select");
  for(const [key,label] of Object.entries(labels))freq.add(new Option(label,key));
  control(fields,"Hora local","clock","time","08:00").required=true;
  const fmt=control(fields,"Adjunto","fmt","select");
  for(const f of ["xlsx","pdf","csv"])fmt.add(new Option(f.toUpperCase(),f));
  const cat=control(fields,"Categoría","category","select");
  options(cat,catalog.categories,"Todas");
  const values=()=>({...Object.fromEntries(new FormData(form)),category:+cat.value||null});
  const preview=node("p");
  form.append(node("h3","Nueva regla para "+chosen.code),fields,button("Vista previa",async()=>{
    if(!form.reportValidity())return;
    try{
      const r=await write(path+"/preview",values());
      preview.textContent=r.start+" al "+r.end+" · "+clp.format(BigInt(r.total))+" · "+r.alerts.join(" ");
      updateSample();preview.append(node("span","Vista previa · Sin enviar"));
    }catch{}
  }),node("button","Guardar en pausa","primary"),preview);
  form.onsubmit=async e=>{
    e.preventDefault();
    try{await write(path,values());render()}catch{}
  };
  const box=node("section");box.append(node("h3","Reglas de envío programado"),rules);
  if(!data.rules.length)box.append(node("p","No hay reglas configuradas para esta clínica."));
  const active=data.rules.filter(i=>i.active);
  panel.append(viewMetrics([
    ["Reglas activas",active.length,"Hora de Santiago"],
    ["Destinatarios",new Set(active.map(i=>i.rule.email)).size,"Direcciones activas"],
    ["Reglas en pausa",data.rules.length-active.length,chosen.code],
    ["Envío automático",data.enabled?"Habilitado":"Desactivado","Configuración del servidor"]
  ]));
  const modal=demoMode?null:viewForm("Nueva regla de envío",form);
  const sample=node("section"),body=node("div");
  sample.append(node("h3","Vista previa del correo"),body);
  if(modal)sample.append(button("Preparar vista previa",modal.open));
  function updateSample(){
    const v=values();
    body.replaceChildren(node("p",v.name||"Reporte financiero · "+chosen.code),node("p",v.email||"Sin destinatario"),
      node("p",labels[v.frequency]+" · "+v.clock+" · "+v.fmt.toUpperCase()),node("p",preview.textContent));
  }
  form.oninput=()=>{preview.textContent="";updateSample()};
  updateSample();
  const layout=node("div",null,"split");layout.append(box,sample);
  panel.append(layout);panel.refresh=async()=>{};
}
