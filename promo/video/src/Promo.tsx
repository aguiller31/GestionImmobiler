import { Audio } from "@remotion/media";
import { Series, staticFile } from "remotion";
import { Feature } from "./components/Feature";
import { Dashboard } from "./scenes/Dashboard";
import { FEATURES } from "./scenes/features";
import { Hook } from "./scenes/Hook";
import { Mobile } from "./scenes/Mobile";
import { Outro } from "./scenes/Outro";
import { Wall } from "./scenes/Wall";
import { SCENES } from "./timeline";

// Hard cuts on the beat; each scene opens with its own whip so nothing overlaps.
export const TOTAL =
  SCENES.hook + SCENES.dashboard + FEATURES.length * SCENES.feature + SCENES.wall + SCENES.mobile + SCENES.outro;

export const Promo: React.FC = () => (
  <>
    <Series>
      <Series.Sequence name="Hook" durationInFrames={SCENES.hook}>
        <Hook />
      </Series.Sequence>
      <Series.Sequence name="Dashboard" durationInFrames={SCENES.dashboard}>
        <Dashboard />
      </Series.Sequence>
      {FEATURES.map(({ id, ...props }, i) => (
        <Series.Sequence key={id} name={id} durationInFrames={SCENES.feature}>
          <Feature {...props} side={i % 2 ? "left" : "right"} index={i} />
        </Series.Sequence>
      ))}
      <Series.Sequence name="Wall" durationInFrames={SCENES.wall}>
        <Wall />
      </Series.Sequence>
      <Series.Sequence name="Mobile" durationInFrames={SCENES.mobile}>
        <Mobile />
      </Series.Sequence>
      <Series.Sequence name="Outro" durationInFrames={SCENES.outro}>
        <Outro />
      </Series.Sequence>
    </Series>
    <Audio src={staticFile("soundtrack.wav")} />
  </>
);
