# Capture vidéo : tampon de replay GNOME avec clips Fortnite automatiques

[English](README.md) · [Notes de mise à jour](CHANGELOG.md)

Une extension GNOME Shell qui enregistre l'écran, garde un tampon de replay en mémoire vive et découpe toute seule tes clips Fortnite sous Linux.

## Ce qu'elle fait

- **Enregistrement normal** d'un écran ou d'une fenêtre, depuis les réglages rapides.
- **Tampon de replay** en mémoire vive, jusqu'à 6 heures : F9 pour le sauvegarder.
- **Clips Fortnite automatiques** : le tampon démarre avec le jeu et s'arrête après lui. Chaque kill, knock, mort et top 1 donne un clip, de 30 s avant à 15 s après. Les actions proches vont dans le même clip.
- **Dossiers rangés** : `Vidéos/Fortnite/<jour>/Partie N - <heure> - <skin> - Top N/`.
- **Clips de bots à part** : un clip dont toutes les victimes sont des bots va dans un sous-dossier `Bots`.
- Deux pistes audio : système et micro.

## Prérequis

Faite pour une configuration précise. Elle peut demander des changements sur la tienne.

- GNOME Shell 51 sous Wayland, avec systemd
- Une carte graphique AMD qui encode l'AV1 par VAAPI, sur `/dev/dri/renderD128`
- `ffmpeg`, `python-cryptography`, `libnotify`, `xdg-user-dirs`
- `gpu-screen-recorder` (testé en 6.2.3), pour l'enregistrement et le tampon manuel
- `obs-studio` et `gamescope`, pour les clips Fortnite
- Fortnite lancé par Heroic dans gamescope, avec son préfixe dans `~/Games/Heroic/Prefixes/Fortnite`. Pour un autre emplacement, change `SAVED` dans `fortnite.py`.
- L'enregistrement des replays activé dans les réglages de Fortnite
- Facultatif : le SDK .NET 11, pour savoir exactement qui est un bot. Sans lui, les bots sont devinés d'après les identifiants vus dans plusieurs parties.

## Installation

```
git clone https://github.com/alphaziod/gnome-capture-video-fortnite
cd gnome-capture-video-fortnite
./install.sh
```

Ferme ta session et reconnecte-toi, puis lance `gnome-extensions enable capture-video@saya`.

Au premier lancement de Fortnite, GNOME demande quoi partager : prends l'onglet **Fenêtre**, puis **gamescope**.

Le profil Fortnite fixe la résolution maximale du tampon. Au démarrage, l’extension tient compte de l’écran du jeu, de son échelle et de la taille de la fenêtre. Une fenêtre ou un écran de 1920 × 1080 ou moins limite le profil à 1080p sans modifier le réglage enregistré. Si l’écran est inconnu, le profil choisi reste utilisé.

OBS ajuste la fenêtre entière directement à la résolution de sortie, sans recadrage. Pendant un changement d’écran, la résolution du fichier reste stable pour conserver le tampon. Le profil est recalculé au prochain démarrage du tampon.

## Vie privée et anti-triche

- Elle lit seulement des fichiers que Fortnite écrit lui-même : son journal et ses replays. Elle ne lit ni ne modifie jamais la mémoire ou les fichiers du jeu. Ce projet n'est pas lié à Epic Games, et personne là-bas ne l'a approuvé.
- Les vidéos restent sur ton ordinateur.
- Une seule requête réseau : l'identifiant de ton skin part vers [fortnite-api.com](https://fortnite-api.com) pour obtenir son nom, gardé ensuite en cache.

## Limites connues

- Si gamescope plante en pleine partie, le replay peut être illisible : les clips de cette partie sont gardés mais pas triés.
- GNOME peut redemander quelle fenêtre partager après une relance du jeu.
- À la fermeture du tampon, l’extension attend 10 secondes qu’OBS quitte avant d’arrêter elle-même son affichage privé si nécessaire.
- Une mise à jour de Fortnite peut changer le format du journal ou des replays et casser la détection.

## Crédits

- [gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder/about/), [OBS Studio](https://obsproject.com) et [gamescope](https://github.com/ValveSoftware/gamescope)
- [FortniteReplayDecompressor](https://github.com/Shiqan/FortniteReplayDecompressor) (MIT), téléchargé depuis NuGet à l'installation

Outils d'IA utilisés pour ce travail : Claude et Codex.

Licence : [GPL-3.0](LICENSE)
