async function importsView(chosen,current){
  const base="centers/"+chosen.id,path=base+"/imports";
  const data=await get(base+"/catalog");
  if(current!==generation)return;
  const form=node("form"),mapping=node("div",null,"fields"),preview=node("div",null,"scroll");
  const history=node("section"),help=node("details"),template=node("a","Descargar plantilla CSV","download");
  const columns=["fecha","categoria","canal","pagado","por_pagar","descripcion"];
  template.download="gastos.csv";
  template.href="data:text/csv;charset=utf-8,"+encodeURIComponent("\ufeff"+columns.join(";")+"\r\n");
  help.append(node("summary","Categorías y canales habilitados"));
  for(const link of data.links.filter(l=>l.active)){
    const k=data.categories.find(k=>k.id===link.category_id&&k.active&&!k.snw_only);
    const h=data.channels.find(h=>h.id===link.channel_id&&h.active);
    if(k&&h)help.append(node("p",k.id+" · "+k.name+" / "+h.id+" · "+h.name));
  }
  const file=control(form,"Archivo CSV","file","file");file.accept=".csv";file.required=true;
  const check=node("button","Vista previa","primary"),commit=button("Confirmar importación",confirmBatch);
  const status=node("p");
  commit.disabled=true;
  form.append(mapping,check,status,preview,commit);
  panel.hidden=false;
  $("#message").textContent="Importar gastos · "+chosen.code;
  if(!demoMode)panel.append(template,node("p","CSV UTF-8 de hasta 500 filas. Usa fecha AAAA-MM-DD, identificadores numéricos y pesos enteros sin separadores. No incluyas datos de pacientes."),help,form,history);
  if(demoMode)panel.append(history);
  let payload=null,ticket=0,serial=0;
  function clearPreview(){
    ticket++;payload=null;commit.disabled=true;preview.replaceChildren();status.textContent="";
  }
  file.onchange=()=>{mapping.replaceChildren();clearPreview()};
  mapping.onchange=clearPreview;
  form.onsubmit=async e=>{
    e.preventDefault();clearPreview();
    const seq=ticket,source=file.files[0];
    if(!source||source.size>500000){status.textContent="Selecciona un CSV de hasta 500 KB.";return}
    try{
      const text=new TextDecoder("utf-8",{fatal:true}).decode(await source.arrayBuffer());
      const names=Object.fromEntries(Array.from(mapping.querySelectorAll("select"),s=>[s.name,s.value]));
      const result=await requestJSON(path+"/preview","POST",{text,mapping:names});
      if(seq!==ticket||current!==generation)return;
      mapping.replaceChildren();
      for(const name of columns){
        const select=control(mapping,name,name,"select");
        select.add(new Option("Seleccionar columna",""));
        for(const h of result.headers)select.add(new Option(h,h));
        const legacy=name==="pagado"&&!result.headers.includes(name)&&result.headers.includes("corte");
        select.value=names[name]||(legacy?"corte":name);select.required=true;
      }
      if(!result.rows.length){status.textContent="Asigna cada columna y vuelve a revisar.";return}
      const table=node("table"),head=table.createTHead().insertRow(),body=table.createTBody();
      for(const label of ["Fila",...columns,"Validación"])head.append(node("th",label));
      let total=0n;
      for(const row of result.rows){
        const tr=body.insertRow();
        for(const value of [row.line,...(row.values.length?row.values:Array(6).fill("")),row.errors.join(" · ")||"Correcta"])tr.insertCell().textContent=value;
        if(!row.errors.length)total+=BigInt(row.values[3])+BigInt(row.values[4]);
      }
      mobileRows(table);preview.append(table);
      if(!result.token){status.textContent="Corrige las filas observadas antes de importar.";return}
      payload={text,mapping:names,token:result.token};commit.disabled=false;
      status.textContent=result.rows.length+" gastos · "+clp.format(total)+" · "+chosen.code;
    }catch{if(seq===ticket)status.textContent="Revisa la codificación, los encabezados y el límite de 500 filas."}
  };
  async function confirmBatch(){
    if(!payload||!confirm("¿Registrar "+status.textContent+"?"))return;
    commit.disabled=true;
    try{
      const id=await requestJSON(path+"/confirm","POST",payload);
      clearPreview();form.reset();mapping.replaceChildren();status.textContent="Lote #"+id+" registrado.";
      await refresh();
    }catch{status.textContent="Revisa los lotes guardados y vuelve a generar la vista previa."}
  }
  async function refresh(){
    const seq=++serial,batches=await get(path);
    if(current!==generation||seq!==serial)return;
    history.replaceChildren(node("h3","Lotes de "+chosen.code));
    for(const batch of batches){
      const line=node("div",null,"row");
      line.append(node("p","#"+batch.id+" · "+batch.created+" UTC · "+batch.count+" gastos"));
      if(batch.reversed)line.append(node("b","Revertido · "+batch.kept+" con cambios conservados"));
      else if(!demoMode)line.append(button("Revertir lote",async()=>{
        const reason=prompt("Se anularán solo los gastos sin correcciones posteriores. Escribe el motivo de reversión.");
        if(!reason?.trim())return;
        try{
          const kept=await write(path+"/"+batch.id+"/reverse",{reason});
          status.textContent="Lote revertido. Gastos con cambios conservados · "+kept;
          await refresh();
        }catch{}
      }));
      history.append(line);
    }
  }
  panel.refresh=async events=>{
    if(events.some(e=>e.entity==="import"))await refresh();
  };
  await refresh();
}
