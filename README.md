# LoveMusic DJ Studio

Application desktop Python pour télécharger, écouter, analyser, découper et enregistrer de l'audio.

## Fonctionnalités

- Téléchargement via YouTube avec sélection MP3, WAV, MP4 ou WEBM.
- Visualisation de waveform, BPM estimé, zoom et sélection temporelle.
- Lecture normale ou en boucle, avec vitesse réglable de 0.25x à 4x.
- Découpe, conversion MP3, volume, vitesse de fichier et normalisation FFmpeg.
- Fusion de plusieurs pistes.
- Mixer multichannel, pads synthétiseur et enregistrement microphone.
- Sons de base disponibles automatiquement : kick, snare, hats, clap, basses, lead et riser.
- Séquenceur 16 pas avec neuf sons intégrés, tempo réglable et jusqu'à 32 mesures.
- Import et enregistrement de sons courts, avec volume et hauteur réglables par piste.
- Fenêtre adaptée à la résolution écran au lancement.

## Créer un morceau

1. Ouvre l'onglet **Séquenceur** au centre de la fenêtre.
2. Choisis une mesure et place les sons en cliquant sur les cases, ou avec les touches AZERTY :
   `A` kick, `Z` snare, `E` hat fermé, `R` hat ouvert, `T` clap,
   `Q` basse C1, `S` basse C2, `D` lead C4, `F` riser.
3. Les touches ajoutent un son au pas sélectionné puis avancent le curseur. Les flèches gauche/droite déplacent le curseur.
4. Dans **Modifier le son de la piste**, importe un fichier audio ou enregistre jusqu'à 5 secondes pour la piste sélectionnée. Volume et hauteur/vitesse s'appliquent à toutes les occurrences de cette piste; **Réinitialiser** restaure le son d'origine.
5. Règle le tempo (120 BPM par défaut) et clique sur **Créer et écouter le WAV**.

Les échantillons personnalisés et les réglages sont conservés dans `downloads/`. Les sons sont limités à 5 secondes et traités hors du flux audio; le morceau est enregistré en WAV dans `downloads/edited/`, chargé dans le Deck et lu immédiatement.

## Installation

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

FFmpeg doit être disponible dans `PATH` ou via la variable `FFMPEG_PATH`.

## Version web du séquenceur

La version web autonome est dans `web/`. Elle reprend le séquenceur, les neuf sons générés localement, l'import/enregistrement d'échantillons courts, les réglages par piste et l'export WAV. Elle n'utilise ni serveur audio, ni API payante, ni ressource audio distante. Les patterns sont conservés dans le navigateur et les échantillons personnalisés dans son stockage local.

Depuis la racine du projet, lance un petit serveur statique :

```powershell
python -m http.server 8000 --directory web
```

Ouvre ensuite `http://localhost:8000`. L'accès au microphone nécessite `localhost` ou un hébergement HTTPS. Seul le dossier `web/` est nécessaire pour héberger cette version sur un service statique.

Clique sur **Lire la boucle** pour écouter les mesures en continu : les modifications de grille, de tempo et de son s'appliquent aux prochaines notes, avec un court délai de planification. Le contour orange indique le pas joué dans la mesure affichée; l'indicateur de lecture précise la mesure courante. **Pause** reprend au pas suivant et **Recommencer** revient au curseur de la grille. La lecture se met en pause si la page est masquée. **Créer et écouter** arrête la boucle et génère le WAV séparément. La lecture en boucle utilise une protection contre les pics audio et peut donc sonner légèrement différemment du WAV normalisé.

## Lancement

```powershell
.venv\Scripts\python.exe lovemusic.py
```
