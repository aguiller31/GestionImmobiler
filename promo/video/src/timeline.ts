/** Every cut lands on a beat: 120 bpm at 30 fps is one beat every 15 frames. */
export const BEAT = 15;

// Long enough to read each caption (a feature stays on screen for two bars, 4 s).
export const SCENES = {
  hook: 14 * BEAT,
  dashboard: 14 * BEAT,
  feature: 8 * BEAT,
  wall: 16 * BEAT,
  mobile: 10 * BEAT,
  outro: 12 * BEAT,
};
