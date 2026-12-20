import {gameDisplay} from '../capture-video@saya/display.js';

const monitors = [
    {width: 2048, height: 1152, scale: 1.25},
    {width: 1920, height: 1080, scale: 1},
];
const display = {
    get_n_monitors: () => monitors.length,
    get_monitor_geometry: i => monitors[i],
    get_monitor_scale: i => monitors[i].scale,
};
function check(index, preset, expected, frame = monitors[index]) {
    const window = {get_monitor: () => index, get_frame_rect: () => frame};
    const result = gameDisplay(display, window, preset);
    if ((result?.preset ?? null) !== expected)
        throw new Error(JSON.stringify({index, preset, expected, result}));
    return result;
}

if (!check(0, '1440-max', '1440-max').label.includes('2560×1440'))
    throw new Error('Fractional scale ignored');
check(0, '1080-max', '1080-max');
check(1, '1440-max', '1080-max');
check(1, '1440-medium', '1080-medium');
check(0, '1440-max', '1080-max', {width: 1536, height: 864});
check(0, '1440-max', null, {width: 0, height: 0});
check(-1, '1440-max', null);
check(2, '1080-max', null);
