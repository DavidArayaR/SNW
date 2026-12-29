const gmailErrors={
  GMAIL_ORIGIN:"Abre CliniMetrics en su URL base registrada en Google. Reinicia el servidor si cambiaste el dominio.",
  GMAIL_KEY:"No se puede acceder al cifrado de credenciales del servicio.",
  GMAIL_PERMISSION:"Verifica que Gmail API esté habilitada y autoriza la lectura.",
  GMAIL_AUTH:"Vuelve a conectar Gmail para renovar el permiso.",
  GMAIL_NETWORK:"No se pudo consultar Google. Revisa la conexión y las credenciales.",
  GMAIL_UNVERIFIED:"Se omitieron mensajes que no pasaron las comprobaciones del recibo.",
  GMAIL_BUSY:"Ya hay una consulta en curso.",
  GMAIL_READ:"No se pudo procesar el buzón. Se reintentará automáticamente.",
  DUPLICATE:"Ese WABA ya tiene una asociación.",
  INVALID_INPUT:"Revisa los datos ingresados."
};
function watchGmail(){
  const update=async()=>{
    if(document.hidden)return;
    try{
      const {pending}=await get("gmail/alerts");
      const alerts=$("#alerts");
      alerts.title=pending?"Recibos de Meta por revisar · "+pending:"Avisos";
      alerts.classList.toggle("metaPending",pending>0);
    }catch{}
  };
  update();
  setInterval(update,60000);
}
async function gmailSettings(section,offset=0,message="",range=null){
  const title=node("h3","Meta · Recibos de WhatsApp"),status=node("p",message);
  status.setAttribute("role","status");
  section.replaceChildren(title,status);
  let data;
  try{data=await get("gmail?"+new URLSearchParams({offset,...range}))}
  catch{status.textContent="No se pudo cargar la integración. Comprueba las migraciones.";return}
  if(!section.isConnected)return;
  const controls=node("div",null,"metaControls");
  section.classList.add("metaSettings");
  let busy=false;
  async function run(path,method="POST",payload={},done="Guardado."){
    if(busy)return;
    busy=true;status.textContent="Procesando…";
    try{
      const result=await requestJSON("gmail"+path,method,payload);
      if(path==="/start"){location.assign(result);return}
      if(path.startsWith("/sync"))done="Nuevos recibos · "+result.added+" · Omitidos en la verificación · "+result.skipped;
      await gmailSettings(section,offset,done,range);
    }catch(e){status.textContent=gmailErrors[e.code]||"No se completó la operación. Actualiza la vista y revisa los permisos."}
    finally{busy=false}
  }
  section.append(node("p",data.mailbox?"Conectado a "+data.mailbox+" · Consulta automática cada hora":"Conecta el buzón que recibe los comprobantes de las clínicas."));
  if(data.last)section.append(node("p","Última consulta · "+timeCL(data.last)));
  if(data.error)section.append(node("p",gmailErrors[data.error]||"Revisa la conexión."));
  if(!data.mailbox){
    section.append(node("p","Carga el JSON del cliente web de Google. El permiso de lectura abarca el buzón. CliniMetrics consulta solo los recibos de WhatsApp."));
    const file=control(controls,"Cliente OAuth de Google","gmail_client","file");
    file.accept=".json,application/json";
    file.onchange=async()=>{
      if(!file.files.length)return;
      try{
        const {web}=JSON.parse(await file.files[0].text());
        if(!web?.client_id||!web.client_secret)throw Error();
        if(!web.redirect_uris?.includes(cfURLs.absolute("/api/gmail/callback"))){
          status.textContent="Registra en Google "+cfURLs.absolute("/api/gmail/callback")+" y descarga el JSON actualizado.";return;
        }
        await run("/client","PUT",{client_id:web.client_id,client_secret:web.client_secret},"Cliente guardado. Conecta tu cuenta.");
      }catch{status.textContent="Selecciona el JSON de una aplicación web de Google."}
      finally{file.value=""}
    };
  }
  if(data.configured)controls.append(button(data.mailbox?"Renovar acceso":"Conectar con Google",()=>run("/start")));
  if(data.mailbox){
    controls.append(button("Consultar ahora",()=>run("/sync")),button("Importar historial",()=>run("/sync?history=true")));
    if(data.more)section.append(node("p","Quedan páginas por consultar. La siguiente se importará automáticamente."));
  }
  if(data.configured)controls.append(button("Desconectar",()=>{
    if(confirm("¿Eliminar las credenciales locales? Se conservarán los recibos. Puedes revocar el permiso en tu cuenta de Google."))run("","DELETE",{},"Credenciales eliminadas.");
  }));
  section.append(controls);
  const dates=node("form",null,"metaControls"),feedback=node("p");
  feedback.setAttribute("role","status");
  const start=control(dates,"Desde","received_start","date",range?.start||"");
  const end=control(dates,"Hasta (opcional)","received_end","date",range?.end||"");
  start.required=true;
  start.min="1971-01-01";
  start.oninput=()=>{end.min=start.value};
  start.oninput();
  const search=node("button",data.mailbox?"Buscar en Gmail":"Filtrar guardados","primary");
  dates.append(search);
  if(range)dates.append(button("Ver todos",()=>gmailSettings(section)));
  dates.onsubmit=async e=>{
    e.preventDefault();
    if(busy)return;
    const filter={start:start.value};
    if(end.value)filter.end=end.value;
    busy=true;
    for(const field of dates.elements)field.disabled=true;
    try{
      let added=0,skipped=0;
      if(data.mailbox){
        let cursor=null,page=0;
        do{
          feedback.textContent="Consultando Gmail · Página "+(++page);
          const result=await requestJSON("gmail/search","POST",{...filter,cursor});
          added+=result.added;skipped+=result.skipped;
          cursor=result.cursor;
        }while(cursor&&section.isConnected);
      }
      if(section.isConnected)await gmailSettings(section,0,data.mailbox?
        "Nuevos recibos · "+added+" · Omitidos en la verificación · "+skipped:"",filter);
    }catch(error){
      feedback.textContent=gmailErrors[error.code]||"No se pudo completar la búsqueda. Puedes repetirla sin duplicar recibos.";
    }finally{
      busy=false;
      for(const field of dates.elements)field.disabled=false;
    }
  };
  section.append(node("h3","Buscar por fecha de recepción"),
    node("p","Hora de Chile. Deja Hasta vacío para buscar un solo día. Se incluyen ambas fechas."),
    dates,feedback,node("h3","Recibos · "+data.pending+" por revisar"),
    node("p","Compara el importe facturado con los gastos del mismo período. Revisar un recibo no confirma el cargo bancario ni cambia la planilla."),
    button("Actualizar lista",()=>gmailSettings(section,offset,"",range)));
  if(!data.receipts.length)section.append(node("p",range?"Sin recibos para las fechas seleccionadas.":"Sin recibos en esta página."));
  const price=n=>n==null?"—":clp.format(BigInt(n));
  for(const r of data.receipts){
    const card=node("article");
    card.append(node("strong",(r.clinic?r.clinic+" · "+r.system:"WABA sin asociar · "+r.waba)+" · "+price(r.total)),
      node("p","Recibido "+timeCL(r.received)));
    if(r.issue)card.append(node("p","Revisa el formato y los importes en Gmail."));
    else{
      card.append(node("p",r.start+" a "+r.end+" · Neto "+price(r.subtotal)+" · IVA "+price(r.vat)));
      if(r.clinic)card.append(node("p","En planilla "+price(r.registered)+" · Diferencia "+price(BigInt(r.total)-BigInt(r.registered||0))));
      if(r.reviewed)card.append(node("span","Revisado"));
      else if(r.clinic)card.append(button("Marcar revisado",()=>run("/review/"+r.id)));
    }
    section.append(card);
  }
  if(offset)section.append(button("Anteriores",()=>gmailSettings(section,offset-50,"",range)));
  if(data.next)section.append(button("Siguientes",()=>gmailSettings(section,offset+50,"",range)));
}
