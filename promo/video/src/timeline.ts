/** Every cut lands on a beat: 120 bpm at 30 fps is one beat every 15 frames. */
export const BEAT = 15;

export const SCENES = {
  hook: 12 * BEAT,
  dashboard: 10 * BEAT,
  feature: 4 * BEAT,
  wall: 8 * BEAT,
  mobile: 8 * BEAT,
  outro: 10 * BEAT,
};
