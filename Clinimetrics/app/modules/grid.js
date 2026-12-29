const amountFields=["cut_amount","payable"];
const amountValid=s=>/^(0|[1-9]\d{0,18})$/.test(s);
const historyStacks=new Map();
let liveLocks=[];
function paintLocks(){
  for(const td of document.querySelectorAll("#daily [data-field]")){
    const lock=liveLocks.find(l=>l.id===+td.dataset.id&&l.field===td.dataset.field);
    td.dataset.owner=lock&&!td.querySelector("input")?lock.name:"";
  }
}
function installGrid(table,chosen,day,rows){
  const scope=domain(chosen.id)+day,base="centers/"+chosen.id;
  const path=base+"/batch";
  const stack=historyStacks.get(scope)||{undo:[],redo:[]};
  historyStacks.set(scope,stack);
  const fields=()=>Array.from(table.querySelectorAll("td[data-field]"));
  const draftKey=td=>scope+"/"+td.dataset.id+"/"+td.dataset.field;
  const record=td=>rows().find(r=>r.id===+td.dataset.id);
  const lockPath=td=>base+"/locks/"+td.dataset.id;
  let edit=null,anchor=null,drag=false;
  const tool=node("div",null,"row");
  const undo=button("Deshacer",()=>travel("undo")),redo=button("Rehacer",()=>travel("redo"));
  tool.append(undo,redo,button("Revisar pendientes",()=>retryQueue(chosen.id,true)));
  for(const [b,icon,title] of [[undo,"undo","Deshacer"],[redo,"redo","Rehacer"],[tool.lastChild,"sync","Revisar pendientes"]]){
    b.setAttribute("aria-label",title);b.title=title;b.dataset.icon=icon;b.textContent="";
  }
  tool.className="sheetTools";
  table.closest(".sheetBox").querySelector(".sheetHead").append(tool);
  function buttons(){
    undo.disabled=!stack.undo.length;redo.disabled=!stack.redo.length;
  }
  buttons();
  function select(td,extend){
    const list=fields(),end=list.indexOf(td);
    if(!extend||!list.includes(anchor))anchor=td;
    const start=list.indexOf(anchor);
    list.forEach((el,i)=>{
      const inside=Math.floor(i/2)>=Math.floor(Math.min(start,end)/2)&&Math.floor(i/2)<=Math.floor(Math.max(start,end)/2)&&
        (start%2!==end%2||i%2===end%2);
      el.classList.toggle("selected",inside);
    });
  }
  function cell(td,value){
    const r=record(td);
    return {movement_id:r.id,center_id:chosen.id,version:r.version,field:td.dataset.field,value,operation_id:uid()};
  }
  function inverse(cells,original,result){
    const versions=new Map(result.map(r=>[r.id,r.version]));
    return cells.map((c,i)=>({...c,value:original[i],operation_id:uid(),version:versions.get(c.movement_id),lease:undefined}));
  }
  async function commit(cells,original,keys=[]){
    const result=await submitLocal(path,"POST",{cells},keys,original);
    stack.undo.push(inverse(cells,original,result));
    stack.redo=[];buttons();
  }
  async function travel(direction){
    if(edit||!stack[direction].length||panel.dataset.closed==="true")return;
    const batch=stack[direction].at(-1);
    const cells=batch.map(c=>({...c,reason:direction}));
    const original=cells.map(c=>rows().find(r=>r.id===c.movement_id)?.[c.field]);
    if(original.includes(undefined)){state("El movimiento ya no está visible");return}
    undo.disabled=redo.disabled=true;
    try{
      const result=await submitLocal(path,"POST",{cells},[],original);
      stack[direction].pop();
      stack[direction==="undo"?"redo":"undo"].push(inverse(cells,original,result));
    }catch{}finally{buttons()}
  }
  async function release(e){
    clearInterval(e.timer);
    try{await requestJSON(lockPath(e.td),"POST",{...e.lease,release:true})}catch{}
  }
  async function finish(save){
    const e=edit;if(!e)return true;
    const {td,input,key,baseValue}=e;
    if(save&&!amountValid(input.value)){
      state("Ingresa pesos enteros sin separadores");input.focus();return false;
    }
    edit=null;clearInterval(e.timer);
    td.textContent=clp.format(BigInt(record(td)?.[td.dataset.field]??baseValue));
    if(!save||input.value===baseValue){
      await localDraft(key,null);await release(e);state("Sin cambios pendientes");return true;
    }
    const op={...cell(td,input.value),version:e.version,lease:e.lease.lease};
    try{await commit([op],[baseValue],[key]);return true}
    catch{td.classList.add("unsaved");return false}
    finally{await release(e)}
  }
  async function start(td){
    if(panel.dataset.closed==="true"||edit?.td===td)return;
    if(edit&&!await finish(true))return;
    const lease={lease:uid(),field:td.dataset.field};
    const key=draftKey(td),saved=drafts.get(key);
    const e={td,key,lease};
    let lock;
    try{lock=await requestJSON(lockPath(td),"POST",lease)}
    catch(err){state(err.owner?"Editando · "+err.owner:"Celda no disponible");return}
    if(!td.isConnected||edit){release(e);return}
    const input=node("input");input.inputMode="numeric";
    input.setAttribute("aria-label",td.dataset.label);
    input.value=saved?.value??lock.value;
    Object.assign(e,{input,baseValue:saved?.original??lock.value,version:saved?.version??lock.version});
    edit=e;
    state(saved?"Borrador recuperado":"Editando");
    e.timer=setInterval(async()=>{
      try{await requestJSON(lockPath(td),"POST",lease)}
      catch{state("Bloqueo sin renovar · Borrador local")}
    },10000);
    td.classList.remove("unsaved");td.dataset.owner="";
    td.replaceChildren(input);input.focus({preventScroll:true});input.select();
    input.oninput=()=>localDraft(key,{value:input.value,version:e.version,original:e.baseValue,operation_id:uid()}).catch(()=>{});
    input.onblur=()=>{if(edit===e)finish(true)};
    input.onkeydown=async event=>{
      if(!["Escape","Enter","Tab"].includes(event.key))return;
      event.stopPropagation();event.preventDefault();
      const list=fields(),next=list[list.indexOf(td)+(event.shiftKey?-1:1)];
      if(!await finish(event.key!=="Escape"))return;
      if(event.key==="Tab"&&next){next.focus();select(next,false);start(next)}
      else td.focus({preventScroll:true});
    };
  }
  table.oncopy=e=>{
    if(edit)return;
    const selected=fields().filter(td=>td.classList.contains("selected"));
    if(!selected.length)return;
    const lines=new Map();
    for(const td of selected){
      const id=td.dataset.id;
      if(!lines.has(id))lines.set(id,[]);
      lines.get(id).push(record(td)[td.dataset.field]);
    }
    e.preventDefault();
    e.clipboardData.setData("text/plain",[...lines.values()].map(line=>line.join("\t")).join("\n"));
  };
  table.onpointerdown=e=>{
    const td=e.target.closest("td[data-field]");if(!td||e.target.tagName==="INPUT")return;
    select(td,e.shiftKey);drag=true;
  };
  table.onpointerover=e=>{
    const td=e.target.closest("td[data-field]");
    if(drag&&e.buttons===1&&td)select(td,true);
  };
  table.onpointerup=()=>drag=false;
  table.ondblclick=e=>{const td=e.target.closest("td[data-field]");if(td)start(td)};
  table.onkeydown=e=>{
    const td=e.target.closest("td[data-field]");if(!td||e.target.tagName==="INPUT")return;
    if(e.ctrlKey&&["z","y"].includes(e.key.toLowerCase())){
      e.preventDefault();travel(e.key.toLowerCase()==="z"?"undo":"redo");return;
    }
    if(e.key==="Enter"||e.key==="F2"){e.preventDefault();start(td);return}
    const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-2,ArrowDown:2}[e.key];
    if(delta){e.preventDefault();const list=fields(),next=list[list.indexOf(td)+delta];if(next){next.focus();select(next,e.shiftKey)}}
  };
  table.onpaste=async event=>{
    const td=event.target.closest("td[data-field]");if(!td)return;
    const text=event.clipboardData.getData("text/plain");
    if(edit&&!/[\t\n\r]/.test(text))return;
    event.preventDefault();
    const matrix=text.replace(/\r\n?/g,"\n").replace(/\n$/,"").split("\n").map(row=>row.split("\t"));
    const startCol=amountFields.indexOf(td.dataset.field),width=matrix[0].length;
    const cells=[],original=[];
    if(startCol+width>2||width*matrix.length>100||matrix.some(row=>row.length!==width)){
      state("Rango inválido · Máximo 100 celdas y dos columnas");return;
    }
    for(const [i,row] of matrix.entries()){
      for(const [j,value] of row.entries()){
        const target=table.rows[td.parentElement.rowIndex+i]?.cells[2+startCol+j];
        if(!target?.dataset.field||!amountValid(value)){
          state("Celda inválida · Fila "+(i+1)+", columna "+(j+1));return;
        }
        original.push(record(target)[target.dataset.field]);
        cells.push(cell(target,value));
      }
    }
    if(edit)await finish(false);
    try{await commit(cells,original)}catch{}
  };
  panel.freeze=()=>{
    if(!edit)return;
    const e=edit;edit=null;release(e);
    e.td.textContent=clp.format(BigInt(e.baseValue));e.td.classList.add("unsaved");
  };
  panel.dispose=()=>{
    panel.freeze=null;delete panel.dataset.closed;
    if(edit){
      const e=edit;edit=null;release(e);
    }
  };
  return {mark(td,r,field){
    td.dataset.field=field;td.dataset.id=r.id;td.tabIndex=0;
    td.classList.toggle("unsaved",!td.querySelector("input")&&drafts.has(draftKey(td)));
  },active:()=>edit?.td,start};
}
