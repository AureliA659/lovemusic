# LoveMusic DJ Studio

LoveMusic est un studio audio local disponible en deux versions :

- une **application desktop Python** pour télécharger, écouter, analyser, éditer et mixer de l'audio ;
- un **séquenceur web autonome** pour composer rapidement des boucles et les exporter en WAV.

## Fonctionnalités

### Application desktop

- Téléchargement depuis YouTube au format MP3, WAV, MP4 ou WEBM.
- Affichage de la forme d'onde, estimation du BPM, zoom et sélection temporelle.
- Lecture normale ou en boucle, avec vitesse réglable de 0,25× à 4×.
- Découpe et conversion MP3, réglage du volume et de la vitesse, normalisation audio avec FFmpeg.
- Fusion de plusieurs fichiers audio.
- Mixer à 8 voies, pads de synthétiseur et enregistrement du microphone.
- Mode DJ à deux decks indépendants avec crossfader à puissance constante.
- Pitch, vitesse, BPM sync, quantification, cue principal et quatre hot cues par deck.
- EQ trois bandes, gain, filtres et écho de beat sur chaque deck.
- Bibliothèque DJ locale avec BPM, tonalité, formes d'onde, recherche, favoris, playlists et historique.
- Enregistrement du mix master en WAV stéréo.
- Sélection de la sortie audio, raccourcis de performance et mapping MIDI persistant.
- Séquenceur 16 pas, de 1 à 32 mesures, avec tempo réglable de 40 à 240 BPM.
- Neuf sons intégrés : kick, snare, hi-hats, clap, basses, lead et riser.
- Jusqu'à 8 patterns réutilisables, avec duplication, renommage et suppression.
- Timeline permettant d'ordonner et de répéter les patterns pour construire un morceau complet.
- Import ou enregistrement de sons personnalisés de 5 secondes maximum.
- Réglage du volume et de la hauteur de chaque piste.
- Sauvegarde automatique du pattern, des échantillons et des réglages du séquenceur.
- Interface adaptée à la résolution de l'écran au démarrage.

### Séquenceur web

- Fonctionne entièrement dans le navigateur, sans serveur applicatif ni API externe.
- Téléchargement de médias depuis un lien compatible grâce au serveur Python local.
- Bibliothèque des musiques téléchargées, écoute et chargement direct sur une piste.
- Lecture en boucle du pattern avec modification de la grille, du tempo et des sons pendant la lecture.
- Patterns réutilisables et timeline exportable pour composer un morceau complet.
- Import audio et enregistrement du microphone.
- Export WAV normalisé et disponible au téléchargement.
- Conservation du pattern et des échantillons dans le stockage du navigateur.
- Hébergement possible sur n'importe quel service de fichiers statiques.

## Prérequis

Pour l'application desktop :

- Python 3.12 recommandé ;
- `tkinter`, généralement fourni avec Python ;
- une entrée audio et une sortie audio compatibles avec `sounddevice` ;
- FFmpeg et FFprobe pour les téléchargements convertis et les traitements audio.

Le séquenceur web nécessite uniquement un navigateur récent. L'enregistrement du microphone doit être utilisé depuis `localhost` ou une page HTTPS.

## Installation de l'application desktop

Depuis la racine du projet, crée et active un environnement virtuel :

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-desktop.txt
```

Vérifie ensuite que FFmpeg est accessible :

```powershell
ffmpeg -version
ffprobe -version
```

Si les exécutables ne sont pas dans le `PATH`, place FFmpeg dans l'un des emplacements reconnus par le projet (`ffmpeg\bin`, `C:\ffmpeg\bin`, etc.) ou définis la variable d'environnement :

```powershell
$env:FFMPEG_PATH = "C:\chemin\vers\ffmpeg\bin"
```

## Lancer l'application desktop

```powershell
.\.venv\Scripts\python.exe lovemusic.py
```

Les fichiers téléchargés sont enregistrés dans `downloads\`. Les découpes, conversions, fusions et enregistrements générés sont placés dans `downloads\edited\`.

## Créer un morceau avec le séquenceur desktop

1. Ouvre l'onglet **Séquenceur**.
2. Crée ou duplique un pattern, puis choisis une mesure et place les sons sur les 16 pas.
3. Utilise les touches du clavier pour composer plus rapidement. Le séquenceur détecte automatiquement AZERTY ou QWERTY ; en AZERTY :
   - `A` kick, `Z` snare, `E` hat fermé, `R` hat ouvert, `T` clap ;
   - `Q` basse C1, `S` basse C2, `D` lead C4, `F` riser.
   En QWERTY, les deux rangées deviennent `Q W E R T` et `A S D F`.
4. Chaque touche ajoute le son au pas sélectionné puis avance le curseur. Les flèches gauche et droite déplacent le curseur.
5. Dans **Modifier le son de la piste**, importe ou enregistre un échantillon, puis ajuste son volume et sa hauteur.
6. Ajoute le pattern dans la **Timeline du morceau** autant de fois que nécessaire, puis ordonne les blocs.
7. Utilise **Créer le morceau complet** pour assembler, enregistrer et écouter toute la timeline.

Les réglages personnalisés sont appliqués lors du rendu audio. Le morceau généré est conservé dans `downloads\edited\`, chargé dans le Deck puis lu immédiatement.

## Utiliser le mode DJ

1. Ouvre l'onglet **DJ**.
2. Importe un fichier ou un dossier dans la bibliothèque. Le BPM, la tonalité et la forme d'onde sont mis en cache.
3. Charge les morceaux sur **Deck A** et **Deck B**, règle le pitch ou synchronise B sur A avec **SYNC B → A**.
4. Utilise le crossfader, les égaliseurs, les filtres, l'écho, le flanger, le jog et les hot cues pendant le mix.
5. Sélectionne une seconde sortie dans **Casque** pour pré-écouter A, B ou les deux indépendamment du master.
6. Clique sur **Enregistrer le set** pour capturer le master stéréo dans `downloads\edited\`.
7. Connecte un contrôleur MIDI, choisis une action puis clique sur **Apprendre** pour mapper un potentiomètre, un fader ou un bouton.

Raccourcis clavier du mode DJ :

- `Espace` : lecture/pause du deck A ;
- `Entrée` : lecture/pause du deck B ;
- `Q W E R` : hot cues du deck A ;
- `A S D F` : hot cues du deck B ;
- flèches gauche/droite : déplacement du crossfader.

Le clic droit sur un hot cue l'efface. Les playlists, favoris, analyses, mappings MIDI et positions des decks sont sauvegardés localement.

## Lancer le séquenceur web

Le séquenceur web est dans le dossier `web\`. Lance le serveur local LoveMusic depuis la racine du projet :

```powershell
.\.venv\Scripts\python.exe web_server.py
```

Puis ouvre [http://localhost:8000](http://localhost:8000).

Le téléchargement fonctionne avec ce serveur local et `yt-dlp`. Sans serveur
de conversion, le formulaire reste visible mais inactif ; la bibliothèque privée
du navigateur continue de fonctionner.

## Déployer le convertisseur public dans un conteneur

Le frontend, le serveur de conversion, `yt-dlp` et FFmpeg sont réunis dans l'image
`Dockerfile`. Construis-la puis publie-la sur un hébergeur compatible Docker :

```powershell
docker build -t lovemusic-web .
docker run --rm -p 8000:8000 lovemusic-web
```

Monte un volume sur `/app/downloads` pour conserver la bibliothèque entre les
redéploiements. L'hébergeur doit fournir une variable `PORT`; l'image utilise
`8000` par défaut. La configuration est volontairement limitée aux liens YouTube,
à 20 téléchargements par heure et IP, et aux médias de 20 minutes maximum.

Ces limites se règlent avec `MAX_DOWNLOADS_PER_HOUR`, `MAX_MEDIA_SECONDS` et
`MAX_CONCURRENT_DOWNLOADS`. Le conteneur sert le frontend et l'API sur la même
origine : le nom de domaine Cloudflare peut donc être relié directement au service.
Si le trafic passe obligatoirement par le proxy Cloudflare, définis
`TRUST_CLOUDFLARE_PROXY=1` pour que la limite par IP utilise `CF-Connecting-IP`.
Prévois un stockage persistant et un contrôle anti-abus ou Turnstile avant une
ouverture à grande échelle.

## Publier gratuitement sur Cloudflare Pages

Le dépôt est préparé pour Cloudflare Pages :

1. connecte-toi à Cloudflare et ouvre **Workers & Pages** ;
2. clique sur **Create application → Pages → Import an existing Git repository** ;
3. sélectionne le dépôt GitHub contenant LoveMusic ;
4. indique `npm run build` comme commande de build ;
5. définis `web` comme dossier de sortie ;
6. laisse la commande de déploiement vide : Cloudflare Pages publie lui-même le dossier `web` ;
7. lance le premier déploiement.

Cloudflare fournit gratuitement une adresse `https://<nom>.pages.dev` avec HTTPS. Tu peux aussi lancer manuellement depuis la racine :

```powershell
npx wrangler pages deploy web --project-name lovemusic
```

Wrangler demande une connexion Cloudflare lors de la première utilisation, mais les visiteurs n'ont aucun compte à créer.

Sur Cloudflare, chaque visiteur clique sur **Importer des musiques**. Les fichiers restent dans IndexedDB sur son appareil, ne sont pas envoyés à Cloudflare et restent invisibles des autres utilisateurs. Ils doivent être réimportés si l'utilisateur vide les données du site ou change d'appareil.

### Utilisation

- **Lire la boucle** lance une lecture continue ; les modifications sont appliquées aux prochaines notes.
- **Pause** conserve la position et **Recommencer** revient au début.
- Le contour orange indique le pas actuellement joué.
- Les changements de volume, de hauteur ou d'échantillon peuvent légèrement différer du rendu WAV à cause de la protection contre les pics utilisée pendant la lecture en direct.
- Crée, duplique et renomme des patterns dans la zone **Arrangement**, puis assemble-les dans la timeline.
- **Créer le pattern** exporte le pattern actif ; **Créer le morceau** assemble tous les blocs de la timeline.
- La vue **Morceau complet** affiche la waveform construite depuis tous les blocs, avec les mesures, le curseur et une mini-carte.
- Clique dans la timeline pour déplacer le curseur ; double-clique pour ouvrir directement la mesure et le pas concernés.
- Glisse sur la waveform pour sélectionner une région, active **Boucle sélection**, puis lis cette région en répétition.
- Utilise le zoom de 100 % à 2000 %, Ctrl+molette ou la mini-carte pour travailler précisément sur un passage.
- L'onglet **Télécharger & bibliothèque** permet d'analyser un lien, de le télécharger en MP3 ou WAV, puis de choisir, modifier et charger un extrait sur n'importe quelle piste.
- Pour récupérer un son de la bibliothèque, clique sur **Choisir et modifier**, choisis le début et la durée (5 s maximum), ajuste le volume et la hauteur, pré-écoute puis clique sur **Utiliser cet extrait**.
- Ces actions arrêtent la boucle, normalisent le mix et rendent le WAV disponible au téléchargement.
- La lecture s'interrompt automatiquement lorsque l'onglet est masqué.

## Tests

Les tests du séquenceur web utilisent le test runner intégré à Node.js :

```powershell
node --test web\app.test.js
```

## Structure du projet

- `lovemusic.py` : point d'entrée desktop ;
- `lovemusic_gui.py` : interface graphique, lecteur, séquenceur et contrôles ;
- `lovemusic_core.py` : téléchargement et traitement avec FFmpeg ;
- `mixer.py`, `synth.py`, `recorder.py` : mixage, synthèse et capture audio ;
- `dj_engine.py` : moteur deux decks, traitement temps réel, crossfader et recording master ;
- `dj_ui.py` : interface de performance DJ, bibliothèque et contrôles MIDI ;
- `dj_library.py` : analyse, cache SQLite, favoris, playlists et historique ;
- `midi_manager.py` : découverte des contrôleurs, apprentissage et mappings persistants ;
- `sequencer.py`, `built_in_sounds.py` : moteur du séquenceur, patterns, arrangement et sons intégrés ;
- `web\` : version web statique et ses tests.

## Notes

- Les sons et les paramètres du séquenceur desktop sont conservés localement dans `downloads\`.
- Les données du séquenceur web restent dans le stockage local du navigateur.
- La bibliothèque DJ, les analyses et les mappings MIDI sont conservés localement dans `downloads`.
- Aucun audio n'est envoyé vers un serveur par la version web.
- Le téléchargement depuis YouTube dépend de la disponibilité du média, du service source et de `yt-dlp`.
