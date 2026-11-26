"""HonTex modular backend package (pure Python 3.7+ standard library)."""

from .app import HonTexApp
from .http_handler import make_handler

__all__ = ["HonTexApp", "make_handler"]
