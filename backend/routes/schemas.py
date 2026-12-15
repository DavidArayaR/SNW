"""Modelos de datos que reciben las rutas de la API.

Mantenerlos fuera de las rutas evita que la capa HTTP y las reglas de negocio
queden mezcladas en ``main.py``.
"""

from pydantic import BaseModel, Field


class PlantillaIn(BaseModel):
    nombre: str
    texto: str
    centro: str | None = None
    clave: str | None = None
    whatsapp_template_lang: str | None = None
    whatsapp_template_categoria: str | None = None
    area_id: int | None = None
    encabezado_media_id: str | None = None
    encabezado_texto: str | None = None
    pie_texto: str | None = None
    ejemplos: dict[str, str] | None = None
    botones: list[dict] | None = None


class SincronizarPlantillasIn(BaseModel):
    centro: str
    # Clave: identificador de la plantilla en Meta. None es global explícito.
    asignaciones: dict[str, int | None]
    # IDs locales que el usuario vio como ausentes de Meta en la previsualización.
    eliminadas: list[int] = Field(default_factory=list)


class PlantillaPreviaIn(BaseModel):
    whatsapp_template_categoria: str | None = None
    plantilla_id: int | None = None
    centro: str | None = None
    texto: str
    encabezado_media_id: str | None = None
    encabezado_texto: str | None = None
    pie_texto: str | None = None
    ejemplos: dict[str, str] | None = None
    botones: list[dict] | None = None


class GenerarPlantillaIAIn(BaseModel):
    instruccion: str


class PruebaPlantillaIn(BaseModel):
    telefono: str
    ejemplos: dict[str, str] | None = None


class EnvioIn(BaseModel):
    incluir_otras_plantillas: bool = False
    pacientes: list[int] | None = None
    plantilla_id: int
    ambiente: str | None = None
    limite: int | None = None
    area_id: int | None = None
    centro: str | None = None
    lista_reservo_id: int | None = None
    tratamientos: list[str] = Field(default_factory=list, max_length=50)


class ConfigIn(BaseModel):
    entorno: str | None = None
    metodo_envio: str | None = None
    numeros_prueba_dev: list[str] | None = None
    numeros_prueba_prod: list[str] | None = None
    intervalo_ms: int | None = None
    url_base: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_pass: str | None = None
    smtp_tls: bool | None = None
    correo_emisor: str | None = None
    correo_destino: str | None = None
    wa_token: str | None = None
    wa_verify_token: str | None = None
    wa_app_secret: str | None = None
    wa_template_nombre: str | None = None
    wa_template_lang: str | None = None
    wa_webhook_path: str | None = None
    wa_graph_version: str | None = None


class LoginIn(BaseModel):
    usuario: str
    clave: str


class InvitarIn(BaseModel):
    correo: str


class ActivarCuentaIn(BaseModel):
    token: str
    clave: str


class UsuarioUpdIn(BaseModel):
    rol: str | None = None
    permisos: list[str] | None = None
    nombre: str | None = None
    activo: bool | None = None


class ClavePropiaIn(BaseModel):
    clave_actual: str
    clave_nueva: str


class OlvideIn(BaseModel):
    correo: str


class ResetIn(BaseModel):
    token: str
    clave_nueva: str


class CorreoRecuperacionIn(BaseModel):
    correo: str


class ConfigTodoIn(BaseModel):
    cambios: dict[str, str]


class PruebaWAIn(BaseModel):
    telefono: str
    centro: str
    mensaje: str = "Mensaje de prueba del sistema SNW"


class AreaIn(BaseModel):
    nombre: str
    # preguntar: si el nombre visible ya existe, no crea nada y devuelve las
    # coincidencias para que la UI pregunte. reutilizar: usa la existente.
    # nueva: crea una instancia nueva (pacientes_<slug><n>).
    modo: str | None = "preguntar"


class AreaRenombrarIn(BaseModel):
    nombre_visible: str


class RolAreaIn(BaseModel):
    usuario: str


class RechazoPlantillaIn(BaseModel):
    motivo: str | None = None
