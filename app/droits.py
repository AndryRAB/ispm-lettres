"""Droits des utilisateurs dans l'application, calculés à partir de leurs groupes.

En mode « authentik », Traefik ne laisse passer que les utilisateurs autorisés à ouvrir
l'application et transmet leurs groupes ; ce module traduit ces groupes en droits
internes (catégories de lettres accessibles, gestion des modèles, paramètres…).
En mode « local » (un seul compte), l'utilisateur connecté a tous les droits.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PERMISSIONS = {
    "lots": "Génération en lot",
    "modeles": "Créer et modifier les modèles",
    "supprimer": "Supprimer des lettres du registre",
    "parametres": "Paramètres et droits",
}

# Droits par défaut, modifiables dans Paramètres. « admin » donne tout.
DROITS_DEFAUT: dict[str, dict[str, Any]] = {
    "authentik Admins": {"admin": True},
    "Administrateurs": {"admin": True},
    "Direction pédagogique": {"categories": ["admin", "rh", "etudiant"], "lots": True,
                              "modeles": True, "supprimer": True},
    "Scolarité": {"categories": ["etudiant"], "lots": True},
    "RH - Enseignants": {"categories": ["rh"], "lots": True},
}


@dataclass
class Droits:
    utilisateur: str
    nom: str = ""
    email: str = ""
    groupes: list[str] = field(default_factory=list)
    admin: bool = False
    categories: set[str] = field(default_factory=set)
    lots: bool = False
    modeles: bool = False
    supprimer: bool = False
    parametres: bool = False

    def peut_categorie(self, categorie: str) -> bool:
        return self.admin or categorie in self.categories

    def peut(self, permission: str) -> bool:
        return self.admin or bool(getattr(self, permission, False))

    @property
    def affichage(self) -> str:
        return self.nom or self.utilisateur

    @property
    def aucun_acces(self) -> bool:
        return not self.admin and not self.categories


def tout(utilisateur: str) -> Droits:
    return Droits(utilisateur=utilisateur, admin=True)


def calculer(utilisateur: str, nom: str, email: str, groupes: list[str],
             regles: dict[str, dict[str, Any]], categories_connues: set[str]) -> Droits:
    """Réunit (OU logique) les droits de tous les groupes de l'utilisateur."""
    d = Droits(utilisateur=utilisateur, nom=nom, email=email, groupes=groupes)
    for g in groupes:
        regle = regles.get(g)
        if not regle:
            continue
        if regle.get("admin"):
            d.admin = True
        d.categories |= set(regle.get("categories", [])) & categories_connues
        for p in PERMISSIONS:
            if regle.get(p):
                setattr(d, p, True)
    if d.admin:
        d.categories = set(categories_connues)
        for p in PERMISSIONS:
            setattr(d, p, True)
    return d


def _utf8(valeur: str | None) -> str:
    """Les en-têtes HTTP arrivent décodés en latin-1 ; Authentik les envoie en UTF-8
    (noms de groupes accentués comme « Scolarité »)."""
    if not valeur:
        return ""
    try:
        return valeur.encode("latin-1").decode("utf-8").strip()
    except (UnicodeEncodeError, UnicodeDecodeError):
        return valeur.strip()


def lire_entetes(entetes: Any) -> tuple[str, str, str, list[str]]:
    """En-têtes posés par l'outpost Authentik (groupes séparés par « | »)."""
    utilisateur = _utf8(entetes.get("x-authentik-username"))
    nom = _utf8(entetes.get("x-authentik-name"))
    email = _utf8(entetes.get("x-authentik-email"))
    groupes = [g.strip() for g in _utf8(entetes.get("x-authentik-groups")).split("|") if g.strip()]
    return utilisateur, nom, email, groupes
