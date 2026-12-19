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
- Séquenceur 16 pas, de 1 à 32 mesures, avec tempo réglable de 40 à 240 BPM.
- Neuf sons intégrés : kick, snare, hi-hats, clap, basses, lead et riser.
- Import ou enregistrement de sons personnalisés de 5 secondes maximum.
- Réglage du volume et de la hauteur de chaque piste.
- Sauvegarde automatique du pattern, des échantillons et des réglages du séquenceur.
- Interface adaptée à la résolution de l'écran au démarrage.

### Séquenceur web

- Fonctionne entièrement dans le navigateur, sans serveur applicatif ni API externe.
- Lecture en boucle avec modification de la grille, du tempo et des sons pendant la lecture.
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
python -m pip install -r requirements.txt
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
2. Choisis une mesure puis place les sons sur les 16 pas.
3. Utilise les touches AZERTY pour composer plus rapidement :
   - `A` kick, `Z` snare, `E` hat fermé, `R` hat ouvert, `T` clap ;
   - `Q` basse C1, `S` basse C2, `D` lead C4, `F` riser.
4. Chaque touche ajoute le son au pas sélectionné puis avance le curseur. Les flèches gauche et droite déplacent le curseur.
5. Dans **Modifier le son de la piste**, importe ou enregistre un échantillon, puis ajuste son volume et sa hauteur.
6. Règle le tempo et clique sur **Créer et écouter le WAV**.

Les réglages personnalisés sont appliqués lors du rendu audio. Le morceau généré est conservé dans `downloads\edited\`, chargé dans le Deck puis lu immédiatement.

## Lancer le séquenceur web

Le séquenceur web est autonome dans le dossier `web\`. Lance un serveur statique depuis la racine du projet :

```powershell
python -m http.server 8000 --directory web
```

Puis ouvre [http://localhost:8000](http://localhost:8000).

Pour déployer cette version, copie uniquement le contenu du dossier `web\` vers un hébergement statique.

### Utilisation

- **Lire la boucle** lance une lecture continue ; les modifications sont appliquées aux prochaines notes.
- **Pause** conserve la position et **Recommencer** revient au début.
- Le contour orange indique le pas actuellement joué.
- Les changements de volume, de hauteur ou d'échantillon peuvent légèrement différer du rendu WAV à cause de la protection contre les pics utilisée pendant la lecture en direct.
- **Créer et écouter** arrête la boucle, normalise le mix et permet de le télécharger en WAV.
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
- `sequencer.py`, `built_in_sounds.py` : moteur du séquenceur et sons intégrés ;
- `web\` : version web statique et ses tests.

## Notes

- Les sons et les paramètres du séquenceur desktop sont conservés localement dans `downloads\`.
- Les données du séquenceur web restent dans le stockage local du navigateur.
- Aucun audio n'est envoyé vers un serveur par la version web.
- Le téléchargement depuis YouTube dépend de la disponibilité du média, du service source et de `yt-dlp`.
