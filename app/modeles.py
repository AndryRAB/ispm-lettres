"""Gabarits de lettres (fichiers JSON « ispm-gabarit/1 ») : validation, chargement, rendu.

Un gabarit décrit un type de lettre : ses champs de saisie et son texte. Le texte peut
contenir des variables {{ champ }} et des filtres ; le corps est une liste de blocs :

  "Un paragraphe avec {{ nom | nom }}"           paragraphe
  {"si": "champ", "alors": …, "sinon": …}        bloc conditionnel (champ rempli ou non)
  {"si": "champ", "egal": "Madame", "alors": …}  condition sur une valeur précise
  {"liste": "champ"}                             liste à puces, une puce par ligne du champ
  {"puces": ["…", "…"]}                          liste à puces fixe
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from jinja2 import TemplateSyntaxError, Undefined, meta, nodes
from jinja2.sandbox import SandboxedEnvironment

from .config import DATA_DIR, MODELES_DIR
from .texte import date_fr, elision_de, heure_fr, majuscules_nom, typo_fr

FORMAT = "ispm-gabarit/1"

CATEGORIES = {
    "admin": "Lettres administratives",
    "rh": "Ressources humaines — enseignants",
    "etudiant": "Scolarité — étudiants",
}
GENRES = {
    "lettre": "Lettre (destinataire, objet)",
    "attestation": "Attestation (grand titre centré)",
    "note": "Note (titre, « À l'attention de »)",
}
TYPES_CHAMP = {"texte", "texte_long", "date", "nombre", "choix", "heure"}
LARGEURS = {"pleine", "demi", "tiers"}
# Variables fournies automatiquement à tous les gabarits.
VARIABLES_SYSTEME = {
    "g", "gs", "signataire", "etablissement", "institution", "sigle", "ville",
    "date_lettre", "range", "loop", "true", "false", "none",
}
NOMS_RESERVES = VARIABLES_SYSTEME | {"modele_id", "lettre_id", "corps_personnalise", "champ",
                                     "action", "consigne"}
RE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
RE_CHAMP = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")
RE_SERVICE = re.compile(r"^[A-Z0-9-]{1,12}$")


@dataclass
class Champ:
    nom: str
    label: str
    type: str = "texte"
    requis: bool = False
    defaut: Any = ""
    options: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    aide: str = ""
    ia: bool = False
    largeur: str = "pleine"


@dataclass
class Modele:
    id: str
    titre: str
    categorie: str
    genre: str
    service: str
    description: str
    champs: list[Champ]
    corps: Any  # liste de blocs (JSON) ou chaîne Jinja (anciens YAML)
    titre_document: str = ""
    objet: str = ""
    destinataire: str = ""
    libelle: str = ""
    signataire_defaut: str = ""
    consigne_ia: str = ""
    exemple: dict[str, Any] = field(default_factory=dict)
    ordre: int = 100
    source: dict[str, Any] = field(default_factory=dict)
    chemin: Path | None = None

    @property
    def categorie_label(self) -> str:
        return CATEGORIES.get(self.categorie, self.categorie)


class GabaritInvalide(ValueError):
    def __init__(self, erreurs: list[str]):
        super().__init__("; ".join(erreurs))
        self.erreurs = erreurs


class _Vide(Undefined):
    """Un champ absent s'affiche vide au lieu de lever une erreur."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return ""


_env = SandboxedEnvironment(undefined=_Vide, autoescape=False, trim_blocks=True, lstrip_blocks=True)
_env.filters["date_fr"] = date_fr
_env.filters["nom"] = majuscules_nom
_env.filters["de"] = elision_de
_env.filters["heure_fr"] = heure_fr

FILTRES = {
    "date_fr": "2026-10-01 → « 1er octobre 2026 »",
    "nom": "met en majuscules",
    "de": "« de Secrétaire » / « d'Enseignant »",
    "heure_fr": "09:00 → « 9 h »",
}


# ------------------------------------------------------------------ utilitaires

def annee_universitaire(aujourd_hui: date | None = None) -> str:
    j = aujourd_hui or date.today()
    debut = j.year if j.month >= 9 else j.year - 1
    return f"{debut}-{debut + 1}"


def valeur_defaut(defaut: Any) -> Any:
    if defaut == "@aujourdhui":
        return date.today().isoformat()
    if defaut == "@annee_universitaire":
        return annee_universitaire()
    return "" if defaut is None else defaut


def _lignes(valeur: Any) -> str:
    """Accepte une chaîne ou une liste de lignes."""
    if isinstance(valeur, list):
        return "\n".join(str(v) for v in valeur)
    return str(valeur or "")


def _en_liste(valeur: Any) -> list[Any]:
    if valeur is None:
        return []
    return valeur if isinstance(valeur, list) else [valeur]


# ------------------------------------------------------------------ validation

def _variables(texte: str, ou: str, erreurs: list[str]) -> set[str]:
    try:
        arbre = _env.parse(texte)
    except TemplateSyntaxError as e:
        erreurs.append(f"{ou} : syntaxe incorrecte ({e.message}).")
        return set()
    try:
        _env.from_string(texte)  # la compilation détecte les filtres inconnus
        return meta.find_undeclared_variables(arbre)
    except TemplateSyntaxError as e:
        m = re.search(r"No filter named '([^']+)'", e.message or "")
        if m:
            erreurs.append(f"{ou} : filtre inconnu « {m.group(1)} » "
                           f"(filtres ISPM : {', '.join(FILTRES)}).")
        else:
            erreurs.append(f"{ou} : syntaxe incorrecte ({e.message}).")
    lus = {n.name for n in arbre.find_all(nodes.Name) if n.ctx == "load"}
    ecrits = {n.name for n in arbre.find_all(nodes.Name) if n.ctx == "store"}
    return lus - ecrits


def _verifier_texte(texte: Any, ou: str, noms: set[str], erreurs: list[str]) -> None:
    if not isinstance(texte, str):
        erreurs.append(f"{ou} doit être un texte.")
        return
    inconnues = _variables(texte, ou, erreurs) - noms - VARIABLES_SYSTEME
    for v in sorted(inconnues):
        erreurs.append(f"{ou} : la variable {{{{ {v} }}}} ne correspond à aucun champ.")


def _verifier_blocs(blocs: Any, ou: str, noms: set[str], erreurs: list[str]) -> None:
    for i, bloc in enumerate(_en_liste(blocs)):
        lieu = f"{ou}[{i + 1}]"
        if isinstance(bloc, str):
            _verifier_texte(bloc, lieu, noms, erreurs)
        elif isinstance(bloc, dict):
            cles = set(bloc)
            if "si" in cles:
                if bloc["si"] not in noms:
                    erreurs.append(f"{lieu} : « si » vise le champ « {bloc['si']} », qui n'existe pas.")
                if "alors" not in cles and "sinon" not in cles:
                    erreurs.append(f"{lieu} : un bloc « si » doit avoir « alors » ou « sinon ».")
                inconnues = cles - {"si", "egal", "different", "alors", "sinon"}
                if inconnues:
                    erreurs.append(f"{lieu} : clés inconnues {sorted(inconnues)}.")
                _verifier_blocs(bloc.get("alors"), f"{lieu}.alors", noms, erreurs)
                _verifier_blocs(bloc.get("sinon"), f"{lieu}.sinon", noms, erreurs)
            elif "liste" in cles:
                if bloc["liste"] not in noms:
                    erreurs.append(f"{lieu} : « liste » vise le champ « {bloc['liste']} », qui n'existe pas.")
            elif "puces" in cles:
                if not isinstance(bloc["puces"], list):
                    erreurs.append(f"{lieu} : « puces » doit être une liste de textes.")
                else:
                    for j, p in enumerate(bloc["puces"]):
                        _verifier_texte(p, f"{lieu}.puces[{j + 1}]", noms, erreurs)
            else:
                erreurs.append(f"{lieu} : bloc non reconnu (attendu : texte, « si », « liste » ou « puces »).")
        else:
            erreurs.append(f"{lieu} : bloc non reconnu.")


def valider(data: Any, ids_existants: set[str] | None = None) -> tuple[list[str], list[str]]:
    """Renvoie (erreurs, avertissements) pour un gabarit décodé."""
    erreurs: list[str] = []
    avert: list[str] = []
    if not isinstance(data, dict):
        return ["Le gabarit doit être un objet JSON { … }."], []

    connues = {"$schema", "format", "ordre", "id", "titre", "description", "categorie", "genre", "service",
               "signataire_defaut", "titre_document", "libelle", "champs", "destinataire", "objet",
               "corps", "consigne_ia", "exemple"}
    for cle in sorted(set(data) - connues):
        avert.append(f"Clé « {cle} » inconnue : elle sera ignorée.")

    ident = data.get("id", "")
    if not isinstance(ident, str) or not RE_ID.match(ident):
        erreurs.append("« id » : 2 à 60 caractères, minuscules, chiffres et tirets (ex. attestation-stage).")
    if not str(data.get("titre", "")).strip():
        erreurs.append("« titre » est obligatoire.")
    if data.get("categorie") not in CATEGORIES:
        erreurs.append(f"« categorie » doit valoir : {', '.join(CATEGORIES)}.")
    if data.get("genre", "lettre") not in GENRES:
        erreurs.append(f"« genre » doit valoir : {', '.join(GENRES)}.")
    if "ordre" in data and not isinstance(data["ordre"], int):
        erreurs.append("« ordre » doit être un nombre entier (position dans la liste).")
    if not RE_SERVICE.match(str(data.get("service", ""))):
        erreurs.append("« service » : code court en majuscules (ex. DIR, RH, SCOL).")

    noms: set[str] = set()
    champs = data.get("champs", [])
    if not isinstance(champs, list):
        erreurs.append("« champs » doit être une liste.")
        champs = []
    for i, c in enumerate(champs):
        lieu = f"champs[{i + 1}]"
        if not isinstance(c, dict):
            erreurs.append(f"{lieu} doit être un objet.")
            continue
        nom = c.get("nom", "")
        if not isinstance(nom, str) or not RE_CHAMP.match(nom):
            erreurs.append(f"{lieu} : « nom » en minuscules, chiffres et _ (ex. date_naissance).")
        elif nom in NOMS_RESERVES:
            erreurs.append(f"{lieu} : le nom « {nom} » est réservé.")
        elif nom in noms:
            erreurs.append(f"{lieu} : le champ « {nom} » est déclaré deux fois.")
        noms.add(str(nom))
        lieu = f"champ « {nom} »"
        if not str(c.get("label", "")).strip():
            erreurs.append(f"{lieu} : « label » est obligatoire.")
        if c.get("type", "texte") not in TYPES_CHAMP:
            erreurs.append(f"{lieu} : type inconnu « {c.get('type')} » ({', '.join(sorted(TYPES_CHAMP))}).")
        if c.get("type") == "choix" and not c.get("options"):
            erreurs.append(f"{lieu} : un champ « choix » doit avoir des « options ».")
        if c.get("largeur", "pleine") not in LARGEURS:
            erreurs.append(f"{lieu} : « largeur » doit valoir pleine, demi ou tiers.")
        if c.get("ia") and c.get("type") != "texte_long":
            avert.append(f"{lieu} : l'assistant IA n'est proposé que sur les champs texte_long.")
        for cle in sorted(set(c) - {"nom", "label", "type", "requis", "defaut", "options",
                                     "suggestions", "aide", "ia", "largeur"}):
            avert.append(f"{lieu} : clé « {cle} » inconnue.")

    for cle in ("titre_document", "objet", "libelle"):
        if cle in data:
            _verifier_texte(data[cle], f"« {cle} »", noms, erreurs)
    if "destinataire" in data:
        _verifier_texte(_lignes(data["destinataire"]), "« destinataire »", noms, erreurs)

    corps = data.get("corps")
    if isinstance(corps, str):
        _verifier_texte(corps, "« corps »", noms, erreurs)
    elif isinstance(corps, list) and corps:
        _verifier_blocs(corps, "corps", noms, erreurs)
    else:
        erreurs.append("« corps » est obligatoire : une liste de paragraphes.")

    genre = data.get("genre", "lettre")
    if genre == "lettre" and not data.get("destinataire"):
        avert.append("Lettre sans « destinataire » : aucun bloc d'adresse ne sera imprimé.")
    if genre in {"attestation", "note"} and not data.get("titre_document"):
        avert.append("« titre_document » vide : l'attestation n'aura pas de grand titre.")

    exemple = data.get("exemple", {})
    if not isinstance(exemple, dict):
        erreurs.append("« exemple » doit être un objet { champ: valeur }.")
    else:
        for cle in sorted(set(exemple) - noms - {"date_lettre", "signataire"}):
            avert.append(f"« exemple » : « {cle} » n'est pas un champ.")

    if ids_existants and ident in ids_existants:
        erreurs.append(f"Un modèle d'identifiant « {ident} » existe déjà.")
    return erreurs, avert


def _champ(c: dict[str, Any]) -> Champ:
    return Champ(
        nom=c["nom"],
        label=c.get("label", c["nom"]),
        type=c.get("type", "texte"),
        requis=bool(c.get("requis", False)),
        defaut=c.get("defaut", ""),
        options=[str(o) for o in c.get("options", [])],
        suggestions=[str(s) for s in c.get("suggestions", [])],
        aide=c.get("aide", ""),
        ia=bool(c.get("ia", False)),
        largeur=c.get("largeur", "pleine"),
    )


def construire(data: dict[str, Any], chemin: Path | None = None) -> Modele:
    """Construit un modèle à partir d'un gabarit ; lève GabaritInvalide s'il est incorrect."""
    erreurs, _ = valider(data)
    if erreurs:
        raise GabaritInvalide(erreurs)
    return Modele(
        id=data["id"],
        titre=data["titre"],
        categorie=data["categorie"],
        genre=data.get("genre", "lettre"),
        service=data["service"],
        description=data.get("description", ""),
        champs=[_champ(c) for c in data.get("champs", [])],
        corps=data["corps"],
        titre_document=data.get("titre_document", ""),
        objet=data.get("objet", ""),
        destinataire=_lignes(data.get("destinataire", "")),
        libelle=data.get("libelle", "") or data["titre"],
        signataire_defaut=data.get("signataire_defaut", ""),
        consigne_ia=data.get("consigne_ia", ""),
        exemple=data.get("exemple", {}) or {},
        ordre=int(data.get("ordre", 100)),
        source=data,
        chemin=chemin,
    )


# ------------------------------------------------------------------ fichiers

def fichiers_gabarits() -> list[Path]:
    """Gabarits du dossier ; les fichiers commençant par « _ » (schéma, vierge) sont ignorés."""
    chemins = [*MODELES_DIR.glob("*.json"), *MODELES_DIR.glob("*.yaml"), *MODELES_DIR.glob("*.yml")]
    return sorted(p for p in chemins if not p.name.startswith("_"))


def lire_fichier(chemin: Path) -> dict[str, Any]:
    with chemin.open(encoding="utf-8") as f:
        if chemin.suffix == ".json":
            return json.load(f)
        return yaml.safe_load(f)


def charger_modeles() -> tuple[dict[str, Modele], dict[str, list[str]]]:
    """Charge tous les gabarits. Un fichier incorrect est écarté et son erreur signalée."""
    modeles: dict[str, Modele] = {}
    erreurs: dict[str, list[str]] = {}
    for chemin in fichiers_gabarits():
        try:
            m = construire(lire_fichier(chemin), chemin)
        except GabaritInvalide as e:
            erreurs[chemin.name] = e.erreurs
            continue
        except (json.JSONDecodeError, yaml.YAMLError, OSError) as e:
            erreurs[chemin.name] = [f"Fichier illisible : {e}"]
            continue
        if m.id in modeles:
            erreurs[chemin.name] = [f"Identifiant « {m.id} » déjà utilisé par {modeles[m.id].chemin.name}."]
            continue
        modeles[m.id] = m
    tries = sorted(modeles.values(), key=lambda m: (m.ordre, m.titre))
    return {m.id: m for m in tries}, erreurs


def json_gabarit(data: dict[str, Any]) -> str:
    ordre = ["$schema", "format", "id", "ordre", "titre", "description", "categorie", "genre", "service",
             "signataire_defaut", "titre_document", "libelle", "champs", "destinataire", "objet",
             "corps", "consigne_ia", "exemple"]
    propre = {"$schema": "./_schema.json", "format": FORMAT}
    propre.update({k: data[k] for k in ordre if k in data and k not in ("$schema", "format")})
    propre.update({k: v for k, v in data.items() if k not in propre})
    return json.dumps(propre, ensure_ascii=False, indent=2) + "\n"


def _corbeille(chemin: Path) -> None:
    dossier = DATA_DIR / "corbeille-modeles"
    dossier.mkdir(parents=True, exist_ok=True)
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.move(str(chemin), dossier / f"{chemin.stem}-{horodatage}{chemin.suffix}")


def enregistrer_gabarit(data: dict[str, Any], modeles: dict[str, Modele],
                        id_origine: str | None = None) -> Modele:
    """Écrit le gabarit dans modeles/<id>.json (création ou modification)."""
    autres = set(modeles) - ({id_origine} if id_origine else set())
    erreurs, _ = valider(data, autres)
    if erreurs:
        raise GabaritInvalide(erreurs)
    chemin = MODELES_DIR / f"{data['id']}.json"
    ancien = modeles.get(id_origine) if id_origine else None
    if chemin.exists() and not (ancien and ancien.chemin == chemin):
        raise GabaritInvalide([f"Le fichier {chemin.name} existe déjà."])
    tmp = chemin.with_suffix(".json.tmp")
    tmp.write_text(json_gabarit(data), encoding="utf-8")
    tmp.replace(chemin)
    if ancien and ancien.chemin and ancien.chemin != chemin and ancien.chemin.exists():
        _corbeille(ancien.chemin)  # renommage d'id ou ancien YAML converti
    return construire(data, chemin)


def supprimer_gabarit(modele: Modele) -> None:
    if modele.chemin and modele.chemin.exists():
        _corbeille(modele.chemin)


def gabarit_vierge() -> dict[str, Any]:
    return json.loads((MODELES_DIR / "_vierge.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ rendu

def accords(civilite: str) -> dict[str, str]:
    """Petites aides d'accord en genre selon la civilité saisie."""
    fem = civilite.strip().lower().startswith(("madame", "mademoiselle", "mme", "mlle"))
    return {
        "e": "e" if fem else "",
        "il": "elle" if fem else "il",
        "Il": "Elle" if fem else "Il",
        "le": "la" if fem else "le",
        "lui": "lui",
        "intéressé": "intéressée" if fem else "intéressé",
        "né": "née" if fem else "né",
        "étudiant": "étudiante" if fem else "étudiant",
    }


def signataire_choisi(
    valeurs: dict[str, Any], parametres: dict[str, Any], modele: Modele | None = None
) -> dict[str, str]:
    signataires = parametres.get("signataires") or []
    voulu = valeurs.get("signataire") or (modele.signataire_defaut if modele else "")
    for s in signataires:
        if s.get("id") == voulu:
            return s
    return signataires[0] if signataires else {"id": "", "titre": "", "nom": ""}


def contexte(modele: Modele, valeurs: dict[str, Any], parametres: dict[str, Any]) -> dict[str, Any]:
    signataire = signataire_choisi(valeurs, parametres, modele)
    ctx: dict[str, Any] = dict(valeurs)
    ctx.update(
        {
            "g": accords(str(valeurs.get("civilite", ""))),
            "gs": accords(str(signataire.get("civilite", ""))),
            "signataire": signataire,
            "etablissement": parametres,
            "institution": parametres.get("institution_nom", ""),
            "sigle": parametres.get("institution_sigle", ""),
            "ville": parametres.get("ville", ""),
        }
    )
    return ctx


def rendre(source: str, ctx: dict[str, Any]) -> str:
    if not source:
        return ""
    return _env.from_string(source).render(**ctx).strip()


def _condition(bloc: dict[str, Any], ctx: dict[str, Any]) -> bool:
    valeur = str(ctx.get(bloc["si"], "") or "").strip()
    if "egal" in bloc:
        return valeur == str(bloc["egal"])
    if "different" in bloc:
        return valeur != str(bloc["different"])
    return bool(valeur)


def _rendre_blocs(blocs: Any, ctx: dict[str, Any]) -> list[str]:
    sortie: list[str] = []
    for bloc in _en_liste(blocs):
        if isinstance(bloc, str):
            texte = rendre(bloc, ctx)
            if texte:
                sortie.append(texte)
        elif "si" in bloc:
            branche = bloc.get("alors") if _condition(bloc, ctx) else bloc.get("sinon")
            sortie.extend(_rendre_blocs(branche, ctx))
        elif "liste" in bloc:
            lignes = [l.strip().lstrip("-•").strip()
                      for l in str(ctx.get(bloc["liste"], "") or "").splitlines()]
            lignes = [l for l in lignes if l]
            if lignes:
                sortie.append("\n".join(f"- {l}" for l in lignes))
        elif "puces" in bloc:
            puces = [rendre(p, ctx) for p in bloc["puces"]]
            puces = [p for p in puces if p]
            if puces:
                sortie.append("\n".join(f"- {p}" for p in puces))
    return sortie


def rendre_corps(modele: Modele, ctx: dict[str, Any]) -> str:
    if isinstance(modele.corps, str):
        return rendre(modele.corps, ctx)
    return "\n\n".join(_rendre_blocs(modele.corps, ctx))


def rendre_lettre(
    modele: Modele,
    valeurs: dict[str, Any],
    parametres: dict[str, Any],
    corps_personnalise: str | None = None,
) -> dict[str, Any]:
    """Produit la structure neutre d'une lettre, utilisée par les rendus HTML, PDF et DOCX."""
    ctx = contexte(modele, valeurs, parametres)
    date_lettre = valeurs.get("date_lettre") or date.today().isoformat()
    corps = corps_personnalise.strip() if corps_personnalise else rendre_corps(modele, ctx)
    return {
        "genre": modele.genre,
        "titre_document": typo_fr(rendre(modele.titre_document, ctx)),
        "objet": typo_fr(rendre(modele.objet, ctx)),
        "destinataire": typo_fr(rendre(modele.destinataire, ctx)),
        "corps": corps,
        "corps_typo": typo_fr(corps),
        "lieu_date": f"{parametres.get('ville', '')}, le {date_fr(date_lettre)}",
        "signataire": {k: typo_fr(str(v)) for k, v in ctx["signataire"].items()},
    }


def libelle(modele: Modele, valeurs: dict[str, Any], parametres: dict[str, Any]) -> str:
    texte = rendre(modele.libelle, contexte(modele, valeurs, parametres))
    return " ".join(texte.split())[:160] or modele.titre


def valeurs_formulaire(modele: Modele, formulaire: dict[str, Any]) -> dict[str, Any]:
    valeurs: dict[str, Any] = {}
    for c in modele.champs:
        valeurs[c.nom] = str(formulaire.get(c.nom, "")).strip()
    valeurs["date_lettre"] = str(formulaire.get("date_lettre") or date.today().isoformat())
    valeurs["signataire"] = str(formulaire.get("signataire") or modele.signataire_defaut)
    return valeurs


def valeurs_exemple(modele: Modele) -> dict[str, Any]:
    """Valeurs d'aperçu : « exemple » du gabarit, sinon défaut, sinon [Libellé du champ]."""
    v: dict[str, Any] = {}
    for c in modele.champs:
        if c.nom in modele.exemple:
            v[c.nom] = str(modele.exemple[c.nom])
        elif valeur_defaut(c.defaut):
            v[c.nom] = str(valeur_defaut(c.defaut))
        elif c.type == "choix" and c.options:
            v[c.nom] = c.options[0]
        elif c.type == "date":
            v[c.nom] = date.today().isoformat()
        elif c.type == "heure":
            v[c.nom] = "09:00"
        else:
            v[c.nom] = f"[{c.label}]"
    v["date_lettre"] = str(modele.exemple.get("date_lettre") or date.today().isoformat())
    v["signataire"] = str(modele.exemple.get("signataire") or modele.signataire_defaut)
    return v


def champs_manquants(modele: Modele, valeurs: dict[str, Any]) -> list[str]:
    return [c.label for c in modele.champs if c.requis and not valeurs.get(c.nom)]
