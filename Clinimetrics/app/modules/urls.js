// Las rutas internas se reciben sin prefijo. No modificar enlaces externos ni fragmentos.
const cfURLs=(()=>{
  const root=document.documentElement.dataset.root||"";
  const path=resource=>root+resource;
  const api=resource=>path("/api/"+resource);
  const absolute=resource=>location.origin+path(resource);
  const socket=resource=>(location.protocol==="https:"?"wss://":"ws://")+location.host+path(resource);
  const storage=key=>root?"clinimetrics:"+root+":"+key:key;
  return Object.freeze({root,path,api,absolute,socket,storage});
})();
