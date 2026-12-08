import { loadFont } from "@remotion/fonts";
import { staticFile } from "remotion";

export const C = {
  page: "#f3f4f7",
  surface: "#ffffff",
  ink: "#161b29",
  muted: "#5d6476",
  line: "#dfe2ea",
  blue: "#2b4c8c",
  blueDeep: "#1d3463",
  blueSoft: "#e7ecf6",
  brick: "#a64f39",
  brickSoft: "#f3e2dc",
  ok: "#1d6b45",
  danger: "#b42318",
};

export const FONT = "Instrument Sans";

loadFont({ family: FONT, url: staticFile("fonts/instrument-sans.woff2"), weight: "400 700" });
loadFont({ family: FONT, url: staticFile("fonts/instrument-sans-ext.woff2"), weight: "400 700" });

/** Condensed display style: the variable font's width axis carries the voice. */
export const display = (wdth = 75, wght = 680): React.CSSProperties => ({
  fontFamily: FONT,
  fontVariationSettings: `'wdth' ${wdth}, 'wght' ${wght}`,
  letterSpacing: "-0.01em",
});

export const FPS = 30;
export const W = 1920;
export const H = 1080;
