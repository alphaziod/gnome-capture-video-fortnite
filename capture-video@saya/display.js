// Mutter reports logical coordinates. PipeWire can deliver a larger texture.
export function gameDisplay(display, window, preset) {
    const index = window.get_monitor();
    if (index < 0 || index >= display.get_n_monitors())
        return null;
    const monitor = display.get_monitor_geometry(index);
    const frame = window.get_frame_rect();
    const scale = display.get_monitor_scale(index);
    const pixels = value => Math.round(value * scale);
    const width = pixels(Math.min(monitor.width, frame.width));
    const height = pixels(Math.min(monitor.height, frame.height));
    if (!(width > 0 && height > 0))
        return null;

    return {
        preset: width <= 1920 && height <= 1080 ? preset.replace(/^1440-/, '1080-') : preset,
        label: `Écran ${index + 1} · ${pixels(monitor.width)}×${pixels(monitor.height)}` +
            ` à ${Math.round(scale * 100)} % · fenêtre ${pixels(frame.width)}×${pixels(frame.height)}`,
    };
}
