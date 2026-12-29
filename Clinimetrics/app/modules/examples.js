// Datos deterministas de demostración. Este módulo no tiene acceso a la API.
const sequence=(n,fn)=>Array.from({length:n},(_,i)=>fn(i));
const iso=date=>new Date(date).toISOString().slice(0,10);
const today=new Intl.DateTimeFormat("sv-SE",{timeZone:"America/Santiago"}).format(new Date());
const offset=(day,n)=>iso(Date.parse(day)+86400000*n);
const stamp=(day,i=0)=>day+"T"+String(12+i%10).padStart(2,"0")+":"+String(i%60).padStart(2,"0")+":00Z";
const sum=(rows,fn)=>rows.reduce((total,row)=>total+fn(row),0);
const total=r=>Number(r.cut_amount)+Number(r.payable);
const size=Number(new URLSearchParams(location.search).get("rows"));
export const count=[40,120,400].includes(size)?size:120;
const make=(id,code,name)=>({id,code,name,sort_order:id,active:true,color:"#1b5e9e"});
const centers=["SMPT","MVyS","CMS","Prosalud"].map((code,i)=>({
  ...make(i+1,code,["Salud Mental Para Todos","Más Vida y Salud","Centro Mentalidad Saludable","Prosalud"][i]),
  role:"admin",snw_ref:"DEMO-"+(i+1)
}));
const names=["Publicidad","Mensajes masivos","CRM","Otros","Campañas regionales","Difusión digital","Reactivación","Contenido audiovisual","Diseño gráfico","Capacitación","Encuestas","Comunicaciones","Material impreso","Eventos","Convenios","Servicios externos"];
const categories=names.map((name,i)=>({...make(i+1,"CAT-"+(i+1),name),snw_only:i===1}));
const channels=["Meta Ads","Google Ads","WhatsApp API","Personalizado","Correo","Redes sociales","Imprenta","Proveedor externo"].map((name,i)=>make(i+1,"CAN-"+(i+1),name));
const links=categories.flatMap(({id})=>(id===1?[1,2]:id<=3?[3]:id===4?[4]:[4,5+id%4]).map(channel_id=>({category_id:id,channel_id,active:true})));
const people=sequence(48,i=>({
  id:i+1,name:["Paz","Andrés","Antonia","Martín","Paula","Felipe","Javiera","Nicolás"][i%8]+" "+["Rojas","Campos","Lagos","Vidal","Toledo","Silva"][Math.floor(i/8)],
  email:"ejemplo"+(i+1)+"@example.invalid",active:i%9!==8,role:["admin","editor","viewer","editor"][i%4]
}));
const catalog={categories,channels,links,global_admin:false,
  centers:[...centers,...sequence(16,i=>({...make(i+5,"D"+(i+1),"Centro de ejemplo "+(i+1)),active:false}))],
  subcategories:sequence(24,i=>({...make(i+1,"SUB-"+(i+1),"Campaña "+(i+1)),category_id:1}))
};
const allRows=centers.flatMap(c=>sequence(92,d=>{
  const day=offset(today,-d);
  return sequence(d===0?count/4:d===1?15:4+(d*7+c.id)%9,i=>{
    const seed=d*317+i*137+c.id*53;
    const id=c.id*1000000+(92-d)*1000+i+1;
    const link=links[(i+d*3+c.id)%links.length];
    const snw=link.category_id===2||i%9===6;
    const category=snw?2:link.category_id,channel=snw?3:link.channel_id;
    const origin=snw?"snw":["manual","recurring","manual","import"][seed%4];
    const charge=snw?(100+seed%950)*35:(12+seed%225)*1000;
    const due=snw?charge:Math.round(charge*(seed%5)/4);
    const author=people[seed%people.length].name;
    return {id,center_id:c.id,date:day,cut_amount:String(charge-due),payable:String(due),
      category_id:category,channel_id:channel,labels:[categories[category-1].name,channels[channel-1].name,c.code,""],
      status:d>1&&seed%37===0&&!snw?"void":"active",origin,description:"Ejemplo "+id+" · "+categories[category-1].name+" · "+c.code,
      author,editor:author,updated:stamp(day,i),version:1,reference:snw?"SNW-DEMO-"+id:null};
  });
}).flat());
function matches(r,q){
  return (!q.get("category")||+q.get("category")===r.category_id)&&(!q.get("channel")||+q.get("channel")===r.channel_id)
    &&(!q.get("origin")||q.get("origin")===r.origin)&&(!q.get("day")||q.get("day")===r.date)
    &&(!q.get("start")||r.date>=q.get("start"))&&(!q.get("end")||r.date<=q.get("end"))
    &&(q.get("include_void")==="true"||r.status===(q.get("status")||"active"));
}
function week(day){return offset(day,-((new Date(day).getUTCDay()+6)%7))}
function report(source,q){
  const rows=source.filter(r=>matches(r,q));
  const groups={daily:{},weekly:{},monthly:{},yearly:{},clinics:{},categories:{}};
  for(const r of rows){
    const keys={daily:r.date,weekly:week(r.date),monthly:r.date.slice(0,7),yearly:r.date.slice(0,4),clinics:r.labels[2],categories:r.labels[0]};
    for(const [name,key] of Object.entries(keys))groups[name][key]=(groups[name][key]||0)+total(r);
  }
  const prev=new URLSearchParams(q),start=q.get("start");
  prev.set("end",offset(start,-1));
  prev.set("start",offset(start,-1-(Date.parse(q.get("end"))-Date.parse(start))/86400000));
  const amount=sum(rows,total),pending=sum(rows,r=>r.origin==="snw"&&r.id%2?total(r):0);
  return {groups,total:amount,confirmed:amount-pending,pending,previous:sum(source.filter(r=>matches(r,prev)),total),
    cutoff:new Date().toISOString(),rows:rows.length};
}
function summary(source,q){
  const day=q.get("day"),mode=q.get("mode"),groups=new Map();
  const filters=new URLSearchParams(q);filters.delete("day");
  const rows=source.filter(r=>matches(r,filters)&&
    (mode==="year"?r.date.slice(0,4)===day.slice(0,4):mode==="month"?r.date.slice(0,7)===day.slice(0,7):mode==="week"?week(r.date)===week(day):r.date===day));
  for(const r of rows){
    const period=mode==="year"?r.date.slice(0,7):r.date;
    const key=[period,r.center_id,r.category_id].join("/");
    if(!groups.has(key))groups.set(key,{period,clinic:r.labels[2],center:r.center_id,category:r.labels[0],cut:0,due:0});
    const g=groups.get(key);g.cut+=+r.cut_amount;g.due+=+r.payable;
  }
  const estimated=sum(rows,r=>r.origin==="snw"&&r.id%2?total(r):0);
  return {groups:[...groups.values()],confirmed:sum(rows,total)-estimated,estimated,days:new Set(rows.map(r=>r.date)).size,
    calendar_days:mode==="year"?new Date(day.slice(0,4)+"-02-29").getUTCMonth()===1?366:365:mode==="week"?7:mode==="month"?new Date(Date.UTC(+day.slice(0,4),+day.slice(5,7),0)).getUTCDate():1};
}
function budgets(rows,month){
  const items=categories.map(c=>{
    const used=sum(rows.filter(r=>r.date.startsWith(month)&&r.category_id===c.id&&r.status==="active"),total);
    const amount=Math.max(300000,Math.ceil(used*(.75+(c.id%6)*.18)/100000)*100000);
    const pct=Math.round(used*1000/amount)/10,levels=[75,90,100];
    return {name:c.name,category:c.id,span:"month",used,amount,available:amount-used,pct,levels,
      projected:null,alerts:levels.filter(n=>n<=pct),version:1,notify:false};
  });
  return {items,warnings:[]};
}
function history(rows,q){
  return rows.slice().sort((a,b)=>b.id-a.id).map((r,i)=>({
    id:r.id,actor:people.find(p=>p.name===r.author).id,name:r.author,key:r.id,time:r.updated,
    source:r.origin,entity:"movement",action:i%3?"create":"cut_amount",
    before:i%3?null:{cut_amount:0},after:{cut_amount:r.cut_amount,payable:r.payable},
    version:1,operation:"DEMO-"+r.id,reason:r.description
  })).filter(r=>(!q.get("before")||r.id<+q.get("before"))&&
    ["actor","key","action","entity"].every(k=>!q.get(k)||String(r[k])===q.get(k))&&
    (!q.get("start")||r.time>=q.get("start"))&&(!q.get("end")||r.time<=q.get("end")))
    .slice(0,Number(q.get("limit"))||100);
}
export function exportsLog(code){
  return sequence(32,i=>({time:stamp(offset(today,-i),i),period:offset(today,-i-6)+" – "+offset(today,-i),
    scope:i%3?code:"Todas las autorizadas",format:["XLSX","PDF","CSV"][i%3],kb:20+i*3}));
}
export function read(path){
  const url=new URL(path,"https://example.invalid/");
  if(path==="me")return {id:-1,name:"Cuenta de ejemplo",email:"demo@example.invalid",centers};
  if(path==="health")return {date:today};
  const [,base,id,type]=url.pathname.split("/"),q=url.searchParams;
  if(base!=="centers"||!centers.some(c=>c.id===+id))throw Error("Centro de ejemplo desconocido");
  const rows=allRows.filter(r=>r.center_id===+id);
  const source=q.get("all_centers")==="true"?allRows:rows;
  switch(type){
    case "catalog":return catalog;
    case "movements":return rows.filter(r=>matches(r,q)).sort((a,b)=>a.id-b.id);
    case "reports":return report(source,q);
    case "summary":return summary(source,q);
    case "days":return {state:"open",version:1,body:"Ejemplo · Revisar los gastos de campañas y los importes pendientes de conciliación.",author:people[0].name,time:stamp(today)};
    case "budgets":return budgets(rows,q.get("month").slice(0,7));
    case "history":return history(rows,q);
    case "imports":return sequence(25,i=>({id:250-i,created:stamp(offset(today,-i),i),count:30+7*i,reversed:i%8===7,kept:i%3}));
    case "snw":return rows.filter(r=>r.origin==="snw").map(r=>({
      ...r,unit:"35.0000",messages:total(r)/35,estimate:total(r),initial:total(r),synced:r.updated,
      confirmed:r.id%2?null:total(r),invoice:"FAC-DEMO-"+r.id
    }));
    case "recurrences":return sequence(36,i=>({id:i+1,active:i%7!==6,version:1,next:offset(today,i%24),
      rule:{description:names[(i+3)%names.length]+" · Plan "+(i+1),amount:35000+i*5700,
        shares:{[id]:10000},frequency:["monthly","weekly","monthly","yearly"][i%4]}}));
    case "team":return {members:people,invitations:sequence(18,i=>({id:i+1,email:"invitacion"+(i+1)+"@example.invalid",
      expired:i%5===4,expires:stamp(offset(today,i%5===4?-2:1),i),role:i%2?"editor":"viewer"}))};
    case "schedules":return {enabled:false,rules:sequence(24,i=>({id:i+1,active:i%3!==2,
      rule:{name:"Resumen de "+names[i%names.length]+" · "+(i+1),email:people[i].email,
        frequency:["weekly","monthly","daily"][i%3],clock:String(8+i%10).padStart(2,"0")+":00",fmt:["pdf","csv","xlsx"][i%3]}}))};
    default:throw Error("Vista de ejemplo desconocida");
  }
}

export function setup(){
  document.body.classList.add("examples");
  $("#examplesLink").hidden=true;
  $("#logout").hidden=true;
  $("#examplesBar").hidden=false;
  const select=$("#examplesCount");
  select.value=String(count);
  select.onchange=()=>{
    const url=new URL(location.href);
    url.searchParams.set("rows",select.value);
    location.replace(url);
  };
}
export function densitySample(id){
  const rows=allRows.filter(r=>r.center_id===id&&r.date===today);
  return viewTable("Vista previa de la densidad de filas",
    ["Fecha","Categoría","Canal","Pagado","Por pagar","Total"],
    rows.map(r=>[r.date.split("-").reverse().join("/"),...r.labels.slice(0,2),clp.format(r.cut_amount),clp.format(r.payable),clp.format(total(r))]));
}
