import { describe, expect, it } from "vitest"
import type { components } from "../api/schema"
import {
  answerText,
  applyEvent,
  type Conversation,
  elapsedMs,
  emptyConversation,
  historyOf,
  reduce,
  sourcesOf,
  type Turn,
} from "./conversation"

type ChatEvent = components["schemas"]["ChatEvent"]

const SOURCE = {
  index: 1,
  id: "vpn-0",
  title: "VPN",
  section: "Connect",
  url: "kb/vpn.md#connect",
  passage: "Open the client.",
}

function play(events: ChatEvent[], question = "How do I connect to the VPN?"): Conversation {
  let state = reduce(emptyConversation, { type: "ask", turnId: "t1", question, at: 1000 })
  events.forEach((event, i) => {
    state = reduce(state, { type: "event", turnId: "t1", event, at: 1000 + (i + 1) * 10 })
  })
  return state
}

const turnOf = (state: Conversation): Turn => state.turns[0] as Turn

const ANSWER: ChatEvent[] = [
  { type: "RUN_STARTED", threadId: "th", runId: "r1" },
  {
    type: "CUSTOM",
    name: "activity",
    value: { id: "a1", kind: "search", label: "Searching", status: "running" },
  },
  { type: "STEP_STARTED", stepName: "search" },
  {
    type: "CUSTOM",
    name: "activity",
    value: { id: "a1", kind: "search", label: "Searching", status: "done", count: 3 },
  },
  { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
  { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Open the " },
  { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "client [1]." },
  { type: "TEXT_MESSAGE_END", messageId: "m1" },
  { type: "CUSTOM", name: "ui", value: { component: "sources", sources: [SOURCE] } },
  { type: "RUN_FINISHED", threadId: "th", runId: "r1", outcome: "success", llmCalls: 4 },
]

describe("the conversation reducer", () => {
  it("builds a finished turn from the run's events", () => {
    const state = play(ANSWER)
    const turn = turnOf(state)
    expect(state.threadId).toBe("th")
    expect(turn.runId).toBe("r1")
    expect(turn.phase).toBe("done")
    expect(turn.llmCalls).toBe(4)
    // A later update of an activity replaces the earlier one.
    expect(turn.activities).toEqual([
      { id: "a1", kind: "search", label: "Searching", status: "done", count: 3 },
    ])
    expect(answerText(turn)).toBe("Open the client [1].")
    expect(turn.segments.map((s) => s.kind)).toEqual(["text", "ui"])
    expect(sourcesOf(turn)).toEqual([SOURCE])
    expect(elapsedMs(turn)).toBe(100)
  })

  it("streams text into an open segment and drops an empty one", () => {
    const open = turnOf(play(ANSWER.slice(0, 6)))
    expect(open.phase).toBe("streaming")
    expect(open.segments).toEqual([{ kind: "text", id: "m1", text: "Open the ", streaming: true }])
    const empty = turnOf(
      play([
        { type: "TEXT_MESSAGE_START", messageId: "m0", role: "assistant" },
        { type: "TEXT_MESSAGE_END", messageId: "m0" },
      ]),
    )
    expect(empty.segments).toEqual([])
  })

  it("keeps the first thread id of a conversation", () => {
    let state = play(ANSWER)
    state = reduce(state, { type: "ask", turnId: "t2", question: "And on a phone?", at: 2000 })
    state = reduce(state, {
      type: "event",
      turnId: "t2",
      event: { type: "RUN_STARTED", threadId: "other", runId: "r2" },
      at: 2001,
    })
    expect(state.threadId).toBe("th")
  })

  it("marks an interrupted run and a pending draft, then confirms it", () => {
    let state = play([
      { type: "RUN_STARTED", threadId: "th", runId: "r1" },
      {
        type: "CUSTOM",
        name: "ui",
        value: {
          component: "ticket_draft",
          runId: "r1",
          shortDescription: "VPN down",
          urgency: "high",
          caller: { displayName: "Jane", email: "jane@contoso.com" },
          system: "table_storage",
        },
      },
      { type: "RUN_FINISHED", threadId: "th", runId: "r1", outcome: "interrupt" },
    ])
    expect(turnOf(state).phase).toBe("interrupted")
    expect(turnOf(state).drafts).toEqual({ r1: "pending" })
    state = reduce(state, { type: "decide", turnId: "t1", runId: "r1", state: "submitting" })
    state = reduce(state, { type: "resume", turnId: "t1", at: 2000 })
    expect(turnOf(state).phase).toBe("streaming")
    state = reduce(state, {
      type: "event",
      turnId: "t1",
      event: {
        type: "CUSTOM",
        name: "ui",
        value: {
          component: "ticket_created",
          ticket: {
            number: "IT-20261212-ABCD",
            shortDescription: "VPN down",
            caller: { displayName: "Jane", email: "jane@contoso.com" },
            createdAt: "2026-12-12T12:00:00Z",
            status: "new",
            urgency: "high",
          },
        },
      },
      at: 2010,
    })
    expect(turnOf(state).drafts).toEqual({ r1: "confirmed" })
  })

  it("expires a submitting draft on draft_expired without failing the turn", () => {
    const turn: Turn = {
      ...turnOf(play([])),
      drafts: { r1: "submitting" },
    }
    const after = applyEvent(
      turn,
      { type: "RUN_ERROR", message: "Expired.", code: "draft_expired" },
      5,
    )
    expect(after.drafts).toEqual({ r1: "expired" })
    expect(after.phase).toBe("done")
    expect(after.error).toEqual({ code: "draft_expired", message: "Expired." })
    const failed = applyEvent(turn, { type: "RUN_ERROR", message: "Down.", code: "failed" }, 5)
    expect(failed.phase).toBe("error")
    expect(failed.drafts).toEqual({ r1: "submitting" })
  })

  it("returns a submitting draft to pending when the request fails", () => {
    let state = play([])
    state = reduce(state, { type: "decide", turnId: "t1", runId: "r1", state: "submitting" })
    state = reduce(state, { type: "failed", turnId: "t1", message: "No.", at: 3000 })
    expect(turnOf(state).phase).toBe("error")
    expect(turnOf(state).drafts).toEqual({ r1: "pending" })
    expect(turnOf(state).error).toEqual({ message: "No." })
  })

  it("stops a streaming turn and marks its running steps", () => {
    let state = play(ANSWER.slice(0, 6))
    state = reduce(state, { type: "stopped", turnId: "t1", at: 4000 })
    const turn = turnOf(state)
    expect(turn.phase).toBe("stopped")
    expect(turn.segments.every((s) => s.kind !== "text" || !s.streaming)).toBe(true)
    // A finished turn is not reopened by a late stop.
    const done = play(ANSWER)
    expect(reduce(done, { type: "stopped", turnId: "t1", at: 5000 })).toEqual(done)
    const running = reduce(play(ANSWER.slice(0, 2)), { type: "stopped", turnId: "t1", at: 1 })
    expect(turnOf(running).activities[0]).toMatchObject({ status: "error", detail: "stopped" })
  })

  it("replaces a turn for a regenerate and appends local results", () => {
    let state = reduce(play(ANSWER), {
      type: "replace",
      turnId: "t1",
      question: "How do I connect to the VPN?",
      at: 9000,
    })
    expect(turnOf(state).segments).toEqual([])
    expect(turnOf(state).startedAt).toBe(9000)
    state = reduce(state, {
      type: "local",
      turnId: "t1",
      component: { component: "follow_ups", suggestions: ["More?"] },
      text: "Done.",
    })
    expect(turnOf(state).segments.map((s) => s.kind)).toEqual(["ui", "text"])
    expect(reduce(state, { type: "reset" })).toEqual(emptyConversation)
  })

  it("sends only answered turns as history, at most six exchanges", () => {
    const turns: Turn[] = Array.from({ length: 8 }, (_, i) => ({
      ...turnOf(play(ANSWER, `Question ${i}`)),
      id: `t${i}`,
    }))
    turns.push({ ...turnOf(play(ANSWER.slice(0, 3))), id: "streaming" })
    const history = historyOf(turns)
    expect(history).toHaveLength(12)
    expect(history[0]).toEqual({ role: "user", text: "Question 2" })
    expect(history[1]).toEqual({ role: "assistant", text: "Open the client [1]." })
  })
})
