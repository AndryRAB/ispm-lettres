"""Authentification mono-utilisateur (mot de passe haché scrypt)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from collections import defaultdict

from .config import APP_PASSWORD, APP_PASSWORD_HASH, APP_USER

_N, _R, _P = 2**14, 8, 1


def hacher(mot_de_passe: str) -> str:
    sel = os.urandom(16)
    h = hashlib.scrypt(mot_de_passe.encode(), salt=sel, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt:" + base64.b64encode(sel).decode() + ":" + base64.b64encode(h).decode()


def _verifier_hash(mot_de_passe: str, stocke: str) -> bool:
    try:
        algo, sel_b64, h_b64 = stocke.split(":")
        if algo != "scrypt":
            return False
        sel, attendu = base64.b64decode(sel_b64), base64.b64decode(h_b64)
    except ValueError:
        return False
    h = hashlib.scrypt(mot_de_passe.encode(), salt=sel, n=_N, r=_R, p=_P, dklen=len(attendu))
    return hmac.compare_digest(h, attendu)


def verifier(utilisateur: str, mot_de_passe: str) -> bool:
    if not hmac.compare_digest(utilisateur.strip().lower(), APP_USER.lower()):
        return False
    if APP_PASSWORD_HASH:
        return _verifier_hash(mot_de_passe, APP_PASSWORD_HASH)
    if APP_PASSWORD:
        return hmac.compare_digest(mot_de_passe, APP_PASSWORD)
    return False


def configuree() -> bool:
    return bool(APP_PASSWORD_HASH or APP_PASSWORD)


# Freinage des tentatives : 5 échecs par IP → blocage de 15 minutes.
_echecs: dict[str, list[float]] = defaultdict(list)
FENETRE, MAX_ECHECS = 15 * 60, 5


def bloquee(ip: str) -> bool:
    maintenant = time.time()
    _echecs[ip] = [t for t in _echecs[ip] if maintenant - t < FENETRE]
    return len(_echecs[ip]) >= MAX_ECHECS


def noter_echec(ip: str) -> None:
    _echecs[ip].append(time.time())


def reinitialiser(ip: str) -> None:
    _echecs.pop(ip, None)
