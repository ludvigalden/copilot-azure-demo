import type { components } from "../api/schema"
import type { ChatEvent } from "./stream"

type Schemas = components["schemas"]
export type Activity = Schemas["Activity"]
export type UiComponent = Schemas["UiComponent"]
export type Source = Schemas["Source"]

/** One piece of an answer, in the order the run produced it. */
export type Segment =
  | { kind: "text"; id: string; text: string; streaming: boolean }
  | { kind: "ui"; id: string; component: UiComponent }

export type DraftState = "pending" | "submitting" | "confirmed" | "cancelled" | "expired"

export type TurnPhase = "streaming" | "done" | "interrupted" | "error" | "stopped"

export type Turn = {
  id: string
  question: string
  runId?: string
  phase: TurnPhase
  activities: Activity[]
  segments: Segment[]
  drafts: Record<string, DraftState>
  llmCalls?: number
  error?: { code?: string; message: string }
  startedAt: number
  finishedAt?: number
}

export type Conversation = {
  threadId?: string
  turns: Turn[]
}

export type Action =
  | { type: "ask"; turnId: string; question: string; at: number }
  | { type: "event"; turnId: string; event: ChatEvent; at: number }
  | { type: "stopped"; turnId: string; at: number }
  | { type: "failed"; turnId: string; message: string; at: number }
  | { type: "decide"; turnId: string; runId: string; state: DraftState }
  | { type: "resume"; turnId: string; at: number }
  | { type: "replace"; turnId: string; question: string; at: number }
  | { type: "local"; turnId: string; component: UiComponent; text?: string }
  | { type: "reset" }

export const emptyConversation: Conversation = { turns: [] }

function newTurn(id: string, question: string, at: number): Turn {
  return {
    id,
    question,
    phase: "streaming",
    activities: [],
    segments: [],
    drafts: {},
    startedAt: at,
  }
}

function updateTurn(state: Conversation, id: string, update: (turn: Turn) => Turn): Conversation {
  return {
    ...state,
    turns: state.turns.map((turn) => (turn.id === id ? update(turn) : turn)),
  }
}

/** Applies one contract event to a turn. Pure: the tests drive it directly. */
export function applyEvent(turn: Turn, event: ChatEvent, at: number): Turn {
  switch (event.type) {
    case "RUN_STARTED":
      return { ...turn, runId: turn.runId ?? event.runId, phase: "streaming" }
    case "RUN_FINISHED":
      return {
        ...turn,
        phase: event.outcome === "interrupt" ? "interrupted" : "done",
        llmCalls: event.llmCalls ?? turn.llmCalls,
        finishedAt: at,
        segments: turn.segments.map((s) => (s.kind === "text" ? { ...s, streaming: false } : s)),
      }
    case "RUN_ERROR": {
      const drafts = { ...turn.drafts }
      if (event.code === "draft_expired") {
        for (const [runId, state] of Object.entries(drafts)) {
          if (state === "submitting") drafts[runId] = "expired"
        }
      }
      return {
        ...turn,
        drafts,
        phase: event.code === "draft_expired" ? "done" : "error",
        error: { code: event.code, message: event.message },
        finishedAt: at,
      }
    }
    case "TEXT_MESSAGE_START":
      return {
        ...turn,
        segments: [
          ...turn.segments,
          { kind: "text", id: event.messageId, text: "", streaming: true },
        ],
      }
    case "TEXT_MESSAGE_CONTENT":
      return {
        ...turn,
        segments: turn.segments.map((s) =>
          s.kind === "text" && s.id === event.messageId ? { ...s, text: s.text + event.delta } : s,
        ),
      }
    case "TEXT_MESSAGE_END":
      return {
        ...turn,
        segments: turn.segments
          .map((s) =>
            s.kind === "text" && s.id === event.messageId ? { ...s, streaming: false } : s,
          )
          // A message that streamed nothing (a tool-only turn) leaves no gap.
          .filter((s) => s.kind !== "text" || s.text.trim() !== "" || s.id !== event.messageId),
      }
    case "CUSTOM":
      if (event.name === "activity") {
        const known = turn.activities.some((a) => a.id === event.value.id)
        return {
          ...turn,
          activities: known
            ? turn.activities.map((a) => (a.id === event.value.id ? event.value : a))
            : [...turn.activities, event.value],
        }
      }
      if (event.name === "ui") {
        const component = event.value
        const drafts =
          component.component === "ticket_draft"
            ? { ...turn.drafts, [component.runId]: "pending" as DraftState }
            : component.component === "ticket_created"
              ? markSubmitted(turn.drafts, "confirmed")
              : turn.drafts
        return {
          ...turn,
          drafts,
          segments: [
            ...turn.segments,
            { kind: "ui", id: `${component.component}-${turn.segments.length}`, component },
          ],
        }
      }
      return turn
    default:
      // Step and tool-call boundaries are mirrored by the activities.
      return turn
  }
}

function markSubmitted(
  drafts: Record<string, DraftState>,
  next: DraftState,
): Record<string, DraftState> {
  const out = { ...drafts }
  for (const [runId, state] of Object.entries(out)) {
    if (state === "submitting") out[runId] = next
  }
  return out
}

export function reduce(state: Conversation, action: Action): Conversation {
  switch (action.type) {
    case "ask":
      return {
        ...state,
        turns: [...state.turns, newTurn(action.turnId, action.question, action.at)],
      }
    case "replace":
      return updateTurn(state, action.turnId, () =>
        newTurn(action.turnId, action.question, action.at),
      )
    case "event": {
      const threadId =
        action.event.type === "RUN_STARTED" && !state.threadId
          ? action.event.threadId
          : state.threadId
      return {
        ...updateTurn(state, action.turnId, (turn) => applyEvent(turn, action.event, action.at)),
        threadId,
      }
    }
    case "resume":
      return updateTurn(state, action.turnId, (turn) => ({
        ...turn,
        phase: "streaming",
        error: undefined,
      }))
    case "stopped":
      return updateTurn(state, action.turnId, (turn) =>
        turn.phase === "streaming"
          ? {
              ...turn,
              phase: "stopped",
              finishedAt: action.at,
              activities: turn.activities.map((a) =>
                a.status === "running" ? { ...a, status: "error", detail: "stopped" } : a,
              ),
              segments: turn.segments.map((s) =>
                s.kind === "text" ? { ...s, streaming: false } : s,
              ),
            }
          : turn,
      )
    case "failed":
      return updateTurn(state, action.turnId, (turn) => ({
        ...turn,
        phase: "error",
        finishedAt: action.at,
        error: { message: action.message },
        drafts: markSubmitted(turn.drafts, "pending"),
      }))
    case "decide":
      return updateTurn(state, action.turnId, (turn) => ({
        ...turn,
        drafts: { ...turn.drafts, [action.runId]: action.state },
      }))
    case "local":
      // A result the interface produced itself, such as a ticket opened
      // directly after its draft expired.
      return updateTurn(state, action.turnId, (turn) => {
        const at = turn.segments.length
        const segments: Segment[] = [
          ...turn.segments,
          { kind: "ui", id: `${action.component.component}-${at}`, component: action.component },
        ]
        if (action.text) {
          segments.push({ kind: "text", id: `local-${at}`, text: action.text, streaming: false })
        }
        return { ...turn, segments }
      })
    case "reset":
      return emptyConversation
  }
}

/** The plain text of a turn's answer, for the next request's history. */
export function answerText(turn: Turn): string {
  return turn.segments
    .filter((s): s is Extract<Segment, { kind: "text" }> => s.kind === "text")
    .map((s) => s.text)
    .join("\n")
    .trim()
}

/** Earlier turns as the API's history: at most six exchanges, trimmed. */
export function historyOf(turns: Turn[]) {
  return turns
    .filter((t) => t.question && (t.phase === "done" || t.phase === "interrupted"))
    .slice(-6)
    .flatMap((t) => [
      { role: "user" as const, text: t.question.slice(0, 2000) },
      { role: "assistant" as const, text: answerText(t).slice(0, 2000) },
    ])
    .filter((t) => t.text)
}

/** The sources a turn cites, for its citation markers. */
export function sourcesOf(turn: Turn): Source[] {
  for (const segment of turn.segments) {
    if (segment.kind === "ui" && segment.component.component === "sources") {
      return segment.component.sources
    }
  }
  return []
}

/** Total wall time of a turn's finished steps. */
export function elapsedMs(turn: Turn): number | null {
  return turn.finishedAt ? turn.finishedAt - turn.startedAt : null
}
