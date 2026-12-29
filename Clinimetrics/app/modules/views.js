const mobileHeadings={
  category:"Categorías",domain:"Centros registrados",settings:"Sistema",mail:"Correos y alertas",
  monitoring:"Análisis y estadísticas",autorenew:"Gastos recurrentes",history:"Auditoría de cambios",
  hub:"Integraciones",account_balance_wallet:"Presupuestos mensuales",summarize:"Generador de reportes",group:"Equipo y roles"
};
function viewLayout(name){
  const view=document.body.dataset.view;
  $("#heading").dataset.short=mobileHeadings[view]||views[name][1];
  if(view==="table_chart")return;
  sheetNavigation(name);
  const scope=sheetIcon("calendar_month","Clínica y periodo",()=>{
    const open=$("#selectors").classList.toggle("expanded");
    scope.setAttribute("aria-expanded",open);
  });
  scope.id="scopeToggle";scope.setAttribute("aria-expanded","false");
  $("#selectors").classList.remove("expanded");$("#selectors").before(scope);
  const alerts=$("#alerts");
  if(!$("#mobileAlerts")){
    const copy=button("Avisos",()=>alerts.click());copy.id="mobileAlerts";copy.dataset.icon="notifications";
    $("#selectors").append(copy);
  }
}
function viewMetrics(items){
  const grid=node("div",null,"viewMetrics");
  for(const [label,value,caption] of items){
    const card=node("article");
    card.append(node("h3",label),node("strong",String(value)));
    if(caption)card.append(node("small",caption));
    grid.append(card);
  }
  return grid;
}
function viewForm(label,form,init){
  const modal=node("dialog",null,"viewDialog"),close=sheetIcon("close","Cerrar",()=>modal.close());
  const error=node("output");
  modal.append(close,form,error);panel.append(modal);
  const observer=new MutationObserver(()=>{if(modal.open)error.textContent=$("#notice").textContent});
  modal.onclose=()=>observer.disconnect();
  panel.dispose=()=>observer.disconnect();
  const open=()=>{
    error.textContent="";observer.observe($("#notice"),{childList:true,subtree:true});
    modal.showModal();
  };
  if(label)action(label,"add",()=>{init?.();open()},true);
  return {open,close:()=>modal.close()};
}
function viewTable(title,labels,rows){
  const section=node("section",null,"viewTable"),wrap=node("div",null,"scroll"),table=node("table");
  const heading=table.createTHead().insertRow(),body=table.createTBody();
  for(const label of labels)heading.append(node("th",label));
  for(const values of rows){
    const row=body.insertRow();
    for(const value of values)row.insertCell().append(value??"—");
  }
  mobileRows(table);wrap.append(table);section.append(node("h3",title),wrap);return section;
}
function exportVisible(table,name){
  const csv=Array.from(table.rows,row=>Array.from(row.cells).slice(0,-1).map(cell=>{
    const raw=cell.textContent.trim().replaceAll('"','""');
    return '"'+(/^[=+@-]/.test(raw)?"'":"")+raw+'"';
  }).join(";")).join("\r\n");
  const link=node("a");link.download=name+".csv";
  link.href=URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
function totalOf(items,key){
  return items.reduce((n,r)=>n+BigInt(r[key]??0),0n);
}
