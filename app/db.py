"""Stockage SQLite : paramètres de l'établissement et registre des lettres émises."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from .config import DB_PATH
from .droits import DROITS_DEFAUT

PARAMETRES_DEFAUT: dict[str, Any] = {
    "institution_nom": "Institut Supérieur Polytechnique de Madagascar",
    "institution_sigle": "ISPM",
    "institution_devise": "",
    "adresse": "",
    "telephone": "",
    "email": "",
    "site": "www.ispm-edu.com",
    "ville": "Antananarivo",
    "couleur": "#1F3A68",
    "format_reference": "N° {num:03d}/{annee}/ISPM/{service}",
    "droits": DROITS_DEFAUT,
    "signataires": [
        {
            "id": "recteur",
            "titre": "Le Recteur",
            "nom": "Pr. Julien Amédée RABOANARY",
            "fonction": "Recteur de l'Institut Supérieur Polytechnique de Madagascar",
            "civilite": "Monsieur",
        },
        {
            "id": "dpaq",
            "titre": "Le Directeur de la Pédagogie et de l'Assurance Qualité",
            "nom": "RABOANARY Heriniaina Andry",
            "fonction": "Directeur de la Pédagogie et de l'Assurance Qualité de l'Institut"
            " Supérieur Polytechnique de Madagascar",
            "civilite": "Monsieur",
        },
    ],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS parametres (
    cle TEXT PRIMARY KEY,
    valeur TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lettres (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL,
    numero INTEGER NOT NULL,
    annee INTEGER NOT NULL,
    service TEXT NOT NULL,
    modele_id TEXT NOT NULL,
    libelle TEXT NOT NULL,
    valeurs TEXT NOT NULL,
    corps_personnalise TEXT,
    cree_le TEXT NOT NULL,
    modifie_le TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lettres_annee_service ON lettres(annee, service);
CREATE TABLE IF NOT EXISTS lots (
    id TEXT PRIMARY KEY,
    modele_id TEXT NOT NULL,
    titre TEXT NOT NULL,
    fichier TEXT NOT NULL,
    mode TEXT NOT NULL,
    nb_ok INTEGER NOT NULL,
    nb_ignorees INTEGER NOT NULL,
    cree_le TEXT NOT NULL
);
"""


@contextmanager
def connexion():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def initialiser() -> None:
    with connexion() as con:
        con.executescript(SCHEMA)
        colonnes = {r["name"] for r in con.execute("PRAGMA table_info(lettres)")}
        if "gabarit" not in colonnes:  # migration : copie du gabarit utilisé par chaque lettre
            con.execute("ALTER TABLE lettres ADD COLUMN gabarit TEXT")
        if "lot" not in colonnes:  # migration : lot de génération
            con.execute("ALTER TABLE lettres ADD COLUMN lot TEXT")
        if "auteur" not in colonnes:  # migration : utilisateur qui a créé la lettre
            con.execute("ALTER TABLE lettres ADD COLUMN auteur TEXT")


# ---------------------------------------------------------------- paramètres

def lire_parametres() -> dict[str, Any]:
    params = json.loads(json.dumps(PARAMETRES_DEFAUT))
    with connexion() as con:
        for row in con.execute("SELECT cle, valeur FROM parametres"):
            params[row["cle"]] = json.loads(row["valeur"])
    return params


def ecrire_parametres(valeurs: dict[str, Any]) -> None:
    with connexion() as con:
        for cle, valeur in valeurs.items():
            con.execute(
                "INSERT INTO parametres(cle, valeur) VALUES(?, ?) "
                "ON CONFLICT(cle) DO UPDATE SET valeur = excluded.valeur",
                (cle, json.dumps(valeur, ensure_ascii=False)),
            )


# ------------------------------------------------------------------- lettres

def _ligne(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["valeurs"] = json.loads(d["valeurs"])
    d["gabarit"] = json.loads(d["gabarit"]) if d.get("gabarit") else None
    return d


def creer_lettre(
    modele_id: str,
    service: str,
    annee: int,
    libelle: str,
    valeurs: dict[str, Any],
    corps_personnalise: str | None,
    format_reference: str,
    gabarit: dict[str, Any] | None = None,
    lot: str | None = None,
    auteur: str | None = None,
) -> int:
    maintenant = datetime.now().isoformat(timespec="seconds")
    with connexion() as con:
        con.execute("BEGIN IMMEDIATE")
        numero = con.execute(
            "SELECT COALESCE(MAX(numero), 0) + 1 FROM lettres WHERE annee = ? AND service = ?",
            (annee, service),
        ).fetchone()[0]
        try:
            reference = format_reference.format(num=numero, annee=annee, service=service)
        except (KeyError, ValueError, IndexError):
            reference = f"N° {numero:03d}/{annee}/{service}"
        cur = con.execute(
            "INSERT INTO lettres(reference, numero, annee, service, modele_id, libelle, valeurs,"
            " corps_personnalise, cree_le, modifie_le, gabarit, lot, auteur)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                reference, numero, annee, service, modele_id, libelle,
                json.dumps(valeurs, ensure_ascii=False), corps_personnalise or None,
                maintenant, maintenant, json.dumps(gabarit, ensure_ascii=False) if gabarit else None,
                lot, auteur,
            ),
        )
        return int(cur.lastrowid)


def modifier_lettre(
    lettre_id: int, libelle: str, valeurs: dict[str, Any], corps_personnalise: str | None,
    gabarit: dict[str, Any] | None = None,
) -> None:
    with connexion() as con:
        con.execute(
            "UPDATE lettres SET libelle = ?, valeurs = ?, corps_personnalise = ?, modifie_le = ?,"
            " gabarit = ? WHERE id = ?",
            (
                libelle, json.dumps(valeurs, ensure_ascii=False), corps_personnalise or None,
                datetime.now().isoformat(timespec="seconds"),
                json.dumps(gabarit, ensure_ascii=False) if gabarit else None, lettre_id,
            ),
        )


def renommer_modele(ancien: str, nouveau: str) -> None:
    with connexion() as con:
        con.execute("UPDATE lettres SET modele_id = ? WHERE modele_id = ?", (nouveau, ancien))


def lire_lettre(lettre_id: int) -> dict[str, Any] | None:
    with connexion() as con:
        return _ligne(con.execute("SELECT * FROM lettres WHERE id = ?", (lettre_id,)).fetchone())


def supprimer_lettre(lettre_id: int) -> None:
    with connexion() as con:
        con.execute("DELETE FROM lettres WHERE id = ?", (lettre_id,))


def lister_lettres(recherche: str = "", limite: int = 200, lot: str = "") -> list[dict[str, Any]]:
    with connexion() as con:
        if lot:
            rows = con.execute(
                "SELECT * FROM lettres WHERE lot = ? ORDER BY id LIMIT ?", (lot, limite)
            ).fetchall()
        elif recherche:
            motif = f"%{recherche}%"
            rows = con.execute(
                "SELECT * FROM lettres WHERE libelle LIKE ? OR reference LIKE ? OR valeurs LIKE ?"
                " ORDER BY id DESC LIMIT ?",
                (motif, motif, motif, limite),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM lettres ORDER BY id DESC LIMIT ?", (limite,)
            ).fetchall()
    return [_ligne(r) for r in rows]


# ---------------------------------------------------------------------- lots

def enregistrer_lot(lot_id: str, modele_id: str, titre: str, fichier: str, mode: str,
                    nb_ok: int, nb_ignorees: int) -> None:
    with connexion() as con:
        con.execute(
            "INSERT OR REPLACE INTO lots(id, modele_id, titre, fichier, mode, nb_ok, nb_ignorees, cree_le)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (lot_id, modele_id, titre, fichier, mode, nb_ok, nb_ignorees,
             datetime.now().isoformat(timespec="seconds")),
        )


def lister_lots(limite: int = 30) -> list[dict[str, Any]]:
    with connexion() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM lots ORDER BY cree_le DESC LIMIT ?", (limite,)).fetchall()]


def lire_lot(lot_id: str) -> dict[str, Any] | None:
    with connexion() as con:
        r = con.execute("SELECT * FROM lots WHERE id = ?", (lot_id,)).fetchone()
        return dict(r) if r else None
