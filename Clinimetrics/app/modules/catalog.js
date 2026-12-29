const panel=$("#module");
const titles={centers:"Clínicas",categories:"Categorías",channels:"Canales",subcategories:"Subcategorías"};
const drafts=new Map();
function node(tag,text,cls){
  const el=document.createElement(tag);
  if(text!=null)el.textContent=text;
  if(cls)el.className=cls;
  return el;
}
function button(label,fn){
  const b=node("button",label);b.type="button";b.onclick=fn;return b;
}
function control(parent,label,name,type="text",value=""){
  const wrapper=node("label",label), el=node(type==="select"?"select":"input");
  if(type!=="select")el.type=type;
  el.name=name;el.value=value;
  el.setAttribute("aria-label",label);
  if(type==="text"||type==="number")el.placeholder=label;
  if(type==="checkbox")el.checked=!!value;
  wrapper.append(el);parent.append(wrapper);return el;
}
function options(select,items,placeholder){
  const prev=select.value;
  select.replaceChildren();
  if(placeholder)select.add(new Option(placeholder,""));
  for(const it of items)select.add(new Option(it.name,it.id));
  if(Array.from(select.options).some(x=>x.value===prev))select.value=prev;
}
async function write(path,payload,method="POST"){
  $("#sync").textContent="Guardando…";$("#notice").textContent="";
  try{
    const r=await apiFetch("/api/"+path,{method,headers:{"Content-Type":"application/json","X-CF-User":String(profile.id)},body:JSON.stringify(payload)});
    const result=await r.json();
    if(!r.ok){
      const errors={PERIOD_CLOSED:"Periodo cerrado",CELL_LOCKED:"Otra persona está editando el movimiento",PERIOD_CHANGED:"El estado del mes cambió. Actualiza el historial.",SWITCH_CENTER_FIRST:"Selecciona otra clínica antes de desactivar la actual.",DUPLICATE:"Ya existe esa abreviatura o referencia.",INVALID_CATALOG:"La clasificación dejó de estar disponible.",STALE_VERSION:"Otra persona cambió este gasto. Revisa la versión actual."};
      throw Error(errors[result.error?.code]||"No se pudo guardar. Revisa permisos y datos.");
    }
    $("#sync").textContent="Guardado";
    return result.data;
  }catch(e){$("#sync").textContent="Sin guardar";$("#notice").textContent=e.message;throw e}
}
async function refreshCenters(){
  const prior=activeId;
  profile=await get("me");
  populateCenters();
  applyScope(document.body.dataset.view);
  if(activeId!==prior)connect();
}
function editor(kind,item,data,path){
  const popup=node("dialog"),form=node("form"),fields=node("div",null,"fields");
  popup.append(form);document.body.append(popup);
  form.append(node("h2",titles[kind]),fields);
  const name=control(fields,"Nombre","name","text",item.name||"");
  name.required=true;name.maxLength=160;
  const code=control(fields,"Abreviatura","code","text",item.code||"");
  code.required=true;code.maxLength=32;
  control(fields,"Color","color","color",item.color||"#00467d");
  const order=control(fields,"Orden","sort_order","number",item.sort_order??10);
  order.min=0;order.max=99999;order.required=true;
  if(kind==="subcategories"){
    const parent=control(fields,"Categoría padre","category_id","select");
    options(parent,data.categories);parent.required=true;
    if(item.id){parent.value=item.category_id;parent.disabled=true}
  }
  const active=control(fields,"Activo","active","checkbox",item.active??true);
  const save=node("button","Guardar","primary"),error=node("output");
  form.append(error,button("Cancelar",()=>popup.close()),save);
  popup.onclose=()=>popup.remove();
  form.onsubmit=async e=>{
    e.preventDefault();save.disabled=true;
    const values=Object.fromEntries(new FormData(form));
    values.active=active.checked;values.sort_order=Number(order.value);
    if(kind==="subcategories")values.category_id=Number(form.elements.category_id.value);
    try{
      await write(path+"/"+kind+(item.id?"/"+item.id:""),values,item.id?"PUT":"POST");
      popup.close();await refreshCenters();render();
    }catch(err){error.textContent=err.message;save.disabled=false}
  };
  popup.showModal();
}
async function catalogView(data,path,clinics){
  const current=generation;
  const [y,m]=month.value.split("-").map(Number);
  const start=month.value+"-01",end=new Date(Date.UTC(y,m,0)).toISOString().slice(0,10);
  const groups=await Promise.all((clinics?profile.centers:[profile.centers.find(c=>c.id===+center.value)]).map(async c=>{
    const base="centers/"+c.id;
    const [rows,budgets]=await Promise.all([get(base+"/movements?start="+start+"&end="+end),clinics?get(base+"/budgets?month="+start):null]);
    return {id:c.id,rows:rows.filter(r=>r.status==="active"),limit:totalOf(budgets?.items.filter(r=>r.span==="month")||[],"amount")};
  }));
  if(current!==generation)return;
  const entries=groups.flatMap(g=>g.rows);
  const cost=rows=>totalOf(rows,"cut_amount")+totalOf(rows,"payable");
  const limit=totalOf(groups,"limit"),spent=cost(entries);
  if(clinics)panel.append(viewMetrics([
    ["Clínicas activas",data.centers.filter(c=>c.active).length,"Chile"],
    ["Gasto acumulado",clp.format(spent),month.value],
    ["Presupuesto consolidado",clp.format(limit),sheetPercent(spent,limit)+" ejecutado"],
  ]));
  const extra=node("details");extra.append(node("summary","Administrar canales y subcategorías"));
  $("#message").textContent=clinics?"Administración de clínicas y referencias de integración":"Configuración de canales y subcategorías por clínica";
  for(const kind of clinics?["centers"]:["categories","channels","subcategories"]){
    const head=node("div",null,"row"),cards=node("div",null,"cards");
    head.append(node("h3",titles[kind]));
    if(data.global_admin){
      const add=()=>editor(kind,{},data,path);
      if(kind==="categories"||clinics)action(clinics?"Agregar centro":"Nueva categoría","add",add,true);
      else head.append(button("Agregar",add));
    }
    for(const item of data[kind]){
      const card=node("article",null,"catalogCard"),badge=node("span",item.code,"badge");
      card.style.setProperty("--accent",item.color||"#00467d");
      badge.style.borderLeftColor=item.color;
      card.append(badge,node("h3",item.name),node("p",(item.active?"Activo":"Inactivo")+" · Orden "+item.sort_order));
      if(clinics||kind==="categories"){
        const group=groups.find(g=>g.id===item.id);
        const rows=clinics?group?.rows:entries.filter(r=>r.category_id===item.id);
        const enabled=data.links.filter(l=>l.active&&l.category_id===item.id);
        const platforms=data.channels.filter(c=>enabled.some(l=>l.channel_id===c.id)).map(c=>c.name);
        const status=node("span",item.active?"Activa":"Inactiva",item.active?"pill success":"pill");
        if(!clinics){badge.textContent="";badge.dataset.icon=["monitoring","chat_bubble_outline","hub","settings"][(item.id-1)%4]}
        card.replaceChildren(badge,status,node("h3",item.name));
        if(clinics)card.append(node("p","Presupuesto · "+(group?clp.format(group.limit):"—")));
        card.append(node("strong",rows?clp.format(cost(rows)):"—"));
        if(!clinics)card.append(node("p",platforms.join(", ")+" · "+sheetPercent(cost(rows),spent)));
      }
      if(item.category_id)card.append(node("p",data.categories.find(c=>c.id===item.category_id)?.name));
      if(!demoMode&&(clinics||data.global_admin)){
        const edit=button("Editar",()=>editor(kind,item,data,path));
        edit.dataset.icon="edit";edit.setAttribute("aria-label","Editar "+item.name);
        card.append(edit);
      }
      cards.append(card);
    }
    if(clinics||kind==="categories")panel.append(cards);
    else extra.append(head,cards);
  }
  if(clinics)return;
  const rows=data.links.filter(l=>l.active).map(l=>{
    const ch=data.channels.find(c=>c.id===l.channel_id),cat=data.categories.find(c=>c.id===l.category_id);
    return [ch?.name,cat?.name,clp.format(cost(entries.filter(r=>r.channel_id===l.channel_id&&r.category_id===l.category_id))),ch?.active&&cat?.active?"Activo":"Inactivo"];
  });
  panel.append(viewTable("Plataformas y subcategorías habilitadas",["Plataforma","Categoría padre","Ejecutado","Estado"],rows),extra);
  extra.append(node("h3","Canales habilitados en "+center.selectedOptions[0].text));
  for(const cat of data.categories.filter(c=>c.active)){
    const line=node("fieldset"),fields=node("div",null,"row");
    line.append(node("legend",cat.name),fields);extra.append(line);
    for(const ch of data.channels.filter(c=>c.active)){
      const linked=data.links.find(x=>x.category_id===cat.id&&x.channel_id===ch.id);
      const box=control(fields,ch.name,"enabled","checkbox",linked?.active);
      box.disabled=demoMode;
      box.onchange=async()=>{
        box.disabled=true;
        try{await write(path+"/links",{category_id:cat.id,channel_id:ch.id,active:box.checked},"PUT")}
        catch{box.checked=!box.checked}finally{box.disabled=false}
      };
    }
  }
}
async function moduleView(title,chosen,current){
  $("#message").textContent="Cargando…";
  const base="centers/"+chosen.id, path=base+"/catalog";
  try{
    const data=await get(path);
    if(current!==generation)return;
    panel.hidden=false;
    if(title==="Planilla de gastos")await daily(data,chosen,base,current);
    else await catalogView(data,path,title==="Clínicas y centros");
  }catch(e){if(current===generation)$("#message").textContent=e.message}
}
