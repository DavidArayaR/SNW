"""Tarifas de SNW y estimaciones monetarias sin redondeo por destinatario."""
from decimal import Decimal, localcontext

CATEGORIAS = ("marketing", "utility", "authentication")
GRATIS = {"free_entry_point", "free_customer_service", "free_group_customer_service",
          "free_tier", "paid_exempt"}


def indicacion_meta(pricing):
    if not isinstance(pricing, dict):
        return None, None
    tipo = pricing.get("type")
    cat = pricing.get("category")
    if tipo in GRATIS or cat == "referral_conversion" or pricing.get("billable") is False:
        tarifa = "gratis"
    elif tipo == "regular" or pricing.get("billable") is True:
        tarifa = "regular"
    else:
        tarifa = None
    return tarifa, cat if cat in (*CATEGORIAS, "service") else None


def tarifa_para_fecha(tarifas, fecha_iso, *, estricta=False):
    if not tarifas:
        return None
    fechadas = [t for t in tarifas if t.get("efectiva_desde")]
    aplicables = [t for t in fechadas if fecha_iso and t["efectiva_desde"] <= fecha_iso]
    if aplicables:
        return max(aplicables, key=lambda t: t["efectiva_desde"])
    if estricta:
        return None
    return min(fechadas, key=lambda t: t["efectiva_desde"]) if fechadas else next(iter(tarifas), None)


def unitario(tarifa, categoria, fecha, *, marca=None, gratuito=False, precio=None):
    if marca == "gratis" or (gratuito and marca != "regular"):
        return Decimal(0)
    if precio is None:
        t = tarifa or {}
        if categoria == "service":
            if fecha < "2026-10-01" and marca != "regular":
                return Decimal(0)
            precio = t.get("service") or t.get("utility") or t.get("authentication")
        elif categoria in CATEGORIAS:
            precio = t.get(categoria)
    if precio is None:
        return None
    valor = Decimal(str(precio))
    return valor if valor.is_finite() and valor >= 0 else None


def en_pesos(valor, moneda, cambio):
    if valor is None:
        return None
    if not valor or moneda == "CLP":
        return valor
    if moneda == "USD" and cambio:
        with localcontext() as ctx:
            ctx.prec = 48
            return valor * Decimal(str(cambio))
    return None
