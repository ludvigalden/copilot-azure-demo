import {
  type BrandVariants,
  createDarkTheme,
  createLightTheme,
  type Theme,
} from "@fluentui/react-components"

/**
 * The service desk's own register: warm stone ground, paper surfaces, ink
 * text and one deep teal for what you can act on. IBM Plex Sans carries the
 * text and Plex Mono the things you would quote to a technician (ticket
 * numbers, timings, step numbers). Every text pair meets WCAG 2.1 AA.
 */
export const teal: BrandVariants = {
  10: "#031413",
  20: "#06211f",
  30: "#083230",
  40: "#0a403d",
  50: "#0b4f4b",
  60: "#0b5c56",
  70: "#0c625d",
  80: "#0d6e67",
  90: "#1f877f",
  100: "#36958d",
  110: "#4fa39b",
  120: "#6ab1aa",
  130: "#86bfb9",
  140: "#a3cdc8",
  150: "#c1dcd8",
  160: "#dfece9",
}

const SANS =
  '"IBM Plex Sans Variable","IBM Plex Sans",system-ui,-apple-system,"Segoe UI",sans-serif'
const MONO = '"IBM Plex Mono",ui-monospace,"SF Mono",Menlo,Consolas,monospace'

const shape = {
  fontFamilyBase: SANS,
  fontFamilyMonospace: MONO,
  fontFamilyNumeric: SANS,
  borderRadiusMedium: "6px",
  borderRadiusLarge: "10px",
  borderRadiusXLarge: "12px",
}

export const appTheme: Theme = {
  ...createLightTheme(teal),
  ...shape,
  colorNeutralBackground1: "#fbfaf7",
  colorNeutralBackground1Hover: "#f4f2ed",
  colorNeutralBackground1Pressed: "#ebe8e1",
  colorNeutralBackground2: "#eeece7",
  colorNeutralBackground3: "#e6e3dc",
  colorNeutralBackground4: "#dedad2",
  colorSubtleBackgroundHover: "#e6e3dc",
  colorSubtleBackgroundPressed: "#dedad2",
  colorNeutralForeground1: "#1c1d1f",
  colorNeutralForeground2: "#45484d",
  colorNeutralForeground3: "#5a5d62",
  colorNeutralForeground4: "#5a5d62",
  colorNeutralStroke1: "#cfcac0",
  colorNeutralStroke2: "#e0dcd4",
  colorNeutralStroke3: "#e9e6df",
  colorNeutralStrokeAccessible: "#8a867d",
  colorNeutralBackgroundInverted: "#1c1d1f",
}

export const appDarkTheme: Theme = {
  ...createDarkTheme(teal),
  ...shape,
  colorNeutralBackground1: "#1c1f1e",
  colorNeutralBackground1Hover: "#232726",
  colorNeutralBackground1Pressed: "#2a2e2d",
  colorNeutralBackground2: "#141615",
  colorNeutralBackground3: "#262a28",
  colorNeutralBackground4: "#2e3331",
  colorNeutralForeground1: "#ecebe6",
  colorNeutralForeground2: "#c9c6bf",
  colorNeutralForeground3: "#a8a49b",
  colorNeutralForeground4: "#a8a49b",
  colorNeutralStroke1: "#3d4240",
  colorNeutralStroke2: "#2e3331",
  colorNeutralStroke3: "#262a28",
}
