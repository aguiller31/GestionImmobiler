import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";

/** A colour panel that leaves the screen at the start of a scene: the cut reads as a whip. */
export const Swipe: React.FC<{ color: string; direction?: 1 | -1; frames?: number }> = ({
  color, direction = 1, frames = 10,
}) => {
  const frame = useCurrentFrame();
  const p = interpolate(frame, [0, frames], [0, 1], {
    extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.bezier(0.7, 0, 0.3, 1),
  });
  if (p >= 1) return null;
  return (
    <AbsoluteFill
      style={{ backgroundColor: color, transform: `translateX(${direction * p * 115}%) skewX(${-direction * 8}deg) scaleX(1.2)` }}
    />
  );
};
