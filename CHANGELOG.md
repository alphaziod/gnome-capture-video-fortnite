# Capture vidéo

## v2 · 2026-12-20

### Français

Le menu **Capture vidéo** affiche maintenant la résolution du tampon Fortnite en cours.

- **Choix de la résolution.** Au démarrage, l’extension tient compte de l’écran du jeu, de la taille de la fenêtre et de l’échelle GNOME. Un profil 1440p passe à 1080p si l’écran ou la fenêtre ne dépasse pas 1920 × 1080. Un profil 1080p reste en 1080p. Le réglage enregistré reste intact.
- **Changement d’écran.** OBS ajuste la fenêtre entière au format de sortie en une seule étape. Le tampon continue sans recadrage et garde sa résolution jusqu’au prochain démarrage.
- **Arrêt du tampon.** L’extension demande à OBS de quitter avant de fermer son affichage privé Gamescope. Si OBS ne répond pas après 10 secondes, l’extension lance la procédure de secours.

**Mise à jour.** Depuis le dossier du dépôt, lance `git pull --ff-only`, puis `./install.sh`. Déconnecte-toi de GNOME et reconnecte-toi pour charger la nouvelle détection d’écran.

**Vérifications.** Cinq clips AV1 en 1080p60 avec deux pistes audio ont été vérifiés en partie. La sélection du profil et l’arrêt d’OBS ont été testés en simulation. Le déplacement entre deux écrans physiques reste à valider.

### English

The **Capture vidéo** menu now shows the resolution of the active Fortnite replay buffer.

- **Resolution selection.** At startup, the extension checks the game’s monitor, window size and GNOME display scale. A 1440p preset switches to 1080p when the monitor or window is 1920 × 1080 or smaller. A 1080p preset stays at 1080p. Your saved preference is unchanged.
- **Moving between displays.** OBS fits the entire window to the output in one step. The buffer keeps running without cropping and retains its resolution until the next start.
- **Stopping the buffer.** The extension asks OBS to quit before closing its private Gamescope display. If OBS does not respond within 10 seconds, the extension starts its fallback shutdown procedure.

**Update.** In the repository directory, run `git pull --ff-only`, then `./install.sh`. Log out of GNOME and back in to load the new monitor detection code.

**Verification.** Five AV1 clips recorded during gameplay were checked at 1080p60 with two audio tracks. Preset selection and OBS shutdown were tested in simulation. Moving the window between physical monitors still needs a live test.
