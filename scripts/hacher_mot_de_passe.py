"""Génère la valeur de APP_PASSWORD_HASH à placer dans le fichier .env.

Usage : python scripts/hacher_mot_de_passe.py
   ou : docker compose run --rm lettres python scripts/hacher_mot_de_passe.py
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import hacher  # noqa: E402

mdp = getpass.getpass("Mot de passe : ")
if len(mdp) < 10:
    sys.exit("Choisissez au moins 10 caractères.")
if mdp != getpass.getpass("Confirmation : "):
    sys.exit("Les deux saisies diffèrent.")
h = hacher(mdp)
print("\nAjoutez cette ligne à votre fichier .env :\n")
print("APP_PASSWORD_HASH=" + h)
