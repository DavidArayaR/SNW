"""Límites operativos de SNW, persistidos en configuracion."""
LIMITES = {
    "mysql_pool": (5, 0, 24, "Conexiones MySQL reutilizables por proceso"),
    "reservo_citas_concurrencia": (5, 1, 12, "Historias simultáneas de Reservo"),
    "reservo_citas_por_segundo": (2, 1, 20, "Solicitudes por segundo en Citas por usuario"),
    "reservo_citas_cache_dias": (7, 0, 90, "Días de caché de autores"),
    "reservo_citas_guardado_s": (4, 1, 30, "Segundos entre guardados del avance"),
    "reservo_citas_reintentos": (2, 0, 5, "Reintentos por solicitud a Reservo"),
    "reservo_citas_lote": (100, 10, 500, "Contactos por escritura en Extras"),
    "envio_concurrencia": (4, 1, 12, "Solicitudes masivas simultáneas por número"),
    "envio_lote": (100, 10, 500, "Destinatarios por lectura de la cola"),
    "progreso_segundos": (5, 2, 30, "Actualización del progreso en pantalla (s)"),
}
DEFAULTS = {k: str(v[0]) for k, v in LIMITES.items()}
DEFAULTS["procesos_separados"] = "false"
SECCION = {
    "id": "rendimiento", "titulo": "Rendimiento", "icono": "fa-gauge-high",
    "campos": [
        {"clave": "procesos_separados", "tipo": "bool", "etiqueta": "Separar procesos del servidor web",
         "ayuda": "Activa procesos de Reservo, envíos, tareas internas y webhooks. Reinicia SNW sin campañas activas. Usa una instancia web."},
        *[{"clave": clave, "tipo": "number", "etiqueta": nombre,
           "ayuda": f"De {minimo} a {maximo}. Inicial {valor}." +
           (" Reinicia SNW para aplicar." if clave in ("mysql_pool", "envio_concurrencia") else "")}
          for clave, (valor, minimo, maximo, nombre) in LIMITES.items()]
    ]
}


def valor(cfg, clave):
    defecto, minimo, maximo, _ = LIMITES[clave]
    try:
        return max(minimo, min(maximo, int(cfg.get(clave, defecto))))
    except (ValueError, TypeError):
        return defecto
