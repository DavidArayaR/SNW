// Borradores y solicitudes confirmadas por el usuario se almacenan por separado.
const localStore=(()=>{
  let db;
  const open=()=>db??=new Promise((resolve,reject)=>{
    const req=indexedDB.open(cfURLs.storage("clinicas-finanzas"),1);
    req.onupgradeneeded=()=>req.result.createObjectStore("local");
    req.onsuccess=()=>resolve(req.result);
    req.onerror=()=>reject(req.error);
  });
  async function run(mode,fn){
    try{
      const conn=await open();
      return await new Promise((resolve,reject)=>{
        const tx=conn.transaction("local",mode),req=fn(tx.objectStore("local"));
        tx.oncomplete=()=>resolve(req.result);
        tx.onabort=()=>reject(tx.error);
      });
    }catch(e){
      $("#notice").textContent="El navegador no pudo conservar los cambios locales. No cierres esta página.";
      throw e;
    }
  }
  return {
    put:(key,value)=>run("readwrite",s=>s.put(value,key)),
    remove:key=>run("readwrite",s=>s.delete(key)),
    list:prefix=>run("readonly",s=>s.getAll(IDBKeyRange.bound(prefix,prefix+"\uffff")))
  };
})();
const uid=()=>crypto.randomUUID();
window.addEventListener("online",()=>{if(profile&&activeId)retryQueue(activeId)});
window.addEventListener("offline",()=>state("Sin conexión · Se conservan los borradores"));
const domain=(id)=>profile.id+"/"+id+"/";
const pending=new Map(), activeRequests=new Map();
function state(text){$("#sync").textContent=text;$("#status").hidden=false}
function localDraft(key,value){
  if(demoMode)return Promise.resolve();
  const storage="draft/"+key;
  if(value===null){drafts.delete(key);return localStore.remove(storage)}
  drafts.set(key,structuredClone(value));
  return localStore.put(storage,{key,value:structuredClone(value)});
}
async function recover(id){
  if(demoMode)return;
  const scope=domain(id);
  const [saved,queue]=await Promise.all([localStore.list("draft/"+scope),localStore.list("pending/"+scope)]);
  for(const item of saved)if(!drafts.has(item.key))drafts.set(item.key,item.value);
  for(const item of queue)pending.set(item.key,item);
}
async function requestJSON(path,method,payload){
  const response=await apiFetch("/api/"+path,{method,headers:{"Content-Type":"application/json","X-CF-User":String(profile.id)},body:JSON.stringify(payload)});
  const json=await response.json();
  if(response.status===401)location.replace(cfURLs.path("/access"));
  if(!response.ok)throw Object.assign(Error(json.error.code),json.error,{status:response.status});
  return json.data;
}
function conflict(item,error){
  if(item.center!==+activeId)return;
  const box=node("dialog"),index=error.index??0;
  const c=item.payload.cells?.[index];
  const label=c?"Movimiento "+c.movement_id+" · "+(c.field==="cut_amount"?"Pagado":"Por pagar"):"Nota diaria";
  const original=item.original?.[index]??"";
  box.append(node("h2","Conflicto de edición"),node("p",label),
    node("p","Original · "+original),node("p","Guardado · "+error.current),
    node("p","Borrador · "+(c?.value??item.payload.body)),
    node("p",[error.author,error.time&&new Date(error.time).toLocaleString("es-CL",{timeZone:"America/Santiago"})].filter(Boolean).join(" · ")));
  async function discard(){
    await localStore.remove(item.key);
    pending.delete(item.key);
    box.close();
  }
  box.append(button("Conservar guardado",async()=>{
    await discard();
    for(const k of item.draftKeys)if(drafts.get(k)?.operation_id===item.draftVersions[k])await localDraft(k,null);
    state("Se conservó el valor guardado");
    if(panel.refresh)await panel.refresh([{entity:"movement",period:month.value},{entity:"note"}]);
    else render();
  }),button("Seguir revisando",()=>box.close()));
  if(!c||item.payload.cells.length===1){
    box.append(button("Aplicar mi versión",async()=>{
      const target=c||item.payload;
      target.version=error.version;target.operation_id=uid();delete target.lease;
      item.original=[error.current];item.error=null;
      await localStore.put(item.key,item);box.close();
      sendPending(item).catch(()=>{});
    }));
  }
  box.onclose=()=>box.remove();document.body.append(box);box.showModal();
}
async function sendPending(item){
  if(activeRequests.has(item.key))return activeRequests.get(item.key);
  const task=(async()=>{
    state("Guardando…");
    try{
      const result=await requestJSON(item.path,item.method,item.payload);
      await localStore.remove(item.key);
      pending.delete(item.key);
      for(const k of item.draftKeys){
        if(drafts.get(k)?.operation_id===item.draftVersions[k])await localDraft(k,null);
      }
      if(item.center===+activeId){
        state("Guardado");$("#notice").textContent="";
        if(panel.refresh)await panel.refresh([{entity:"movement",period:month.value},{entity:"note"}]);
      }
      return result;
    }catch(e){
      if(!pending.has(item.key))throw e;
      if(e.status&&e.status<500){
        item.error={...e};await localStore.put(item.key,item);
        if(e.code==="STALE_VERSION"&&e.current!==undefined){
          state("Conflicto");conflict(item,e);
        }else{
          state("Cambio pendiente");
          const messages={CELL_LOCKED:"Celda bloqueada",PERIOD_CLOSED:"Periodo cerrado",INVALID_AMOUNT:"Importe inválido",INVALID_CATALOG:"Catálogo desactivado",FORBIDDEN:"Sin permiso"};
          $("#notice").textContent=(messages[e.code]||"Revisa los datos")+(e.index!=null?" · Celda "+(e.index+1)+" del rango":"");
        }
      }else state("Sin conexión · Cambio pendiente");
      throw e;
    }finally{activeRequests.delete(item.key)}
  })();
  activeRequests.set(item.key,task);return task;
}
async function submitLocal(path,method,payload,keys=[],original=[]){
  if(demoMode)throw Error("Ejemplos de solo lectura");
  const id=payload.center_id??+activeId;
  const item={center:id,key:"pending/"+domain(id)+(payload.operation_id||payload.cells[0].operation_id),
    path,method,payload,original,draftKeys:keys,draftVersions:Object.fromEntries(keys.map(k=>[k,drafts.get(k)?.operation_id])),
    created:Date.now()};
  await localStore.put(item.key,item);
  pending.set(item.key,item);
  return sendPending(item);
}
async function retryQueue(id,manual=false){
  const scope="pending/"+domain(id);
  for(const item of [...pending.values()].sort((a,b)=>a.created-b.created)){
    if(+activeId!==+id||!item.key.startsWith(scope))continue;
    if(item.error?.code==="STALE_VERSION"){
      if(manual&&item.error.current!==undefined)conflict(item,item.error);
      state("Conflicto pendiente");continue;
    }
    if(item.error&&!manual&&item.error.code!=="CELL_LOCKED")continue;
    if(activeRequests.has(item.key))continue;
    state("Sincronizando…");
    try{await sendPending(item)}catch{}
  }
}
