"""Assistant de rédaction (API Claude d'Anthropic)."""
from __future__ import annotations

from typing import Any

from .config import ANTHROPIC_API_KEY, CLAUDE_MODEL
from .modeles import Modele, signataire_choisi

SYSTEME = """Tu es l'assistant de rédaction administrative de l'{institution} ({sigle}), \
établissement d'enseignement supérieur à {ville}, Madagascar.
Tu rédiges en français soutenu, dans le style des courriers administratifs malgaches et \
francophones : phrases nettes, formules consacrées, aucune familiarité.

Règles impératives :
- Réponds UNIQUEMENT par le texte demandé, sans préambule, sans commentaire, sans guillemets.
- N'écris ni en-tête, ni référence, ni date, ni lieu, ni objet, ni bloc de signature : \
la mise en page les ajoute automatiquement.
- N'invente aucun fait, chiffre, date, note, nom ou engagement absent des informations \
fournies. S'il manque une information indispensable, écris [À COMPLÉTER : …] à sa place.
- Balisage autorisé : paragraphes séparés par une ligne vide, **gras** avec parcimonie, \
*italique*, lignes commençant par « - » pour une liste. Pas de titres, pas de Markdown \
au-delà.
- Le signataire est {signataire_nom}, {signataire_fonction}. Écris à la première personne \
du singulier (ou « nous » institutionnel si le texte s'y prête)."""

ACTIONS = {
    "rediger": "Rédige le texte du champ « {label} ».",
    "reformuler": (
        "Reformule le texte actuel du champ « {label} » dans un style administratif plus soigné, "
        "en conservant strictement son sens et ses informations."
    ),
    "corriger": (
        "Corrige uniquement l'orthographe, la grammaire, la typographie française (espaces "
        "insécables avant « : ; ? ! », guillemets « ») et la ponctuation du texte actuel du "
        "champ « {label} ». Ne change ni le fond ni la structure."
    ),
    "raccourcir": (
        "Raccourcis le texte actuel du champ « {label} » d'environ un tiers sans perdre "
        "d'information essentielle."
    ),
}


class IAIndisponible(RuntimeError):
    pass


def _client():
    if not ANTHROPIC_API_KEY:
        raise IAIndisponible("Aucune clé ANTHROPIC_API_KEY n'est configurée sur le serveur.")
    import anthropic

    return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


def assister(
    modele: Modele,
    champ: str,
    action: str,
    valeurs: dict[str, Any],
    consigne: str,
    parametres: dict[str, Any],
) -> str:
    if action not in ACTIONS:
        raise ValueError("Action inconnue.")
    champs = {c.nom: c for c in modele.champs}
    if champ not in champs:
        raise ValueError("Champ inconnu.")
    label = champs[champ].label
    signataire = signataire_choisi(valeurs, parametres, modele)

    systeme = SYSTEME.format(
        institution=parametres.get("institution_nom", ""),
        sigle=parametres.get("institution_sigle", ""),
        ville=parametres.get("ville", ""),
        signataire_nom=signataire.get("nom", ""),
        signataire_fonction=signataire.get("fonction") or signataire.get("titre", ""),
    )

    infos = "\n".join(
        f"- {c.label} : {valeurs.get(c.nom)}"
        for c in modele.champs
        if c.nom != champ and str(valeurs.get(c.nom, "")).strip()
    ) or "- (aucune)"
    actuel = str(valeurs.get(champ, "")).strip()

    message = [
        f"Type de document : {modele.titre}.",
        f"Consigne propre à ce modèle : {modele.consigne_ia}" if modele.consigne_ia else "",
        f"Informations saisies :\n{infos}",
        f"Texte actuel du champ « {label} » :\n{actuel}" if actuel else "",
        f"Demande de l'utilisateur : {consigne.strip()}" if consigne.strip() else "",
        ACTIONS[action].format(label=label),
    ]
    client = _client()
    reponse = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2000,
        system=systeme,
        messages=[{"role": "user", "content": "\n\n".join(m for m in message if m)}],
    )
    texte = "".join(b.text for b in reponse.content if getattr(b, "type", "") == "text")
    return texte.strip()


CONSIGNE_GABARIT = """Tu conçois des gabarits de lettres pour l'application de l'{institution} ({sigle}).
À partir d'une lettre exemple, produis le gabarit JSON réutilisable correspondant, au format \
« ispm-gabarit/1 » décrit par ce schéma JSON :

{schema}

Règles :
- Réponds UNIQUEMENT par le JSON du gabarit, sans texte autour ni bloc de code.
- Repère tout ce qui change d'une lettre à l'autre (nom, prénoms, civilité, dates, niveau, \
montants, références, organisme…) et fais-en des champs ; garde le reste comme texte fixe.
- Les variables s'écrivent {{{{ nom_du_champ }}}} ; filtres disponibles : \
{{{{ date | date_fr }}}} (date en toutes lettres), {{{{ nom | nom }}}} (majuscules), \
{{{{ fonction | de }}}} (« de » ou « d' »), {{{{ heure | heure_fr }}}}.
- Les dates sont des champs de type "date" (format AAAA-MM-JJ) affichés avec date_fr.
- Accords selon la civilité saisie : {{{{ g.e }}}} (inscrit{{{{ g.e }}}}), {{{{ g.né }}}}, \
{{{{ g.il }}}}, {{{{ g.étudiant }}}} ; pour le signataire : {{{{ gs.e }}}} (soussigné{{{{ gs.e }}}}).
- Le signataire est automatique : {{{{ signataire.nom }}}}, {{{{ signataire.fonction }}}}. \
N'en fais pas un champ. N'écris ni en-tête, ni référence, ni lieu et date, ni bloc de \
signature : la mise en page les ajoute.
- Le corps est une liste de paragraphes ; utilise {{"si": "champ", "alors": …}} pour une \
phrase facultative, {{"liste": "champ"}} pour une énumération saisie ligne à ligne. Pour \
une partie facultative au milieu d'une phrase, {{% if champ %}}…{{% endif %}} est permis.
- Remplis "exemple" avec les valeurs de la lettre fournie, pour l'aperçu.
- categorie : admin, rh ou etudiant ; service : DIR, RH ou SCOL selon le cas ; \
signataire_defaut : "recteur" ou "dpaq".
- Libellés de champs et textes en français soutenu, typographie française.

Voici un gabarit existant à prendre pour modèle de style :

{exemple}"""


def generer_gabarit(lettre: str, consigne: str, exemple: str, parametres: dict[str, Any]) -> str:
    from .config import MODELES_DIR

    schema = (MODELES_DIR / "_schema.json").read_text(encoding="utf-8")
    systeme = CONSIGNE_GABARIT.format(
        institution=parametres.get("institution_nom", ""),
        sigle=parametres.get("institution_sigle", ""),
        schema=schema,
        exemple=exemple,
    )
    message = f"Lettre exemple :\n\n{lettre}"
    if consigne.strip():
        message += f"\n\nPrécisions : {consigne.strip()}"
    reponse = _client().messages.create(
        model=CLAUDE_MODEL,
        max_tokens=8000,
        system=systeme,
        messages=[{"role": "user", "content": message}],
    )
    texte = "".join(b.text for b in reponse.content if getattr(b, "type", "") == "text").strip()
    if texte.startswith("```"):
        texte = texte.split("\n", 1)[1] if "\n" in texte else texte
        texte = texte.rsplit("```", 1)[0]
    return texte.strip()
