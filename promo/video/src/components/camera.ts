import { Easing, interpolate } from "remotion";
import type { View } from "./Window";

const EASE = Easing.bezier(0.65, 0, 0.35, 1);

/** Interpolates a camera over keyframes: [[frame, view], ...]. */
export const camera = (frame: number, keys: [number, View][]): View => {
  const frames = keys.map(([f]) => f);
  const pick = (k: keyof View) =>
    interpolate(frame, frames, keys.map(([, v]) => v[k]), {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: EASE,
    });
  return { x: pick("x"), y: pick("y"), scale: pick("scale") };
};
