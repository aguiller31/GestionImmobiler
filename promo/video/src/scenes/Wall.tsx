import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { BEAT } from "../timeline";
import { C, FONT, display } from "../theme";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

// Smaller features, one tile per half beat.
const TILES: [string, string][] = [
  ["Plusieurs utilisateurs", "chacun ses contacts"],
  ["Hors connexion", "l’appli reste lisible"],
  ["Partager vers l’appli", "depuis le téléphone"],
  ["Synchro Nextcloud", "agenda et tâches"],
  ["Import Gmail", "en lecture seule"],
  ["Journal d’appels", "rattaché aux contacts"],
  ["Paiements partiels", "le reste dû suivi"],
  ["Fusion de biens", "sans rien perdre"],
  ["Export CSV", "pour le tableur"],
  ["Import JSON et CSV", "annulable en un clic"],
  ["Corbeille 30 jours", "rien n’est perdu"],
  ["Badge sur l’icône", "les retards en vue"],
];
const COLS = 4;

export const Wall: React.FC = () => {
  const frame = useCurrentFrame();
  const titleAt = 6 * BEAT + 8;
  return (
    <AbsoluteFill style={{ backgroundColor: C.blue, overflow: "hidden" }}>
      <div
        style={{
          position: "absolute", left: 110, right: 110, top: 227, display: "grid",
          gridTemplateColumns: `repeat(${COLS}, 1fr)`, gap: 28,
          scale: String(interpolate(frame, [titleAt, titleAt + 20], [1, 0.94], { ...clamp, easing: Easing.bezier(0.65, 0, 0.35, 1) })),
          opacity: interpolate(frame, [titleAt, titleAt + 10], [1, 0.25], clamp),
        }}
      >
        {TILES.map(([title, sub], i) => {
          const at = Math.round(i * BEAT / 2);
          const p = interpolate(frame, [at, at + 9], [0, 1], { ...clamp, easing: Easing.spring({ damping: 12 }) });
          const fromLeft = i % COLS < COLS / 2;
          return (
            <div
              key={title}
              style={{
                height: 190, borderRadius: 22, padding: "30px 32px", background: i % 5 === 2 ? C.brick : "#fff",
                display: "flex", flexDirection: "column", justifyContent: "flex-end",
                opacity: interpolate(frame, [at, at + 2], [0, 1], clamp),
                translate: `${(1 - p) * (fromLeft ? -120 : 120)}px ${(1 - p) * 80}px`,
                rotate: `${(1 - p) * (fromLeft ? -8 : 8)}deg`,
                boxShadow: "0 30px 50px -30px rgb(0 0 0 / 0.5)",
              }}
            >
              <div style={{ ...display(78, 700), fontSize: 50, lineHeight: 1.02, color: i % 5 === 2 ? "#fff" : C.ink }}>{title}</div>
              <div style={{ marginTop: 10, fontFamily: FONT, fontSize: 28, color: i % 5 === 2 ? "rgb(255 255 255 / 0.85)" : C.muted }}>{sub}</div>
            </div>
          );
        })}
      </div>
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
        <div
          style={{
            ...display(72, 720), fontSize: 210, color: "#fff", textShadow: "0 20px 70px rgb(10 20 45 / 0.6)",
            opacity: interpolate(frame, [titleAt, titleAt + 3], [0, 1], clamp),
            scale: String(interpolate(frame, [titleAt, titleAt + 8], [1.5, 1], { ...clamp, easing: Easing.bezier(0.16, 1, 0.3, 1) })),
          }}
        >
          Et bien plus.
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
