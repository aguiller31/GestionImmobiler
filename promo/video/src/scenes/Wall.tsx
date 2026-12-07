import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { BEAT } from "../timeline";
import { C, FONT, display } from "../theme";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

// Smaller features, two tiles per beat.
const TILES: [string, string][] = [
  ["Avis par e-mail", "chaque mois, tout seuls"],
  ["Relances", "et mises en demeure"],
  ["Relevé bancaire", "les loyers pointés"],
  ["Baux en PDF", "logement et parking"],
  ["Garants et Visale", "liés au bail"],
  ["Dépôt de garantie", "décompte et délai légal"],
  ["Signature scannée", "sur chaque PDF"],
  ["Colocation", "parts et solidarité"],
  ["Courte durée", "séjours et nuitées"],
  ["Loyers encadrés", "plafond vérifié"],
  ["Biens en onglets", "tout à portée de clic"],
  ["Charges", "régularisées"],
  ["États des lieux", "pièce par pièce"],
  ["Inventaire", "du meublé"],
  ["Annonces", "prêtes à publier"],
  ["Export FEC", "pour le comptable"],
  ["Sauvegardes", "chiffrées, chaque nuit"],
  ["Connexion", "clés d’accès, 2FA"],
  ["Partage", "propriétaire ou lecture"],
  ["API, Docker", "et notifications"],
];
const COLS = 5;

export const Wall: React.FC = () => {
  const frame = useCurrentFrame();
  const titleAt = 12 * BEAT;
  return (
    <AbsoluteFill style={{ backgroundColor: C.blue, overflow: "hidden" }}>
      <div
        style={{
          position: "absolute", left: 100, right: 100, top: 150, display: "grid",
          gridTemplateColumns: `repeat(${COLS}, 1fr)`, gap: 24,
          scale: String(interpolate(frame, [titleAt, titleAt + 20], [1, 0.94], { ...clamp, easing: Easing.bezier(0.65, 0, 0.35, 1) })),
          opacity: interpolate(frame, [titleAt, titleAt + 10], [1, 0.25], clamp),
        }}
      >
        {TILES.map(([title, sub], i) => {
          const at = Math.floor(i / 2) * BEAT + (i % 2) * (BEAT / 2);
          const p = interpolate(frame, [at, at + 12], [0, 1], { ...clamp, easing: Easing.spring({ damping: 12 }) });
          const fromLeft = i % COLS < COLS / 2;
          return (
            <div
              key={title}
              style={{
                height: 172, borderRadius: 22, padding: "24px 26px", background: i % 7 === 3 ? C.brick : "#fff",
                display: "flex", flexDirection: "column", justifyContent: "flex-end",
                opacity: interpolate(frame, [at, at + 2], [0, 1], clamp),
                translate: `${(1 - p) * (fromLeft ? -120 : 120)}px ${(1 - p) * 80}px`,
                rotate: `${(1 - p) * (fromLeft ? -8 : 8)}deg`,
                boxShadow: "0 30px 50px -30px rgb(0 0 0 / 0.5)",
              }}
            >
              <div style={{ ...display(78, 700), fontSize: 40, lineHeight: 1.02, color: i % 7 === 3 ? "#fff" : C.ink }}>{title}</div>
              <div style={{ marginTop: 8, fontFamily: FONT, fontSize: 24, color: i % 7 === 3 ? "rgb(255 255 255 / 0.85)" : C.muted }}>{sub}</div>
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
