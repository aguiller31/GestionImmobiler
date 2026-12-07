import { AbsoluteFill, Easing, interpolate, Sequence, useCurrentFrame } from "remotion";
import { Caption } from "../components/Caption";
import { Cursor } from "../components/Cursor";
import { camera } from "../components/camera";
import { toWindow, Window } from "../components/Window";
import { C } from "../theme";
import { Swipe } from "../components/Swipe";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const OUT = Easing.bezier(0.16, 1, 0.3, 1);
const CLICK = 120; // on the ninth beat

export const Dashboard: React.FC = () => {
  const frame = useCurrentFrame();
  const view = camera(frame, [
    [0, { x: 230, y: 0, scale: 1.04 }],
    [24, { x: 230, y: 0, scale: 1.04 }],
    [66, { x: 582, y: 130, scale: 1.3 }],
    [CLICK + 18, { x: 582, y: 130, scale: 1.3 }],
    [CLICK + 56, { x: 230, y: 0, scale: 1.04 }],
  ]);
  // "Marquer payé" button and the "Loyers en retard" cell, in page CSS px.
  const button = toWindow(view, 1318, 254);
  const late = toWindow(view, 826, 98);
  const lateEnd = toWindow(view, 1108, 170);
  const cursorX = interpolate(frame, [64, CLICK - 4], [1150, button.x], { ...clamp, easing: OUT });
  const cursorY = interpolate(frame, [64, CLICK - 4], [760, button.y + 6], { ...clamp, easing: OUT });
  const press = interpolate(frame, [CLICK - 3, CLICK, CLICK + 5], [0, 1, 0], clamp);
  const paid = interpolate(frame, [CLICK + 4, CLICK + 12], [0, 1], clamp);
  const burst = interpolate(frame, [CLICK + 2, CLICK + 22], [0, 1], { ...clamp, easing: OUT });

  return (
    <AbsoluteFill style={{ backgroundColor: C.page, overflow: "hidden" }}>
      <Sequence durationInFrames={92} layout="none">
        <div style={{ opacity: interpolate(frame, [82, 90], [1, 0], clamp) }}>
          <Caption start={2} topic="Tableau de bord" lines={["Vos biens,", "d’un coup d’œil."]} support="Loyers attendus, retards, échéances : l’essentiel dès l’ouverture." />
        </div>
      </Sequence>
      <Sequence from={90} layout="none">
        <Caption start={0} topic="Loyers" lines={["Un retard ?", "Un clic, réglé."]} support="Marqué payé, l’alerte disparaît et la quittance est prête à imprimer." />
      </Sequence>

      <Window
        src="shots/dashboard-late.jpg"
        overlay={{ src: "shots/dashboard-paid.jpg", opacity: paid }}
        view={view}
        width={1240}
        height={840}
        style={{
          left: 830,
          top: 120,
          translate: interpolate(frame, [0, 16], ["160px 0px", "0px 0px"], { ...clamp, easing: OUT }),
          opacity: interpolate(frame, [0, 4], [0, 1], clamp),
        }}
      >
        <div
          style={{
            position: "absolute",
            left: late.x - 8,
            top: late.y - 8,
            width: lateEnd.x - late.x + 16,
            height: lateEnd.y - late.y + 16,
            borderRadius: 14,
            border: `4px solid ${C.brick}`,
            opacity: interpolate(frame, [26, 32, 58, 66], [0, 1, 1, 0], clamp),
            scale: String(interpolate(frame, [26, 36], [1.15, 1], { ...clamp, easing: OUT })),
          }}
        />
        <div
          style={{
            position: "absolute",
            left: button.x - 90,
            top: button.y - 90,
            width: 180,
            height: 180,
            borderRadius: 90,
            border: `6px solid ${C.ok}`,
            opacity: burst > 0 && burst < 1 ? 1 - burst : 0,
            scale: String(0.3 + burst),
          }}
        />
        <Cursor x={cursorX} y={cursorY} press={press} opacity={interpolate(frame, [60, 68, CLICK + 30, CLICK + 40], [0, 1, 1, 0], clamp)} />
      </Window>
      <Swipe color={C.blue} />
    </AbsoluteFill>
  );
};
