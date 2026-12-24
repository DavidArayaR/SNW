# Gastos estimados de WhatsApp en CliniMetrics

## Qué se sincroniza

SNW consulta el gasto de cada número configurado mediante Graph API. Se incluyen pruebas, respuestas y actividad externa a SNW cuando Meta las atribuye al número. Solo el trabajador financiero se comunica con CliniMetrics. La integración se instala desactivada. No cambia el estado de los pacientes ni inicia envíos de WhatsApp.

La única salida financiera es un POST HTTPS por grupo a `/api/snw/deliveries`, con autorización Bearer. El [contrato JSON](CONTRATO_CLINIMETRICS.json) reproduce los diez campos admitidos en [app/snw.py](https://github.com/DavidArayaR/CliniMetrics/blob/main/app/snw.py). Ejemplo de solicitud y posibles respuestas independientes:

```json
{"clinic":"1","reference":"snw-12548-20261222-marketing","revision":1,"effective_date":"2026-12-22","messages":1000,"unit_cost":"35.50","currency":"CLP","estimate":"35500","cut_amount":"0","payable":"35500"}
```

```json
{"data":{"status":"estimated","id":123,"version":1},"error":null}
```
```json
{"data":{"status":"duplicate","id":123},"error":null}
```
```json
{"data":{"status":"pending","reason":"PERIOD_CLOSED"},"error":null}
```

CliniMetrics recibe exclusivamente los diez campos financieros. El número emisor se usa como filtro en Graph y se incluye solo dentro de la huella de la referencia. No se consultan mensajes ni datos de pacientes.

## Instalación y actualización en Ubuntu 22.04

1. Respaldar la base SNW y la clave local por separado. Usar el entorno virtual del servicio con Python 3.11 o superior y ejecutar `python -m pip install -r requirements.txt`. Distribuir también el archivo SQL del módulo. Mantener los servidores y las fechas históricas locales en America/Santiago. La programación interna de la cola usa UTC.
2. Revisar permisos de CREATE, ALTER e INDEX en MariaDB 10.6. En una ventana de mantenimiento iniciar primero una instancia de SNW. La migración habitual en `backend/db.py` añade a `log_envios` las columnas cm_precio, cm_categoria, cm_fecha, cm_prueba y cm_modificado con el índice idx_cm_modificado. En historiales grandes estas operaciones pueden tardar. Verificar el esquema antes de habilitar más instancias.
3. El rol interno ejecuta `backend/snw/reportes/clinimetrics.sql` de manera idempotente. Si se separan permisos de instalación, el administrador puede ejecutar ese archivo previamente en la base de SNW. Verificar que el rol interno está corriendo y que existen las seis tablas. No se necesita conexión SQL a CliniMetrics.
4. El token se cifra con Fernet en la tabla configuracion. Se reutiliza la ruta protegida de SNW `/var/lib/snw/config.key`. Solo si **no existe**, desde el entorno virtual y como la cuenta del servicio, con el directorio ya creado y privado, ejecutar lo siguiente. El modo exclusivo evita sobrescribir una clave existente.

```bash
umask 077
python -c 'from cryptography.fernet import Fernet; open("/var/lib/snw/config.key","xb").write(Fernet.generate_key())'
```

Usar permisos 0600, sin enlaces simbólicos. Todos los procesos deben leer la misma clave. En Windows se usa `%LOCALAPPDATA%/SNW/config.key` de la cuenta que ejecuta SNW, con acceso restringido a esa cuenta. La clave de cifrado debe permanecer separada de la base. No añadir variables a .env. No registrar cabeceras ni cuerpos de solicitudes en el proxy.

## Configuración y uso

- En CliniMetrics activar cada centro, configurar `centers.snw_ref`, un actor SNW con rol admin/editor para cada centro, el token de integración y exactamente un par activo de categoría snw_only y canal whatsapp_api por centro. Las referencias iniciales son SMPT → 1, VS (también MVYS) → 2 y MS → 3. Deben coincidir con snw_ref aunque los IDs internos difieran.
- En Configuración → CliniMetrics, como desarrollador, guardar el origen HTTPS público sin ruta, token de 32 a 4096 caracteres sin espacios, fecha inicial, frecuencia (1 a 1440 minutos, inicialmente 15), referencias y, si la WABA factura en USD, pesos por dólar con hasta seis decimales. Las clínicas adicionales provienen del catálogo SNW. Los valores se guardan como clinimetrics_config y clinimetrics_token. La lectura solo indica si existe una credencial. Dejar el campo en blanco conserva el secreto para la misma URL. Cambiar de destino exige reingresarlo. No cambiar a una instalación financiera distinta con revisiones pendientes.
- Guardar primero con el interruptor apagado. Probar conexión usa OPTIONS sin token, sin cuerpo y sin gastos. Comprueba accesibilidad de la ruta, no credenciales ni permisos. Solo se acepta HTTPS en puerto 443, con verificación de certificado, resolución pública fijada al conectar y sin seguir redirecciones.
- Al activar y guardar, se inicia el histórico desde la fecha indicada y luego la detección incremental. Para detener los nuevos despachos, desactivar y guardar. Se preservan la cola y los movimientos aceptados. Un POST ya transmitido no se revoca. Si hay una operación en curso, esperar y volver a guardar.
- Sincronizar ahora usa hoy por defecto. Sincronizar histórico usa la fecha inicial. Ambos respetan la clínica y el rango elegidos, con fechas inclusivas. El filtro de estado afecta solo a la vista. Ver detalle enseña los importes originales y el cambio. Ver historial muestra el contenido financiero enviado, intentos y errores. El saldo pendiente es la diferencia entre totales calculados y aceptados. Los errores de Meta o de conversión aparecen en el historial de procesos. Tras resolverlos, usar Reintentar errores.

Cada clínica con referencia debe tener configurado su número visible, Phone Number ID, WABA ID y token con acceso a las analíticas y la moneda de la cuenta. Se usa la versión Graph guardada en SNW. La prueba de conexión de CliniMetrics no verifica los permisos de Meta.

## Persistencia y recuperación

| Tabla | Función |
| --- | --- |
| cm_control | Programación, última aceptación, marca de lectura y conexión |
| cm_meta_tareas | Consultas a Graph por clínica, siguiente día, progreso y error |
| cm_tareas y cm_mensajes | Historial de la integración local anterior |
| cm_grupos | Referencia, valores originales, conversión congelada, cantidades y último saldo aceptado |
| cm_cola | JSON inmutable por referencia y revisión, hash, estado, intentos, error, próximo intento e ID financiero |

Un bloqueo GET_LOCK específico de la base se mantiene en una conexión exclusiva por paso. Al cerrar o perder la conexión se libera. Cada paso consulta hasta siete días de una clínica. Se confirma el rango completo después de leer todas las páginas. Un fallo deja el tramo para reintento sin bloquear a las demás clínicas. La primera ejecución automática consulta desde la fecha configurada dentro de los últimos 365 días. Las siguientes revisan desde dos días antes de la última ejecución para incluir correcciones recientes. Para fechas anteriores dentro de esa ventana, sincronizar manualmente. Los POST se realizan con el contenido persistido de la revisión, incluso al reiniciar.

Los endpoints internos requieren el mismo permiso de desarrollador que Configuración. Prefijo `/api/clinimetrics`:

- GET y PUT /config consultan y guardan los ajustes. La auditoría registra actor y nombres de campos modificados.
- POST /probar comprueba la ruta guardada.
- POST /sincronizar acepta tipo manual o historico, centro, desde y hasta. Devuelve 202 e ID de proceso.
- GET /estado acepta centro, estado, desde, hasta y pagina. Se muestran 25 movimientos por página.
- GET /grupos/{referencia} devuelve detalle e historial.
- POST /reintentar permite indicar referencia o revisar errores de todas las clínicas. Reenvía la misma revisión y contenido.

## Costos, correcciones y límites

SNW consulta [pricing_analytics](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/pricing_analytics/) por WABA, con el número visible como filtro, dimensión PHONE y métricas COST y VOLUME. Agrupa los intervalos de media hora según America/Santiago. Cada día y número genera una referencia estable. El volumen incluye entregas gratuitas. El costo unitario es el promedio del gasto diario sobre el volumen completo, ajustado a la precisión del contrato. El total se redondea una sola vez a pesos con HALF_UP. Se conserva el cambio USD a CLP del primer cálculo. El importe original del grupo Meta es el total diario en la moneda de la WABA.

[Meta informa cargos aproximados](https://developers.facebook.com/documentation/business-messaging/whatsapp/analytics), sujetos a actualización. Algunas cuentas con crédito de un socio no reciben COST. Si falta el costo, la moneda no es CLP o USD o falta la conversión, SNW muestra un error y evita enviar tarifas locales. Una respuesta vacía no anula importes anteriores. Los días sin gasto no generan nuevos movimientos. Si un importe publicado baja a cero, se requiere revisión.

Una corrección modifica la revisión de la misma referencia. Las estimaciones locales previas no se vuelven a despachar. Los días con revisiones anteriores de la misma clínica quedan en revisión con HISTORICO_LOCAL para conciliar en destino antes de cualquier ajuste. No borrar la cola para resolver conflictos.

Estimado y duplicado con ID válido confirman el gasto. Pending requiere resolver UNMAPPED, PERIOD_CLOSED, CATALOG o REVIEW_REQUIRED en destino y luego reintentar. HTTP 401/403 exige revisar credencial y actor, 409 la revisión y 422 el contrato. Errores de red, 408, 429 y 5xx esperan desde un minuto hasta una hora, con un máximo de ocho intentos automáticos por revisión. Conexión de cinco segundos y espera de socket de doce. Los errores permanentes requieren intervención. SNW guarda motivos controlados sin copiar respuestas arbitrarias.

## Validación y trabajo del receptor

Ejecutar `python verificaciones/finanzas.py D:/XAMPP/mysql/bin` con las dependencias del proyecto. Se usa MariaDB temporal y transporte simulado para Graph y CliniMetrics. Comprobar en una clínica un día cerrado contra la vista de costos de Meta antes de ampliar el histórico.

El POST actual basta para registrar estimaciones. Conviene incorporar en CliniMetrics una comprobación autenticada de solo lectura, consulta de estado por referencia y revisión, resolución trazable de pendientes y un contrato separado de reversión o correcciones de fecha. Mantener el POST estricto y compatible. SNW todavía no consume esos endpoints futuros.
