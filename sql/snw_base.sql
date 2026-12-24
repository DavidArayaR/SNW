-- ============================================================
-- SNW - Base de datos única (snw_base)
-- ============================================================
-- Infraestructura de la base de datos con 10 tablas:
--   - pacientes_dev   : números autorizados para pruebas de desarrollo
--   - pacientes_prod  : números autorizados (sin datos ficticios)
--   - envios          : lotes de envío (una fila por "Iniciar envío")
--   - log_envios      : historial individual de mensajes
--   - whatsapp_eventos: eventos del webhook (idempotencia)
--   - configuracion   : ajustes editables de la app (entorno, método de envío, etc.)
--   - tarifas_whatsapp: rate card de Meta (tarifas por mensaje, para costos)
--   - call_center_log : respuestas enviadas a pacientes interesados + número de call center asignado
--   - usuarios        : cuentas de la app (rol + permisos, verificador de contraseña)
--   - password_resets : enlaces temporales de "Olvidé mi contraseña" (2 h)
--
-- Es idempotente (IF NOT EXISTS / INSERT IGNORE): crea la estructura y
-- siembra los números autorizados. Está pensado para
-- ejecutarse una sola vez (INICIAR_SNW.bat lo omite si la base ya existe).
-- ============================================================

CREATE DATABASE IF NOT EXISTS snw_base CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE snw_base;

-- ------------------------------------------------------------
-- Tablas de pacientes (desarrollo y producción)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pacientes_dev (
  id INT AUTO_INCREMENT PRIMARY KEY,
  nombre VARCHAR(150) NOT NULL,
  apellido VARCHAR(150) NOT NULL DEFAULT '',
  telefono VARCHAR(20) NOT NULL,
  tratamiento_ultima_atencion TEXT NULL,
  fecha_ultima_atencion DATE NULL,
  estado ENUM('pendiente','enviado','error') NOT NULL DEFAULT 'pendiente',
  whatsapp_opt_out TINYINT(1) NOT NULL DEFAULT 0,
  respuesta_manual VARCHAR(12) DEFAULT NULL,
  interesado TINYINT(1) NOT NULL DEFAULT 0,
  fecha_actualizacion DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pacientes_prod (
  id INT AUTO_INCREMENT PRIMARY KEY,
  nombre VARCHAR(150) NOT NULL,
  apellido VARCHAR(150) NOT NULL DEFAULT '',
  telefono VARCHAR(20) NOT NULL,
  tratamiento_ultima_atencion TEXT NULL,
  fecha_ultima_atencion DATE NULL,
  estado ENUM('pendiente','enviado','error') NOT NULL DEFAULT 'pendiente',
  whatsapp_opt_out TINYINT(1) NOT NULL DEFAULT 0,
  respuesta_manual VARCHAR(12) DEFAULT NULL,
  interesado TINYINT(1) NOT NULL DEFAULT 0,
  fecha_actualizacion DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- ------------------------------------------------------------
-- Tablas auxiliares (una sola por sistema)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS envios (
  id INT AUTO_INCREMENT PRIMARY KEY,
  base_datos VARCHAR(150) DEFAULT NULL,
  plantilla_clave VARCHAR(50) DEFAULT NULL,
  plantilla_nombre VARCHAR(100) DEFAULT NULL,
  total_pacientes INT DEFAULT 0,
  enviados INT DEFAULT 0,
  fallidos INT DEFAULT 0,
  invalidos INT DEFAULT 0,
  estado ENUM('pendiente','en_proceso','completado','cancelado','rechazado','error') NOT NULL DEFAULT 'en_proceso',
  comentario VARCHAR(255) DEFAULT NULL,
  area_id INT DEFAULT NULL,
  reservo_lista_id INT DEFAULT NULL,
  tabla_pacientes VARCHAR(64) DEFAULT NULL,
  fecha_hora DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_envios_reservo_lista (reservo_lista_id)
);

CREATE TABLE IF NOT EXISTS pacientes_sincronizaciones (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  creado DATETIME NOT NULL,
  bases LONGTEXT NOT NULL,
  INDEX idx_pacientes_sinc_creado (creado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pacientes_sincronizaciones_diarias (
  fecha DATE PRIMARY KEY,
  sincronizacion_id BIGINT UNSIGNED NOT NULL UNIQUE,
  finalizada TINYINT(1) NOT NULL DEFAULT 1,
  FOREIGN KEY (sincronizacion_id) REFERENCES pacientes_sincronizaciones(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS log_envios (
  id INT AUTO_INCREMENT PRIMARY KEY,
  envio_id INT DEFAULT NULL,
  paciente_id INT DEFAULT NULL,
  nombre_paciente VARCHAR(150) DEFAULT NULL,
  numero_telefono VARCHAR(20) DEFAULT NULL,
  mensaje TEXT,
  plantilla_clave VARCHAR(50) DEFAULT NULL,
  estado_envio ENUM('enviado','error','numero_invalido') NOT NULL,
  respuesta ENUM('pendiente','respondio','baja') DEFAULT 'pendiente',
  whatsapp_message_id VARCHAR(255) DEFAULT NULL,
  estado_whatsapp ENUM('sent','delivered','read','failed') DEFAULT NULL,
  wa_phone_id VARCHAR(64) DEFAULT NULL,
  entregado_en DATETIME DEFAULT NULL,
  descripcion_error VARCHAR(255) DEFAULT NULL,
  area_id INT DEFAULT NULL,
  tabla_pacientes VARCHAR(64) DEFAULT NULL,
  fecha_hora DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_envio (envio_id),
  INDEX idx_paciente (paciente_id),
  INDEX idx_log_paciente_base_plantilla (paciente_id, tabla_pacientes, plantilla_clave, id),
  INDEX idx_log_resp_tel_fecha (numero_telefono, fecha_hora),
  INDEX idx_log_cupo_emisor_fecha (wa_phone_id, estado_envio, fecha_hora),
  INDEX idx_log_wa_message_id (whatsapp_message_id(191)),
  INDEX idx_log_area (area_id)
);

-- Importación idempotente de citas atendidas recibidas por API externa.
-- Nunca se guarda el RUT ni se activa el envío por crear esta tabla.
CREATE TABLE IF NOT EXISTS reagendar_lotes (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  fecha DATE NOT NULL,
  ventana VARCHAR(5) NOT NULL,
  recibido_en DATETIME NOT NULL,
  programado_para DATETIME NULL,
  estado VARCHAR(20) NOT NULL DEFAULT 'REVISION',
  aplazado_en DATETIME NULL,
  aplazado_por VARCHAR(100) NULL,
  motivo_aplazamiento VARCHAR(255) NULL,
  creados INT UNSIGNED NOT NULL DEFAULT 0,
  rechazados INT UNSIGNED NOT NULL DEFAULT 0,
  KEY idx_reagendar_lote_vencimiento (estado, programado_para)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS paciente_reagendar (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  lote_id BIGINT UNSIGNED NULL,
  fecha DATE NOT NULL,
  ventana VARCHAR(5) NOT NULL,
  clinica_id INT NULL,
  clinica_nombre VARCHAR(100) NOT NULL,
  reservo_cita_uuid VARCHAR(80) COLLATE utf8mb4_bin NOT NULL,
  paciente_nombre VARCHAR(200) NOT NULL,
  paciente_telefono VARCHAR(40) NULL,
  paciente_telefono_normalizado VARCHAR(20) NULL,
  doctor_nombre VARCHAR(200) NULL,
  inicio_cita DATETIME NOT NULL,
  centro_codigo VARCHAR(10) NULL,
  modo_prueba TINYINT(1) NOT NULL DEFAULT 0,
  whatsapp_opt_out TINYINT(1) NOT NULL DEFAULT 0,
  estado_envio VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',
  intentos_envio INT UNSIGNED NOT NULL DEFAULT 0,
  reservado_en DATETIME NULL,
  reserva_token CHAR(32) NULL,
  ultimo_intento_en DATETIME NULL,
  proximo_reintento_en DATETIME NULL,
  enviado_en DATETIME NULL,
  whatsapp_message_id VARCHAR(255) NULL,
  whatsapp_phone_number_id VARCHAR(100) NULL,
  whatsapp_numero_emisor VARCHAR(40) NULL,
  plantilla_clave VARCHAR(80) NULL,
  envio_id INT NULL,
  log_envio_id INT NULL,
  ultimo_error_codigo VARCHAR(60) NULL,
  ultimo_error_detalle VARCHAR(255) NULL,
  importado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_paciente_reagendar_cita (reservo_cita_uuid),
  KEY idx_reagendar_estado (estado_envio, proximo_reintento_en),
  KEY idx_reagendar_centro (centro_codigo, estado_envio),
  KEY idx_reagendar_fecha (fecha, ventana),
  KEY idx_reagendar_wa_id (whatsapp_message_id),
  KEY idx_reagendar_log (log_envio_id),
  KEY idx_reagendar_lote (lote_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS reagendar_flujo (
  cita_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  estado VARCHAR(30) NOT NULL,
  actualizado_en DATETIME NOT NULL,
  ultimo_mensaje_id VARCHAR(255) NULL,
  CONSTRAINT fk_reagendar_flujo_cita FOREIGN KEY (cita_id)
    REFERENCES paciente_reagendar(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS reagendar_interacciones (
  mensaje_id VARCHAR(255) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
  cita_id BIGINT UNSIGNED NOT NULL,
  accion VARCHAR(30) NOT NULL,
  texto TEXT NULL,
  respuesta_id VARCHAR(255) NULL,
  respuesta_estado VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',
  creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_reagendar_interaccion_cita (cita_id),
  CONSTRAINT fk_reagendar_interaccion_cita FOREIGN KEY (cita_id)
    REFERENCES paciente_reagendar(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS reagendar_import_quota (
  actor_hash CHAR(64) NOT NULL,
  ventana BIGINT NOT NULL,
  intentos INT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (actor_hash, ventana)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS whatsapp_eventos (
  id INT AUTO_INCREMENT PRIMARY KEY,
  clave VARCHAR(64) NOT NULL,
  payload TEXT,
  recibido DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_clave (clave)
);

CREATE TABLE IF NOT EXISTS whatsapp_avisos_unicos (
  telefono VARCHAR(32) NOT NULL,
  tipo VARCHAR(32) NOT NULL,
  enviado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (telefono, tipo)
);

-- Una pregunta de aclaración por paciente, número emisor y campaña normal.
CREATE TABLE IF NOT EXISTS campania_consultas (
  wa_phone_id VARCHAR(64) NOT NULL,
  telefono VARCHAR(20) NOT NULL,
  campania_log_id BIGINT NOT NULL,
  primer_mensaje_id VARCHAR(255) NOT NULL,
  ultimo_mensaje_id VARCHAR(255) NULL,
  estado ENUM('esperando','completada') NOT NULL DEFAULT 'esperando',
  creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (wa_phone_id, telefono),
  KEY idx_campania_consultas_actualizado (actualizado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Se conserva solo una huella HMAC tras ELIMINAR; el número crudo es temporal
-- mientras se confirma el bloqueo en Meta. La clave HMAC queda fuera de la BD.
CREATE TABLE IF NOT EXISTS supresion_telefonos (
  huella CHAR(64) PRIMARY KEY,
  estado ENUM('pendiente','procesando','completo','exento') NOT NULL DEFAULT 'pendiente',
  telefono_pendiente VARCHAR(20) NULL,
  wa_phone_id VARCHAR(64) NULL,
  bases_afectadas INT NOT NULL DEFAULT 0,
  pacientes_eliminados INT NOT NULL DEFAULT 0,
  creado DATETIME DEFAULT CURRENT_TIMESTAMP,
  completado DATETIME NULL
) CHARACTER SET utf8mb4;

-- TODA la configuración de la app. En .env solo quedan las credenciales 
-- de la base de datos (DB_*), que se necesitan para llegar aquí.
CREATE TABLE IF NOT EXISTS configuracion (
  clave VARCHAR(60) PRIMARY KEY,
  valor TEXT,
  actualizada DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) CHARACTER SET utf8mb4;

INSERT IGNORE INTO configuracion (clave, valor) VALUES
  -- App / envío
  ('entorno', 'desarrollo'),
  ('metodo_envio', 'simulado'),
  ('numeros_prueba_dev', ''),
  ('numeros_prueba_prod', ''),
  ('intervalo_ms', '1000'),
  ('sesion_expira_horas', '5'),
  ('url_base', ''),
  ('call_center_url', 'https://saludmentalparatodos.cl/telefonosmpt.php'),
  ('call_center_numeros', ''),
  ('call_center_boton_mensaje', 'Hola, estoy interesado/a en la información que me enviaron.'),
  ('call_center_boton_mensaje_oferta', 'Hola, estoy interesado/a en la oferta que me enviaron.'),
  -- Correo (confirmación de envíos en producción)
  ('smtp_host', ''),
  ('smtp_port', '587'),
  ('smtp_user', ''),
  ('smtp_pass', ''),
  ('smtp_tls', 'true'),
  ('correo_emisor', ''),
  ('correo_destino', ''),
  -- WhatsApp Business Cloud API (Meta)
  ('wa_token', ''),
  ('wa_verify_token', ''),
  ('wa_app_secret', ''),
  ('wa_template_nombre', ''),
  ('wa_template_lang', 'es'),
  ('wa_webhook_path', '/api/whatsapp/webhook'),
  ('wa_graph_version', 'v26.0'),
  ('wa_moneda', 'USD'),
  ('plantillas_revision_minutos', '2'),
  ('plantillas_badge_aprobada_minutos', '2'),
  -- Límites de envío de Meta (Graph API rate limits, throughput y messaging limit)
  ('wa_rate_limit_activo', 'true'),
  ('wa_rate_limit_umbral_pct', '80'),
  ('wa_rate_limit_pausa_max_s', '30'),
  ('wa_rate_limit_espera_defecto_s', '60'),
  ('wa_rate_limit_reintentos', '3'),
  ('wa_throughput_mps', '10'),
  ('wa_messaging_limit_24h', '2000');
  
-- Rate card de WhatsApp: tarifas por mensaje (USD) descargadas de la página
-- de precios de Meta. Cada rate card distinto se guarda una vez (uq_hash).
CREATE TABLE IF NOT EXISTS tarifas_whatsapp (
  id INT AUTO_INCREMENT PRIMARY KEY,
  pais VARCHAR(60) NOT NULL DEFAULT 'Chile',
  moneda VARCHAR(8) DEFAULT 'USD',
  marketing DECIMAL(12,6) NULL,
  utility DECIMAL(12,6) NULL,
  authentication DECIMAL(12,6) NULL,
  service DECIMAL(12,6) NULL,
  efectiva_desde DATE NULL,
  hash CHAR(64) NOT NULL,
  fuente VARCHAR(255) NULL,
  csv_texto MEDIUMTEXT NULL,
  descargada DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_hash (hash)
) CHARACTER SET utf8mb4;

-- Log de las respuestas enviadas a pacientes interesados (mensaje de call
-- center). Se guarda qué número de call center se asignó.
CREATE TABLE IF NOT EXISTS respuestas_manuales_envios (
    solicitud_id CHAR(36) PRIMARY KEY,
    registro_id INT NOT NULL,
    mensaje_entrante VARCHAR(255) NOT NULL,
    categoria VARCHAR(30) NOT NULL,
    centro_codigo VARCHAR(32) NOT NULL,
    actor VARCHAR(150) NOT NULL,
    estado ENUM('procesando','aceptado','error','incierto') NOT NULL DEFAULT 'procesando',
    mensaje_meta VARCHAR(255) DEFAULT NULL,
    fecha_hora DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) CHARACTER SET utf8mb4;

CREATE TABLE IF NOT EXISTS call_center_log (
  id INT AUTO_INCREMENT PRIMARY KEY,
  paciente_id INT DEFAULT NULL,
  nombre_paciente VARCHAR(150) DEFAULT NULL,
  numero_paciente VARCHAR(20) DEFAULT NULL,
  numero_call_center VARCHAR(20) NOT NULL,
  plantilla_clave VARCHAR(50) DEFAULT NULL,
  automatico TINYINT(1) NOT NULL DEFAULT 0,
  estado ENUM('enviado','error') NOT NULL DEFAULT 'enviado',
  descripcion_error VARCHAR(255) DEFAULT NULL,
  base_datos VARCHAR(50) DEFAULT NULL,
  fecha_hora DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_numero (numero_call_center),
  INDEX idx_fecha (fecha_hora)
) CHARACTER SET utf8mb4;

-- Cuentas de la aplicación. `usuario` es el correo (o un identificador corto
-- para las cuentas semilla); `permisos` es una lista separada por comas y solo
-- aplica al rol `usuario` (admin y desarrollador tienen acceso implícito).
-- La página de Configuración es exclusiva del rol `desarrollador`.
CREATE TABLE IF NOT EXISTS usuarios (
  id INT AUTO_INCREMENT PRIMARY KEY,
  usuario VARCHAR(150) NOT NULL,
  nombre VARCHAR(150) NOT NULL DEFAULT '',
  rol ENUM('usuario','supervisor','administrador','desarrollador') NOT NULL DEFAULT 'usuario',
  permisos VARCHAR(500) NOT NULL DEFAULT '',
  clave_hash VARCHAR(255) NOT NULL,
  correo_recuperacion VARCHAR(150) NOT NULL DEFAULT '',
  creado DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_usuario (usuario)
) CHARACTER SET utf8mb4;

-- Multi-área (Fase 1): cada área vive en UNA sola tabla
-- `pacientes_<slug>` (sin sufijo de entorno), creada por el backend al crear
-- el área. Cada instancia tiene su propio rol y los usuarios se
-- vinculan a esos roles sin tocar el rol global de `usuarios`.
CREATE TABLE IF NOT EXISTS areas (
  id INT AUTO_INCREMENT PRIMARY KEY,
  nombre_visible VARCHAR(150) NOT NULL,
  nombre_tabla_base VARCHAR(64) NOT NULL,
  fecha_creacion DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_tabla_base (nombre_tabla_base)
) CHARACTER SET utf8mb4;

CREATE TABLE IF NOT EXISTS roles_area (
  id INT AUTO_INCREMENT PRIMARY KEY,
  area_id INT NOT NULL,
  nombre VARCHAR(150) NOT NULL,
  descripcion VARCHAR(255) NOT NULL DEFAULT '',
  UNIQUE KEY uq_area (area_id),
  INDEX idx_rol_nombre (nombre)
) CHARACTER SET utf8mb4;

CREATE TABLE IF NOT EXISTS usuario_area_roles (
  usuario_id INT NOT NULL,
  rol_id INT NOT NULL,
  creado DATETIME DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (usuario_id, rol_id),
  INDEX idx_uer_rol (rol_id)
) CHARACTER SET utf8mb4;

-- El operador crea la primera cuenta con backend/crear_primer_desarrollador.py.

-- Enlaces temporales de "Olvidé mi contraseña" (token de 2 horas).
CREATE TABLE IF NOT EXISTS password_resets (
  token CHAR(64) PRIMARY KEY,
  usuario VARCHAR(150) NOT NULL,
  creado DATETIME DEFAULT CURRENT_TIMESTAMP,
  expira DATETIME NOT NULL,
  usado TINYINT(1) NOT NULL DEFAULT 0,
  INDEX idx_pr_usuario (usuario)
) CHARACTER SET utf8mb4;

-- ------------------------------------------------------------
-- Datos: pacientes_dev (números autorizados)
-- ------------------------------------------------------------
INSERT IGNORE INTO pacientes_dev (id, nombre, apellido, telefono, estado) VALUES
(1, 'David', 'Araya', '+56993921740', 'pendiente'),
(2, 'Sergio', 'Madariaga', '+56941508435', 'pendiente');

-- ------------------------------------------------------------
-- Datos: pacientes_prod (solo números autorizados)
-- ------------------------------------------------------------
INSERT IGNORE INTO pacientes_prod (id, nombre, apellido, telefono, estado) VALUES
(1, 'David', 'Araya', '+56993921740', 'pendiente'),
(2, 'Sergio', 'Madariaga', '+56941508435', 'pendiente');
