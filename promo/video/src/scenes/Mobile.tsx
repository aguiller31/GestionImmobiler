import { AbsoluteFill, Easing, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { Caption } from "../components/Caption";
import { C } from "../theme";
import { Swipe } from "../components/Swipe";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const OUT = Easing.bezier(0.16, 1, 0.3, 1);
const EASE = Easing.bezier(0.65, 0, 0.35, 1);

const Phone: React.FC<{ src: string; scroll: number; style?: React.CSSProperties }> = ({ src, scroll, style }) => (
  <div
    style={{
      position: "absolute", width: 430, height: 900, borderRadius: 64, padding: 14,
      background: "#10131c", boxShadow: "0 60px 100px -30px rgb(22 27 41 / 0.55)", ...style,
    }}
  >
    <div style={{ position: "relative", width: "100%", height: "100%", borderRadius: 50, overflow: "hidden", background: C.page }}>
      <Img src={staticFile(src)} style={{ position: "absolute", left: 0, top: 0, width: 402, translate: `0px ${-scroll}px` }} />
      <div style={{ position: "absolute", left: 151, top: 12, width: 100, height: 30, borderRadius: 16, background: "#10131c" }} />
    </div>
  </div>
);

export const Mobile: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ backgroundColor: C.page, overflow: "hidden" }}>
      <Caption start={2} width={620} topic="Sur mobile" lines={["Toujours", "dans la poche."]} support="Installable sur iPhone et Android, et même consultable hors connexion." />
      {([
        ["shots/m-property.jpg", 760, 130, -8, 0, 900],
        ["shots/m-finances.jpg", 1150, 80, -2, 4, 700],
        ["shots/m-dashboard.jpg", 1480, 40, 5, 8, 600],
      ] as const).map(([src, left, top, rot, delay, dist]) => (
        <Phone
          key={src}
          src={src}
          scroll={interpolate(frame, [14 + delay, 110], [0, dist], { ...clamp, easing: EASE })}
          style={{
            left, top, rotate: `${rot}deg`, scale: "0.92",
            translate: interpolate(frame, [delay, delay + 14], ["0px 1000px", "0px 0px"], { ...clamp, easing: OUT }),
          }}
        />
      ))}
      <Swipe color={C.blue} direction={-1} />
    </AbsoluteFill>
  );
};
