# ISPM Lettres

Application web de génération des courriers et attestations de l'**Institut Supérieur Polytechnique de Madagascar** (www.ispm-edu.com), à héberger sur un VPS derrière Traefik.

- **9 types de lettres prêts à l'emploi** : lettre officielle, convocation, note de service, attestation de travail, attestation d'enseignement (volume horaire), attestation d'inscription, attestation de réussite, lettre de recommandation, lettre de présentation pour stage.
- **Aperçu en direct** de la lettre sur une feuille A4 pendant la saisie.
- **Assistant IA (Claude)** sur les champs de texte libre : rédiger, reformuler, corriger, raccourcir. Il n'invente aucun fait et laisse `[À COMPLÉTER : …]` quand une information manque.
- **Gabarits JSON** : chaque type de lettre est un fichier JSON à remplir ; l'éditeur intégré le vérifie et l'affiche en aperçu, et l'IA peut le construire à partir d'une lettre existante.
- **Export PDF** (WeasyPrint) et **Word .docx** (python-docx), avec la même mise en page : en-tête avec logo, référence, lieu et date, bloc de signature, pied de page.
- **Registre numéroté** : chaque lettre enregistrée reçoit une référence `N° 001/2026/ISPM/RH`. La numérotation repart à 1 chaque année et pour chaque service (DIR, RH, SCOL). Recherche, duplication, modification.
- **Brouillons** PDF/Word sans numéro ni enregistrement.
- **Génération en lot depuis Excel ou CSV** : une ligne = une lettre, vérification ligne par ligne avant lancement, archive ZIP (PDF unique pour l'impression, PDF et Word par lettre, rapport).
- **Retouche manuelle** du texte final quand un cas sort du modèle.
- Typographie française automatique (apostrophes courbes, espaces insécables avant `: ; ? !`), dates en toutes lettres (« 1er octobre 2026 »), accords selon la civilité (inscrit/inscrite, né/née).
- **Connexion par le portail des outils** (Authentik, `tools.raboanary.me`) avec des **droits par groupe** : catégories de lettres accessibles, lots, modèles, suppression, paramètres. Chaque lettre garde le nom de son auteur. Un mode local à compte unique reste disponible.

## Déploiement sur le VPS (Docker + Traefik)

Prérequis : le Traefik du VPS (mode *host*, entrypoint `websecure`, certresolver `letsencrypt`) et le **portail Authentik** déployé (dossier `tools-portail`).

```bash
# 1. Copier le projet sur le VPS (scp, rsync ou git clone), puis :
cd ~/ispm-lettres
mkdir -p data
cp .env.example .env

# 2. DNS : enregistrement A « lettres » → IP du VPS (DOMAINE=lettres.raboanary.me dans .env)

# 3. (facultatif) Clé API Anthropic pour l'assistant IA → ANTHROPIC_API_KEY dans .env

# 4. Construire et lancer
docker compose build
docker compose up -d
docker compose logs -f lettres
```

Ouvrir ensuite `https://lettres.raboanary.me` : Traefik renvoie vers la page de connexion du portail, puis revient sur Lettres. Dans **Paramètres** : téléverser le logo ISPM (PNG), compléter l'adresse, le téléphone et l'e-mail, vérifier les signataires et les **droits par groupe**.

Aucun port n'est publié : l'application n'est joignable que par Traefik, qui ne la sert qu'aux utilisateurs autorisés par Authentik. En mode `authentik`, une requête qui n'a pas reçu l'en-tête d'identité du portail est refusée.

`UID`/`GID` dans `.env` doivent correspondre à l'utilisateur propriétaire du dossier (`id -u andry`), sinon la base ne pourra pas être écrite dans `./data`.

### Déploiement sans SSH (image GitHub)

À chaque envoi sur la branche `main`, l'action GitHub `.github/workflows/image.yml` construit l'image et la publie sur `ghcr.io/andryrab/ispm-lettres`. Le fichier `deploy/docker-compose.vps.yml` la déploie sans rien construire sur le serveur : on peut le coller dans le Docker Manager de hPanel ou le faire déployer par le connecteur Hostinger. L'image doit être **publique** (GitHub → Packages → ispm-lettres → Package settings → Change visibility) : elle ne contient que le code, pas les données ni les secrets. Pour mettre à jour : envoyer sur `main`, attendre la fin de l'action, puis redéployer le projet (qui retélécharge `latest`).

Avec ce mode, les données et les gabarits sont dans des volumes Docker (`data`, `modeles`) ; les gabarits sont copiés depuis l'image au premier démarrage, puis gérés depuis la page Modèles.

### Droits par groupe

| Groupe (Authentik) | Par défaut dans Lettres |
|---|---|
| authentik Admins, Administrateurs | tout |
| Direction pédagogique | toutes les catégories, lots, modèles, suppression |
| Scolarité | lettres étudiants, lots |
| RH - Enseignants | lettres RH, lots |

Un membre de plusieurs groupes cumule leurs droits. Le registre ne montre à chacun que les lettres des catégories auxquelles il a accès. Le tableau se modifie dans **Paramètres** ; un garde-fou empêche de retirer ses propres droits d'administration.

### Mode local (sans portail)

`AUTH_MODE=local` dans `.env`, supprimer la ligne `middlewares` du `docker-compose.yml`, puis renseigner `SECRET_KEY` (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`) et `APP_PASSWORD_HASH` (`docker compose run --rm lettres python scripts/hacher_mot_de_passe.py`). Un seul compte, avec tous les droits.

### Mise à jour

```bash
docker compose build && docker compose up -d
```

Les gabarits (`./modeles`) et les données (`./data`) sont montés depuis l'hôte : une mise à jour de l'image ne les touche pas.

### Sauvegarde

Tout l'état tient dans `./data` : `lettres.db` (registre, paramètres, lots), `logo.png` et `lots/` (archives ZIP des lots, purgées après 30 jours). Exemple de sauvegarde quotidienne (crontab de l'utilisateur `andry`) :

```cron
30 2 * * * sqlite3 ~/ispm-lettres/data/lettres.db ".backup ~/sauvegardes/lettres-$(date +\%F).db"
```

## Génération en lot (Excel / CSV)

Menu **En lot** :

1. Choisir le type de lettre, puis **Télécharger le modèle Excel**. Il contient une colonne par champ (les obligatoires sont marqués « * » en rouge), des listes déroulantes pour les champs à choix et un onglet « Aide » qui décrit chaque colonne. Un modèle CSV est aussi proposé.
2. Remplir une ligne par lettre et envoyer le fichier (`.xlsx` ou `.csv`, séparateur `;` ou `,`, UTF-8 ou Windows-1252 ; 1 000 lignes au plus). Un tableau existant convient aussi : les colonnes sont reconnues par leur intitulé ou leur nom technique, dans n'importe quel ordre, sans tenir compte des accents ni des majuscules. Les autres colonnes sont ignorées.
3. L'application vérifie chaque ligne et indique les erreurs, par exemple une valeur hors liste, une date illisible ou un champ obligatoire vide. Les lignes en erreur sont écartées ; on peut corriger le fichier et le renvoyer.
4. Choisir la date et le signataire par défaut (des colonnes « Date de la lettre » et « Signataire » permettent de les fixer ligne par ligne), le mode et le contenu de l'archive :
   - **Enregistrer et numéroter** : chaque lettre reçoit sa référence, dans l'ordre des lignes, et entre au registre ; le registre peut être filtré par lot.
   - **Brouillons** : rien n'est enregistré, pour relire avant l'émission définitive.
5. La génération se fait en arrière-plan, avec une barre de progression ; compter environ un quart de seconde par lettre. L'archive ZIP contient `Toutes les lettres.pdf` (impression en une fois), les dossiers `PDF/` et `Word/` selon les options, et `Rapport.csv` (statut de chaque ligne et référence attribuée). Les archives restent téléchargeables 30 jours depuis la page En lot.

Conversions automatiques : dates Excel ou `JJ/MM/AAAA`, heures `9h30`/`09:30`, numéros lus comme nombres par Excel (matricule, CIN) remis en texte, abréviations `M.`, `Mme`, `Mlle`, `L3`, `M1`… Une cellule vide prend la valeur par défaut du modèle (par exemple l'année universitaire en cours). Les champs rédigés par l'IA ne sont pas remplis en lot : saisissez leur texte dans la colonne correspondante.

## Créer un type de lettre : le gabarit JSON

Chaque type de lettre est un **gabarit JSON** (format `ispm-gabarit/1`) rangé dans `modeles/<id>.json`. Il décrit les champs du formulaire et le texte de la lettre. Trois façons d'en créer un, toutes depuis la page **Modèles** de l'application :

1. **Nouveau modèle** : l'éditeur s'ouvre sur le gabarit vierge (`modeles/_vierge.json`). Les boutons *Champ*, *Champ date*, *Champ choix*, *Paragraphe*, *Paragraphe conditionnel* et *Liste* ajoutent les éléments sans risque d'erreur de syntaxe.
2. **Dupliquer** un modèle proche, puis l'adapter.
3. **À partir d'une lettre existante** (si la clé IA est configurée) : collez le texte d'une ancienne lettre, Claude repère les parties variables et produit le gabarit.

Pendant la saisie, l'éditeur vérifie le gabarit (JSON, champs, variables inconnues, filtres) avec des messages en français, et affiche l'aperçu de la lettre avec les valeurs de `exemple`. **Enregistrer** écrit le fichier dans `modeles/` ; le nouveau type apparaît aussitôt sur l'accueil. On peut aussi **Exporter** un gabarit (pour le partager ou le versionner) et **Importer** un fichier JSON.

Chaque lettre enregistrée garde une copie du gabarit utilisé : modifier ou supprimer un modèle ne change pas les lettres déjà émises. Un modèle supprimé est déplacé dans `data/corbeille-modeles/`.

### Le format

```json
{
  "$schema": "./_schema.json",
  "format": "ispm-gabarit/1",
  "id": "attestation-stage",
  "ordre": 75,
  "titre": "Attestation de stage",
  "description": "Atteste qu'un étudiant a effectué son stage.",
  "categorie": "etudiant",
  "genre": "attestation",
  "service": "SCOL",
  "signataire_defaut": "dpaq",
  "titre_document": "Attestation de stage",
  "libelle": "Attestation de stage — {{ nom | nom }}",
  "champs": [
    { "nom": "civilite", "label": "Civilité", "type": "choix",
      "options": ["Monsieur", "Madame"], "requis": true, "largeur": "tiers" },
    { "nom": "nom", "label": "Nom", "requis": true, "largeur": "tiers" },
    { "nom": "organisme", "label": "Organisme d'accueil", "requis": true },
    { "nom": "date_debut", "label": "Du", "type": "date", "largeur": "demi" },
    { "nom": "date_fin", "label": "Au", "type": "date", "largeur": "demi" },
    { "nom": "taches", "label": "Travaux réalisés", "type": "texte_long",
      "aide": "Un travail par ligne." },
    { "nom": "appreciation", "label": "Appréciation", "type": "texte_long", "ia": true }
  ],
  "corps": [
    "Je soussigné{{ gs.e }}, **{{ signataire.nom }}**, {{ signataire.fonction }}, atteste que {{ civilite }} **{{ nom | nom }}** a effectué un stage au sein de **{{ organisme }}** du {{ date_debut | date_fr }} au {{ date_fin | date_fr }}.",
    { "si": "taches", "alors": ["Au cours de ce stage, {{ g.il }} a notamment réalisé :", { "liste": "taches" }] },
    { "si": "appreciation", "alors": "{{ appreciation }}" },
    "En foi de quoi, la présente attestation lui est délivrée pour servir et valoir ce que de droit."
  ],
  "consigne_ia": "Rédige une appréciation de stage sobre, sans rien inventer.",
  "exemple": { "civilite": "Madame", "nom": "Rakoto", "organisme": "TELMA Madagascar" }
}
```

| Clé | Rôle |
|---|---|
| `id` | identifiant unique et nom du fichier (minuscules, chiffres, tirets) |
| `ordre` | position sur l'accueil (petit = en premier) |
| `titre`, `description` | nom et explication affichés à l'accueil |
| `categorie` | `admin`, `rh` ou `etudiant` |
| `genre` | `lettre` (destinataire + objet), `attestation` (grand titre centré), `note` (titre + « À l'attention de ») |
| `service` | code de la référence (`DIR`, `RH`, `SCOL`…) ; chaque service a sa numérotation |
| `signataire_defaut` | identifiant d'un signataire des Paramètres (`recteur`, `dpaq`) |
| `titre_document` | grand titre (attestation, note) |
| `destinataire`, `objet` | pour une lettre ; `destinataire` accepte une liste de lignes |
| `libelle` | libellé dans le registre |
| `champs` | `nom`, `label`, `type` (`texte`, `texte_long`, `date`, `heure`, `nombre`, `choix`), `requis`, `defaut` (`@aujourdhui`, `@annee_universitaire`), `options`, `suggestions`, `aide`, `ia`, `largeur` (`pleine`, `demi`, `tiers`) |
| `corps` | liste de blocs, voir ci-dessous |
| `consigne_ia` | consigne de l'assistant pour les champs `"ia": true` |
| `exemple` | valeurs de l'aperçu dans l'éditeur |

**Blocs du corps**

| Bloc | Effet |
|---|---|
| `"Texte avec {{ champ }}"` | un paragraphe |
| `{"si": "champ", "alors": …, "sinon": …}` | selon que le champ est rempli ou vide ; `alors`/`sinon` contiennent un bloc ou une liste de blocs |
| `{"si": "civilite", "egal": "Madame", "alors": …}` | selon une valeur précise (`different` pour l'inverse) |
| `{"liste": "champ"}` | une puce par ligne saisie dans le champ |
| `{"puces": ["…", "…"]}` | puces fixes |

**Dans les textes**

| Élément | Rôle |
|---|---|
| `{{ champ }}` | valeur saisie |
| `{{ signataire.nom }}`, `.titre`, `.fonction` | signataire choisi |
| `{{ g.e }}`, `g.né`, `g.il`, `g.le`, `g.étudiant` | accords selon la civilité ; `gs.…` pour le signataire |
| `\| date_fr` | `2026-10-01` → « 1er octobre 2026 » |
| `\| nom` | majuscules |
| `\| de` | « de Secrétaire » / « d'Enseignant » |
| `\| heure_fr` | `09:00` → « 9 h » |
| `{% if champ %}…{% endif %}` | partie facultative au milieu d'une phrase |
| `**gras**`, `*italique*`, `\n` | mise en forme, saut de ligne |

Pour éditer les gabarits hors de l'application (VS Code…), le fichier `modeles/_schema.json` (JSON Schema) fournit l'autocomplétion et la vérification. Après une modification directe sur le serveur, cliquez sur **Relire le dossier** dans la page Modèles ; un fichier incorrect est écarté et signalé, les autres restent disponibles.

## Essai en local sans Docker

```bash
pip install -r requirements.txt     # WeasyPrint demande aussi Pango (apt install libpango-1.0-0 libpangoft2-1.0-0)
APP_PASSWORD=essai-local COOKIE_SECURE=false SECRET_KEY=dev uvicorn app.main:app --reload
```

Puis http://127.0.0.1:8000 (identifiant `andry`). `APP_PASSWORD` en clair n'est prévu que pour ce genre d'essai.

## Structure

```
app/
  main.py        routes web et API
  modeles.py     gabarits JSON : validation, chargement, rendu
  rendu.py       HTML / PDF / DOCX
  texte.py       dates, typographie, balisage
  ia.py          assistant Claude
  auth.py        connexion locale (mode à compte unique)
  droits.py      droits par groupe (mode Authentik)
  db.py          SQLite (paramètres, registre, lots)
  lots.py        génération en lot (Excel/CSV, archive ZIP)
  web/           gabarits des pages et de la lettre
  static/        CSS et JavaScript de l'éditeur
modeles/         gabarits JSON (+ _schema.json et _vierge.json)
scripts/         hachage du mot de passe
data/            base SQLite et logo (volume, non versionné)
```
