import { Img, staticFile } from "remotion";
import { C, FONT } from "../theme";

export type View = { x: number; y: number; scale: number };

/**
 * A browser window showing a 2x screenshot. `view` is the top-left corner of the visible
 * area in page CSS pixels (1440 px wide page) and the zoom applied to it.
 */
export const Window: React.FC<{
  src: string;
  view: View;
  width: number;
  height: number;
  pageWidth?: number;
  url?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
  overlay?: { src: string; opacity: number };
}> = ({ src, view, width, height, pageWidth = 1440, url = "immobilier.maison", style, children, overlay }) => {
  const bar = 46;
  const img: React.CSSProperties = {
    position: "absolute",
    left: 0,
    top: 0,
    width: pageWidth,
    transformOrigin: "0 0",
    translate: `${-view.x * view.scale}px ${-view.y * view.scale}px`,
    scale: String(view.scale),
  };
  return (
    <div
      style={{
        position: "absolute",
        width,
        height,
        borderRadius: 22,
        overflow: "hidden",
        background: C.page,
        boxShadow: "0 50px 90px -30px rgb(22 27 41 / 0.45), 0 0 0 1px rgb(22 27 41 / 0.08)",
        ...style,
      }}
    >
      <div style={{ height: bar, background: "#fff", borderBottom: `1px solid ${C.line}`, display: "flex", alignItems: "center", gap: 9, padding: "0 20px" }}>
        {["#e5e7ee", "#e5e7ee", "#e5e7ee"].map((c, i) => (
          <div key={i} style={{ width: 13, height: 13, borderRadius: 7, background: c }} />
        ))}
        <div style={{ marginLeft: 18, padding: "6px 18px", borderRadius: 8, background: C.page, color: C.muted, fontFamily: FONT, fontSize: 17 }}>
          {url}
        </div>
      </div>
      <div style={{ position: "absolute", top: bar, left: 0, right: 0, bottom: 0, overflow: "hidden" }}>
        <Img src={staticFile(src)} style={img} />
        {overlay ? <Img src={staticFile(overlay.src)} style={{ ...img, opacity: overlay.opacity }} /> : null}
        {children}
      </div>
    </div>
  );
};

/** Maps a point of the page (CSS px) into the window content box for the current view. */
export const toWindow = (view: View, x: number, y: number) => ({
  x: (x - view.x) * view.scale,
  y: (y - view.y) * view.scale,
});
