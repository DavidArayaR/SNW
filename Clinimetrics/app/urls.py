"""Direcciones externas de CliniMetrics. El origen nunca contiene la subruta."""
from fastapi.responses import HTMLResponse
from .database import ROOT


def public_url(cfg, path):
    return cfg.public_url.rstrip("/") + cfg.root_path + path


def page(cfg, filename):
    html = (ROOT / "app" / filename).read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__CF_ROOT__", cfg.root_path),
                        headers={"Cache-Control":"no-store", "Referrer-Policy":"no-referrer"})
