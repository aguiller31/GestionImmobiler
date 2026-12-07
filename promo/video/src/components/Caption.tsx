import { Easing, interpolate, useCurrentFrame } from "remotion";
import { C, FONT, display } from "../theme";

const OUT = Easing.bezier(0.16, 1, 0.3, 1);

/**
 * Left-column caption for a feature scene: a short topic label, a condensed headline
 * (one string per line) and a sentence of support. Lines rise in one after the other.
 */
export const Caption: React.FC<{
  topic: string;
  lines: string[];
  support: string;
  start?: number;
  width?: number;
  style?: React.CSSProperties;
}> = ({ topic, lines, support, start = 6, width = 700, style }) => {
  const frame = useCurrentFrame();
  const rise = (delay: number): React.CSSProperties => ({
    opacity: interpolate(frame, [start + delay, start + delay + 10], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: OUT }),
    translate: interpolate(frame, [start + delay, start + delay + 16], ["0px 46px", "0px 0px"], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: OUT }),
  });
  return (
    <div style={{ position: "absolute", left: 120, top: 0, bottom: 0, width, display: "flex", flexDirection: "column", justifyContent: "center", ...style }}>
      <div style={{ ...rise(0), display: "flex", alignItems: "center", gap: 14, color: C.blue, fontFamily: FONT, fontSize: 34, fontWeight: 600, marginBottom: 22 }}>
        <div style={{ width: 44, height: 4, borderRadius: 2, background: C.brick }} />
        {topic}
      </div>
      {lines.map((line, i) => (
        <div key={line} style={{ overflow: "hidden", paddingBottom: 6 }}>
          <div style={{ ...display(75, 690), ...rise(4 + i * 4), fontSize: 104, lineHeight: 1, color: C.ink }}>{line}</div>
        </div>
      ))}
      <div style={{ ...rise(8 + lines.length * 4), marginTop: 34, fontFamily: FONT, fontSize: 40, lineHeight: 1.32, color: C.muted, maxWidth: width - 40, textWrap: "pretty" }}>
        {support}
      </div>
    </div>
  );
};
