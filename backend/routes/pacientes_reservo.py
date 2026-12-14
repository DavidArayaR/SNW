from ._registry import crear_router

RUTAS = (
    ("/api/extras/usuarios-reservo", "POST", "buscar_usuarios_reservo", 202),
    ("/api/extras/usuarios-reservo", "GET", "listar_usuarios_reservo", None),
    ("/api/extras/citas-usuario", "POST", "exportar_citas_usuario", 202),
    ("/api/extras/citas-usuario", "GET", "estado_citas_usuario", None),
    ("/api/extras/citas-usuario/{job_id}/transformar", "POST", "transformar_citas_usuario", 202),
    ("/api/extras/citas-usuario/{job_id}/reanudar", "POST", "reanudar_citas_usuario", 202),
    ("/api/extras/citas-usuario/{job_id}", "DELETE", "cancelar_citas_usuario", None),
    ("/api/v1/recuperacion-pacientes/clinicas", "GET", "clinicas_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/tratamientos", "POST", "consultar_tratamientos_recuperacion", 202),
    ("/api/v1/recuperacion-pacientes/tratamientos/{consulta_id}", "GET", "estado_tratamientos_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes", "POST", "registrar_solicitud_recuperacion", 202),
    ("/api/v1/recuperacion-pacientes/solicitudes", "GET", "listar_solicitudes_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}", "GET", "obtener_solicitud_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}", "DELETE", "borrar_analisis_recuperacion", 204),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/resultado", "GET", "obtener_resultado_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/pacientes.csv", "GET", "descargar_base_recuperacion_csv", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/revision-contactos", "GET", "revisar_contactos_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/revision-contactos", "POST", "solicitar_revision_contactos_recuperacion", 202),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/bases-comparacion", "GET", "listar_bases_comparacion_recuperacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/bases-comparacion/{base_id}/clinica", "PUT", "asignar_clinica_comparacion", None),
    ("/api/v1/recuperacion-pacientes/solicitudes/{solicitud_id}/publicar", "POST", "publicar_base_recuperacion", None),
    ("/api/reservo/configuracion", "GET", "listar_configuracion_reservo", None),
    ("/api/reservo/clinicas/{codigo}/probar", "POST", "probar_conexion_reservo", None),
    ("/api/reservo/tratamientos", "POST", "listar_tratamientos_reservo", None),
    ("/api/reservo/sincronizaciones", "GET", "listar_sincronizaciones_reservo", None),
    ("/api/reservo/sincronizaciones", "POST", "iniciar_sincronizacion_reservo", 202),
    ("/api/reservo/sincronizaciones/{job_id}", "GET", "obtener_sincronizacion_reservo", None),
    ("/api/reservo/sincronizaciones/{job_id}/reintentar", "POST", "reintentar_sincronizacion_reservo", 202),
    ("/api/reservo/sincronizaciones/{job_id}/deshacer", "POST", "deshacer_sincronizacion_reservo", None),
    ("/api/reservo/sincronizaciones/{job_id}/pacientes.csv", "GET", "descargar_sincronizacion_reservo_csv", None),
    ("/api/reservo/bases", "GET", "listar_bases_reservo", None),
    ("/api/reservo/sincronizaciones/{job_id}/bases/previsualizar", "POST", "previsualizar_base_reservo", None),
    ("/api/reservo/sincronizaciones/{job_id}/bases", "POST", "guardar_base_reservo", None),
    ("/api/reservo/bases/{base_id}/pacientes", "GET", "listar_pacientes_base_reservo", None),
    ("/api/reservo/pacientes", "GET", "listar_pacientes_reservo", None),
)


def registrar(handlers):
    return crear_router("Pacientes Reservo", handlers, RUTAS)
