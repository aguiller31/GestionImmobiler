import { C } from "../theme";

/** The app's logo: a house with a brick roof (same shape as the in-app mark). */
export const HouseMark: React.FC<{ size: number; body?: string; door?: string; style?: React.CSSProperties }> = ({
  size, body = C.blue, door = C.page, style,
}) => (
  <svg width={size} height={size} viewBox="0 0 100 100" style={style}>
    <defs>
      <clipPath id={`house-${body}`}>
        <polygon points="50,0 100,42 100,100 0,100 0,42" />
      </clipPath>
    </defs>
    <g clipPath={`url(#house-${body})`}>
      <rect width="100" height="100" rx="12" fill={body} />
      <rect width="100" height="42" fill={C.brick} />
      <rect x="38" y="66" width="24" height="34" rx="3" fill={door} />
    </g>
  </svg>
);
