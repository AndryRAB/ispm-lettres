"""Outils de texte : dates en français et mini-balisage des corps de lettres.

Balisage accepté dans les corps de lettres (modèles, saisie manuelle et IA) :
  - paragraphes séparés par une ligne vide ;
  - un simple retour à la ligne force un saut de ligne dans le paragraphe ;
  - lignes commençant par « - » : liste à puces ;
  - **gras** et *italique*.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime
from typing import Any

MOIS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]


def _en_date(valeur: Any) -> date | None:
    if isinstance(valeur, datetime):
        return valeur.date()
    if isinstance(valeur, date):
        return valeur
    if not valeur:
        return None
    texte = str(valeur).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(texte, fmt).date()
        except ValueError:
            continue
    return None


def date_fr(valeur: Any) -> str:
    """« 2026-12-03 » → « 3 décembre 2026 » (« 1er » pour le premier du mois)."""
    d = _en_date(valeur)
    if d is None:
        return str(valeur or "")
    jour = "1er" if d.day == 1 else str(d.day)
    return f"{jour} {MOIS[d.month - 1]} {d.year}"


def elision_de(valeur: Any) -> str:
    """« de » élidé devant voyelle ou h muet : de Comptable, d'Enseignant."""
    texte = str(valeur or "").strip()
    if texte[:1].lower() in "aâàeéèêëiîïoôuûùyh":
        return f"d'{texte}"
    return f"de {texte}"


def heure_fr(valeur: Any) -> str:
    """« 09:00 » → « 9 h », « 14:30 » → « 14 h 30 »."""
    texte = str(valeur or "").strip()
    m = re.match(r"^(\d{1,2})[:hH.](\d{2})$", texte)
    if not m:
        return texte
    h, mn = int(m.group(1)), m.group(2)
    return f"{h} h" if mn == "00" else f"{h} h {mn}"


def majuscules_nom(valeur: Any) -> str:
    return str(valeur or "").strip().upper()


def typo_fr(texte: str) -> str:
    """Typographie française : apostrophe courbe, espace insécable avant : ; ? ! et dans « »."""
    if not texte:
        return texte
    t = texte.replace("'", "\u2019")
    t = re.sub(r"[ \u00a0]*([;?!])", "\u202f\\1", t)
    t = re.sub(r"(?<=\S)[ \u00a0]*:(?=\s|$)", "\u00a0:", t)
    t = re.sub(r"«[ \u00a0]*", "«\u00a0", t)
    t = re.sub(r"[ \u00a0]*»", "\u00a0»", t)
    return t


# ------------------------------------------------------------------ balisage

_INLINE = re.compile(r"(\*\*.+?\*\*|\*[^*\s][^*]*?\*)")


def runs(ligne: str) -> list[tuple[str, bool, bool]]:
    """Découpe une ligne en segments (texte, gras, italique)."""
    resultat: list[tuple[str, bool, bool]] = []
    for morceau in _INLINE.split(ligne):
        if not morceau:
            continue
        if morceau.startswith("**") and morceau.endswith("**") and len(morceau) > 4:
            resultat.append((morceau[2:-2], True, False))
        elif morceau.startswith("*") and morceau.endswith("*") and len(morceau) > 2:
            resultat.append((morceau[1:-1], False, True))
        else:
            resultat.append((morceau, False, False))
    return resultat


def blocs(texte: str) -> list[dict[str, Any]]:
    """Transforme le texte balisé en blocs : {"type": "p"|"liste", "lignes": [[runs], ...]}."""
    texte = (texte or "").replace("\r\n", "\n").strip()
    if not texte:
        return []
    resultat: list[dict[str, Any]] = []
    for para in re.split(r"\n\s*\n", texte):
        lignes = [l.rstrip() for l in para.split("\n") if l.strip()]
        if not lignes:
            continue
        courant: dict[str, Any] | None = None
        for l in lignes:
            puce = re.match(r"^\s*[-•]\s+(.*)$", l)
            type_ = "liste" if puce else "p"
            contenu = puce.group(1) if puce else l.strip()
            if courant is None or courant["type"] != type_:
                courant = {"type": type_, "lignes": []}
                resultat.append(courant)
            courant["lignes"].append(runs(contenu))
    return resultat


def _runs_html(r: list[tuple[str, bool, bool]]) -> str:
    out = []
    for txt, gras, ital in r:
        t = html.escape(txt)
        if gras:
            t = f"<strong>{t}</strong>"
        if ital:
            t = f"<em>{t}</em>"
        out.append(t)
    return "".join(out)


def vers_html(texte: str) -> str:
    morceaux = []
    for b in blocs(texte):
        if b["type"] == "liste":
            items = "".join(f"<li>{_runs_html(l)}</li>" for l in b["lignes"])
            morceaux.append(f"<ul>{items}</ul>")
        else:
            morceaux.append("<p>" + "<br>".join(_runs_html(l) for l in b["lignes"]) + "</p>")
    return "\n".join(morceaux)


def multiligne_html(texte: str) -> str:
    return "<br>".join(_runs_html(runs(l.strip())) for l in (texte or "").splitlines() if l.strip())
