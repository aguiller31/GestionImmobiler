import "./theme";
import { Composition, Folder } from "remotion";
import { Feature } from "./components/Feature";
import { Promo, TOTAL } from "./Promo";
import { Dashboard } from "./scenes/Dashboard";
import { FEATURES } from "./scenes/features";
import { Hook } from "./scenes/Hook";
import { Mobile } from "./scenes/Mobile";
import { Outro } from "./scenes/Outro";
import { Wall } from "./scenes/Wall";
import { FPS, H, W } from "./theme";
import { SCENES } from "./timeline";

const scene = { width: W, height: H, fps: FPS };

export const RemotionRoot: React.FC = () => (
  <>
    <Folder name="Scenes">
      <Composition id="Hook" component={Hook} durationInFrames={SCENES.hook} {...scene} />
      <Composition id="Dashboard" component={Dashboard} durationInFrames={SCENES.dashboard} {...scene} />
      {FEATURES.map(({ id, ...props }, i) => (
        <Composition
          key={id}
          id={id}
          component={Feature}
          defaultProps={{ ...props, side: i % 2 ? "left" : "right", index: i } as const}
          durationInFrames={SCENES.feature}
          {...scene}
        />
      ))}
      <Composition id="Wall" component={Wall} durationInFrames={SCENES.wall} {...scene} />
      <Composition id="Mobile" component={Mobile} durationInFrames={SCENES.mobile} {...scene} />
      <Composition id="Outro" component={Outro} durationInFrames={SCENES.outro} {...scene} />
    </Folder>
    <Composition id="Promo" component={Promo} durationInFrames={TOTAL} {...scene} />
  </>
);
