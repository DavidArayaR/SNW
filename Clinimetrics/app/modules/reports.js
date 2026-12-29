function bars(title,group){
  const box=node("article");box.append(node("h3",title));
  const max=Math.max(1,...Object.values(group).map(Number));
  for(const [name,value] of Object.entries(group)){
    const line=node("div",null,"bar"),fill=node("i");
    fill.style.width=100*Number(value)/max+"%";
    line.append(node("span",name),node("span",clp.format(BigInt(value))),fill);
    box.append(line);
  }
  return box;
}
function trend(series){
  const box=node("article"),ns="http://www.w3.org/2000/svg";
  box.append(node("h3","Evolución diaria y acumulada"));
  const svg=document.createElementNS(ns,"svg");svg.setAttribute("viewBox","0 0 700 210");
  svg.setAttribute("aria-label","Gasto diario y acumulado en pesos");
  const values=Object.values(series).map(Number),max=Math.max(1,values.reduce((a,b)=>a+b,0));
  for(const sum of [true,false]){
    const line=document.createElementNS(ns,"polyline");
    let running=0;
    const points=values.map((v,i)=>{
      running+=v;
      const x=12+676*i/Math.max(values.length-1,1),y=192-176*(sum?running:v)/max;
      return x+","+y;
    });
    if(points.length===1)points.push("688,"+points[0].split(",")[1]);
    line.setAttribute("fill","none");line.setAttribute("stroke",sum?"var(--plot-blue,#00467d)":"var(--plot-green,#0f766e)");
    line.setAttribute("stroke-width","3");line.setAttribute("points",points.join(" "));svg.append(line);
  }
  box.append(svg,node("p","Verde · Diario   /   Azul · Acumulado"));
  const heat=node("div",null,"heat"),peak=Math.max(1,...values);
  for(const [d,v] of Object.entries(series)){
    const tile=node("span",d.slice(-2));tile.title=d+" · "+clp.format(BigInt(v));
    const ratio=Number(v)/peak;
    tile.style.background="rgba(0,70,125,"+(.05+.95*ratio)+")";
    if(ratio>.55)tile.style.color="white";
    heat.append(tile);
  }
  box.append(node("h3","Intensidad diaria"),heat);return box;
}
async function statsView(chosen,current,downloads){
  const base="centers/"+chosen.id;
  const [data,health]=await Promise.all([get(base+"/catalog"),get("health")]);
  if(current!==generation)return;
  panel.hidden=false;
  const form=node("form",null,"fields"),result=node("div"),quick=control(form,"Periodo","preset","select");
  for(const [key,label] of [["month","Mes"],["day","Día"],["week","Semana"],["quarter","Trimestre"],["year","Año"],["7","Últimos 7 días"],["30","Últimos 30 días"],["free","Personalizado"]])quick.add(new Option(label,key));
  const start=control(form,"Desde","start","date"),end=control(form,"Hasta","end","date");
  const cat=control(form,"Categoría","category","select");options(cat,data.categories,"Todas");
  const origin=control(form,"Origen","origin","select");
  for(const [id,name] of Object.entries({"":"Todos",manual:"Manual",snw:"SNW histórico",meta:"Meta API",recurring:"Recurrente",import:"Importado"}))origin.add(new Option(name,id));
  const status=control(form,"Estado","status","select");
  status.add(new Option("Vigente","active"));status.add(new Option("Anulado","void"));
  const all=allSelected();
  const links=node("div",null,"row");
  const layout=node("div",null,"reportLayout");
  if(!downloads){
    const modes=node("div",null,"modePills");
    for(const [key,label] of [["day","Diario"],["week","Semanal"],["month","Mensual"],["year","Anual"]]){
      const b=button(label,()=>{quick.value=key;preset();update()});
      b.dataset.key=key;modes.append(b);
    }
    $("#actions").append(modes);
    const advanced=button("Más filtros",()=>{
      const expanded=form.classList.toggle("showFilters");
      advanced.setAttribute("aria-expanded",String(expanded));
      advanced.textContent=expanded?"Menos filtros":"Más filtros";
    });
    advanced.className="statToggle";advanced.setAttribute("aria-expanded","false");
    form.append(advanced);
    cat.options[0].textContent="Todas las categorías";
  }
  result.className="reportResults";
  if(downloads){
    const controls=node("section"),preview=node("section");
    controls.append(node("h3","Parámetros del reporte"),form);
    if(!demoMode)controls.append(node("h3","Exportar archivo"),links);
    preview.append(node("h3","Vista previa · Formato ejecutivo"),result);
    layout.append(controls,preview);panel.append(layout);
  }else panel.append(form,links,result);
  const downloadsUI=downloads?reportDownloads(chosen):null;
  if(downloads)panel.append(downloadsUI.box);
  const iso=day=>day.toISOString().slice(0,10);
  function preset(){
    const [y,m]=month.value.split("-").map(Number);
    if(!y||!m)return;
    const date=(mm,d)=>iso(new Date(Date.UTC(y,mm-1,d)));
    const today=new Date(health.date+"T00:00Z"),anchor=new Date((health.date.startsWith(month.value)?health.date:date(m,1))+"T00:00Z");
    const monday=+anchor-((anchor.getUTCDay()+6)%7)*86400000;
    const q=Math.floor((m-1)/3)*3+1;
    const periods={day:[iso(anchor),iso(anchor)],month:[date(m,1),date(m+1,0)],
      week:[iso(new Date(monday)),iso(new Date(monday+6*86400000))],
      quarter:[date(q,1),date(q+3,0)],year:[date(1,1),date(13,0)]};
    for(const n of [7,30])periods[n]=[iso(new Date(+today-(n-1)*86400000)),health.date];
    if(periods[quick.value])[start.value,end.value]=periods[quick.value];
  }
  let ticket=0;
  async function update(){
    const seq=++ticket;
    links.replaceChildren();
    if(!start.value||!end.value||start.value>end.value){result.textContent="Revisa las fechas.";return}
    const params=new URLSearchParams({start:start.value,end:end.value,status:status.value,all_centers:all});
    if(cat.value)params.set("category",cat.value);
    if(origin.value)params.set("origin",origin.value);
    const path=base+"/reports?"+params;
    try{
      const prior=new URLSearchParams(params);
      prior.set("end",iso(new Date(Date.parse(start.value)-86400000)));
      prior.set("start",iso(new Date(Date.parse(start.value)*2-Date.parse(end.value)-86400000)));
      const [report,comparison]=await Promise.all([get(path),downloads?null:get(base+"/reports?"+prior)]);
      if(current!==generation||ticket!==seq)return;
      for(const b of document.querySelectorAll("#actions [data-key]"))b.setAttribute("aria-pressed",String(b.dataset.key===quick.value));
      const total=BigInt(report.total),prev=BigInt(report.previous),diff=total-prev;
      const g=report.groups,days=Object.keys(g.daily).length;
      const avg=days?(total+BigInt(Math.floor(days/2)))/BigInt(days):0n;
      $("#message").textContent=report.rows+(report.rows===1?" movimiento":" movimientos")+" · Corte "+timeCL(report.cutoff);
      result.replaceChildren();
      const cards=node("div",null,"cards reportMetrics");
      for(const [title,value] of [["Total",total],["Confirmado",report.confirmed],["Estimado pendiente",report.pending]]){
        const card=node("article",title);card.append(node("strong",clp.format(BigInt(value))));cards.append(card);
      }
      if(downloads){
        result.append(node("h2","CliniMetrics"),node("p","Reporte Consolidado de Gastos Operacionales · "+start.value+" – "+end.value),cards,
          viewTable("Consolidado",["Clínica","Total"],[...Object.entries(g.clinics).map(([name,value])=>[name,clp.format(BigInt(value))]),["Total general",clp.format(total)]]));
      }else{
        const average=node("article","Promedio diario");average.append(node("strong",days?clp.format(avg):"—"));
        cards.append(average);
        result.append(cards,node("p","Diferencia frente a los "+((Date.parse(end.value)-Date.parse(start.value))/86400000+1)+" días anteriores · "+clp.format(diff)+" · "+(prev?((Number(diff)*100)/Number(prev)).toFixed(2)+" %":"Porcentaje no definido")));
        result.append(node("p","Promedio por día registrado · "+(days?clp.format(avg):"—")+" · "+days+" días con movimientos"));
        if(days&&quick.value==="month"){
          const projected=avg*BigInt(Number(end.value.slice(-2)));
          result.append(node("p","Proyección mensual · "+clp.format(projected)+" · Promedio redondeado por días del mes"));
        }
      }
      if(downloads&&!demoMode){
        for(const fmt of ["xlsx","pdf","csv"]){
          const a=node("a","Descargar "+fmt.toUpperCase(),"download");a.href=cfURLs.api(path+"&fmt="+fmt);downloadsUI.download(a,fmt);links.append(a);
        }
      }else if(!downloads){
        const series={};
        for(let t=Date.parse(start.value);t<=Date.parse(end.value);t+=86400000){
          const d=iso(new Date(t));series[d]=g.daily[d]||"0";
        }
        const charts=node("div",null,"cards");
        charts.append(bars("Clínicas",g.clinics),bars("Categorías",g.categories),
          bars("Estado del gasto",{"Confirmado":report.confirmed,"Pendiente":report.pending}));
        const line=trend(series),heat=node("article"),grid=node("div",null,"statCharts");
        heat.append(node("h3","Mapa de calor mensual"),line.querySelector(".heat"));
        line.lastElementChild.remove();
        const previous=Object.keys(series).map((_,i)=>Number(comparison.groups.daily[iso(new Date(Date.parse(prior.get("start"))+86400000*i))]||0));
        grid.append(plot("Comparación entre periodos",series,false,previous),heat,
          bars("Estimados frente a confirmados",{Confirmado:report.confirmed,Estimado:report.pending}),line);
        const explanation=node("details");
        explanation.append(node("summary","Ver cálculos del periodo"),...result.querySelectorAll(":scope > p"));
        result.append(grid,explanation,charts);
      }
      if(!downloads)result.append(bars("Totales por año",g.yearly),bars("Totales por mes",g.monthly),bars("Totales por semana",g.weekly));
    }catch(e){if(current===generation&&ticket===seq)result.textContent=e.message}
  }
  form.onchange=e=>{
    if(e.target===quick)preset();
    if(e.target===start||e.target===end)quick.value="free";
    update();
  };
  panel.refresh=update;
  panel.refreshAll=()=>all&&!links.contains(document.activeElement)&&!form.contains(document.activeElement)?update():null;
  preset();await update();
}

function reportDownloads(chosen){
  const box=node("section",null,"exportLog");
  const key=cfURLs.storage("exports/"+profile.id+"/"+chosen.id);
  let log=[];
  if(demoMode)log=examples.exportsLog(chosen.code);
  else try{log=JSON.parse(sessionStorage.getItem(key)||"[]")}catch{}
  function draw(){
    box.replaceChildren(node("h3","Historial de reportes generados"),node("p","Esta pestaña · "+chosen.code));
    if(!log.length){box.append(node("p","Todavía no has generado reportes en esta sesión."));return}
    const wrap=node("div",null,"scroll"),table=node("table"),head=table.createTHead().insertRow(),body=table.createTBody();
    for(const label of ["Fecha y hora","Periodo","Clínicas","Formato","Tamaño"])head.append(node("th",label));
    for(const entry of log){
      const row=body.insertRow();
      for(const value of [timeCL(entry.time),entry.period,entry.scope,entry.format,entry.kb+" KB"])row.insertCell().textContent=value;
    }
    mobileRows(table);wrap.append(table);box.append(wrap);
  }
  function download(link,fmt){
    link.dataset.icon="download";
    link.onclick=async e=>{
      if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
      e.preventDefault();
      if(link.ariaBusy==="true")return;
      link.ariaBusy="true";
      const query=new URL(link.href).searchParams;
      try{
        const response=await fetch(link.href,{headers:{"X-CF-User":String(profile.id)}});
        if(response.status===401){location.replace(cfURLs.path("/access"));return}
        if(!response.ok)throw Error();
        const blob=await response.blob(),save=node("a");
        save.href=URL.createObjectURL(blob);
        save.download="gastos-"+query.get("start")+"-"+query.get("end")+"."+fmt;
        save.click();setTimeout(()=>URL.revokeObjectURL(save.href),60000);
        log.unshift({time:new Date().toISOString(),period:["start","end"].map(k=>query.get(k).split("-").reverse().join("/")).join(" – "),
          scope:query.get("all_centers")==="true"?"Todas las autorizadas":chosen.code,format:fmt.toUpperCase(),kb:Math.ceil(blob.size/1024)});
        log=log.slice(0,20);
        try{sessionStorage.setItem(key,JSON.stringify(log))}catch{}
        draw();
      }catch{$("#notice").textContent="No se pudo generar el reporte. Revisa la conexión y tus permisos."}
      finally{link.ariaBusy="false"}
    };
  }
  draw();return {box,download};
}
