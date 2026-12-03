"""Configuration lue depuis les variables d'environnement."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
MODELES_DIR = Path(os.getenv("MODELES_DIR", BASE_DIR / "modeles"))
DB_PATH = DATA_DIR / "lettres.db"
LOGO_TELEVERSE = DATA_DIR / "logo.png"
LOGO_DEFAUT = BASE_DIR / "app" / "static" / "logo-defaut.png"


class _Logo:
    """Logo téléversé dans Paramètres, sinon logo ISPM fourni avec l'application."""

    def _chemin(self):
        return LOGO_TELEVERSE if LOGO_TELEVERSE.exists() else LOGO_DEFAUT

    def exists(self) -> bool:
        return self._chemin().exists()

    def read_bytes(self) -> bytes:
        return self._chemin().read_bytes()

    def __fspath__(self) -> str:
        return str(self._chemin())

    def __str__(self) -> str:
        return str(self._chemin())


LOGO_PATH = _Logo()

# Mode d'authentification :
#   local     : un seul compte, identifiant et mot de passe ci-dessous
#   authentik : connexion unique via Authentik (Traefik forward auth), droits par groupe
AUTH_MODE = os.getenv("AUTH_MODE", "local").strip().lower()
PORTAIL_URL = os.getenv("PORTAIL_URL", "https://tools.raboanary.me")

# Authentification locale (un seul utilisateur)
APP_USER = os.getenv("APP_USER", "andry")
APP_PASSWORD_HASH = os.getenv("APP_PASSWORD_HASH", "")  # format scrypt:<sel>:<hash>
APP_PASSWORD = os.getenv("APP_PASSWORD", "")  # repli en clair, déconseillé en production
SECRET_KEY = os.getenv("SECRET_KEY", "")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() in {"1", "true", "yes", "oui"}
SESSION_MAX_AGE = int(os.getenv("SESSION_MAX_AGE", str(14 * 24 * 3600)))

# Assistant IA (Claude)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
IA_ACTIVE = bool(ANTHROPIC_API_KEY)

DATA_DIR.mkdir(parents=True, exist_ok=True)
