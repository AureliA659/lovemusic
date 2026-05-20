import sys


def main():
    try:
        from lovemusic_gui import LoveMusicApp
    except Exception as exc:
        print("Impossible de démarrer l'interface graphique LoveMusic.")
        print(exc)
        print("Installe ou vérifie les dépendances : yt-dlp, librosa, numpy, matplotlib, sounddevice, soundfile.")
        sys.exit(1)

    app = LoveMusicApp()
    app.run()


if __name__ == "__main__":
    main()
