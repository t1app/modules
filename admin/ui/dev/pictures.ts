// The mockup's drawings, in place of photos.
const SHAPES = {
  mug: (h: number) =>
    `<rect x="24" y="28" width="28" height="34" rx="4" fill="hsl(${h},38%,36%)"/><path d="M52 35h5a7 7 0 0 1 0 15h-5" fill="none" stroke="hsl(${h},38%,36%)" stroke-width="4"/>`,
  bowl: (h: number) => `<path d="M16 36h48q-3 26-24 26t-24-26z" fill="hsl(${h},38%,38%)"/>`,
  vase: (h: number) =>
    `<path d="M33 14h14l-3 12q12 9 10 24-1 12-6 14H32q-5-2-6-14-2-15 10-24z" fill="hsl(${h},38%,36%)"/>`,
  plate: (h: number) =>
    `<ellipse cx="40" cy="46" rx="30" ry="15" fill="hsl(${h},38%,38%)"/><ellipse cx="40" cy="45" rx="19" ry="8" fill="hsl(${h},34%,48%)"/>`,
}

export const picture = (hue: number, shape: keyof typeof SHAPES) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80"><rect width="80" height="80" fill="hsl(${hue},22%,78%)"/><rect y="58" width="80" height="22" fill="hsl(${hue},18%,66%)"/>${SHAPES[shape](hue)}</svg>`,
  )}`
