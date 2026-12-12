import { tokens } from "@fluentui/react-components"

/**
 * The one type scale and spacing rhythm every surface uses. Fluent's
 * tokens keep colour, radius and focus; size and rhythm come from here so
 * the header, the conversation and the in-chat components line up.
 */
export const type = {
  display: {
    fontSize: "clamp(32px, 5.2vw, 44px)",
    lineHeight: "1.1",
    letterSpacing: "-0.025em",
    fontWeight: 500,
  },
  body: { fontSize: "15px", lineHeight: "24px" },
  label: { fontSize: "14px", lineHeight: "20px" },
  meta: { fontSize: "13px", lineHeight: "20px" },
  micro: { fontSize: "12px", lineHeight: "16px" },
} as const

/** What a person would quote to a technician: ticket numbers, timings, step numbers. */
export const mono = {
  fontFamily: tokens.fontFamilyMonospace,
  fontVariantNumeric: "tabular-nums",
  letterSpacing: "0",
} as const

export const space = {
  xs: "4px",
  s: "8px",
  m: "12px",
  l: "16px",
  xl: "24px",
  xxl: "40px",
} as const

/** The width of the conversation column and the composer. */
export const COLUMN = "46rem"

/** Inline padding of the page at every width. */
export const GUTTER = "clamp(16px, 4vw, 24px)"

/** The one surface the in-chat components share. */
export const panel = {
  display: "flex",
  flexDirection: "column",
  gap: space.m,
  minWidth: 0,
  backgroundColor: tokens.colorNeutralBackground1,
  borderRadius: tokens.borderRadiusXLarge,
  // Paper on the stone ground: a faint ring and lift instead of a drawn border.
  boxShadow: `0 0 0 1px ${tokens.colorNeutralStroke3}, ${tokens.shadow2}`,
  paddingBlock: space.l,
  paddingInline: "20px",
} as const

/** A hairline on one logical side, in the longhands Griffel accepts. */
export function rule(side: "BlockStart" | "BlockEnd" | "InlineStart") {
  return {
    [`border${side}Width`]: "1px",
    [`border${side}Style`]: "solid",
    [`border${side}Color`]: tokens.colorNeutralStroke2,
  } as Record<string, string>
}
