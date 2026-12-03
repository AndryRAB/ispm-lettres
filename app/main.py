"""Application web ISPM Lettres."""
from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import date
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import auth, db, droits as droits_mod, ia
from . import lots as lots_mod
from .config import (
    APP_USER, AUTH_MODE, BASE_DIR, COOKIE_SECURE, IA_ACTIVE, LOGO_PATH, LOGO_TELEVERSE, PORTAIL_URL,
    SECRET_KEY, SESSION_MAX_AGE,
)
from .droits import Droits
from . import modeles as gab
from .modeles import (
    CATEGORIES, Modele, champs_manquants, charger_modeles, libelle, rendre_lettre,
    valeur_defaut, valeurs_formulaire,
)
from .rendu import docx_lettre, html_lettre, pdf_lettre

APP_DIR = BASE_DIR / "app"
REF_PROVISOIRE = "N° ___ (attribué à l'enregistrement)"

app = FastAPI(title="ISPM Lettres", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "web")
templates.env.filters["jj_mm_aaaa"] = lambda iso: f"{iso[8:10]}/{iso[5:7]}/{iso[0:4]}" if iso else ""

PUBLIC = ("/connexion", "/static/", "/sante")
DECONNEXION_AUTHENTIK = "/outpost.goauthentik.io/sign_out"


def _identifier(request: Request) -> Droits | None:
    """Utilisateur de la requête et ses droits, selon le mode d'authentification."""
    if AUTH_MODE == "authentik":
        utilisateur, nom, email, groupes = droits_mod.lire_entetes(request.headers)
        if not utilisateur:
            return None
        regles = db.lire_parametres().get("droits") or droits_mod.DROITS_DEFAUT
        return droits_mod.calculer(utilisateur, nom, email, groupes, regles, set(CATEGORIES))
    if request.session.get("connecte"):
        return droits_mod.tout(APP_USER)
    return None


@app.middleware("http")
async def exiger_connexion(request: Request, call_next):
    chemin = request.url.path
    if not chemin.startswith(PUBLIC):
        d = _identifier(request)
        if d is None:
            if AUTH_MODE == "authentik":
                # Requête arrivée sans passer par Traefik + Authentik : refusée.
                return HTMLResponse(
                    f"<p>Accès réservé : passez par <a href='{PORTAIL_URL}'>{PORTAIL_URL}</a>.</p>",
                    status_code=401)
            if chemin.startswith("/api/"):
                return JSONResponse({"erreur": "Session expirée, reconnectez-vous."}, status_code=401)
            return RedirectResponse("/connexion", status_code=303)
        request.state.droits = d
    reponse = await call_next(request)
    reponse.headers.setdefault("X-Content-Type-Options", "nosniff")
    reponse.headers.setdefault("Referrer-Policy", "same-origin")
    reponse.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return reponse


# Le middleware de session doit envelopper celui d'authentification : ajouté en dernier.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY or secrets.token_urlsafe(32),
    session_cookie="ispm_lettres",
    max_age=SESSION_MAX_AGE,
    same_site="strict",
    https_only=COOKIE_SECURE,
)

MODELES: dict[str, Modele] = {}
ERREURS_MODELES: dict[str, list[str]] = {}


def recharger() -> None:
    nouveaux, erreurs = charger_modeles()
    MODELES.clear()
    MODELES.update(nouveaux)
    ERREURS_MODELES.clear()
    ERREURS_MODELES.update(erreurs)


@app.on_event("startup")
def demarrage() -> None:
    db.initialiser()
    recharger()
    lots_mod.nettoyer()


def _modele(modele_id: str) -> Modele:
    m = MODELES.get(modele_id)
    if m is None:
        raise HTTPException(404, "Modèle de lettre introuvable.")
    return m


def _lettre(lettre_id: int) -> dict[str, Any]:
    l = db.lire_lettre(lettre_id)
    if l is None:
        raise HTTPException(404, "Lettre introuvable.")
    return l


def _page(request: Request, nom: str, **ctx: Any) -> HTMLResponse:
    ctx.setdefault("ia_active", IA_ACTIVE)
    ctx.setdefault("logo_present", LOGO_PATH.exists())
    ctx.setdefault("droits", getattr(request.state, "droits", None))
    ctx.setdefault("auth_mode", AUTH_MODE)
    ctx.setdefault("portail_url", PORTAIL_URL)
    ctx.setdefault("deconnexion_url", DECONNEXION_AUTHENTIK if AUTH_MODE == "authentik" else "/deconnexion")
    return templates.TemplateResponse(request, nom, ctx)


# ----------------------------------------------------------------- droits

def _droits(request: Request) -> Droits:
    return request.state.droits


def _exiger(request: Request, permission: str) -> None:
    if not _droits(request).peut(permission):
        raise HTTPException(403, f"Votre rôle ne donne pas accès à : {droits_mod.PERMISSIONS[permission].lower()}.")


def _exiger_modele(request: Request, m: Modele) -> None:
    if not _droits(request).peut_categorie(m.categorie):
        raise HTTPException(403, f"Votre rôle ne donne pas accès aux « {CATEGORIES.get(m.categorie, m.categorie)} ».")


def _categorie_lettre(l: dict[str, Any]) -> str:
    if l.get("gabarit") and l["gabarit"].get("categorie"):
        return l["gabarit"]["categorie"]
    m = MODELES.get(l["modele_id"])
    return m.categorie if m else ""


def _exiger_lettre(request: Request, l: dict[str, Any]) -> None:
    if not _droits(request).peut_categorie(_categorie_lettre(l)):
        raise HTTPException(403, "Votre rôle ne donne pas accès à cette lettre.")


def _visibles(request: Request, lettres: list[dict[str, Any]]) -> list[dict[str, Any]]:
    d = _droits(request)
    return [l for l in lettres if d.peut_categorie(_categorie_lettre(l))]


def _modeles_visibles(request: Request) -> dict[str, Modele]:
    d = _droits(request)
    return {k: m for k, m in MODELES.items() if d.peut_categorie(m.categorie)}


@app.exception_handler(HTTPException)
async def erreur_http(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"erreur": exc.detail}, status_code=exc.status_code)
    if not hasattr(request.state, "droits"):
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)
    reponse = _page(request, "erreur.html", code=exc.status_code, message=exc.detail)
    reponse.status_code = exc.status_code
    return reponse


def _nom_fichier(lettre: dict[str, Any], extension: str) -> str:
    base = f"{lettre['reference']} {lettre['libelle']}"
    base = re.sub(r"[^\w\s.-]", " ", base.replace("/", "-"))
    base = re.sub(r"\s+", " ", base).strip()[:120]
    return f"{base}.{extension}"


def _telechargement(contenu: bytes, nom: str, media: str) -> Response:
    ascii_nom = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode() or "lettre"
    return Response(
        contenu,
        media_type=media,
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_nom}\"; "
            f"filename*=UTF-8''{quote(nom)}"
        },
    )


# ------------------------------------------------------------------ connexion

@app.get("/sante", response_class=PlainTextResponse)
def sante() -> str:
    return "ok"


@app.get("/connexion", response_class=HTMLResponse)
def page_connexion(request: Request):
    if AUTH_MODE == "authentik":
        return RedirectResponse("/", status_code=303)
    return _page(request, "connexion.html", erreur=None, configuree=auth.configuree())


@app.post("/connexion")
async def connexion(request: Request):
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "?"
    )
    if auth.bloquee(ip):
        return _page(request, "connexion.html", configuree=True,
                     erreur="Trop de tentatives. Réessayez dans quelques minutes.")
    if AUTH_MODE == "authentik":
        return RedirectResponse("/", status_code=303)
    f = await request.form()
    if auth.verifier(str(f.get("utilisateur", "")), str(f.get("mot_de_passe", ""))):
        auth.reinitialiser(ip)
        request.session.clear()
        request.session["connecte"] = True
        return RedirectResponse("/", status_code=303)
    auth.noter_echec(ip)
    return _page(request, "connexion.html", configuree=auth.configuree(),
                 erreur="Identifiant ou mot de passe incorrect.")


@app.get("/deconnexion")
def deconnexion(request: Request):
    request.session.clear()
    if AUTH_MODE == "authentik":
        return RedirectResponse(DECONNEXION_AUTHENTIK, status_code=303)
    return RedirectResponse("/connexion", status_code=303)


# -------------------------------------------------------------------- accueil

@app.get("/", response_class=HTMLResponse)
def accueil(request: Request):
    visibles = _modeles_visibles(request)
    groupes = {k: [m for m in visibles.values() if m.categorie == k] for k in CATEGORIES}
    return _page(
        request, "accueil.html", groupes=groupes, categories=CATEGORIES,
        recentes=_visibles(request, db.lister_lettres(limite=40))[:8], modeles=MODELES,
    )


@app.get("/historique", response_class=HTMLResponse)
def historique(request: Request, q: str = "", lot: str = ""):
    return _page(request, "historique.html",
                 lettres=_visibles(request, db.lister_lettres(q.strip(), 1000, lot)),
                 q=q, lot=db.lire_lot(lot) if lot else None, modeles=MODELES)


# ---------------------------------------------------------------- formulaires

def _valeurs_initiales(m: Modele) -> dict[str, Any]:
    v = {c.nom: valeur_defaut(c.defaut) for c in m.champs}
    v["date_lettre"] = date.today().isoformat()
    v["signataire"] = m.signataire_defaut
    return v


@app.get("/nouvelle/{modele_id}", response_class=HTMLResponse)
def nouvelle(request: Request, modele_id: str, depuis: int | None = None):
    m = _modele(modele_id)
    _exiger_modele(request, m)
    valeurs, corps_perso = _valeurs_initiales(m), ""
    if depuis:
        source = _lettre(depuis)
        _exiger_lettre(request, source)
        if source["modele_id"] == modele_id:
            valeurs.update(source["valeurs"])
            valeurs["date_lettre"] = date.today().isoformat()
            corps_perso = source["corps_personnalise"] or ""
    return _page(request, "formulaire.html", m=m, valeurs=valeurs, corps_perso=corps_perso,
                 lettre=None, parametres=db.lire_parametres(), erreurs=[])


@app.get("/lettres/{lettre_id}/modifier", response_class=HTMLResponse)
def modifier(request: Request, lettre_id: int):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    m = _modele(l["modele_id"])
    _exiger_modele(request, m)
    valeurs = _valeurs_initiales(m) | l["valeurs"]
    return _page(request, "formulaire.html", m=m, valeurs=valeurs,
                 corps_perso=l["corps_personnalise"] or "", lettre=l,
                 parametres=db.lire_parametres(), erreurs=[])


async def _lire_formulaire(request: Request) -> tuple[Modele, dict[str, Any], str]:
    f = await request.form()
    m = _modele(str(f.get("modele_id", "")))
    _exiger_modele(request, m)
    return m, valeurs_formulaire(m, dict(f)), str(f.get("corps_personnalise", "")).strip()


@app.post("/lettres")
async def enregistrer(request: Request):
    m, valeurs, corps_perso = await _lire_formulaire(request)
    params = db.lire_parametres()
    manquants = champs_manquants(m, valeurs)
    if manquants:
        return _page(request, "formulaire.html", m=m, valeurs=valeurs, corps_perso=corps_perso,
                     lettre=None, parametres=params, erreurs=manquants)
    annee = int(valeurs["date_lettre"][:4]) if valeurs["date_lettre"][:4].isdigit() else date.today().year
    lettre_id = db.creer_lettre(
        m.id, m.service, annee, libelle(m, valeurs, params), valeurs, corps_perso,
        params.get("format_reference", "N° {num:03d}/{annee}/{service}"), m.source,
        auteur=_droits(request).affichage,
    )
    return RedirectResponse(f"/lettres/{lettre_id}", status_code=303)


@app.post("/lettres/{lettre_id}")
async def mettre_a_jour(request: Request, lettre_id: int):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    m, valeurs, corps_perso = await _lire_formulaire(request)
    params = db.lire_parametres()
    manquants = champs_manquants(m, valeurs)
    if manquants:
        return _page(request, "formulaire.html", m=m, valeurs=valeurs, corps_perso=corps_perso,
                     lettre=l, parametres=params, erreurs=manquants)
    db.modifier_lettre(lettre_id, libelle(m, valeurs, params), valeurs, corps_perso, m.source)
    return RedirectResponse(f"/lettres/{lettre_id}", status_code=303)


@app.post("/lettres/{lettre_id}/supprimer")
def supprimer(request: Request, lettre_id: int):
    _exiger(request, "supprimer")
    _exiger_lettre(request, _lettre(lettre_id))
    db.supprimer_lettre(lettre_id)
    return RedirectResponse("/historique", status_code=303)


@app.get("/lettres/{lettre_id}", response_class=HTMLResponse)
def voir(request: Request, lettre_id: int):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    m = MODELES.get(l["modele_id"])
    return _page(request, "lettre.html", l=l, m=m)


def _modele_de_lettre(l: dict[str, Any]) -> Modele:
    """Gabarit figé au moment de l'enregistrement : modifier ou supprimer un modèle
    ne change pas les lettres déjà émises."""
    if l.get("gabarit"):
        try:
            return gab.construire(l["gabarit"])
        except gab.GabaritInvalide:
            pass
    return _modele(l["modele_id"])


def _structure(l: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    m = _modele_de_lettre(l)
    params = db.lire_parametres()
    return rendre_lettre(m, l["valeurs"], params, l["corps_personnalise"]), params


@app.get("/lettres/{lettre_id}/apercu", response_class=HTMLResponse)
def apercu_enregistree(request: Request, lettre_id: int):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    structure, params = _structure(l)
    return HTMLResponse(html_lettre(structure, params, l["reference"], apercu=True))


@app.get("/lettres/{lettre_id}/pdf")
async def telecharger_pdf(request: Request, lettre_id: int, inline: bool = False):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    structure, params = _structure(l)
    contenu = await run_in_threadpool(pdf_lettre, structure, params, l["reference"])
    if inline:
        return Response(contenu, media_type="application/pdf")
    return _telechargement(contenu, _nom_fichier(l, "pdf"), "application/pdf")


@app.get("/lettres/{lettre_id}/docx")
async def telecharger_docx(request: Request, lettre_id: int):
    l = _lettre(lettre_id)
    _exiger_lettre(request, l)
    structure, params = _structure(l)
    contenu = await run_in_threadpool(docx_lettre, structure, params, l["reference"])
    return _telechargement(
        contenu, _nom_fichier(l, "docx"),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


# -------------------------------------------------------- API de l'éditeur

async def _structure_formulaire(request: Request):
    f = await request.form()
    m = _modele(str(f.get("modele_id", "")))
    _exiger_modele(request, m)
    valeurs = valeurs_formulaire(m, dict(f))
    params = db.lire_parametres()
    corps_perso = str(f.get("corps_personnalise", "")).strip()
    reference = REF_PROVISOIRE
    if str(f.get("lettre_id", "")).isdigit():
        existante = db.lire_lettre(int(str(f["lettre_id"])))
        if existante and _droits(request).peut_categorie(_categorie_lettre(existante)):
            reference = existante["reference"]
    return m, valeurs, params, rendre_lettre(m, valeurs, params, corps_perso or None), reference


@app.post("/api/apercu", response_class=HTMLResponse)
async def api_apercu(request: Request):
    try:
        _, _, params, structure, reference = await _structure_formulaire(request)
        return HTMLResponse(html_lettre(structure, params, reference, apercu=True))
    except HTTPException:
        raise
    except Exception as e:  # erreur de modèle : on l'affiche dans l'aperçu
        return HTMLResponse(f"<pre style='color:#b00;padding:1em'>Erreur de rendu : {e}</pre>")


@app.post("/api/corps")
async def api_corps(request: Request):
    f = await request.form()
    m = _modele(str(f.get("modele_id", "")))
    _exiger_modele(request, m)
    valeurs = valeurs_formulaire(m, dict(f))
    return {"corps": rendre_lettre(m, valeurs, db.lire_parametres())["corps"]}


@app.post("/api/brouillon")
async def api_brouillon(request: Request, format: str = "pdf"):
    m, valeurs, params, structure, _ = await _structure_formulaire(request)
    ref = "BROUILLON — non enregistré"
    nom = f"Brouillon {libelle(m, valeurs, params)}"
    nom = re.sub(r"[^\w\s.-]", " ", nom.replace("/", "-")).strip()[:120]
    if format == "docx":
        contenu = await run_in_threadpool(docx_lettre, structure, params, ref)
        return _telechargement(
            contenu, nom + ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    contenu = await run_in_threadpool(pdf_lettre, structure, params, ref)
    return _telechargement(contenu, nom + ".pdf", "application/pdf")


@app.post("/api/ia")
async def api_ia(request: Request):
    f = await request.form()
    m = _modele(str(f.get("modele_id", "")))
    _exiger_modele(request, m)
    valeurs = valeurs_formulaire(m, dict(f))
    try:
        texte = await run_in_threadpool(
            ia.assister, m, str(f.get("champ", "")), str(f.get("action", "rediger")),
            valeurs, str(f.get("consigne", "")), db.lire_parametres(),
        )
    except ia.IAIndisponible as e:
        return JSONResponse({"erreur": str(e)}, status_code=503)
    except ValueError as e:
        return JSONResponse({"erreur": str(e)}, status_code=400)
    except Exception as e:  # erreur réseau ou API
        return JSONResponse({"erreur": f"L'assistant n'a pas pu répondre : {e}"}, status_code=502)
    return {"texte": texte}


# ------------------------------------------------------------------ paramètres

@app.get("/parametres", response_class=HTMLResponse)
def parametres(request: Request, ok: int = 0):
    _exiger(request, "parametres")
    return _page(request, "parametres.html", p=db.lire_parametres(), ok=bool(ok),
                 logo_televerse=LOGO_TELEVERSE.exists(),
                 modeles=MODELES, categories=CATEGORIES, permissions=droits_mod.PERMISSIONS)


@app.post("/parametres")
async def enregistrer_parametres(request: Request):
    _exiger(request, "parametres")
    f = await request.form()
    simples = ["institution_nom", "institution_sigle", "institution_devise", "adresse",
               "telephone", "email", "site", "ville", "couleur", "format_reference"]
    valeurs: dict[str, Any] = {k: str(f.get(k, "")).strip() for k in simples}
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", valeurs["couleur"]):
        valeurs["couleur"] = "#1F3A68"

    signataires = []
    ids, titres = f.getlist("sig_id"), f.getlist("sig_titre")
    noms, fonctions, civs = f.getlist("sig_nom"), f.getlist("sig_fonction"), f.getlist("sig_civilite")
    for i, nom in enumerate(noms):
        nom = str(nom).strip()
        if not nom:
            continue
        ident = re.sub(r"[^a-z0-9-]", "", str(ids[i] if i < len(ids) else "").lower()) or f"sig{i + 1}"
        signataires.append({
            "id": ident,
            "titre": str(titres[i]).strip() if i < len(titres) else "",
            "nom": nom,
            "fonction": str(fonctions[i]).strip() if i < len(fonctions) else "",
            "civilite": str(civs[i]).strip() if i < len(civs) else "Monsieur",
        })
    if signataires:
        valeurs["signataires"] = signataires
    if f.get("droits_presents"):
        regles: dict[str, dict[str, Any]] = {}
        i = 0
        while f"droit_groupe_{i}" in f:
            nom = str(f.get(f"droit_groupe_{i}", "")).strip()
            if nom:
                regle: dict[str, Any] = {}
                if f.get(f"droit_{i}_admin"):
                    regle["admin"] = True
                cats = [k for k in CATEGORIES if f.get(f"droit_{i}_cat_{k}")]
                if cats:
                    regle["categories"] = cats
                for perm in droits_mod.PERMISSIONS:
                    if f.get(f"droit_{i}_{perm}"):
                        regle[perm] = True
                regles[nom] = regle
            i += 1
        # Garde-fou : on ne retire pas ses propres droits d'administration par mégarde.
        d = _droits(request)
        apres = droits_mod.calculer(d.utilisateur, d.nom, d.email, d.groupes, regles, set(CATEGORIES))
        if AUTH_MODE == "authentik" and not apres.peut("parametres"):
            raise HTTPException(400, "Ces droits vous retireraient l'accès aux Paramètres : "
                                     "gardez au moins un de vos groupes avec « Tout » ou « Paramètres ».")
        valeurs["droits"] = regles
    db.ecrire_parametres(valeurs)

    logo = f.get("logo")
    if logo is not None and getattr(logo, "filename", ""):
        contenu = await logo.read()
        if contenu[:8] != b"\x89PNG\r\n\x1a\n":
            raise HTTPException(400, "Le logo doit être une image PNG.")
        if len(contenu) > 5 * 1024 * 1024:
            raise HTTPException(400, "Logo trop lourd (5 Mo maximum).")
        LOGO_TELEVERSE.write_bytes(contenu)
    if f.get("supprimer_logo") and LOGO_TELEVERSE.exists():
        LOGO_TELEVERSE.unlink()
    return RedirectResponse("/parametres?ok=1", status_code=303)


@app.get("/logo")
def logo():
    if not LOGO_PATH.exists():
        raise HTTPException(404)
    return Response(LOGO_PATH.read_bytes(), media_type="image/png")


# ------------------------------------------------------- gabarits (modèles)

@app.post("/modeles/recharger")
def recharger_modeles(request: Request):
    _exiger(request, "modeles")
    recharger()
    return RedirectResponse("/modeles", status_code=303)


@app.get("/modeles", response_class=HTMLResponse)
def liste_modeles(request: Request, ok: str = ""):
    _exiger(request, "modeles")
    return _page(request, "modeles.html", modeles=MODELES, erreurs_chargement=ERREURS_MODELES,
                 categories=CATEGORIES, ok=ok)


def _editeur(request: Request, texte: str, id_origine: str = "", titre: str = ""):
    return _page(request, "editeur_gabarit.html", texte=texte, id_origine=id_origine,
                 titre=titre, filtres=gab.FILTRES, categories=CATEGORIES, genres=gab.GENRES,
                 parametres=db.lire_parametres())


@app.get("/modeles/nouveau", response_class=HTMLResponse)
def nouveau_modele(request: Request, depuis: str = ""):
    _exiger(request, "modeles")
    if depuis:
        source = dict(_modele(depuis).source)
        source["id"] = f"{source['id']}-copie"[:60]
        source["titre"] = f"{source['titre']} (copie)"
    else:
        source = gab.gabarit_vierge()
    return _editeur(request, gab.json_gabarit(source), "", "Nouveau modèle")


@app.get("/modeles/{modele_id}/editer", response_class=HTMLResponse)
def editer_modele(request: Request, modele_id: str):
    _exiger(request, "modeles")
    m = _modele(modele_id)
    return _editeur(request, gab.json_gabarit(m.source), m.id, m.titre)


@app.get("/modeles/{modele_id}/json")
def exporter_modele(request: Request, modele_id: str):
    _exiger(request, "modeles")
    m = _modele(modele_id)
    return _telechargement(gab.json_gabarit(m.source).encode(), f"{m.id}.json", "application/json")


@app.post("/modeles/{modele_id}/supprimer")
def supprimer_modele(request: Request, modele_id: str):
    _exiger(request, "modeles")
    gab.supprimer_gabarit(_modele(modele_id))
    recharger()
    return RedirectResponse("/modeles?ok=supprime", status_code=303)


_JSON_MESSAGES = {
    "Expecting ',' delimiter": "virgule manquante entre deux éléments",
    "Expecting property name enclosed in double quotes": "nom de clé entre guillemets attendu (virgule en trop avant « } » ?)",
    "Expecting value": "valeur attendue (virgule en trop avant « ] » ou « } » ?)",
    "Expecting ':' delimiter": "« : » attendu après le nom de la clé",
    "Unterminated string starting at": "guillemet non fermé",
    "Invalid control character at": "retour à la ligne dans un texte : écrivez \\n",
    "Extra data": "contenu en trop après la dernière accolade",
    "Illegal trailing comma": "virgule en trop avant la fermeture « ] » ou « } »",
}


def _decoder(texte: str) -> tuple[dict[str, Any] | None, list[str]]:
    import json

    try:
        data = json.loads(texte)
    except json.JSONDecodeError as e:
        msg = next((v for k, v in _JSON_MESSAGES.items() if e.msg.startswith(k)), e.msg)
        return None, [f"JSON invalide, ligne {e.lineno}, colonne {e.colno} : {msg}."]
    if not isinstance(data, dict):
        return None, ["Le gabarit doit être un objet JSON { … }."]
    return data, []


@app.post("/api/gabarit/verifier")
async def api_verifier_gabarit(request: Request):
    _exiger(request, "modeles")
    corps = await request.json()
    data, erreurs = _decoder(str(corps.get("texte", "")))
    if data is None:
        return {"ok": False, "erreurs": erreurs, "avertissements": [], "apercu": ""}
    id_origine = str(corps.get("id_origine", ""))
    erreurs, avert = gab.valider(data, set(MODELES) - {id_origine})
    apercu = ""
    if not erreurs:
        m = gab.construire(data)
        params = db.lire_parametres()
        valeurs = gab.valeurs_exemple(m)
        try:
            structure = rendre_lettre(m, valeurs, params)
            ref = f"N° 001/{date.today().year}/ISPM/{m.service} (exemple)"
            apercu = html_lettre(structure, params, ref, apercu=True)
        except Exception as e:  # erreur à l'exécution d'une expression Jinja
            erreurs = [f"Erreur pendant le rendu de l'exemple : {e}"]
        ids_sig = {s.get("id") for s in params.get("signataires", [])}
        if m.signataire_defaut and m.signataire_defaut not in ids_sig:
            avert.append(f"« signataire_defaut » : « {m.signataire_defaut} » n'existe pas dans "
                         "Paramètres ; le premier signataire sera utilisé.")
    return {"ok": not erreurs, "erreurs": erreurs, "avertissements": avert, "apercu": apercu}


@app.post("/api/gabarit/enregistrer")
async def api_enregistrer_gabarit(request: Request):
    _exiger(request, "modeles")
    corps = await request.json()
    data, erreurs = _decoder(str(corps.get("texte", "")))
    if data is None:
        return JSONResponse({"ok": False, "erreurs": erreurs}, status_code=400)
    id_origine = str(corps.get("id_origine", "")) or None
    if id_origine and id_origine not in MODELES:
        id_origine = None
    try:
        m = gab.enregistrer_gabarit(data, MODELES, id_origine)
    except gab.GabaritInvalide as e:
        return JSONResponse({"ok": False, "erreurs": e.erreurs}, status_code=400)
    if id_origine and m.id != id_origine:
        db.renommer_modele(id_origine, m.id)
    recharger()
    return {"ok": True, "id": m.id}


@app.post("/api/gabarit/ia")
async def api_gabarit_ia(request: Request):
    _exiger(request, "modeles")
    corps = await request.json()
    lettre = str(corps.get("lettre", "")).strip()
    if len(lettre) < 40:
        return JSONResponse({"erreur": "Collez le texte d'une lettre exemple (au moins quelques lignes)."},
                            status_code=400)
    exemple = MODELES.get("attestation-inscription") or next(iter(MODELES.values()), None)
    try:
        texte = await run_in_threadpool(
            ia.generer_gabarit, lettre, str(corps.get("consigne", "")),
            gab.json_gabarit(exemple.source) if exemple else "", db.lire_parametres(),
        )
    except ia.IAIndisponible as e:
        return JSONResponse({"erreur": str(e)}, status_code=503)
    except Exception as e:
        return JSONResponse({"erreur": f"L'assistant n'a pas pu répondre : {e}"}, status_code=502)
    data, erreurs = _decoder(texte)
    if data is not None:
        texte = gab.json_gabarit(data)
    return {"texte": texte}


# ------------------------------------------------------------ génération en lot

def _page_lots(request: Request, erreur: str = "", modele_id: str = ""):
    _exiger(request, "lots")
    visibles = _modeles_visibles(request)
    def autorise(lot: dict[str, Any]) -> bool:
        m = MODELES.get(lot["modele_id"])
        return m is not None and _droits(request).peut_categorie(m.categorie)
    en_cours = [l for l in lots_mod.LOTS.values() if l["etat"] == "en_cours" and autorise(l)]
    return _page(request, "lots.html", modeles=visibles, categories=CATEGORIES, erreur=erreur,
                 modele_choisi=modele_id, historique_lots=[l for l in db.lister_lots(100) if autorise(l)][:30],
                 en_cours=en_cours, max_lignes=lots_mod.MAX_LIGNES)


@app.get("/lots", response_class=HTMLResponse)
def page_lots(request: Request, modele: str = ""):
    return _page_lots(request, modele_id=modele)


@app.get("/lots/modele/{modele_id}.xlsx")
def lots_modele_xlsx(request: Request, modele_id: str):
    m = _modele(modele_id)
    _exiger_modele(request, m)
    contenu = lots_mod.fichier_modele_xlsx(m, db.lire_parametres())
    return _telechargement(contenu, f"Lot - {m.titre}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/lots/modele/{modele_id}.csv")
def lots_modele_csv(request: Request, modele_id: str):
    m = _modele(modele_id)
    _exiger_modele(request, m)
    return _telechargement(lots_mod.fichier_modele_csv(m), f"Lot - {m.titre}.csv", "text/csv")


@app.post("/lots/analyser")
async def lots_analyser(request: Request):
    f = await request.form()
    modele_id = str(f.get("modele_id", ""))
    m = MODELES.get(modele_id)
    fichier = f.get("fichier")
    _exiger(request, "lots")
    if m is not None:
        _exiger_modele(request, m)
    if m is None:
        return _page_lots(request, "Choisissez un type de lettre.", modele_id)
    if fichier is None or not getattr(fichier, "filename", ""):
        return _page_lots(request, "Choisissez un fichier Excel ou CSV.", modele_id)
    contenu = await fichier.read()
    try:
        entetes, lignes = lots_mod.lire_tableau(fichier.filename, contenu)
    except lots_mod.FichierInvalide as e:
        return _page_lots(request, str(e), modele_id)
    analyse = lots_mod.analyser(m, entetes, lignes, db.lire_parametres())
    lot_id = lots_mod.nouveau_lot(m.id, fichier.filename, analyse)
    return RedirectResponse(f"/lots/{lot_id}", status_code=303)


def _lot(request: Request, lot_id: str) -> dict[str, Any]:
    _exiger(request, "lots")
    lot = lots_mod.LOTS.get(lot_id)
    if lot is None:
        archive = db.lire_lot(lot_id)
        if archive is None:
            raise HTTPException(404, "Lot introuvable (une analyse non lancée expire après 24 h).")
        lot = {**archive, "etat": "termine", "reussies": archive["nb_ok"], "archive": True}
    m = MODELES.get(lot["modele_id"])
    if m is not None:
        _exiger_modele(request, m)
    elif not _droits(request).admin:
        raise HTTPException(403, "Lot d'un modèle supprimé : réservé aux administrateurs.")
    return lot


@app.get("/lots/{lot_id}", response_class=HTMLResponse)
def page_lot(request: Request, lot_id: str):
    lot = _lot(request, lot_id)
    m = MODELES.get(lot["modele_id"])
    zip_dispo = False
    try:
        zip_dispo = lots_mod.chemin_zip(lot_id).exists()
    except ValueError:
        pass
    return _page(request, "lot.html", lot=lot, m=m, parametres=db.lire_parametres(),
                 aujourdhui=date.today().isoformat(), zip_dispo=zip_dispo)


@app.post("/lots/{lot_id}/generer")
async def lot_generer(request: Request, lot_id: str):
    lot = lots_mod.LOTS.get(lot_id)
    if lot is None or lot["etat"] != "analyse":
        return RedirectResponse(f"/lots/{lot_id}", status_code=303)
    _exiger(request, "lots")
    m = _modele(lot["modele_id"])
    _exiger_modele(request, m)
    f = await request.form()
    options = {
        "mode": "numeroter" if f.get("mode") == "numeroter" else "brouillon",
        "date_lettre": str(f.get("date_lettre") or date.today().isoformat()),
        "signataire": str(f.get("signataire", "")),
        "pdf": bool(f.get("pdf")),
        "docx": bool(f.get("docx")),
        "fusion": bool(f.get("fusion")),
    }
    if not (options["pdf"] or options["docx"] or options["fusion"]):
        options["pdf"] = True
    lot["etat"] = "en_cours"
    options["auteur"] = _droits(request).affichage
    lots_mod.lancer(lot_id, m, db.lire_parametres(), options, db)
    return RedirectResponse(f"/lots/{lot_id}", status_code=303)


@app.get("/api/lots/{lot_id}/etat")
def lot_etat(request: Request, lot_id: str):
    lot = _lot(request, lot_id)
    return Response(lots_mod.resume_json(lot), media_type="application/json")


@app.get("/lots/{lot_id}/zip")
def lot_zip(request: Request, lot_id: str):
    lot = _lot(request, lot_id)
    try:
        chemin = lots_mod.chemin_zip(lot_id)
    except ValueError:
        raise HTTPException(404)
    if not chemin.exists():
        raise HTTPException(404, "Archive expirée : régénérez les lettres depuis le registre.")
    titre = MODELES[lot["modele_id"]].titre if lot["modele_id"] in MODELES else lot["modele_id"]
    return _telechargement(chemin.read_bytes(), f"Lot {lot_id[:15]} - {titre}.zip", "application/zip")
