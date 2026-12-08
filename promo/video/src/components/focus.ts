import type { View } from "./Window";

/**
 * The camera view that frames a region of the page (CSS px) in a window content box,
 * with `pad` px of breathing room, kept inside the page horizontally when possible.
 */
export const focus = (
  [x0, y0, x1, y1]: [number, number, number, number],
  box: { width: number; height: number },
  pad = 24,
  pageWidth = 1440,
): View => {
  const scale = Math.min(box.width / (x1 - x0 + 2 * pad), box.height / (y1 - y0 + 2 * pad));
  const visibleW = box.width / scale;
  const visibleH = box.height / scale;
  let x = (x0 + x1) / 2 - visibleW / 2;
  if (visibleW <= pageWidth) x = Math.min(Math.max(x, 0), pageWidth - visibleW);
  const y = Math.max(0, (y0 + y1) / 2 - visibleH / 2);
  return { x, y, scale };
};
