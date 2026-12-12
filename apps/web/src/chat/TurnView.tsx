import { Button, MessageBar, MessageBarBody, makeStyles, tokens } from "@fluentui/react-components"
import { ArrowClockwise16Regular } from "@fluentui/react-icons"
import { space, type } from "../ui"
import { type Segment, sourcesOf, type Turn } from "./conversation"
import {
  AnswerText,
  Checklist,
  type DraftDecision,
  FollowUps,
  ProfileCard,
  ServiceStatus,
  SourceCards,
  Steps,
  TicketCreatedCard,
  TicketDraftForm,
  TicketTable,
} from "./parts"

const useStyles = makeStyles({
  turn: {
    display: "flex",
    flexDirection: "column",
    gap: space.l,
    minWidth: 0,
  },
  question: {
    alignSelf: "flex-end",
    maxWidth: "min(34rem, 85%)",
    margin: 0,
    paddingBlock: "10px",
    paddingInline: space.l,
    borderRadius: "18px",
    borderEndEndRadius: "6px",
    backgroundColor: tokens.colorNeutralBackground3,
    color: tokens.colorNeutralForeground1,
    whiteSpace: "pre-wrap",
    ...type.body,
  },
  reply: {
    display: "flex",
    flexDirection: "column",
    gap: space.l,
    minWidth: 0,
  },
  footer: {
    display: "flex",
    flexWrap: "wrap",
    gap: space.xs,
    alignItems: "center",
    marginBlockStart: `-${space.s}`,
  },
  action: {
    ...type.meta,
    minHeight: "28px",
    marginInlineStart: "-8px",
    paddingInline: "8px",
    color: tokens.colorNeutralForeground2,
  },
  muted: { ...type.meta, color: tokens.colorNeutralForeground2, margin: 0 },
})

/**
 * The reading order of a reply: the answer and its in-chat components as
 * they streamed, a draft after the sentence that introduces it, then the
 * sources the answer cites. What to ask next follows the turn's actions.
 */
function readingOrder(segments: Segment[]): Segment[] {
  const isUi = (segment: Segment, name: string) =>
    segment.kind === "ui" && segment.component.component === name
  const body = segments.filter((s) => !isUi(s, "sources") && !isUi(s, "follow_ups"))
  for (let i = 0; i < body.length - 1; i += 1) {
    const here = body[i]
    const next = body[i + 1]
    if (here && next && isUi(here, "ticket_draft") && next.kind === "text") {
      body[i] = next
      body[i + 1] = here
      i += 1
    }
  }
  return [...body, ...segments.filter((s) => isUi(s, "sources"))]
}

export function TurnView({
  turn,
  headingId,
  isLast,
  busy,
  onAsk,
  onRegenerate,
  onDecide,
  onOpenDirectly,
}: {
  turn: Turn
  headingId: string
  isLast: boolean
  busy: boolean
  onAsk: (text: string) => void
  onRegenerate: () => void
  onDecide: (runId: string, decision: DraftDecision) => void
  onOpenDirectly: (runId: string, decision: DraftDecision) => void
}) {
  const styles = useStyles()
  const sources = sourcesOf(turn)
  const streaming = turn.phase === "streaming"
  const hasReply = turn.segments.length > 0
  return (
    <div className={styles.turn}>
      <h2 id={headingId} className="visually-hidden">
        You asked: {turn.question}
      </h2>
      <p className={styles.question} aria-hidden="true">
        {turn.question}
      </p>
      <div className={styles.reply}>
        <Steps turn={turn} />
        {readingOrder(turn.segments).map((segment) => {
          if (segment.kind === "text") {
            return (
              <AnswerText
                key={segment.id}
                turnId={turn.id}
                text={segment.text}
                sources={sources}
                streaming={segment.streaming && streaming}
              />
            )
          }
          const component = segment.component
          switch (component.component) {
            case "sources":
              return <SourceCards key={segment.id} turnId={turn.id} sources={component.sources} />
            case "checklist":
              return (
                <Checklist
                  key={segment.id}
                  turnId={turn.id}
                  title={component.title}
                  steps={component.steps}
                  sourceIndex={component.sourceIndex}
                />
              )
            case "ticket_draft":
              return (
                <TicketDraftForm
                  key={segment.id}
                  draft={component}
                  state={turn.drafts[component.runId] ?? "pending"}
                  onDecide={(decision) => onDecide(component.runId, decision)}
                  onOpenDirectly={(decision) => onOpenDirectly(component.runId, decision)}
                />
              )
            case "ticket_created":
              return <TicketCreatedCard key={segment.id} ticket={component.ticket} />
            case "ticket_table":
              return (
                <TicketTable key={segment.id} tickets={component.tickets} scope={component.scope} />
              )
            case "profile_card":
              return <ProfileCard key={segment.id} card={component} />
            case "service_status":
              return <ServiceStatus key={segment.id} card={component} />
            default:
              return null
          }
        })}
        {streaming && !hasReply && turn.activities.length === 0 && (
          <p className={styles.muted}>Thinking…</p>
        )}
        {turn.phase === "stopped" && (
          <p className={styles.muted}>Stopped. The answer above is incomplete.</p>
        )}
        {turn.phase === "error" && turn.error && (
          <MessageBar intent="error">
            <MessageBarBody>{turn.error.message}</MessageBarBody>
          </MessageBar>
        )}
        {isLast && !streaming && turn.phase !== "interrupted" && (
          <div className={styles.footer}>
            <Button
              appearance="subtle"
              size="small"
              className={styles.action}
              icon={<ArrowClockwise16Regular />}
              disabled={busy}
              onClick={onRegenerate}
            >
              Regenerate
            </Button>
          </div>
        )}
        {isLast &&
          !streaming &&
          turn.segments.map((segment) =>
            segment.kind === "ui" && segment.component.component === "follow_ups" ? (
              <FollowUps
                key={segment.id}
                suggestions={segment.component.suggestions}
                disabled={busy}
                onPick={onAsk}
              />
            ) : null,
          )}
      </div>
    </div>
  )
}
