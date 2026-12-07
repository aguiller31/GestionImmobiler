import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { HouseMark } from "../components/HouseMark";
import { C, FONT, display } from "../theme";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const OUT = Easing.bezier(0.16, 1, 0.3, 1);

export const Outro: React.FC = () => {
  const frame = useCurrentFrame();
  const rise = (at: number, dist = 70): React.CSSProperties => ({
    opacity: interpolate(frame, [at, at + 8], [0, 1], clamp),
    translate: interpolate(frame, [at, at + 18], [`0px ${dist}px`, "0px 0px"], { ...clamp, easing: OUT }),
  });
  return (
    <AbsoluteFill style={{ backgroundColor: C.blue, justifyContent: "center", alignItems: "center", textAlign: "center", overflow: "hidden" }}>
      <div style={{ ...display(75, 700), fontSize: 196, lineHeight: 0.93, color: "#fff", marginTop: -90 }}>
        <div style={rise(0)}>Vos données restent</div>
        <div style={{ ...rise(6), color: "#f0b7a5" }}>à la maison.</div>
      </div>
      <div style={{ ...rise(22, 40), marginTop: 44, fontFamily: FONT, fontSize: 46, lineHeight: 1.3, color: "rgb(255 255 255 / 0.84)", maxWidth: 1300 }}>
        Installée chez vous, sur un simple Raspberry Pi.<br />
        Sans abonnement, sans publicité.
      </div>
      <div
        style={{
          position: "absolute", bottom: 96, display: "flex", alignItems: "center", gap: 22,
          ...rise(44, 30),
        }}
      >
        <HouseMark
          size={78}
          body="#ffffff"
          door={C.blue}
          style={{ scale: String(interpolate(frame, [44, 60], [0.4, 1], { ...clamp, easing: Easing.spring({ damping: 10 }) })) }}
        />
        <div style={{ ...display(85, 680), fontSize: 64, color: "#fff" }}>Gestion immobilière</div>
      </div>
    </AbsoluteFill>
  );
};
