import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { C, FONT, display } from "../theme";
import { camera } from "./camera";
import { focus } from "./focus";
import { Swipe } from "./Swipe";
import { toWindow, Window } from "./Window";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const OUT = Easing.bezier(0.16, 1, 0.3, 1);

export type Rect = [number, number, number, number];

export type FeatureProps = {
  topic: string;
  lines: string[];
  support: string;
  src: string;
  /** Region framed at the start, then the region the camera pushes into (page CSS px). */
  from: Rect;
  to: Rect;
  /** Optional detail outlined once the camera has arrived. */
  mark?: Rect;
  side: "left" | "right";
  index: number;
};

const WIN = { width: 1120, height: 860 };
const BOX = { width: WIN.width, height: WIN.height - 46 };

/** A two-second feature cut: a punchy caption and a live screen with a fast camera push. */
export const Feature: React.FC<FeatureProps> = ({ topic, lines, support, src, from, to, mark, side, index }) => {
  const frame = useCurrentFrame();
  const view = camera(frame, [
    [8, focus(from, BOX)],
    [54, focus(to, BOX)],
  ]);
  // A slow drift once arrived keeps the shot alive while the caption is read.
  view.scale *= interpolate(frame, [54, 120], [1, 1.035], clamp);
  const dir = side === "right" ? 1 : -1;
  const captionLeft = side === "right" ? 110 : 1250;
  const windowLeft = side === "right" ? 740 : 60;
  const rise = (at: number, dist = 60): React.CSSProperties => ({
    opacity: interpolate(frame, [at, at + 8], [0, 1], clamp),
    translate: interpolate(frame, [at, at + 16], [`0px ${dist}px`, "0px 0px"], { ...clamp, easing: OUT }),
  });
  const a = mark ? toWindow(view, mark[0], mark[1]) : null;
  const b = mark ? toWindow(view, mark[2], mark[3]) : null;
  const pop = interpolate(frame, [56, 68], [0, 1], { ...clamp, easing: Easing.spring({ damping: 11 }) });

  return (
    <AbsoluteFill style={{ backgroundColor: C.page, overflow: "hidden" }}>
      <div style={{ position: "absolute", left: captionLeft, top: 0, bottom: 0, width: 570, display: "flex", flexDirection: "column", justifyContent: "center" }}>
        <div style={{ ...rise(3, 30), display: "flex", alignItems: "center", gap: 14, color: C.blue, fontFamily: FONT, fontSize: 32, fontWeight: 600, marginBottom: 18 }}>
          <div style={{ width: 40, height: 4, borderRadius: 2, background: C.brick }} />
          {topic}
        </div>
        {lines.map((line, i) => (
          <div key={line} style={{ overflow: "hidden", paddingBottom: 4 }}>
            <div style={{ ...display(72, 700), ...rise(6 + i * 4, 100), fontSize: 96, lineHeight: 1, color: C.ink, whiteSpace: "nowrap" }}>{line}</div>
          </div>
        ))}
        <div style={{ ...rise(18, 30), marginTop: 28, fontFamily: FONT, fontSize: 36, lineHeight: 1.3, color: C.muted, textWrap: "pretty" }}>
          {support}
        </div>
      </div>
      <Window
        src={src}
        view={view}
        width={WIN.width}
        height={WIN.height}
        style={{
          left: windowLeft,
          top: 110,
          translate: interpolate(frame, [0, 16], [`${dir * 260}px 0px`, "0px 0px"], { ...clamp, easing: OUT }),
          rotate: `${interpolate(frame, [0, 16], [dir * 3, 0], { ...clamp, easing: OUT })}deg`,
        }}
      >
        {a && b ? (
          <div
            style={{
              position: "absolute", left: a.x - 10, top: a.y - 8, width: b.x - a.x + 20, height: b.y - a.y + 16,
              borderRadius: 12, border: `4px solid ${C.brick}`, opacity: pop > 0 ? 1 : 0, scale: String(1.25 - 0.25 * pop),
            }}
          />
        ) : null}
      </Window>
      <Swipe color={index % 2 ? C.brick : C.blue} direction={dir as 1 | -1} frames={10} />
    </AbsoluteFill>
  );
};
