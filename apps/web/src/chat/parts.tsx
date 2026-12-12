import {
  Avatar,
  Badge,
  Button,
  Field,
  Input,
  Link,
  makeStyles,
  mergeClasses,
  Radio,
  RadioGroup,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Textarea,
  tokens,
} from "@fluentui/react-components"
import {
  CheckmarkCircle16Filled,
  ChevronDown12Regular,
  ChevronUp12Regular,
  DismissCircle16Filled,
  Open12Regular,
} from "@fluentui/react-icons"
import { type FormEvent, Fragment, type ReactNode, useId, useState } from "react"
import type { components } from "../api/schema"
import { mono, panel, rule, space, type } from "../ui"
import { type Activity, type DraftState, elapsedMs, type Source, type Turn } from "./conversation"

type Schemas = components["schemas"]
type Ticket = Schemas["Ticket"]
type Urgency = Schemas["Urgency"]

const focusRing = {
  outlineWidth: "2px",
  outlineStyle: "solid",
  outlineColor: tokens.colorStrokeFocus2,
  outlineOffset: "2px",
} as const

const reduceMotion = {
  "@media (prefers-reduced-motion: reduce)": {
    animationName: "none",
    animationDuration: "0s",
    "&::before, &::after": { animationName: "none", animationDuration: "0s" },
  },
} as const

const bareList = { listStyleType: "none", margin: 0, padding: 0 } as const

const useStyles = makeStyles({
  // A radio's indicator carries 8px of margin; pull the row back to the field edge.
  radios: { marginInlineStart: "-8px" },
  panel,
  head: {
    display: "flex",
    alignItems: "center",
    gap: space.s,
    minWidth: 0,
  },
  title: {
    margin: 0,
    ...type.label,
    fontWeight: tokens.fontWeightSemibold,
    color: tokens.colorNeutralForeground1,
  },
  meta: { ...type.meta, color: tokens.colorNeutralForeground2, margin: 0 },
  micro: { ...type.micro, color: tokens.colorNeutralForeground2 },
  push: { marginInlineStart: "auto" },
  done: { color: tokens.colorPaletteGreenForeground1, flexShrink: 0 },
  failed: { color: tokens.colorPaletteRedForeground1, flexShrink: 0 },
  reduceMotion,

  // Steps: one quiet line, the detail on demand.
  steps: { display: "flex", flexDirection: "column", gap: space.s, minWidth: 0 },
  stepsToggle: {
    alignSelf: "flex-start",
    display: "inline-flex",
    alignItems: "center",
    gap: "6px",
    minHeight: "28px",
    padding: 0,
    border: "none",
    background: "none",
    cursor: "pointer",
    fontFamily: "inherit",
    ...type.meta,
    color: tokens.colorNeutralForeground2,
    borderRadius: tokens.borderRadiusMedium,
    "&:hover": { color: tokens.colorNeutralForeground1 },
    "&:focus-visible": focusRing,
  },
  stepList: {
    ...bareList,
    "&[hidden]": { display: "none" },
    display: "flex",
    flexDirection: "column",
    gap: "6px",
    paddingInlineStart: space.m,
    ...rule("InlineStart"),
    marginInlineStart: "7px",
  },
  step: {
    display: "grid",
    gridTemplateColumns: "16px minmax(0, 1fr) auto",
    columnGap: space.s,
    alignItems: "start",
    ...type.meta,
  },
  stepIcon: { display: "flex", paddingBlockStart: "2px" },
  stepLabel: { color: tokens.colorNeutralForeground1 },
  stepDetail: { display: "block", color: tokens.colorNeutralForeground2 },
  stepTime: {
    ...mono,
    ...type.micro,
    lineHeight: "20px",
    color: tokens.colorNeutralForeground3,
    whiteSpace: "nowrap",
  },
  queries: { display: "flex", flexWrap: "wrap", gap: space.xs, marginBlockStart: space.xs },
  query: {
    ...type.micro,
    color: tokens.colorNeutralForeground2,
    backgroundColor: tokens.colorNeutralBackground3,
    borderRadius: tokens.borderRadiusMedium,
    paddingBlock: "2px",
    paddingInline: "6px",
  },

  // Answer text
  answer: {
    margin: 0,
    whiteSpace: "pre-wrap",
    ...type.body,
    color: tokens.colorNeutralForeground1,
  },
  caret: {
    display: "inline-block",
    width: "2px",
    height: "1.1em",
    marginInlineStart: "2px",
    verticalAlign: "-0.15em",
    backgroundColor: tokens.colorBrandForeground1,
    "@media (prefers-reduced-motion: no-preference)": {
      animationName: { "0%": { opacity: 1 }, "50%": { opacity: 0 }, "100%": { opacity: 1 } },
      animationDuration: "1s",
      animationIterationCount: "infinite",
    },
  },
  cite: {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    minWidth: "18px",
    height: "18px",
    marginInlineStart: "3px",
    paddingInline: "5px",
    borderRadius: "9px",
    backgroundColor: tokens.colorBrandBackground2,
    color: tokens.colorBrandForeground2,
    ...type.micro,
    fontSize: "11px",
    fontWeight: tokens.fontWeightSemibold,
    fontVariantNumeric: "tabular-nums",
    textDecorationLine: "none",
    verticalAlign: "2px",
    "&:hover": { backgroundColor: tokens.colorBrandBackground2Hover },
    "&:focus-visible": focusRing,
  },

  // Sources: a compact numbered list under the answer.
  sources: { display: "flex", flexDirection: "column", gap: space.s, minWidth: 0 },
  sourceList: { ...bareList, ...rule("BlockStart") },
  source: {
    display: "grid",
    gridTemplateColumns: "20px minmax(0, 1fr)",
    columnGap: space.m,
    paddingBlock: "10px",
    ...rule("BlockEnd"),
    scrollMarginBlock: space.xl,
    borderRadius: tokens.borderRadiusMedium,
    "&:focus-visible": focusRing,
  },
  sourceNumber: {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    width: "20px",
    height: "20px",
    marginBlockStart: "1px",
    borderRadius: "10px",
    backgroundColor: tokens.colorBrandBackground2,
    color: tokens.colorBrandForeground2,
    fontSize: "11px",
    lineHeight: "20px",
    fontWeight: tokens.fontWeightSemibold,
  },
  sourceHead: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "baseline",
    columnGap: space.s,
    ...type.label,
  },
  sourceTitle: { fontWeight: tokens.fontWeightSemibold, color: tokens.colorNeutralForeground1 },
  sourceSection: { color: tokens.colorNeutralForeground2 },
  external: { marginInlineStart: "3px", verticalAlign: "-1px" },
  passage: {
    gridColumnStart: 2,
    marginBlockStart: "2px",
    ...type.meta,
    color: tokens.colorNeutralForeground2,
    display: "-webkit-box",
    WebkitLineClamp: "2",
    WebkitBoxOrient: "vertical",
    overflow: "hidden",
  },

  // Checklist
  checklist: {
    ...bareList,
    counterReset: "step",
    display: "flex",
    flexDirection: "column",
    gap: "10px",
  },
  checkItem: {
    display: "grid",
    gridTemplateColumns: "22px minmax(0, 1fr)",
    columnGap: space.m,
    ...type.label,
    lineHeight: "22px",
    color: tokens.colorNeutralForeground1,
    counterIncrement: "step",
    "&::before": {
      content: "counter(step)",
      display: "inline-flex",
      alignItems: "center",
      justifyContent: "center",
      width: "22px",
      height: "22px",
      borderRadius: "11px",
      backgroundColor: tokens.colorBrandBackground2,
      color: tokens.colorBrandForeground2,
      fontFamily: tokens.fontFamilyMonospace,
      fontSize: "12px",
      fontWeight: tokens.fontWeightSemibold,
    },
  },

  // Forms
  form: { display: "flex", flexDirection: "column", gap: space.l },
  footer: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: space.s,
    paddingBlockStart: space.m,
    ...rule("BlockStart"),
  },
  outcome: {
    display: "flex",
    alignItems: "center",
    gap: space.s,
    ...type.meta,
    color: tokens.colorNeutralForeground2,
    margin: 0,
  },

  // Facts (ticket, profile)
  facts: {
    display: "grid",
    gridTemplateColumns: "6.5rem minmax(0, 1fr)",
    columnGap: space.m,
    rowGap: "6px",
    margin: 0,
    ...type.label,
    "& dt": { color: tokens.colorNeutralForeground2 },
    "& dd": { margin: 0, color: tokens.colorNeutralForeground1, overflowWrap: "anywhere" },
  },

  // Tables
  scroller: {
    overflowX: "auto",
    maxWidth: "100%",
    borderRadius: tokens.borderRadiusMedium,
    "&:focus-visible": focusRing,
  },
  table: { ...type.label, tableLayout: "auto" },
  th: {
    ...type.micro,
    fontWeight: tokens.fontWeightSemibold,
    color: tokens.colorNeutralForeground2,
  },
  number: {
    ...mono,
    fontWeight: tokens.fontWeightMedium,
    whiteSpace: "nowrap",
  },
  nowrap: { whiteSpace: "nowrap" },

  // Profile
  person: { display: "flex", alignItems: "center", gap: space.m, minWidth: 0 },
  personName: { display: "flex", flexDirection: "column", minWidth: 0 },

  // Service status
  services: { ...bareList, ...rule("BlockStart") },
  service: {
    display: "grid",
    gridTemplateColumns: "minmax(0, 1fr) auto",
    columnGap: space.m,
    alignItems: "center",
    paddingBlock: "10px",
    ...rule("BlockEnd"),
  },

  // Follow-ups
  followUps: { display: "flex", flexDirection: "column", gap: space.s },
  chips: { display: "flex", flexWrap: "wrap", gap: space.s },
  chip: {
    minHeight: "32px",
    ...type.meta,
    fontWeight: tokens.fontWeightRegular,
    textAlign: "start",
  },
})

// --- Steps ---------------------------------------------------------------------

function formatMs(ms: number): string {
  return ms < 1000 ? `${Math.max(0, Math.round(ms))} ms` : `${(ms / 1000).toFixed(1)} s`
}

function StepIcon({ status }: { status: Activity["status"] }) {
  const styles = useStyles()
  if (status === "running") {
    return (
      <Spinner
        size="extra-tiny"
        aria-hidden="true"
        spinner={{ className: styles.reduceMotion }}
        spinnerTail={{ className: styles.reduceMotion }}
      />
    )
  }
  return status === "done" ? (
    <CheckmarkCircle16Filled className={styles.done} aria-hidden="true" />
  ) : (
    <DismissCircle16Filled className={styles.failed} aria-hidden="true" />
  )
}

const STATUS_WORD: Record<Activity["status"], string> = {
  running: "in progress",
  done: "done",
  error: "failed",
}

/** The visible pipeline: what the assistant did, with counts and timings. */
export function Steps({ turn }: { turn: Turn }) {
  const styles = useStyles()
  const listId = useId()
  const [override, setOverride] = useState<boolean | null>(null)
  const live = turn.phase === "streaming"
  const expanded = override ?? live
  if (turn.activities.length === 0) return null
  const elapsed = elapsedMs(turn)
  const total = elapsed == null ? null : formatMs(elapsed)
  const summary = [
    `${turn.activities.length} ${turn.activities.length === 1 ? "step" : "steps"}`,
    total,
    turn.llmCalls != null
      ? `${turn.llmCalls} model ${turn.llmCalls === 1 ? "call" : "calls"}`
      : null,
  ]
    .filter(Boolean)
    .join(" · ")
  return (
    <div className={styles.steps}>
      <button
        type="button"
        className={styles.stepsToggle}
        aria-expanded={expanded}
        aria-controls={listId}
        onClick={() => setOverride(!expanded)}
      >
        {live ? "Working" : "How I answered"}: {summary}
        {expanded ? (
          <ChevronUp12Regular aria-hidden="true" />
        ) : (
          <ChevronDown12Regular aria-hidden="true" />
        )}
      </button>
      <ol id={listId} className={styles.stepList} hidden={!expanded} aria-label="Steps">
        {turn.activities.map((activity) => (
          <li key={activity.id} className={styles.step}>
            <span className={styles.stepIcon}>
              <StepIcon status={activity.status} />
            </span>
            <span>
              <span className={styles.stepLabel}>{activity.label}</span>
              <span className="visually-hidden"> ({STATUS_WORD[activity.status]})</span>
              {activity.detail && <span className={styles.stepDetail}>{activity.detail}</span>}
              {activity.queries && activity.queries.length > 0 && (
                <span className={styles.queries}>
                  {activity.queries.map((query) => (
                    <span key={query} className={styles.query}>
                      {query}
                    </span>
                  ))}
                </span>
              )}
            </span>
            <span className={styles.stepTime}>
              {activity.durationMs != null ? formatMs(activity.durationMs) : ""}
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

// --- Answer text with citation markers --------------------------------------------

function sourceAnchor(turnId: string, index: number): string {
  return `${turnId}-source-${index}`
}

/** The answer, with each [n] turned into a link to source n. */
export function AnswerText({
  turnId,
  text,
  sources,
  streaming,
}: {
  turnId: string
  text: string
  sources: Source[]
  streaming: boolean
}) {
  const styles = useStyles()
  const parts: ReactNode[] = []
  const pattern = /\[(\d+)\]/g
  let last = 0
  for (const match of text.matchAll(pattern)) {
    const index = Number(match[1])
    const source = sources.find((s) => s.index === index)
    if (!source) continue
    // The marker hugs the word before it: drop the space the model left.
    parts.push(text.slice(last, match.index).replace(/[ \t]+$/, ""))
    parts.push(
      <a
        key={`${match.index}-${index}`}
        className={styles.cite}
        href={`#${sourceAnchor(turnId, index)}`}
        aria-label={`Source ${index}: ${source.title}, ${source.section}`}
        onClick={(event) => {
          const target = document.getElementById(sourceAnchor(turnId, index))
          if (!target) return
          event.preventDefault()
          target.focus()
          target.scrollIntoView?.({ block: "nearest" })
        }}
      >
        {index}
      </a>,
    )
    last = (match.index ?? 0) + match[0].length
  }
  parts.push(text.slice(last))
  return (
    <p className={styles.answer}>
      {parts.map((part, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the parts of one string, in order
        <Fragment key={i}>{part}</Fragment>
      ))}
      {streaming && <span className={styles.caret} aria-hidden="true" />}
    </p>
  )
}

// --- Sources ------------------------------------------------------------------------

/** Passage text without Markdown emphasis, its lines joined. */
function plain(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*_`]/g, "")
    .replace(/\s*\n\s*/g, " ")
    .trim()
}

export function SourceCards({ turnId, sources }: { turnId: string; sources: Source[] }) {
  const styles = useStyles()
  const headingId = useId()
  return (
    <section className={styles.sources} aria-labelledby={headingId}>
      <h3 id={headingId} className={styles.meta}>
        Sources
      </h3>
      <ol className={styles.sourceList}>
        {sources.map((source) => (
          <li
            key={source.id}
            id={sourceAnchor(turnId, source.index)}
            tabIndex={-1}
            className={styles.source}
            aria-label={`Source ${source.index}: ${source.title}, ${source.section}`}
          >
            <span className={styles.sourceNumber} aria-hidden="true">
              {source.index}
            </span>
            <span className={styles.sourceHead}>
              {source.url.startsWith("http") ? (
                <Link
                  href={source.url}
                  target="_blank"
                  rel="noreferrer"
                  className={styles.sourceTitle}
                >
                  {source.title}
                  <Open12Regular className={styles.external} aria-label="(opens in a new tab)" />
                </Link>
              ) : (
                <span className={styles.sourceTitle}>{source.title}</span>
              )}
              {source.section && <span className={styles.sourceSection}>{source.section}</span>}
            </span>
            <span className={styles.passage}>{plain(source.passage)}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

// --- Checklist ----------------------------------------------------------------------

export function Checklist({
  turnId,
  title,
  steps,
  sourceIndex,
}: {
  turnId: string
  title: string
  steps: string[]
  sourceIndex: number
}) {
  const styles = useStyles()
  const headingId = useId()
  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.head}>
        <h3 id={headingId} className={styles.title}>
          <span className="visually-hidden">Steps: </span>
          {title}
        </h3>
        <Link
          href={`#${sourceAnchor(turnId, sourceIndex)}`}
          className={mergeClasses(styles.meta, styles.push)}
        >
          From source {sourceIndex}
        </Link>
      </div>
      <ol className={styles.checklist}>
        {steps.map((step) => (
          <li key={step} className={styles.checkItem}>
            <span>{step}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

// --- Tickets --------------------------------------------------------------------------

const URGENCY_SHORT: Record<Urgency, string> = { low: "Low", normal: "Normal", high: "High" }

const STATUS_LABEL: Record<Ticket["status"], string> = {
  new: "New",
  in_progress: "In progress",
  on_hold: "On hold",
  resolved: "Resolved",
  closed: "Closed",
}

export type DraftDecision = {
  action: "confirm" | "cancel"
  shortDescription: string
  description: string
  urgency: Urgency
}

/** The human-in-the-loop form: nothing is created until Confirm. */
export function TicketDraftForm({
  draft,
  state,
  onDecide,
  onOpenDirectly,
}: {
  draft: Schemas["TicketDraftUi"]
  state: DraftState
  onDecide: (decision: DraftDecision) => void
  onOpenDirectly: (decision: DraftDecision) => void
}) {
  const styles = useStyles()
  const headingId = useId()
  const [summary, setSummary] = useState(draft.shortDescription)
  const [description, setDescription] = useState(draft.description ?? "")
  const [urgency, setUrgency] = useState<Urgency>(draft.urgency)
  const editable = state === "pending" || state === "expired"
  const decision = (action: DraftDecision["action"]): DraftDecision => ({
    action,
    shortDescription: summary.trim(),
    description: description.trim(),
    urgency,
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!summary.trim()) return
    if (state === "expired") onOpenDirectly(decision("confirm"))
    else onDecide(decision("confirm"))
  }
  const system = draft.system === "servicenow" ? "ServiceNow" : "the service desk queue"

  // Decided: the form has done its job and folds into one line; the
  // ticket itself (or nothing) follows in the conversation.
  if (state === "confirmed" || state === "cancelled") {
    return (
      <section aria-labelledby={headingId}>
        <h3 id={headingId} className="visually-hidden">
          Ticket draft
        </h3>
        <p className={styles.outcome}>
          {state === "confirmed" ? (
            <CheckmarkCircle16Filled className={styles.done} aria-hidden="true" />
          ) : (
            <DismissCircle16Filled aria-hidden="true" />
          )}
          {state === "confirmed"
            ? "Confirmed. The ticket is open."
            : "Cancelled. No ticket was opened."}
        </p>
      </section>
    )
  }

  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.head}>
        <h3 id={headingId} className={styles.title}>
          Ticket draft
        </h3>
        <Badge appearance="tint" color="informative" className={styles.push}>
          Not sent yet
        </Badge>
      </div>
      <p className={styles.meta}>
        Check the details. Nothing is sent to {system} until you confirm. Caller:{" "}
        {draft.caller.displayName}.
      </p>
      <form className={styles.form} onSubmit={submit} aria-labelledby={headingId}>
        <Field label="Short description" required>
          <Input
            value={summary}
            maxLength={160}
            disabled={!editable}
            onChange={(_, data) => setSummary(data.value)}
          />
        </Field>
        <Field label="Details">
          <Textarea
            value={description}
            maxLength={4000}
            rows={3}
            resize="vertical"
            disabled={!editable}
            onChange={(_, data) => setDescription(data.value)}
          />
        </Field>
        <Field
          label="Urgency"
          hint="High: you cannot work. Normal: broken, with a workaround. Low: it can wait."
        >
          <RadioGroup
            className={styles.radios}
            layout="horizontal"
            value={urgency}
            disabled={!editable}
            onChange={(_, data) => setUrgency(data.value as Urgency)}
          >
            {(Object.keys(URGENCY_SHORT) as Urgency[]).map((value) => (
              <Radio key={value} value={value} label={URGENCY_SHORT[value]} />
            ))}
          </RadioGroup>
        </Field>
        {state === "expired" && (
          <p role="alert" className={styles.meta}>
            This draft expired on the server. You can still open the ticket directly.
          </p>
        )}
        <div className={styles.footer}>
          {editable ? (
            <>
              <Button type="submit" appearance="primary" disabled={!summary.trim()}>
                {state === "expired" ? "Open the ticket directly" : "Confirm and open ticket"}
              </Button>
              {state === "pending" && (
                <Button appearance="subtle" onClick={() => onDecide(decision("cancel"))}>
                  Cancel
                </Button>
              )}
            </>
          ) : (
            // The composer's status region announces the run; this line is
            // only what a sighted reader sees beside the form.
            <p className={styles.outcome}>
              <Spinner
                size="extra-tiny"
                aria-hidden="true"
                spinner={{ className: styles.reduceMotion }}
                spinnerTail={{ className: styles.reduceMotion }}
              />
              Sending your decision…
            </p>
          )}
        </div>
      </form>
    </section>
  )
}

export function TicketCreatedCard({ ticket }: { ticket: Ticket }) {
  const styles = useStyles()
  const headingId = useId()
  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.head}>
        <CheckmarkCircle16Filled className={styles.done} aria-hidden="true" />
        <h3 id={headingId} className={styles.title}>
          Ticket <span className={styles.number}>{ticket.number}</span> opened
        </h3>
        <Badge appearance="tint" color="brand" className={styles.push}>
          {STATUS_LABEL[ticket.status]}
        </Badge>
      </div>
      <dl className={styles.facts}>
        <dt>Summary</dt>
        <dd>{ticket.shortDescription}</dd>
        <dt>Urgency</dt>
        <dd>{URGENCY_SHORT[ticket.urgency]}</dd>
        <dt>Caller</dt>
        <dd>{ticket.caller.displayName}</dd>
      </dl>
      {ticket.url && (
        <Link href={ticket.url} target="_blank" rel="noreferrer" className={styles.meta}>
          Open in ServiceNow <Open12Regular aria-label="(opens in a new tab)" />
        </Link>
      )}
    </section>
  )
}

function formatDate(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })
}

export function TicketTable({
  tickets,
  scope,
}: {
  tickets: Ticket[]
  scope: Schemas["TicketTableUi"]["scope"]
}) {
  const styles = useStyles()
  const headingId = useId()
  const title = scope === "guest_session" ? "Tickets opened in this browser" : "Your tickets"
  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.head}>
        <h3 id={headingId} className={styles.title}>
          {title}
        </h3>
        {tickets.length > 0 && (
          <span className={mergeClasses(styles.meta, styles.push)}>
            {tickets.length} {tickets.length === 1 ? "ticket" : "tickets"}
          </span>
        )}
      </div>
      {tickets.length === 0 ? (
        <p className={styles.meta}>No tickets yet.</p>
      ) : (
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable for keyboard users
        <section className={styles.scroller} tabIndex={0} aria-label="Ticket list, scrollable">
          <Table size="small" aria-labelledby={headingId} className={styles.table}>
            <TableHeader>
              <TableRow>
                <TableHeaderCell className={styles.th}>Number</TableHeaderCell>
                <TableHeaderCell className={styles.th}>Summary</TableHeaderCell>
                <TableHeaderCell className={styles.th}>Status</TableHeaderCell>
                <TableHeaderCell className={styles.th}>Urgency</TableHeaderCell>
                <TableHeaderCell className={styles.th}>Opened</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {tickets.map((ticket) => (
                <TableRow key={ticket.number}>
                  <TableCell>
                    {ticket.url ? (
                      <Link
                        href={ticket.url}
                        target="_blank"
                        rel="noreferrer"
                        className={styles.number}
                      >
                        {ticket.number}
                      </Link>
                    ) : (
                      <span className={styles.number}>{ticket.number}</span>
                    )}
                  </TableCell>
                  <TableCell>{ticket.shortDescription}</TableCell>
                  <TableCell>
                    <Badge
                      appearance="tint"
                      color={ticket.status === "new" ? "brand" : "informative"}
                    >
                      {STATUS_LABEL[ticket.status]}
                    </Badge>
                  </TableCell>
                  <TableCell>{URGENCY_SHORT[ticket.urgency]}</TableCell>
                  <TableCell className={styles.nowrap}>{formatDate(ticket.createdAt)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}
    </section>
  )
}

// --- Profile ------------------------------------------------------------------------

const ORIGIN_NOTE: Record<Schemas["ProfileCardUi"]["origin"], string> = {
  directory: "From the company directory (Microsoft Graph).",
  guest: "You are not signed in, so there is no directory profile to show.",
  development: "Sample profile from the local stand-in directory.",
}

export function ProfileCard({ card }: { card: Schemas["ProfileCardUi"] }) {
  const styles = useStyles()
  const headingId = useId()
  const { profile } = card
  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.person}>
        <Avatar name={profile.displayName} size={40} aria-hidden="true" />
        <div className={styles.personName}>
          <h3 id={headingId} className={styles.title}>
            {profile.displayName}
          </h3>
          <span className={styles.meta}>{profile.email}</span>
        </div>
        {card.origin === "development" && (
          <Badge appearance="tint" color="warning" className={styles.push}>
            Demo data
          </Badge>
        )}
      </div>
      {(profile.department || profile.manager) && (
        <dl className={styles.facts}>
          {profile.department && (
            <>
              <dt>Department</dt>
              <dd>{profile.department}</dd>
            </>
          )}
          {profile.manager && (
            <>
              <dt>Manager</dt>
              <dd>
                {profile.manager.displayName} ({profile.manager.email})
              </dd>
            </>
          )}
        </dl>
      )}
      <p className={styles.micro}>{ORIGIN_NOTE[card.origin]}</p>
    </section>
  )
}

// --- Service status (demo data) ----------------------------------------------------------

const HEALTH: Record<
  Schemas["ServiceHealth"]["status"],
  { label: string; color: "success" | "warning" | "danger" }
> = {
  operational: { label: "Operational", color: "success" },
  degraded: { label: "Degraded", color: "warning" },
  outage: { label: "Outage", color: "danger" },
}

export function ServiceStatus({ card }: { card: Schemas["ServiceStatusUi"] }) {
  const styles = useStyles()
  const headingId = useId()
  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <div className={styles.head}>
        <h3 id={headingId} className={styles.title}>
          Service status
        </h3>
        {card.demoData && (
          <Badge appearance="tint" color="warning" className={styles.push}>
            Demo data
          </Badge>
        )}
      </div>
      <ul className={styles.services}>
        {card.services.map((service) => (
          <li key={service.service} className={styles.service}>
            <span>
              <span className={styles.sourceTitle}>{service.service}</span>
              <span className={mergeClasses(styles.meta, styles.stepDetail)}>
                {service.summary}
              </span>
            </span>
            <Badge appearance="tint" color={HEALTH[service.status].color}>
              {HEALTH[service.status].label}
            </Badge>
          </li>
        ))}
      </ul>
      {card.demoData && (
        <p className={styles.micro}>
          Simulated: this demo has no live service-health feed, so these statuses are fixed sample
          data.
        </p>
      )}
    </section>
  )
}

// --- Follow-ups ------------------------------------------------------------------------

export function FollowUps({
  suggestions,
  disabled,
  onPick,
}: {
  suggestions: string[]
  disabled: boolean
  onPick: (text: string) => void
}) {
  const styles = useStyles()
  const headingId = useId()
  return (
    <section className={styles.followUps} aria-labelledby={headingId}>
      <h3 id={headingId} className={styles.meta}>
        Ask next
      </h3>
      <div className={styles.chips}>
        {suggestions.map((suggestion) => (
          <Button
            key={suggestion}
            shape="circular"
            className={styles.chip}
            disabled={disabled}
            onClick={() => onPick(suggestion)}
          >
            {suggestion}
          </Button>
        ))}
      </div>
    </section>
  )
}
