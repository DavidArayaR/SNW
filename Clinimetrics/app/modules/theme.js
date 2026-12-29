// Se ejecuta antes de las hojas de estilo para evitar un destello al recargar.
const financeTheme=(()=>{
  const key=cfURLs.storage("clinicas-finanzas.theme");
  const system=matchMedia("(prefers-color-scheme: dark)");
  const root=document.documentElement;
  const normalize=value=>["light","dark"].includes(value)?value:"system";
  let preference="system";
  try{preference=normalize(localStorage.getItem(key))}catch{}

  function apply(){
    const dark=preference==="system"?system.matches:preference==="dark";
    root.dataset.theme=dark?"dark":"light";
    const toggle=document.getElementById("themeToggle");
    if(toggle){
      toggle.setAttribute("aria-pressed",String(dark));
      toggle.title=dark?"Cambiar a modo claro":"Cambiar a modo oscuro";
    }
    const selector=document.querySelector("select[name=appearance]");
    if(selector)selector.value=preference;
  }
  function choose(value){
    preference=normalize(value);
    apply();
    try{localStorage.setItem(key,preference)}catch{}
    document.dispatchEvent(new Event("themechoice"));
  }
  apply();
  system.addEventListener("change",apply);
  window.addEventListener("storage",event=>{
    if(event.key===key||event.key===null){preference=normalize(event.newValue);apply()}
  });
  document.addEventListener("DOMContentLoaded",()=>{
    apply();
    document.getElementById("themeToggle").onclick=()=>choose(root.dataset.theme==="dark"?"light":"dark");
  });
  return {choose,get preference(){return preference}};
})();
