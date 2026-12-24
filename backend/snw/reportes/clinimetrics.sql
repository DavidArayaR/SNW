CREATE TABLE IF NOT EXISTS cm_control (
 id TINYINT PRIMARY KEY, proxima DATETIME, ultima DATETIME, conexion VARCHAR(80), marca DATETIME(6),
 error VARCHAR(100)
) ENGINE=InnoDB;
INSERT IGNORE INTO cm_control(id) VALUES (1);
CREATE TABLE IF NOT EXISTS cm_meta_tareas (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, tipo VARCHAR(16), centro VARCHAR(16) NOT NULL,
 desde DATE NOT NULL, hasta DATE NOT NULL, siguiente DATE NOT NULL,
 estado VARCHAR(24) DEFAULT 'pendiente', revisados BIGINT DEFAULT 0,
 error VARCHAR(100), creado DATETIME DEFAULT CURRENT_TIMESTAMP,
 KEY idx_cm_meta_estado (estado,id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS cm_tareas (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, tipo VARCHAR(16), centro VARCHAR(16),
 desde DATE, hasta DATE, marca DATETIME(6), limite DATETIME(6), ultimo BIGINT DEFAULT 0,
 maximo BIGINT, estado VARCHAR(24) DEFAULT 'pendiente', creado DATETIME DEFAULT CURRENT_TIMESTAMP,
 revisados BIGINT DEFAULT 0, KEY idx_cm_tarea (estado,id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS cm_mensajes (
 huella CHAR(64) PRIMARY KEY, log_id BIGINT NOT NULL, centro VARCHAR(16), fecha DATE,
 referencia VARCHAR(80), motivo VARCHAR(60), firma CHAR(64), categoria VARCHAR(32),
 actualizado DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 KEY idx_cm_ref(referencia), KEY idx_cm_motivo(motivo,log_id), KEY idx_cm_log(log_id), KEY idx_cm_fecha(fecha,log_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS cm_grupos (
 referencia VARCHAR(80) PRIMARY KEY, centro VARCHAR(16), clinica VARCHAR(120), origen VARCHAR(80),
 fecha DATE, categoria VARCHAR(32), moneda VARCHAR(8), original DECIMAL(24,8),
 cambio DECIMAL(18,6), unitario DECIMAL(34,14), cantidad INT DEFAULT 0, total DECIMAL(20,0) DEFAULT 0,
 revision BIGINT DEFAULT 0, estado VARCHAR(24) DEFAULT 'pendiente', sucio TINYINT DEFAULT 1,
 error VARCHAR(100), movimiento VARCHAR(80), sincronizado DATETIME, aceptados INT DEFAULT 0,
 importe_aceptado DECIMAL(20,0) DEFAULT 0, creado DATETIME DEFAULT CURRENT_TIMESTAMP,
 actualizado DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 KEY idx_cm_filtros(centro,fecha), KEY idx_cm_sucio(sucio,estado)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS cm_cola (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, referencia VARCHAR(80), revision BIGINT, contenido TEXT,
 huella CHAR(64), estado VARCHAR(24) DEFAULT 'pendiente', intentos INT DEFAULT 0,
 creado DATETIME DEFAULT CURRENT_TIMESTAMP, actualizado DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 intento DATETIME, proximo DATETIME, error VARCHAR(100), movimiento VARCHAR(80),
 UNIQUE KEY uq_cm_revision(referencia,revision), KEY idx_cm_salida (estado,proximo)
) ENGINE=InnoDB
