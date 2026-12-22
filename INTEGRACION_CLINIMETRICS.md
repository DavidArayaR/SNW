# Gastos estimados de WhatsApp en CliniMetrics

## Qué se sincroniza

SNW registra entregas y lecturas en su historial. El proceso interno de SNW lee ese historial en segundo plano y calcula movimientos acumulados. Solo el trabajador financiero se comunica con CliniMetrics. La integración se instala desactivada. No cambia el estado de los pacientes ni inicia envíos de WhatsApp.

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

No salen identificadores de mensajes, datos de pacientes, nombres de plantillas, texto, teléfonos ni antecedentes clínicos. Las referencias se generan con SHA-256. El detalle permanece en SNW y se puede vincular por `cm_mensajes.log_id = log_envios.id` mientras exista el historial original. El panel muestra hasta 100 identificadores por grupo y todas sus revisiones.

## Instalación y actualización en Ubuntu 22.04

1. Respaldar la base SNW y la clave local por separado. Usar el entorno virtual del servicio con Python 3.11 o superior y ejecutar `python -m pip install -r requirements.txt`. Distribuir también el archivo SQL del módulo. Mantener los servidores y las fechas históricas locales en America/Santiago. La programación interna de la cola usa UTC.
2. Revisar permisos de CREATE, ALTER e INDEX en MariaDB 10.6. En una ventana de mantenimiento iniciar primero una instancia de SNW. La migración habitual en `backend/db.py` añade a `log_envios` las columnas cm_precio, cm_categoria, cm_fecha, cm_prueba y cm_modificado con el índice idx_cm_modificado. En historiales grandes estas operaciones pueden tardar. Verificar el esquema antes de habilitar más instancias.
3. El rol interno ejecuta `backend/snw/reportes/clinimetrics.sql` de manera idempotente. Si se separan permisos de instalación, el administrador puede ejecutar ese archivo previamente en la base de SNW. Verificar que el rol interno está corriendo y que existen las cinco tablas. No se necesita conexión SQL a CliniMetrics.
4. El token se cifra con Fernet en la tabla configuracion. Se reutiliza la ruta protegida de SNW `/var/lib/snw/config.key`. Solo si **no existe**, desde el entorno virtual y como la cuenta del servicio, con el directorio ya creado y privado, ejecutar lo siguiente. El modo exclusivo evita sobrescribir una clave existente.

```bash
umask 077
python -c 'from cryptography.fernet import Fernet; open("/var/lib/snw/config.key","xb").write(Fernet.generate_key())'
```

Usar permisos 0600, sin enlaces simbólicos. Todos los procesos deben leer la misma clave. En Windows se usa `%LOCALAPPDATA%/SNW/config.key` de la cuenta que ejecuta SNW, con acceso restringido a esa cuenta. La clave de cifrado debe permanecer separada de la base. No añadir variables a .env. No registrar cabeceras ni cuerpos de solicitudes en el proxy.

## Configuración y uso

- En CliniMetrics activar cada centro, configurar `centers.snw_ref`, un actor SNW con rol admin/editor para cada centro, el token de integración y exactamente un par activo de categoría snw_only y canal whatsapp_api por centro. Las referencias iniciales son SMPT → 1, VS (también MVYS) → 2 y MS → 3. Deben coincidir con snw_ref aunque los IDs internos difieran.
- En Configuración → CliniMetrics, como desarrollador, guardar el origen HTTPS público sin ruta, token de 32 a 4096 caracteres sin espacios, fecha inicial, frecuencia (1 a 1440 minutos, inicialmente 15), referencias y, si hay tarifas USD, pesos por dólar con hasta seis decimales. Las clínicas adicionales provienen del catálogo SNW. Los valores se guardan como clinimetrics_config y clinimetrics_token. La lectura solo indica si existe una credencial. Dejar el campo en blanco conserva el secreto para la misma URL. Cambiar de destino exige reingresarlo. No cambiar a una instalación financiera distinta con revisiones pendientes.
- Guardar primero con el interruptor apagado. Probar conexión usa OPTIONS sin token, sin cuerpo y sin gastos. Comprueba accesibilidad de la ruta, no credenciales ni permisos. Solo se acepta HTTPS en puerto 443, con verificación de certificado, resolución pública fijada al conectar y sin seguir redirecciones.
- Al activar y guardar, se inicia el histórico desde la fecha indicada y luego la detección incremental. Para detener los nuevos despachos, desactivar y guardar. Se preservan la cola y los movimientos aceptados. Un POST ya transmitido no se revoca. Si hay una operación en curso, esperar y volver a guardar.
- Sincronizar ahora usa hoy por defecto. Sincronizar histórico usa la fecha inicial. Ambos respetan la clínica y el rango elegidos, con fechas inclusivas. El filtro de estado afecta solo a la vista. Ver detalle enseña los importes originales y el cambio. Ver historial muestra el contenido financiero enviado, intentos y errores. El saldo pendiente es la diferencia entre totales calculados y aceptados. Los registros sin tarifa o sin cambio se muestran aparte sin inventar un monto.

## Persistencia y recuperación

| Tabla | Función |
| --- | --- |
| cm_control | Programación, última aceptación, marca de lectura y conexión |
| cm_tareas | Rango, clínica, límite superior, último ID leído y progreso |
| cm_mensajes | Una huella por ID WhatsApp, firma de origen, registro local, grupo o motivo |
| cm_grupos | Referencia, valores originales, conversión congelada, cantidades y último saldo aceptado |
| cm_cola | JSON inmutable por referencia y revisión, hash, estado, intentos, error, próximo intento e ID financiero |

Un bloqueo GET_LOCK específico de la base se mantiene en una conexión exclusiva por paso. Al cerrar o perder la conexión se libera. Se confirman hasta 500 registros con su cursor en la misma transacción. El siguiente proceso continúa desde el último lote confirmado. Se solapan cinco minutos de cambios por cm_modificado y se revisitan datos incompletos. Un histórico manual permite repasar períodos antiguos, por ejemplo después de importar correcciones. Se recalculan hasta 100 grupos por paso. Cada POST se realiza tras confirmar el estado procesando, sin transacciones abiertas de WhatsApp. El reinicio repite la revisión interrumpida.

Los endpoints internos requieren el mismo permiso de desarrollador que Configuración. Prefijo `/api/clinimetrics`:

- GET y PUT /config consultan y guardan los ajustes. La auditoría registra actor y nombres de campos modificados.
- POST /probar comprueba la ruta guardada.
- POST /sincronizar acepta tipo manual o historico, centro, desde y hasta. Devuelve 202 e ID de proceso.
- GET /estado acepta centro, estado, desde, hasta y pagina. Se muestran 25 movimientos por página.
- GET /grupos/{referencia} devuelve detalle e historial.
- POST /reintentar permite indicar referencia o revisar errores de todas las clínicas. Reenvía la misma revisión y contenido.

## Costos, correcciones y límites

La fecha efectiva es la primera entrega conocida en Santiago, o la lectura si fue la primera confirmación. Para históricos se usa entregado_en y como último recurso fecha_hora. Se requieren estado enviado, delivered o read e ID de WhatsApp. Se excluyen pruebas identificables, desarrollo, simulación, fallos y respuestas entrantes. Se incluyen los lotes de reagendamiento y las respuestas automáticas de servicio. Los históricos sin marca de prueba dependen de la información conservada y de los números de prueba configurados.

La señal explícita de gratuidad de Meta tiene prioridad. Se reutilizan las [reglas de precios](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing) y los [estados de WhatsApp](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status/). Cuando falta la señal se usa la estimación local de SNW para servicio, con las primeras 1.000 entregas mensuales por emisor desde octubre de 2026 y gratuidad anterior. El cálculo local puede diferir si faltan webhooks, difiere el huso de la cuenta o hay entregas tardías que reordenan el cupo. En ese caso volver a procesar el mes completo. Se conservan los gratuitos sin enviarlos al receptor.

Se utiliza el precio guardado o la tarifa vigente fechada de SNW y el respaldo de servicio existente. No se extrapolan tarifas futuras. Dinero en Decimal, CLP directo o USD multiplicado por el cambio configurado. El primer cálculo congela el cambio del grupo. Se multiplica antes de redondear a pesos con ROUND_HALF_UP. Un costo inferior a medio peso acumulado se retiene hasta sumar más entregas. El unitario que excede la precisión contractual se deriva a revisión. Siempre se asigna el total a por pagar y cero a corte. La factura y el pago los concilia CliniMetrics.

La referencia deriva de clínica canónica, envío (auto si falta), día, identificador de emisor, categoría, moneda e importe unitario original. Los cambios posteriores de configuración no revalorizan grupos existentes. El hash financiero ignora el contador de revisión. Si cambia la cantidad se propone el total completo con la siguiente revisión. Una corrección de fecha, tarifa o grupo que trasladaría costos ya contabilizados pasa a revisión. También se detiene la reducción a cero y el cambio de referencia de clínica ya utilizada. No borrar la cola para solucionar conflictos.

Estimado y duplicado con ID válido confirman el gasto. Pending requiere resolver UNMAPPED, PERIOD_CLOSED, CATALOG o REVIEW_REQUIRED en destino y luego reintentar. HTTP 401/403 exige revisar credencial y actor, 409 la revisión y 422 el contrato. Errores de red, 408, 429 y 5xx esperan desde un minuto hasta una hora, con un máximo de ocho intentos automáticos por revisión. Conexión de cinco segundos y espera de socket de doce. Los errores permanentes requieren intervención. SNW guarda motivos controlados sin copiar respuestas arbitrarias.

## Validación y trabajo del receptor

Se probaron el contrato y las rutas con TestClient, MariaDB temporal 10.4 de XAMPP, datos ficticios y transporte simulado. Ejecutar `python verificaciones/finanzas.py D:/XAMPP/mysql/bin` en Windows. Se comprobaron agrupaciones, precisión, exclusiones, histórico, servicio, cambios de estado, revisión, rechazo, bloqueo entre conexiones y recuperación de una revisión interrumpida. Una ejecución procesó 10.000 entregas en 2,41 segundos en el paso local, sin incluir latencia real. Las 34 pruebas existentes de estadísticas, CSV, servicio y entrega pasaron. No se probó Ubuntu/MariaDB 10.6, la interfaz en navegador ni una conexión real a producción.

El POST actual basta para registrar estimaciones. Conviene incorporar en CliniMetrics una comprobación autenticada de solo lectura, consulta de estado por referencia y revisión, resolución trazable de pendientes y un contrato separado de reversión o correcciones de fecha. Mantener el POST estricto y compatible. SNW todavía no consume esos endpoints futuros.
