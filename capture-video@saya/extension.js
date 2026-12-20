import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as QuickSettings from 'resource:///org/gnome/shell/ui/quickSettings.js';
import {gameDisplay} from './display.js';

function parseDuration(text) {
    const parts = /^(\d{1,3})(?::([0-5]?\d))?$/.exec(text.trim());
    if (!parts)
        return null;
    const seconds = Number(parts[1]) * 60 + Number(parts[2] ?? 0);
    if (seconds < 1 || seconds > 21600)
        return null;
    return {seconds, label: `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`};
}

const PRESETS = [
    ['1440-medium', '1440p · Moyen (léger)'],
    ['1440-max', '1440p · Max'],
    ['1080-medium', '1080p · Moyen (léger)'],
    ['1080-max', '1080p · Max'],
];
const SELECTED = PopupMenu.Ornament.DOT;
const UNSELECTED = PopupMenu.Ornament.NO_DOT ?? PopupMenu.Ornament.NONE;

// En 1080p, tout l'écran est réduit (choix de Saya, 2026-12-17 : plus d'option de recadrage).
function presetSummary(preset) {
    const size = preset.startsWith('1080') ? '1920 × 1080' : '2560 × 1440';
    return `${size} · 60 i/s · ${preset.endsWith('max') ? 'Max' : 'Moyen'}`;
}

const CaptureMenu = GObject.registerClass(class CaptureMenu extends QuickSettings.QuickMenuToggle {
    constructor(start, save, settings) {
        super({
            title: 'Capture vidéo',
            iconName: 'camera-video-symbolic',
            toggleMode: false,
        });
        this.connect('clicked', () => this.menu.open());
        this._settings = settings;
        this._refreshHeader();
        this.record = this.menu.addAction('Enregistrement normal', () => start('record'));

        const row = new PopupMenu.PopupBaseMenuItem({activate: false, reactive: false, can_focus: false});
        row.add_child(new St.Label({text: 'Durée du tampon (min:s)', y_align: Clutter.ActorAlign.CENTER}));
        this.duration = new St.Entry({
            text: settings.get_string('duration'),
            hint_text: '2:04',
            can_focus: true,
            style_class: 'capture-video-duration',
        });
        this.duration.clutter_text.set_max_length(6);
        this.duration.clutter_text.connect('activate', () => start('buffer'));
        row.add_child(this.duration);
        this.menu.addMenuItem(row);
        this.save = this.menu.addAction('💾 Sauvegarder le tampon (F9)', () => save());
        this.save.visible = false;
        this.buffer = this.menu.addAction('Démarrer le tampon', () => start('buffer'));

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Préréglage'));
        this.presets = PRESETS.map(([value, label]) => this._choice(label, 'preset', value));

        // Profil réservé au tampon lancé tout seul avec Fortnite.
        this.fortnite = new PopupMenu.PopupSubMenuMenuItem('Profil Fortnite');
        this.menu.addMenuItem(this.fortnite);
        const sub = this.fortnite.menu;
        this.fortnitePresets = PRESETS.map(([value, label]) => this._choice(label, 'fortnite-preset', value, sub));
        this._syncChoices();
    }

    _choice(label, key, value, menu = this.menu) {
        const item = new PopupMenu.PopupMenuItem(label);
        item._key = key;
        item._value = value;
        // Choisir un réglage ne ferme pas le menu.
        item.activate = () => {
            if (!item.reactive)
                return;
            this._settings.set_string(key, value);
            this._syncChoices();
        };
        menu.addMenuItem(item);
        return item;
    }

    _refreshHeader() {
        this.menu.setHeader('camera-video-symbolic', 'Capture vidéo', presetSummary(this._settings.get_string('preset')));
    }

    _choiceItems() {
        return [...this.presets, ...this.fortnitePresets];
    }

    _syncChoices() {
        for (const item of this._choiceItems())
            item.setOrnament(this._settings.get_string(item._key) === item._value ? SELECTED : UNSELECTED);
        const fortnite = this._settings.get_string('fortnite-preset');
        this.fortnite.label.text = `Profil Fortnite : ${PRESETS.find(([value]) => value === fortnite)?.[1] ?? fortnite}`;
        this._refreshHeader();
    }

    update(run, status) {
        const buffered = !!run && run.mode !== 'record';
        this.checked = status === 'recording' || status === 'buffer';
        this.subtitle = ({
            selecting: 'Choisis un écran ou une fenêtre',
            starting: 'Démarrage…',
            recording: 'En cours · F9 pour terminer',
            buffer: `Tampon ${run?.label ?? ''}${run?.mode === 'auto' ? ` · Fortnite ${run.preset.split('-')[0]}p` : ''} · F9 pour sauvegarder`,
            stopping: 'Finalisation…',
        })[status] ?? null;
        const finishing = status === 'stopping';
        this.record.label.text = run?.mode === 'record' ? 'Terminer l’enregistrement' : 'Enregistrement normal';
        this.buffer.label.text = buffered ? 'Arrêter le tampon (sans sauvegarder)' : 'Démarrer le tampon';
        this.save.visible = buffered;
        this.save.setSensitive(status === 'buffer');
        this.record.setSensitive(!finishing && (!run || run.mode === 'record'));
        this.buffer.setSensitive(!finishing && (!run || buffered));
        this.duration.reactive = !run;
        for (const item of this._choiceItems())
            item.setSensitive(!run);
    }
});

export default class CaptureVideo extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._indicator = new QuickSettings.SystemIndicator();
        this._icon = this._indicator._addIndicator();
        this._icon.icon_name = 'media-record-symbolic';
        this._icon.visible = false;
        this._menu = new CaptureMenu(mode => this._activate(mode), () => this._save(), this._settings);
        this._indicator.quickSettingsItems.push(this._menu);
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator);
        this._run = null;
        this._hasBinding = false;
        // Fortnite lancé => tampon démarré tout seul (clips auto) ; fermé => arrêté peu après.
        // GNOME signale chaque nouvelle fenêtre : on reconnaît celle de gamescope qui fait tourner Fortnite.
        this._gameRunning = false;
        this._autoTried = false;
        this._autoStop = 0;
        this._gameWindow = null;
        this._gameDelay = 0;
        this._pickerUntil = 0;
        this._restartAuto = false;
        this._windowSignal = global.display.connect('window-created', (display, window) => this._onWindow(window));
        for (const actor of global.get_window_actors())
            this._onWindow(actor.meta_window);
    }

    _isFortnite(window) {
        const pid = window.get_pid();
        if (pid <= 0)
            return false;
        try {
            const [, raw] = GLib.file_get_contents(`/proc/${pid}/cmdline`);
            const command = new TextDecoder().decode(raw);
            return command.includes('gamescope') && command.includes('Fortnite');
        } catch {
            return false;
        }
    }

    _isPicker(window) {
        const pid = window.get_pid();
        if (pid <= 0)
            return false;
        try {
            const [, raw] = GLib.file_get_contents(`/proc/${pid}/comm`);
            return new TextDecoder().decode(raw).startsWith('xdg-desktop-por');
        } catch {
            return false;
        }
    }

    _onWindow(window) {
        // Choix « Partager l'écran » ouvert par notre capture : passé devant le jeu plein écran,
        // sinon il attend caché derrière et le tampon n'enregistre que du noir (18/12 04h31).
        if (Date.now() < this._pickerUntil && this._isPicker(window)) {
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {
                if (window.get_compositor_private()) {
                    window.make_above();
                    Main.activateWindow(window);
                }
                return GLib.SOURCE_REMOVE;
            });
            return;
        }
        if (this._gameWindow || !this._isFortnite(window))
            return;
        this._gameWindow = window;
        window.connect('unmanaged', () => {
            if (this._gameWindow !== window)
                return;
            this._gameWindow = null;
            if (this._gameDelay) {
                GLib.source_remove(this._gameDelay);
                this._gameDelay = 0;
            }
            this._onGame(false);
        });
        // La fenêtre du jeu se met en place pendant les premières secondes : on capture après.
        this._gameDelay = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 30, () => {
            this._gameDelay = 0;
            if (this._gameWindow === window) {
                // Preuve : avec gamescope.desktop, l'appli doit être « gamescope.desktop » (pas « window:N »),
                // sinon le portail ne peut pas restaurer le choix de la fenêtre au lancement suivant.
                const app = Shell.WindowTracker.get_default().get_window_app(window);
                console.log(`capture-video@saya: fenêtre du jeu wm_class=${window.get_wm_class()} appli=${app?.get_id()}`);
                this._onGame(true);
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _onGame(running) {
        if (running) {
            // Jeu relancé pendant que l'ancien tampon tourne encore (ex. gamescope planté puis relancé
            // en moins de 75 s, 18/12 05h42) : ce tampon filme la fenêtre morte = image figée.
            // On l'arrête tout de suite et on en relance un sur la nouvelle fenêtre dès qu'il a fini.
            if (this._run?.mode === 'auto' && this._run.window && this._run.window !== this._gameWindow) {
                if (this._autoStop) {
                    GLib.source_remove(this._autoStop);
                    this._autoStop = 0;
                }
                this._gameRunning = true;
                this._autoTried = true;
                this._restartAuto = true;
                console.log('capture-video@saya: nouvelle fenêtre du jeu, tampon relancé dessus');
                this._command('stop');
                return;
            }
            if (this._autoStop) {
                GLib.source_remove(this._autoStop);
                this._autoStop = 0;
            }
            if (!this._gameRunning) {
                this._gameRunning = true;
                this._autoTried = false;
            }
            // Un seul essai par lancement du jeu : arrêt manuel ou choix d'écran annulé = respecté.
            if (!this._run && !this._autoTried) {
                this._autoTried = true;
                this._activate('auto');
            }
            return;
        }
        if (!this._gameRunning)
            return;
        this._gameRunning = false;
        if (this._run?.mode === 'auto' && !this._autoStop) {
            // Laisse le temps au dernier clip (45 s de fusion + coupe) d'être écrit.
            this._autoStop = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 75, () => {
                this._autoStop = 0;
                if (this._run?.mode === 'auto') {
                    this._command('stop');
                    Main.notify('Capture vidéo', 'Fortnite fermé : tampon arrêté.');
                }
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    _displayInfo(window, preset) {
        try {
            return gameDisplay(global.display, window, preset);
        } catch {
            // The window or monitor may disappear during a layout change.
            return null;
        }
    }

    _activate(mode) {
        if (this._run) {
            if (mode === this._run.mode || (mode === 'buffer' && this._run.mode === 'auto'))
                this._command('stop');
            return;
        }
        const duration = mode === 'record' ? {seconds: 1, label: ''}
            : parseDuration(mode === 'auto' ? this._settings.get_string('duration') : this._menu.duration.text);
        if (!duration) {
            Main.notify('Capture vidéo', 'Entre une durée entre 0:01 et 360:00, par exemple 2:04.');
            return;
        }
        if (mode === 'buffer') {
            this._settings.set_string('duration', duration.label);
            this._menu.duration.text = duration.label;
        }

        const preferred = this._settings.get_string(mode === 'auto' ? 'fortnite-preset' : 'preset');
        const screen = mode === 'auto' ? this._displayInfo(this._gameWindow, preferred) : null;
        const preset = screen?.preset ?? preferred;
        if (mode === 'auto')
            console.log(`capture-video@saya: ${screen?.label ?? 'Écran inconnu'} · profil ${preset}`);
        this._pickerUntil = Date.now() + 120000;
        const directory = GLib.build_filenamev([GLib.get_user_runtime_dir(), `capture-video-${GLib.uuid_string_random()}`]);
        if (GLib.mkdir_with_parents(directory, 0o700) < 0) {
            Main.notify('Capture vidéo', 'Impossible de préparer la capture.');
            return;
        }
        let process;
        try {
            process = Gio.Subprocess.new([
                '/usr/bin/systemd-run', '--user', '--quiet', '--wait', '--collect',
                '--service-type=exec', '--expand-environment=no', '--',
                '/usr/bin/python3', this.dir.get_child('backend.py').get_path(),
                directory, mode, String(duration.seconds),
                preset, 'scale',
            ], Gio.SubprocessFlags.NONE);
        } catch (error) {
            GLib.rmdir(directory);
            Main.notify('Capture vidéo', error.message);
            return;
        }
        const run = {process, directory, mode, preset, screen: screen?.label,
            label: duration.label, status: 'selecting',
            window: mode === 'auto' ? this._gameWindow : null};
        this._run = run;
        Main.panel.statusArea.quickSettings.menu.close();
        this._menu.update(run, run.status);
        this._hasBinding = Main.wm.addKeybinding('capture-video-f9', this._settings,
            Meta.KeyBindingFlags.IGNORE_AUTOREPEAT, Shell.ActionMode.ALL,
            () => this._command(run.mode === 'record' ? 'stop' : 'save')) !== Meta.KeyBindingAction.NONE;
        if (!this._hasBinding)
            Main.notify('Capture vidéo', 'F9 est déjà pris par un autre raccourci.');
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 240, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
        process.wait_async(null, (object, result) => {
            object.wait_finish(result);
            if (this._run === run) {
                this._reset();
                if (this._restartAuto) {
                    this._restartAuto = false;
                    if (this._gameWindow)
                        this._activate('auto');
                }
            }
        });
    }

    _save() {
        Main.panel.statusArea.quickSettings.menu.close();
        if (this._run?.status !== 'buffer') {
            Main.notify('Capture vidéo', 'Le tampon n’est pas encore prêt.');
            return;
        }
        this._command('save');
        Main.notify('Capture vidéo', 'Sauvegarde du replay en cours… le tampon continue.');
    }

    _refresh() {
        const run = this._run;
        if (run.window && run.window === this._gameWindow) {
            const screen = this._displayInfo(run.window, run.preset);
            if (screen && screen.label !== run.screen) {
                run.screen = screen.label;
                console.log(`capture-video@saya: ${run.screen} · tampon maintenu en ${run.preset}`);
            }
        }
        try {
            const [, content] = GLib.file_get_contents(GLib.build_filenamev([run.directory, 'status']));
            const status = new TextDecoder().decode(content).trim();
            if (run.status !== status) {
                run.status = status;
                this._icon.visible = status === 'recording' || status === 'buffer';
                this._menu.update(run, status);
            }
        } catch {
            // Le processus crée ce fichier après son lancement.
        }
    }

    _command(command) {
        const run = this._run;
        if (!run || (command === 'save' && run.status !== 'buffer'))
            return;
        try {
            GLib.file_set_contents(GLib.build_filenamev([run.directory, command]), '1');
        } catch (error) {
            Main.notify('Capture vidéo', error.message);
        }
    }

    _reset() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = 0;
        }
        if (this._hasBinding)
            Main.wm.removeKeybinding('capture-video-f9');
        this._hasBinding = false;
        this._run = null;
        this._icon.visible = false;
        this._menu.update(null, '');
    }

    disable() {
        if (this._autoStop)
            GLib.source_remove(this._autoStop);
        this._autoStop = 0;
        if (this._gameDelay)
            GLib.source_remove(this._gameDelay);
        this._gameDelay = 0;
        if (this._windowSignal)
            global.display.disconnect(this._windowSignal);
        this._windowSignal = 0;
        this._gameWindow = null;
        this._restartAuto = false;
        this._command('stop');
        this._reset();
        this._menu.destroy();
        this._indicator.destroy();
        this._indicator = this._menu = this._icon = this._settings = null;
    }
}
