/** A pointer cursor; `press` (0..1) squeezes it for a click. */
export const Cursor: React.FC<{ x: number; y: number; press?: number; opacity?: number }> = ({
  x, y, press = 0, opacity = 1,
}) => (
  <svg
    width={44}
    height={44}
    viewBox="0 0 24 24"
    style={{ position: "absolute", left: x - 6, top: y - 3, opacity, scale: String(1 - press * 0.18), filter: "drop-shadow(0 4px 8px rgb(22 27 41 / 0.35))" }}
  >
    <path d="M5 2.5 19 13l-6.2 1.1L16.5 21l-3 1.4-3.6-7L5 19.5z" fill="#fff" stroke="#161b29" strokeWidth="1.4" strokeLinejoin="round" />
  </svg>
);
