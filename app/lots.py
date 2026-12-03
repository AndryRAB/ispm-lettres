"""Génération en lot : un fichier Excel ou CSV, une lettre par ligne."""
from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import unicodedata
import uuid
import zipfile
from datetime import date, datetime, time as dtime
from pathlib import Path
from typing import Any

from .config import DATA_DIR
from .modeles import Modele, champs_manquants, libelle, rendre_lettre, valeur_defaut

DOSSIER_LOTS = DATA_DIR / "lots"
MAX_LIGNES = 1000
MAX_OCTETS = 10 * 1024 * 1024
DUREE_CONSERVATION = 30 * 24 * 3600  # archives ZIP gardées 30 jours

COL_DATE = ("date_lettre", "Date de la lettre")
COL_SIGNATAIRE = ("signataire", "Signataire")


class FichierInvalide(ValueError):
    pass


def normaliser(texte: Any) -> str:
    t = unicodedata.normalize("NFKD", str(texte or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t.lower())


# ------------------------------------------------------------ fichier modèle

def colonnes(m: Modele) -> list[tuple[str, str]]:
    return [(c.nom, c.label) for c in m.champs] + [COL_DATE, COL_SIGNATAIRE]


def fichier_modele_xlsx(m: Modele, parametres: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Lettres"
    couleur = (parametres.get("couleur") or "#1F3A68").lstrip("#")
    entete = Font(bold=True, color="FFFFFF")
    fond = PatternFill("solid", fgColor=couleur)
    fond_requis = PatternFill("solid", fgColor="8B1A1A")
    signataires = [s.get("id", "") for s in parametres.get("signataires", [])]

    champs = {c.nom: c for c in m.champs}
    for i, (nom, label) in enumerate(colonnes(m), start=1):
        c = champs.get(nom)
        cellule = ws.cell(row=1, column=i, value=label + (" *" if c and c.requis else ""))
        cellule.font, cellule.fill = entete, (fond_requis if c and c.requis else fond)
        cellule.alignment = Alignment(wrap_text=True, vertical="center")
        lettre = get_column_letter(i)
        largeur = 14 if (c and c.type in {"date", "heure", "nombre", "choix"}) else 24
        if c and c.type == "texte_long":
            largeur = 45
        ws.column_dimensions[lettre].width = max(largeur, min(len(label) + 4, 40))
        plage = f"{lettre}2:{lettre}{MAX_LIGNES + 1}"
        options = c.options if (c and c.type == "choix") else (signataires if nom == "signataire" else [])
        if options:
            liste = ",".join(o.replace(",", " ") for o in options)
            if len(liste) < 250:  # limite Excel des listes déroulantes en ligne
                dv = DataValidation(type="list", formula1=f'"{liste}"', allow_blank=True,
                                    showErrorMessage=False)
                ws.add_data_validation(dv)
                dv.add(plage)
        if (c and c.type == "date") or nom == "date_lettre":
            for r in range(2, 202):
                ws.cell(row=r, column=i).number_format = "DD/MM/YYYY"
        if c and c.type == "texte_long":
            for r in range(2, 202):
                ws.cell(row=r, column=i).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"

    aide = wb.create_sheet("Aide")
    aide.append(["Colonne", "Nom technique", "Type", "Obligatoire", "Valeurs possibles / aide", "Exemple"])
    for cel in aide[1]:
        cel.font, cel.fill = entete, fond
    types = {"texte": "texte", "texte_long": "texte (plusieurs lignes possibles)",
             "date": "date (JJ/MM/AAAA)", "heure": "heure (HH:MM)", "nombre": "nombre",
             "choix": "liste"}
    for c in m.champs:
        precisions = " / ".join(c.options) if c.options else c.aide
        if c.type == "texte_long" and any(isinstance(b, dict) and b.get("liste") == c.nom
                                          for b in (m.corps if isinstance(m.corps, list) else [])):
            precisions = (precisions + " — " if precisions else "") + "une puce par ligne (Alt+Entrée dans Excel)"
        exemple = m.exemple.get(c.nom, valeur_defaut(c.defaut))
        aide.append([c.label, c.nom, types.get(c.type, c.type), "oui" if c.requis else "",
                     precisions, str(exemple or "")])
    aide.append([COL_DATE[1], COL_DATE[0], "date (JJ/MM/AAAA)", "",
                 "Facultatif : sinon la date choisie au lancement du lot", ""])
    aide.append([COL_SIGNATAIRE[1], COL_SIGNATAIRE[0], "liste", "",
                 "Facultatif : " + " / ".join(signataires), m.signataire_defaut])
    aide.append([])
    aide.append(["Une ligne = une lettre. Les colonnes peuvent être dans n'importe quel ordre ; "
                 "elles sont reconnues par leur libellé ou leur nom technique. Les colonnes inconnues sont ignorées."])
    for lettre, largeur in zip("ABCDEF", (28, 20, 26, 12, 60, 30)):
        aide.column_dimensions[lettre].width = largeur

    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def fichier_modele_csv(m: Modele) -> bytes:
    tampon = io.StringIO()
    csv.writer(tampon, delimiter=";").writerow([label for _, label in colonnes(m)])
    return ("﻿" + tampon.getvalue()).encode("utf-8")  # BOM : Excel lit l'UTF-8


# ------------------------------------------------------------ lecture

def lire_tableau(nom_fichier: str, contenu: bytes) -> tuple[list[str], list[tuple[int, list[Any]]]]:
    """Renvoie (en-têtes, [(numéro de ligne dans le fichier, cellules)])."""
    if len(contenu) > MAX_OCTETS:
        raise FichierInvalide("Fichier trop lourd (10 Mo maximum).")
    nom = nom_fichier.lower()
    if nom.endswith((".xlsx", ".xlsm")) or contenu[:2] == b"PK":
        lignes = _lire_xlsx(contenu)
    elif nom.endswith((".csv", ".txt")):
        lignes = _lire_csv(contenu)
    elif nom.endswith(".xls"):
        raise FichierInvalide("Format .xls (Excel 97-2003) non pris en charge : enregistrez le fichier en .xlsx ou en CSV.")
    else:
        raise FichierInvalide("Format non reconnu : envoyez un fichier .xlsx ou .csv.")

    numerotees = [(i + 1, l) for i, l in enumerate(lignes)]
    numerotees = [(n, l) for n, l in numerotees if any(_vide(v) is False for v in l)]
    if not numerotees:
        raise FichierInvalide("Le fichier est vide.")
    n_entete, entetes = numerotees[0]
    donnees = numerotees[1:]
    if not donnees:
        raise FichierInvalide("Le fichier ne contient que la ligne d'en-tête.")
    if len(donnees) > MAX_LIGNES:
        raise FichierInvalide(f"{len(donnees)} lignes : la limite est de {MAX_LIGNES} lettres par lot.")
    return [str(e or "").strip() for e in entetes], donnees


def _vide(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _lire_xlsx(contenu: bytes) -> list[list[Any]]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(contenu), read_only=True, data_only=True)
    except Exception as e:
        raise FichierInvalide(f"Fichier Excel illisible : {e}")
    ws = wb["Lettres"] if "Lettres" in wb.sheetnames else wb.worksheets[0]
    lignes = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return lignes


def _lire_csv(contenu: bytes) -> list[list[Any]]:
    for encodage in ("utf-8-sig", "cp1252"):
        try:
            texte = contenu.decode(encodage)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise FichierInvalide("Encodage du CSV non reconnu (enregistrez-le en UTF-8).")
    premiere = texte.split("\n", 1)[0]
    separateur = max([";", ",", "\t"], key=premiere.count)
    return [list(r) for r in csv.reader(io.StringIO(texte), delimiter=separateur)]


# ------------------------------------------------------------ conversion

_RE_DATE = [
    (re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$"), ("j", "m", "a")),
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?$"), ("a", "m", "j")),
]


def _en_date(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    texte = str(v).strip()
    for motif, ordre in _RE_DATE:
        m = motif.match(texte)
        if m:
            parts = dict(zip(ordre, map(int, m.groups())))
            try:
                return date(parts["a"], parts["m"], parts["j"]).isoformat()
            except ValueError:
                break
    raise ValueError(f"date illisible « {texte} » (attendu JJ/MM/AAAA)")


def _en_heure(v: Any) -> str:
    if isinstance(v, (datetime, dtime)):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, float) and 0 <= v < 1:  # heure Excel stockée en fraction de jour
        minutes = round(v * 24 * 60)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    m = re.match(r"^(\d{1,2})\s*[:hH.]\s*(\d{2})?$", str(v).strip())
    if not m:
        raise ValueError(f"heure illisible « {v} » (attendu HH:MM)")
    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}"


def _en_texte(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # matricule ou téléphone lus comme nombre par Excel
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == dtime(0) else v.isoformat(sep=" ", timespec="minutes")
    return str(v).replace("\r\n", "\n").strip()


def _en_nombre(v: Any) -> str:
    if isinstance(v, (int, float)):
        return str(int(v)) if float(v).is_integer() else str(v).replace(".", ",")
    texte = str(v).strip()
    if not re.match(r"^-?[\d\s]+([.,]\d+)?$", texte):
        raise ValueError(f"nombre illisible « {texte} »")
    return texte


ABREVIATIONS = {"m": "monsieur", "mr": "monsieur", "mme": "madame", "mlle": "mademoiselle",
               "melle": "mademoiselle", "l1": "licence1", "l2": "licence2", "l3": "licence3",
               "m1": "master1", "m2": "master2"}


def _en_choix(v: Any, options: list[str]) -> str:
    texte = _en_texte(v)
    cible = normaliser(texte)
    cible = ABREVIATIONS.get(cible, cible)
    for o in options:
        if normaliser(o) == cible:
            return o
    raise ValueError(f"« {texte} » n'est pas une valeur permise ({' / '.join(options)})")


# ------------------------------------------------------------ analyse

def analyser(
    m: Modele, entetes: list[str], lignes: list[tuple[int, list[Any]]], parametres: dict[str, Any]
) -> dict[str, Any]:
    connus: dict[str, str] = {}
    for nom, label in colonnes(m):
        connus[normaliser(nom)] = nom
        connus[normaliser(label)] = nom
    correspondance: dict[int, str] = {}
    ignorees: list[str] = []
    for i, e in enumerate(entetes):
        cle = connus.get(normaliser(e))
        if cle and cle not in correspondance.values():
            correspondance[i] = cle
        elif e:
            ignorees.append(e)
    reconnues = set(correspondance.values())
    absentes = [c.label for c in m.champs if c.requis and c.nom not in reconnues]

    signataires = parametres.get("signataires", [])
    champs = {c.nom: c for c in m.champs}
    resultats = []
    for numero, cellules in lignes:
        valeurs = {c.nom: str(valeur_defaut(c.defaut) or "") for c in m.champs}
        valeurs["date_lettre"] = ""
        valeurs["signataire"] = ""
        erreurs: list[str] = []
        en_erreur: set[str] = set()
        for i, nom in correspondance.items():
            brut = cellules[i] if i < len(cellules) else None
            if _vide(brut):
                continue  # cellule vide : la valeur par défaut du modèle s'applique
            c = champs.get(nom)
            try:
                if nom == "date_lettre" or (c and c.type == "date"):
                    valeurs[nom] = _en_date(brut)
                elif nom == "signataire":
                    cible = normaliser(brut)
                    trouve = next((s for s in signataires if cible in
                                   {normaliser(s.get("id")), normaliser(s.get("nom")), normaliser(s.get("titre"))}), None)
                    if not trouve:
                        raise ValueError(f"signataire inconnu « {brut} »")
                    valeurs[nom] = trouve["id"]
                elif c.type == "heure":
                    valeurs[nom] = _en_heure(brut)
                elif c.type == "nombre":
                    valeurs[nom] = _en_nombre(brut)
                elif c.type == "choix":
                    valeurs[nom] = _en_choix(brut, c.options)
                else:
                    valeurs[nom] = _en_texte(brut)
            except ValueError as e:
                etiquette = c.label if c else dict([COL_DATE, COL_SIGNATAIRE]).get(nom, nom)
                erreurs.append(f"{etiquette} : {e}")
                en_erreur.add(etiquette)
        for label in champs_manquants(m, valeurs):
            if label not in absentes and label not in en_erreur:
                erreurs.append(f"{label} : obligatoire")
        try:
            lib = libelle(m, {**valeurs, "signataire": valeurs["signataire"] or m.signataire_defaut}, parametres)
        except Exception:
            lib = m.titre
        resultats.append({"ligne": numero, "valeurs": valeurs, "erreurs": erreurs, "libelle": lib})

    return {
        "colonnes": [(entetes[i], nom) for i, nom in sorted(correspondance.items())],
        "ignorees": ignorees,
        "absentes": absentes,
        "lignes": resultats,
        "nb_ok": sum(1 for r in resultats if not r["erreurs"]) if not absentes else 0,
    }


# ------------------------------------------------------------ lots en mémoire

LOTS: dict[str, dict[str, Any]] = {}
_verrou = threading.Lock()


def nouveau_lot(modele_id: str, fichier: str, analyse: dict[str, Any]) -> str:
    lot_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    with _verrou:
        LOTS[lot_id] = {"id": lot_id, "modele_id": modele_id, "fichier": fichier,
                        "analyse": analyse, "etat": "analyse", "faits": 0, "total": 0,
                        "message": "", "cree": time.time()}
    return lot_id


def nettoyer() -> None:
    """Supprime les archives anciennes et les analyses jamais lancées."""
    DOSSIER_LOTS.mkdir(parents=True, exist_ok=True)
    limite = time.time() - DUREE_CONSERVATION
    for f in DOSSIER_LOTS.glob("*.zip"):
        if f.stat().st_mtime < limite:
            f.unlink(missing_ok=True)
    with _verrou:
        for k in [k for k, v in LOTS.items() if v["etat"] == "analyse" and v["cree"] < time.time() - 86400]:
            del LOTS[k]


def chemin_zip(lot_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{10,40}", lot_id):
        raise ValueError("Identifiant de lot invalide.")
    return DOSSIER_LOTS / f"{lot_id}.zip"


def _nom_fichier(texte: str) -> str:
    t = re.sub(r"[^\w\s.-]", " ", texte.replace("/", "-"))
    return re.sub(r"\s+", " ", t).strip()[:110]


def generer(
    lot_id: str,
    m: Modele,
    parametres: dict[str, Any],
    options: dict[str, Any],
    db: Any,
) -> None:
    """Exécuté dans un fil séparé : crée les lettres et l'archive ZIP."""
    from weasyprint import HTML

    from .rendu import docx_lettre, html_lettre

    lot = LOTS[lot_id]
    lignes = [r for r in lot["analyse"]["lignes"] if not r["erreurs"]]
    lot.update(etat="en_cours", total=len(lignes), faits=0, message="")
    DOSSIER_LOTS.mkdir(parents=True, exist_ok=True)
    zip_final = chemin_zip(lot_id)
    zip_tmp = zip_final.with_suffix(".tmp")
    rapport = io.StringIO()
    ecrivain = csv.writer(rapport, delimiter=";")
    ecrivain.writerow(["Ligne du fichier", "Statut", "Référence", "Lettre", "Fichier", "Détail"])
    pages: list[Any] = []
    premier_doc = None
    numeroter = options["mode"] == "numeroter"
    reussies = 0
    try:
        with zipfile.ZipFile(zip_tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for i, r in enumerate(lignes, start=1):
                valeurs = dict(r["valeurs"])
                valeurs["date_lettre"] = valeurs["date_lettre"] or options["date_lettre"]
                valeurs["signataire"] = valeurs["signataire"] or options["signataire"] or m.signataire_defaut
                try:
                    lib = libelle(m, valeurs, parametres)
                    structure = rendre_lettre(m, valeurs, parametres)
                    if numeroter:
                        annee = int(valeurs["date_lettre"][:4])
                        lettre_id = db.creer_lettre(
                            m.id, m.service, annee, lib, valeurs, None,
                            parametres.get("format_reference", "N° {num:03d}/{annee}/{service}"),
                            m.source, lot=lot_id, auteur=options.get("auteur"),
                        )
                        reference = db.lire_lettre(lettre_id)["reference"]
                    else:
                        reference = "BROUILLON — non enregistré"
                    base = _nom_fichier(f"{i:03d} {reference if numeroter else ''} {lib}")
                    if options["pdf"] or options["fusion"]:
                        doc = HTML(string=html_lettre(structure, parametres, reference)).render()
                        if options["pdf"]:
                            z.writestr(f"PDF/{base}.pdf", doc.write_pdf())
                        if options["fusion"]:
                            premier_doc = premier_doc or doc
                            pages.extend(doc.pages)
                    if options["docx"]:
                        z.writestr(f"Word/{base}.docx", docx_lettre(structure, parametres, reference))
                    ecrivain.writerow([r["ligne"], "générée", reference if numeroter else "", lib, base, ""])
                    reussies += 1
                except Exception as e:  # une ligne en échec n'arrête pas le lot
                    ecrivain.writerow([r["ligne"], "échec", "", r["libelle"], "", str(e)])
                lot["faits"] = i
            for r in lot["analyse"]["lignes"]:
                if r["erreurs"]:
                    ecrivain.writerow([r["ligne"], "ignorée", "", r["libelle"], "", " ; ".join(r["erreurs"])])
            if pages and premier_doc is not None:
                lot["message"] = "Assemblage du PDF unique…"
                z.writestr("Toutes les lettres.pdf", premier_doc.copy(pages).write_pdf())
            z.writestr("Rapport.csv", "﻿" + rapport.getvalue())
        zip_tmp.replace(zip_final)
        lot.update(etat="termine", reussies=reussies, message="")
        db.enregistrer_lot(lot_id, m.id, m.titre, lot["fichier"], options["mode"], reussies,
                           len(lot["analyse"]["lignes"]) - reussies)
    except Exception as e:
        zip_tmp.unlink(missing_ok=True)
        lot.update(etat="erreur", message=f"Le lot s'est interrompu : {e}")


def lancer(lot_id: str, m: Modele, parametres: dict[str, Any], options: dict[str, Any], db: Any) -> None:
    threading.Thread(target=generer, args=(lot_id, m, parametres, options, db), daemon=True).start()


def resume_json(lot: dict[str, Any]) -> str:
    return json.dumps({k: lot.get(k) for k in ("etat", "faits", "total", "message", "reussies")})
