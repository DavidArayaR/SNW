# CliniMetrics dentro de SNW

SNW monta esta copia de la aplicación en `/clinimetrics/` antes de servir su
frontend. API, WebSockets y páginas usan el mismo puerto. No lanzar otro
Uvicorn ni aplicar las plantillas antiguas de proxy hacia 8010.

## Inicio

1. Instalar las dependencias de la raíz con `python -m pip install -r requirements.txt`
   si el entorno todavía no las tiene.
2. Conservar la base propia de CliniMetrics y sus migraciones. En Windows, el
   inicio local predeterminado reutiliza la credencial protegida de la misma
   cuenta de Windows en `%LOCALAPPDATA%\ClinicasFinanzas\db.protected`.
   La aplicación no copia esa credencial ni usa la contraseña de SNW.
3. Reiniciar SNW y abrir `http://127.0.0.1:8000/clinimetrics/`. Iniciar sesión
   con una cuenta de CliniMetrics. El permiso de SNW solo muestra el enlace.

El montaje comprueba el esquema sin crear ni migrar tablas. Un fallo de inicio
de CliniMetrics deja esa ruta en HTTP 503 y registra el problema en consola.
Después de resolverlo, reiniciar SNW. El origen de los enlaces de correo se
lee de la configuración financiera y debe ir sin la subruta. Los orígenes
locales antiguos del puerto 8010 se adaptan en memoria al puerto 8000.

En Linux, el proceso que ejecuta SNW necesitará la configuración existente
de CliniMetrics (CF_ENV en production, acceso CF_DB_* a su propia base,
CF_MASTER_KEY_FILE y el origen HTTPS en app_settings). Mantener los secretos
fuera de Git. No se añade configuración al archivo .env de SNW.

## Operación

Usar una sola instancia de las tareas de Gmail y Meta. El montaje inicia y
cierra esas tareas con el proceso web. Evitar ejecutar simultáneamente la
copia independiente contra la misma base. Si existe una regla externa que
desvía /clinimetrics/ al puerto 8010, la petición no llegará a SNW.

Las aplicaciones comparten proceso y origen web. Sus usuarios, permisos,
sesiones y bases son independientes. Las rutas bajo el mismo origen comparten
el almacenamiento local del navegador. No guardar secretos en el frontend.
Esta carpeta es una copia versionada en SNW. Los cambios de la carpeta de
origen no se sincronizan automáticamente.
