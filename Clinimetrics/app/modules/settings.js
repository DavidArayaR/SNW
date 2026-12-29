let savingPreferences=Promise.resolve();
function savePreferences(){
  const values={theme:financeTheme.preference,compact:document.body.classList.contains("compact")};
  savingPreferences=savingPreferences.catch(()=>{}).then(async()=>{
    const result=await requestJSON("me/preferences","PUT",values);
    profile.preferences=result;
  });
  return savingPreferences;
}
function loadPreferences(){
  if(demoMode)return;
  if(profile.preferences){
    financeTheme.choose(profile.preferences.theme);
    document.body.classList.toggle("compact",profile.preferences.compact);
  }else{
    try{document.body.classList.toggle("compact",localStorage.getItem(cfURLs.storage("compact/"+profile.id))==="true")}catch{}
  }
  if(!("preferences" in profile))return;
  document.addEventListener("themechoice",()=>savePreferences().catch(()=>{
    $("#notice").textContent="No se pudo guardar el tema en tu cuenta.";
  }));
}

function openSources(){
  if(!profile?.global_admin)return;
  const box=$("#sources"),section=node("section",null,"metaSettings");
  box.querySelector("section").replaceWith(section);
  box.onclose=()=>section.replaceChildren();
  box.showModal();
  metaSettings(section);
}

async function systemSettings(section){
  let values;
  try{values=await get("settings")}
  catch(e){section.append(node("p",e.message));return}
  if(!section.isConnected)return;
  const form=node("form"),smtp=node("div",null,"fields");
  form.autocomplete="off";
  const links=node("div");
  const base=control(links,"URL base para correos","public_url","url",values.public_url);
  base.required=true;base.maxLength=512;base.placeholder="https://finanzas.example.org";
  function validateBase(){
    try{
      const url=new URL(base.value);
      if(!["https:","http:"].includes(url.protocol)||url.pathname!=="/"||/[?#@%\\\s]/.test(base.value))throw Error();
      base.setCustomValidity("");
    }catch{
      base.setCustomValidity("Escribe el dominio con http:// o https://, sin rutas, credenciales ni parámetros.");
    }
  }
  base.oninput=validateBase;
  validateBase();
  const host=control(smtp,"Servidor SMTP","smtp_host","text",values.smtp_host);
  const port=control(smtp,"Puerto STARTTLS","smtp_port","number",values.smtp_port);
  port.min=1;port.max=65535;
  const from=control(smtp,"Remitente","smtp_from","email",values.smtp_from);
  const user=control(smtp,"Usuario SMTP","smtp_user","text",values.smtp_user);
  for(const field of [host,port,from,user])field.required=true;
  const password=control(smtp,"Contraseña SMTP","smtp_password","password");
  const clearPassword=control(smtp,"Eliminar contraseña","clear_password","checkbox",false);
  const reports=control(smtp,"Habilitar envíos programados","reports_enabled","checkbox",values.reports_enabled);
  password.autocomplete="new-password";
  function resetSecrets(){
    password.placeholder=values.has_password?"Guardada · dejar vacío para conservar":"Sin configurar";
    password.value="";clearPassword.checked=false;clearPassword.disabled=!values.has_password;
    password.disabled=false;
  }
  clearPassword.onchange=()=>{password.disabled=clearPassword.checked};
  resetSecrets();
  const submit=node("button","Guardar configuración general","primary"),status=node("p");
  status.setAttribute("role","status");
  form.append(node("h3","Enlaces de correo"),links,node("h3","Correo SMTP"),smtp,node("p","Al cambiar servidor, puerto o usuario, vuelve a ingresar la contraseña o elimínala."),
    submit,status);
  section.append(form);
  const receipts=node("details"),gmail=node("div");
  receipts.append(node("summary","Recibos de WhatsApp · Gmail"),gmail);
  receipts.ontoggle=()=>{
    if(receipts.open&&!gmail.childNodes.length)gmailSettings(gmail);
  };
  section.append(receipts);
  form.onsubmit=async e=>{
    e.preventDefault();
    submit.disabled=true;
    status.textContent="Guardando…";
    try{
      const previous=values.public_url;
      values=await requestJSON("settings","PUT",{version:values.version,public_url:base.value,smtp_host:host.value,smtp_port:+port.value,
        smtp_from:from.value,smtp_user:user.value,smtp_password:password.value,clear_password:clearPassword.checked,
        reports_enabled:reports.checked});
      resetSecrets();
      base.value=values.public_url;validateBase();
      status.textContent=previous===values.public_url?"Configuración general guardada en la base de datos.":
        "URL guardada. Reinicia el servidor y comprueba que puedes abrir "+values.public_url+cfURLs.path("/access")+" antes de enviar correos.";
    }catch(e){
      status.textContent=({STALE_VERSION:"Otro administrador cambió estos ajustes. Recarga la página.",
        INVALID_PUBLIC_URL:"Revisa la URL base. En producción se requiere HTTPS. Usa solo el dominio y el puerto opcional.",
        SMTP_PASSWORD_REQUIRED:"Ingresa la contraseña SMTP o desactiva los envíos y elimina la contraseña anterior.",
        INVALID_INPUT:"Revisa los datos de correo."})[e.code]||"No se pudo guardar la configuración general.";
    }finally{submit.disabled=false}
  };
}
