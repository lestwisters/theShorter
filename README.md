# theShorter

Générateur local de clips courts verticaux (TikTok / Reels / Shorts) à partir de vidéos longues, dans l'esprit d'OpusClip.
Logiciel de bureau 100 % local : le moteur (Python) tourne sur votre machine et s'affiche dans sa propre fenêtre. Aucun site web, aucun envoi de vidéo. Seuls la sélection IA, si elle est activée, et la publication sociale passent par internet.

## Démarrage

```powershell
.\run.ps1                # fenêtre du logiciel
.\creer_raccourci.ps1    # (une fois) raccourci « theShorter » sur le Bureau, sans console
.\run.ps1 -Browser       # variante : interface dans le navigateur
```

Le premier lancement crée l'environnement Python et installe les dépendances.
Dans la fenêtre du logiciel, « Parcourir » ouvre le sélecteur de fichiers Windows. La vidéo est lue sur place, sans copie.

Les projets sont traités **un à la fois**, dans l'ordre. Les suivants affichent « En file d'attente » avec le projet en cours, et peuvent être annulés.
Si le logiciel est fermé pendant un traitement, celui-ci reprend au lancement suivant : la transcription et les clips déjà rendus sont conservés.
Au premier projet, le modèle Whisper choisi est téléchargé (environ 145 Mo pour `base`, 480 Mo pour `small`).

### Activer la sélection par IA (Claude)

```powershell
ant auth login   # ou définir ANTHROPIC_API_KEY dans .env
```

Sans identifiant, une **sélection heuristique** locale prend le relais. Elle s'appuie sur le débit de parole, les mots d'accroche, les questions, les chiffres et les phrases complètes. Elle est moins pertinente que l'IA.

### Meilleur suivi de visage (recommandé)

Par défaut, la détection utilise la cascade de Haar d'OpenCV : visages de face uniquement, détection assez basique.
Pour un suivi nettement plus fiable (profils, plusieurs personnes), téléchargez `face_detection_yunet_2023mar.onnx` depuis le dépôt officiel `opencv/opencv_zoo` et placez-le dans `models/`. Il sera détecté automatiquement.

## Fonctionnalités

| Fonction | Implémentation |
|---|---|
| **Transcription** | faster-whisper, horodatage au mot, multilingue, détection de langue |
| **Sélection intelligente** | Claude analyse la transcription et renvoie, pour chaque clip : début et fin, score /100 détaillé (accroche, rythme, valeur, tendance), justification, titre, texte d'accroche, mots-clés, emojis, description et hashtags. Les bornes sont recalées sur les mots. Une consigne libre permet d'orienter la recherche (« uniquement les moments drôles »…). |
| **Accroche (hook)** | Si la meilleure phrase se trouve au milieu du passage, elle est jouée en **teaser** au début du clip. Un bandeau d'accroche s'affiche pendant les 3 premières secondes. |
| **AI Reframe 16:9 → 9:16** | Détection et suivi des visages. Le locuteur actif est repéré au mouvement de la bouche. Lissage, puis coupe franche au changement d'intervenant. Si tout le monde tient dans le cadre, il est cadré en groupe. Décision plan par plan. Sans visage : sujet repéré par contraste avec le décor et mouvement (activité à l'écran pour les captures). Selon l'étendue de l'action : recadrage 9:16 qui suit le sujet, cadre élargi 3:4, 1:1 ou 4:3 affiché en grand sur fond flou, ou plan entier (réservé aux interfaces étalées, repérées à leurs lignes droites). |
| **Sous-titres dynamiques** | 6 animations : karaoké, mot à mot, bloc glissant, néon, rebond, minimal. Le mot prononcé grossit et pousse ses voisins. Mots-clés colorés et agrandis. Emojis en rapport avec le texte (choisis par Claude, ou par un dictionnaire français/anglais intégré) : ils surgissent au moment du mot, puis oscillent. Polices sélectionnées (Poppins, Montserrat, Gotham, Anton, Bebas Neue, Komika, Segoe UI Black, Bahnschrift…), selon celles installées ; déposez vos propres `.ttf`/`.otf` dans `fonts/`. Palettes de couleurs prêtes et aperçu animé rendu par le vrai moteur. Traduction des sous-titres par Claude. Export `.srt` pour chaque clip. |
| **Édition** | Modifier début et fin, titre, accroche, mots-clés, cadrage et style, puis relancer le rendu du clip. |
| **Planification** | Programmation multi-plateformes depuis l'interface, avec une file persistante (SQLite). |

### Publication sociale : état des connecteurs

- **YouTube Shorts** : envoi réel via l'API YouTube Data v3. Placez un client OAuth Google de type « Application de bureau » dans `data/credentials/youtube_client_secret.json`, puis cliquez sur **Connecter** (onglet Planification).
- **Facebook (Page)** : envoi réel via la Graph API. Renseignez `FB_PAGE_ID` et `FB_PAGE_TOKEN` dans `.env`.
- **TikTok, Instagram, LinkedIn, X** : leurs API de publication exigent que chaque plateforme valide votre application développeur. En attendant, à l'heure prévue, le clip et sa légende sont déposés dans `data/outbox/<plateforme>/`, prêts à publier à la main. Chaque connecteur est une petite classe dans `app/social.py` (`configured()` + `publish()`).

## Architecture

```
app/
  main.py        API FastAPI + service de l'interface
  jobs.py        file de traitement : transcription → sélection → recadrage → rendu
  transcribe.py  faster-whisper (audio décodé via ffmpeg)
  selector.py    sélection par Claude (sortie JSON structurée) + heuristique de secours, traduction
  reframe.py     détection et suivi de visages, locuteur actif, trajectoire de recadrage
  captions.py    sous-titres animés (sprites Pillow + incrustation numpy), polices, bandeau d'accroche, SRT
  emojis.py      dictionnaire mot → emoji (français + anglais)
  preview.py     aperçu animé du style pour la charte graphique
  render.py      composition image par image et encodage H.264 + audio
  social.py      connecteurs de publication et planificateur
web/             interface (HTML/CSS/JS sans framework)
data/            projets, clips, transcriptions, base de planification (créé automatiquement)
```

## Configuration (`.env`)

Voir `.env.example` : modèle Claude, taille du modèle Whisper et identifiants Facebook.
Un GPU NVIDIA avec CUDA est utilisé automatiquement par Whisper s'il est disponible.
