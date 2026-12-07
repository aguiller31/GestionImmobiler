import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { HouseMark } from "../components/HouseMark";
import { BEAT } from "../timeline";
import { C, FONT, display } from "../theme";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const OUT = Easing.bezier(0.16, 1, 0.3, 1);
const IN = Easing.bezier(0.55, 0, 0.75, 0.2);

// One word per beat, then the pile overflows and is sucked into the house on the drop.
const WORDS = ["Baux.", "Quittances.", "Factures.", "Photos.", "Relances.", "Échéances."];
const OVERFLOW = 6 * BEAT;
const SUCK = 7 * BEAT;
const DROP = 8 * BEAT;

// Papers of a landlord's life: [label, kind, x, y, rotation]
const CHIPS: [string, string, number, number, number][] = [
  ["Bail Léa Martin.pdf", "PDF", 110, 110, -7],
  ["Quittance novembre", "PDF", 1250, 80, 5],
  ["Facture chaudière", "PDF", 1450, 300, -4],
  ["DPE 2024.pdf", "PDF", 70, 430, 6],
  ["Taxe foncière 2026", "PDF", 1480, 560, 8],
  ["PV d’AG 2026.pdf", "PDF", 250, 780, -5],
  ["IMG_0423.jpg", "JPG", 760, 60, -3],
  ["Révision IRL ?", "?", 1200, 880, 4],
  ["Attestation PNO", "PDF", 640, 920, -8],
  ["Appel de fonds T1", "PDF", 1580, 790, -6],
  ["État des lieux.pdf", "PDF", 30, 620, 9],
  ["Devis peinture", "PDF", 980, 200, 7],
  ["Relevé compteur.jpg", "JPG", 400, 230, 3],
  ["Acte de vente.pdf", "PDF", 1010, 700, -2],
  ["Loyer de mars ?", "?", 560, 330, -6],
  ["Clés : 3 jeux", "?", 1300, 430, 5],
  ["Contrat syndic.pdf", "PDF", 230, 950, 4],
  ["Facture plombier", "PDF", 1620, 160, -9],
];

const Chip: React.FC<{ i: number; frame: number }> = ({ i, frame }) => {
  const [label, kind, x, y, rot] = CHIPS[i];
  const born = Math.floor(i / 3) * BEAT; // three more papers on every beat
  const shake = frame > OVERFLOW ? Math.sin(frame * 2.1 + i) * 7 : 0;
  const pull = interpolate(frame, [SUCK + (i % 4), DROP], [0, 1], { ...clamp, easing: IN });
  const tx = 960 - 160;
  const ty = 470;
  return (
    <div
      style={{
        position: "absolute",
        left: x + (tx - x) * pull + shake,
        top: y + (ty - y) * pull,
        display: "flex", alignItems: "center", gap: 14, padding: "14px 22px 14px 14px", borderRadius: 14,
        background: "#fff", boxShadow: "0 24px 40px -18px rgb(0 0 0 / 0.6)",
        fontFamily: FONT, fontSize: 28, fontWeight: 560, color: C.ink, whiteSpace: "nowrap",
        rotate: `${rot + pull * 50}deg`,
        scale: String(interpolate(frame, [born, born + 5], [1.4, 1], { ...clamp, easing: OUT }) * (1 - pull * 0.9)),
        opacity: interpolate(frame, [born, born + 2], [0, 1], clamp) * (1 - interpolate(pull, [0.8, 1], [0, 1], clamp)),
      }}
    >
      <div
        style={{
          width: 46, height: 46, borderRadius: 10, display: "grid", placeItems: "center",
          background: kind === "?" ? C.brickSoft : C.blueSoft, color: kind === "?" ? C.brick : C.blue,
          fontSize: 16, fontWeight: 700,
        }}
      >
        {kind}
      </div>
      {label}
    </div>
  );
};

export const Hook: React.FC = () => {
  const frame = useCurrentFrame();
  const beat = Math.floor(frame / BEAT);
  const inBeat = frame - beat * BEAT;
  const word = beat < WORDS.length ? WORDS[beat] : null;
  const punch = interpolate(inBeat, [0, 5], [1.35, 1], { ...clamp, easing: OUT });
  const house = interpolate(frame, [DROP - 2, DROP + 12], [0, 1], { ...clamp, easing: Easing.spring({ damping: 9 }) });
  const tagline = ["Tout", "rentre", "à la", "maison."];

  return (
    <AbsoluteFill style={{ backgroundColor: frame < DROP ? C.ink : C.page, overflow: "hidden" }}>
      {frame < DROP ? CHIPS.map((_, i) => <Chip key={i} i={i} frame={frame} />) : null}

      {word ? (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <div style={{ ...display(72, 720), fontSize: 250, color: "#fff", scale: String(punch), textShadow: "0 10px 60px rgb(22 27 41 / 0.95)" }}>
            {word}
          </div>
        </AbsoluteFill>
      ) : null}
      {frame >= OVERFLOW && frame < DROP ? (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <div
            style={{
              ...display(72, 720), fontSize: 230, color: "#f0a58f", textShadow: "0 10px 60px rgb(22 27 41 / 0.95)",
              scale: String(interpolate(frame, [OVERFLOW, OVERFLOW + 5, SUCK, DROP], [1.4, 1, 1, 0.2], { ...clamp, easing: OUT })),
              opacity: interpolate(frame, [SUCK + 8, DROP], [1, 0], clamp),
            }}
          >
            Ça déborde.
          </div>
        </AbsoluteFill>
      ) : null}

      {frame >= DROP - 2 ? (
        <>
          <div style={{ position: "absolute", left: 960 - 115, top: 170, width: 230, height: 230, scale: String(house) }}>
            <HouseMark size={230} />
          </div>
          <div style={{ position: "absolute", left: 0, right: 0, top: 450, display: "flex", justifyContent: "center", gap: 36 }}>
            {tagline.map((w, i) => {
              const at = DROP + 4 + i * 5;
              return (
                <div
                  key={w}
                  style={{
                    ...display(72, 720), fontSize: 170, lineHeight: 1, color: i === 3 ? C.blue : C.ink,
                    opacity: interpolate(frame, [at, at + 3], [0, 1], clamp),
                    translate: interpolate(frame, [at, at + 10], ["0px -120px", "0px 0px"], { ...clamp, easing: Easing.spring({ damping: 12 }) }),
                  }}
                >
                  {w}
                </div>
              );
            })}
          </div>
          <div
            style={{
              position: "absolute", left: 0, right: 0, top: 680, textAlign: "center", fontFamily: FONT, fontSize: 48, fontWeight: 560, color: C.muted,
              opacity: interpolate(frame, [DROP + 30, DROP + 38], [0, 1], clamp),
              translate: interpolate(frame, [DROP + 30, DROP + 42], ["0px 30px", "0px 0px"], { ...clamp, easing: OUT }),
            }}
          >
            Gestion immobilière, l’appli de vos locations
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
