// @vitest-environment jsdom
// test-support must load before the app graph: it installs the absolutizing
// Request and the recording fetch that openapi-fetch's createClient captures
// at client creation. See test-support.ts.
import "./test-support"
import { FluentProvider } from "@fluentui/react-components"
import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { App } from "./App"
import { api, ReauthRequiredError } from "./api/client"
import type { components } from "./api/schema"
import { API_ORIGIN, clearFetchLog, fetchLog, setFetchImpl } from "./test-support"

/** A button's accessible name, as a person using a screen reader hears it. */
const nameOf = (button: HTMLButtonElement) =>
  (button.getAttribute("aria-label") ?? button.textContent ?? "").trim()

import { appTheme } from "./theme"

// jsdom has no ResizeObserver; Fluent's MessageBar observes its own width.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver

type ChatEvent = components["schemas"]["ChatEvent"]
type ChatRequest = components["schemas"]["ChatRequest"]

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  })
}

const encoder = new TextEncoder()
const frame = (event: ChatEvent) => encoder.encode(`data: ${JSON.stringify(event)}\n\n`)

/** A finished text/event-stream response carrying the given events. */
function sseResponse(events: ChatEvent[]): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const event of events) controller.enqueue(frame(event))
        controller.close()
      },
    }),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  )
}

/**
 * A stream the test feeds event by event. Aborting the request errors the
 * body, as a browser's fetch does, so Stop can be exercised.
 */
function openStream(request: Request) {
  let push: (event: ChatEvent) => void = () => {}
  let close: () => void = () => {}
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      push = (event) => controller.enqueue(frame(event))
      close = () => controller.close()
      request.signal.addEventListener("abort", () =>
        controller.error(new DOMException("The operation was aborted.", "AbortError")),
      )
    },
  })
  const response = new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  })
  return {
    response,
    push: async (event: ChatEvent) => {
      await act(async () => push(event))
      await flush()
    },
    close: async () => {
      await act(async () => close())
      await flush()
    },
  }
}

const PROFILE = { displayName: "Jane Doe", email: "jane@contoso.com" }
const CALLER = { displayName: "Jane Doe", email: "jane@contoso.com" }
const TICKET = {
  number: "IT-20261004-ABCD",
  shortDescription: "Laptop will not start",
  caller: CALLER,
  createdAt: "2026-10-04T12:00:00Z",
  status: "new",
  urgency: "normal",
} as const

const SOURCES = [
  {
    index: 1,
    id: "password-reset-1",
    title: "Password reset",
    section: "Reset it yourself",
    url: "https://kb.example/password-reset#reset-it-yourself",
    passage: "Reset it in Settings.",
    score: 2.4,
  },
  {
    index: 2,
    id: "account-lockout-0",
    title: "Account lockout",
    section: "Unlock",
    url: "https://kb.example/account-lockout#unlock",
    passage: "Wait fifteen minutes.",
  },
]

function answerEvents(text = "Reset it in Settings [1]. If locked out, wait [2]."): ChatEvent[] {
  return [
    { type: "RUN_STARTED", threadId: "thread-1", runId: "run-a" },
    {
      type: "CUSTOM",
      name: "activity",
      value: {
        id: "search-1",
        kind: "search",
        label: "Searching the knowledge base",
        status: "running",
      },
    },
    {
      type: "CUSTOM",
      name: "activity",
      value: {
        id: "search-1",
        kind: "search",
        label: "Searching the knowledge base",
        status: "done",
        count: 2,
        durationMs: 120,
      },
    },
    { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
    { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: text.slice(0, 10) },
    { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: text.slice(10) },
    { type: "TEXT_MESSAGE_END", messageId: "m1" },
    { type: "CUSTOM", name: "ui", value: { component: "sources", sources: SOURCES } },
    {
      type: "CUSTOM",
      name: "ui",
      value: { component: "follow_ups", suggestions: ["What if I am locked out?"] },
    },
    { type: "RUN_FINISHED", threadId: "thread-1", runId: "run-a", outcome: "success", llmCalls: 4 },
  ]
}

const DRAFT_EVENTS: ChatEvent[] = [
  { type: "RUN_STARTED", threadId: "thread-1", runId: "run-d" },
  {
    type: "CUSTOM",
    name: "ui",
    value: {
      component: "ticket_draft",
      runId: "run-d",
      shortDescription: "Laptop will not start",
      description: "It stays black after the logo.",
      urgency: "normal",
      caller: CALLER,
      system: "table_storage",
    },
  },
  { type: "RUN_FINISHED", threadId: "thread-1", runId: "run-d", outcome: "interrupt", llmCalls: 1 },
]

const signIn = vi.fn()
const signOut = vi.fn()
const continueAsGuest = vi.fn()

let container: HTMLDivElement | null = null
let root: Root | null = null
let wired: Parameters<typeof api.use>[0] | null = null
/** The JSON bodies of the /api/chat requests, in order. */
let chatBodies: ChatRequest[] = []
/** The guest-session header of each request, in order. */
let guestHeaders: (string | null)[] = []

function installMiddleware(onRequest: (ctx: { request: Request }) => unknown): void {
  wired = { onRequest } as Parameters<typeof api.use>[0]
  api.use(wired)
}

/** A signed-in middleware that renews successfully, like the real one. */
function installSignedInMiddleware(token = "token-123"): void {
  installMiddleware(({ request }) => {
    request.headers.set("Authorization", `Bearer ${token}`)
  })
}

/** Routes /api/chat to `chat` and answers the rest like the API does. */
function routeChat(chat: (request: Request, body: ChatRequest) => Response | Promise<Response>) {
  setFetchImpl(async (request) => {
    guestHeaders.push(request.headers.get("x-guest-session"))
    const path = new URL(request.url).pathname
    if (path === "/api/me") return jsonResponse(PROFILE)
    if (path === "/api/tickets") return jsonResponse(TICKET, 201)
    if (path === "/api/chat") {
      const body = (await request.clone().json()) as ChatRequest
      chatBodies.push(body)
      return chat(request, body)
    }
    return jsonResponse({}, 404)
  })
}

function renderApp(props: Partial<Parameters<typeof App>[0]> = {}): ReturnType<typeof surface> {
  container = document.createElement("div")
  document.body.append(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <FluentProvider theme={appTheme}>
        <App signIn={signIn} signOut={signOut} continueAsGuest={continueAsGuest} {...props} />
      </FluentProvider>,
    )
  })
  return surface()
}

function surface() {
  return {
    text: () => container?.textContent ?? "",
    has: (label: string) => (container?.textContent ?? "").includes(label),
    button(label: string): HTMLButtonElement {
      const found = [...(container?.querySelectorAll("button") ?? [])].find(
        (b) => nameOf(b) === label,
      )
      if (!found) {
        throw new Error(`no button "${label}" on the surface: ${container?.textContent}`)
      }
      return found
    },
    hasButton: (label: string) =>
      [...(container?.querySelectorAll("button") ?? [])].some((b) => nameOf(b) === label),
    click: async (label: string) => {
      await act(async () => {
        surface()
          .button(label)
          .dispatchEvent(new MouseEvent("click", { bubbles: true }))
      })
      await flush()
    },
    type: async (value: string) => {
      const area = container?.querySelector("textarea")
      if (!area) throw new Error("no textarea on the surface")
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set
      await act(async () => {
        setter?.call(area, value)
        area.dispatchEvent(new Event("input", { bubbles: true }))
      })
    },
    ask: async (question: string) => {
      await surface().type(question)
      await surface().click("Ask")
    },
    alert: () => container?.querySelector('[role="alert"]')?.textContent ?? null,
    status: () => container?.querySelector('[role="status"]')?.textContent ?? null,
    articles: () => [
      ...(document
        .querySelector('[role="feed"]')
        ?.querySelectorAll<HTMLElement>("[data-feed-index]") ?? []),
    ],
  }
}

async function flush(rounds = 12): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {})
  }
}

async function key(target: Element | null | undefined, init: KeyboardEventInit): Promise<void> {
  await act(async () => {
    target?.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, ...init }))
  })
}

describe("App at the component and auth boundary", () => {
  beforeEach(() => {
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
    clearFetchLog()
    chatBodies = []
    guestHeaders = []
    routeChat(() => sseResponse(answerEvents()))
    signIn.mockClear()
    signOut.mockClear()
    continueAsGuest.mockClear()
  })

  afterEach(() => {
    if (root) {
      act(() => root?.unmount())
      root = null
    }
    if (wired) {
      api.eject(wired)
      wired = null
    }
    document.body.innerHTML = ""
  })

  describe("a streamed turn", () => {
    it("streams steps, the answer with numbered citations, the sources and follow-ups", async () => {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      expect(chatBodies[0]).toMatchObject({ message: "How do I reset my password?", history: [] })
      expect(s.has("Reset it in Settings")).toBe(true)
      const citations = [...(container?.querySelectorAll<HTMLAnchorElement>("p a") ?? [])]
      expect(citations.map((a) => a.textContent)).toEqual(["1", "2"])
      expect(citations[0]?.getAttribute("aria-label")).toBe(
        "Source 1: Password reset, Reset it yourself",
      )
      const target = document.getElementById(citations[0]?.getAttribute("href")?.slice(1) ?? "")
      expect(target).toBeTruthy()
      expect(target?.textContent).toContain("Password reset")
      expect(s.has("How I answered: 1 step")).toBe(true)
      expect(s.has("4 model calls")).toBe(true)
      expect(s.hasButton("What if I am locked out?")).toBe(true)
      expect(s.hasButton("Regenerate")).toBe(true)
      expect(s.status()).toBe("Answer ready.")
    })

    it("announces each step while it runs and swaps Ask for Stop", async () => {
      installMiddleware(() => {})
      let stream: ReturnType<typeof openStream> | undefined
      routeChat((request) => {
        stream = openStream(request)
        return stream.response
      })
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      expect(s.status()).toBe("Working on it…")
      expect(s.hasButton("Stop")).toBe(true)
      expect(s.hasButton("Ask")).toBe(false)
      expect(document.querySelector('[role="feed"]')?.getAttribute("aria-busy")).toBe("true")
      const events = answerEvents()
      await stream?.push(events[0] as ChatEvent)
      await stream?.push(events[1] as ChatEvent)
      expect(s.status()).toBe("Searching the knowledge base…")
      expect(s.has("Working: 1 step")).toBe(true)
      for (const event of events.slice(2)) await stream?.push(event)
      await stream?.close()
      expect(s.status()).toBe("Answer ready.")
      expect(s.hasButton("Stop")).toBe(false)
      expect(document.querySelector('[role="feed"]')?.getAttribute("aria-busy")).toBe("false")
    })

    it("keeps the pending indicator decorative with reduced-motion slot rules", async () => {
      installMiddleware(() => {})
      let stream: ReturnType<typeof openStream> | undefined
      routeChat((request) => {
        stream = openStream(request)
        return stream.response
      })
      const s = renderApp({ signedIn: false })
      await flush()
      const status = container?.querySelector('[role="status"]')
      expect(container?.querySelector(".fui-Spinner")).toBeNull()
      await s.ask("Password reset")
      expect(status?.getAttribute("aria-live")).toBe("polite")
      expect(container?.querySelector(".fui-Spinner")?.getAttribute("aria-hidden")).toBe("true")
      for (const slot of ["spinner", "spinnerTail"]) {
        const element = container?.querySelector(`.fui-Spinner__${slot}`)
        expect(element).toBeTruthy()
        const rules = [...document.styleSheets]
          .flatMap((sheet) => [...sheet.cssRules])
          .filter(
            (rule): rule is CSSMediaRule =>
              rule instanceof CSSMediaRule &&
              rule.conditionText.includes("prefers-reduced-motion: reduce"),
          )
          .flatMap((rule) => [...rule.cssRules])
          .filter(
            (rule): rule is CSSStyleRule =>
              rule instanceof CSSStyleRule && !!element?.matches(rule.selectorText),
          )
        expect(rules.some((rule) => rule.style.getPropertyValue("animation-name") === "none")).toBe(
          true,
        )
        expect(
          rules.some((rule) => rule.style.getPropertyValue("animation-duration") === "0s"),
        ).toBe(true)
      }
      for (const event of answerEvents()) await stream?.push(event)
      await stream?.close()
      expect(container?.querySelector('[role="status"]')).toBe(status)
      expect(container?.querySelector(".fui-Spinner")).toBeNull()
    })

    it("stops a running turn, keeps what streamed, and returns focus to the question", async () => {
      installMiddleware(() => {})
      let stream: ReturnType<typeof openStream> | undefined
      routeChat((request) => {
        stream = openStream(request)
        return stream.response
      })
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      for (const event of answerEvents().slice(0, 5)) await stream?.push(event)
      await s.click("Stop")
      expect(s.status()).toBe("Stopped.")
      expect(s.has("Reset it i")).toBe(true)
      expect(s.has("Stopped. The answer above is incomplete.")).toBe(true)
      expect(document.activeElement).toBe(container?.querySelector("textarea"))
      expect(s.hasButton("Regenerate")).toBe(true)
    })

    it("sends earlier exchanges as history and asks a follow-up chip", async () => {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      await s.click("What if I am locked out?")
      expect(chatBodies).toHaveLength(2)
      expect(chatBodies[1]?.message).toBe("What if I am locked out?")
      expect(chatBodies[1]?.threadId).toBe("thread-1")
      expect(chatBodies[1]?.history).toEqual([
        { role: "user", text: "How do I reset my password?" },
        { role: "assistant", text: "Reset it in Settings [1]. If locked out, wait [2]." },
      ])
      expect(s.articles()).toHaveLength(2)
    })

    it("regenerates the last turn in place without its own exchange in the history", async () => {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      routeChat(() => sseResponse(answerEvents("Use the self-service portal [1].")))
      await s.click("Regenerate")
      expect(chatBodies.at(-1)).toMatchObject({
        message: "How do I reset my password?",
        history: [],
      })
      expect(s.articles()).toHaveLength(1)
      expect(s.has("Use the self-service portal")).toBe(true)
      expect(s.has("If locked out")).toBe(false)
    })

    it("starts a new conversation from the header", async () => {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      await s.click("New conversation")
      expect(s.has("How can IT help today?")).toBe(true)
      expect(s.status()).toBe("New conversation.")
      expect(document.activeElement).toBe(container?.querySelector("textarea"))
      await s.ask("Hello")
      expect(chatBodies.at(-1)?.threadId).toBeUndefined()
    })

    it("asks a suggested question from the welcome article", async () => {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      await s.click("How do I connect to the VPN?")
      expect(chatBodies[0]?.message).toBe("How do I connect to the VPN?")
      expect(s.has("How can IT help today?")).toBe(false)
    })

    it.each([
      [500, "Could not get an answer. Try again."],
      [429, "Too many requests right now. Wait a minute and try again."],
    ])("shows a concise error when the chat answers HTTP %i", async (status, message) => {
      installMiddleware(() => {})
      routeChat(() => jsonResponse({ code: "failed" }, status))
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      expect(s.status()).toBe(message)
      expect(s.has(message)).toBe(true)
    })

    it("shows the same answer error on a network failure", async () => {
      installMiddleware(() => {})
      routeChat(() => Promise.reject(new TypeError("Failed to fetch")))
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      expect(s.status()).toBe("Could not get an answer. Try again.")
    })

    it("shows the run's own error message and treats a cut-off stream as a failure", async () => {
      installMiddleware(() => {})
      routeChat(() =>
        sseResponse([
          { type: "RUN_STARTED", threadId: "t", runId: "r" },
          { type: "RUN_ERROR", message: "The model is unavailable.", code: "model_unavailable" },
        ]),
      )
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("How do I reset my password?")
      expect(s.status()).toBe("The model is unavailable.")
      routeChat(() => sseResponse([{ type: "RUN_STARTED", threadId: "t", runId: "r" }]))
      await s.ask("And again?")
      expect(s.status()).toBe("Could not get an answer. Try again.")
    })
  })

  describe("a ticket draft", () => {
    it("waits for the person's confirmation and resumes the run with what they checked", async () => {
      installMiddleware(() => {})
      routeChat((_, body) =>
        body.resume
          ? sseResponse([
              { type: "RUN_STARTED", threadId: "thread-1", runId: "run-d" },
              {
                type: "CUSTOM",
                name: "ui",
                value: { component: "ticket_created", ticket: TICKET },
              },
              { type: "TEXT_MESSAGE_START", messageId: "m2", role: "assistant" },
              { type: "TEXT_MESSAGE_CONTENT", messageId: "m2", delta: "Ticket opened." },
              { type: "TEXT_MESSAGE_END", messageId: "m2" },
              { type: "RUN_FINISHED", threadId: "thread-1", runId: "run-d", outcome: "success" },
            ])
          : sseResponse(DRAFT_EVENTS),
      )
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("My laptop will not start, open a ticket")
      expect(s.status()).toBe("Ticket draft ready. Review it and confirm.")
      // The draft is waiting on the person, so it offers no regenerate.
      expect(s.hasButton("Regenerate")).toBe(false)
      const summary = container?.querySelector<HTMLInputElement>("input")
      expect(summary?.value).toBe("Laptop will not start")
      await s.click("Confirm and open ticket")
      expect(chatBodies[1]?.resume).toEqual({
        runId: "run-d",
        action: "confirm",
        shortDescription: "Laptop will not start",
        description: "It stays black after the logo.",
        urgency: "normal",
      })
      expect(chatBodies[1]?.message).toBeUndefined()
      expect(s.has("Confirmed. The ticket is open.")).toBe(true)
      expect(s.has(TICKET.number)).toBe(true)
      expect(s.hasButton("Confirm and open ticket")).toBe(false)
      expect(s.status()).toBe("Answer ready.")
    })

    it("cancels a draft without opening a ticket", async () => {
      installMiddleware(() => {})
      routeChat((_, body) =>
        body.resume
          ? sseResponse([
              { type: "RUN_STARTED", threadId: "thread-1", runId: "run-d" },
              { type: "RUN_FINISHED", threadId: "thread-1", runId: "run-d", outcome: "success" },
            ])
          : sseResponse(DRAFT_EVENTS),
      )
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("Open a ticket")
      await s.click("Cancel")
      expect(chatBodies[1]?.resume?.action).toBe("cancel")
      expect(s.has("Cancelled. No ticket was opened.")).toBe(true)
      expect(fetchLog().some((entry) => entry.url.endsWith("/api/tickets"))).toBe(false)
    })

    it("opens the ticket directly when the draft's checkpoint expired", async () => {
      installMiddleware(() => {})
      routeChat((_, body) =>
        body.resume
          ? sseResponse([
              {
                type: "RUN_ERROR",
                message: "The draft is no longer open.",
                code: "draft_expired",
              },
            ])
          : sseResponse(DRAFT_EVENTS),
      )
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("Open a ticket")
      await s.click("Confirm and open ticket")
      expect(s.status()).toBe("The draft expired. You can open the ticket directly.")
      await s.click("Open the ticket directly")
      expect(fetchLog().at(-1)?.url).toBe(`${API_ORIGIN}/api/tickets`)
      expect(s.status()).toBe(`Ticket ${TICKET.number} opened.`)
      expect(s.has(TICKET.number)).toBe(true)
    })

    it("keeps the draft open and says so when opening it directly fails", async () => {
      installMiddleware(() => {})
      routeChat((_, body) =>
        body.resume
          ? sseResponse([{ type: "RUN_ERROR", message: "Expired.", code: "draft_expired" }])
          : sseResponse(DRAFT_EVENTS),
      )
      const s = renderApp({ signedIn: false })
      await flush()
      await s.ask("Open a ticket")
      await s.click("Confirm and open ticket")
      setFetchImpl(() => jsonResponse({ code: "failed" }, 500))
      await s.click("Open the ticket directly")
      expect(s.status()).toBe("Could not open the ticket. Try again.")
      expect(s.hasButton("Open the ticket directly")).toBe(true)
    })
  })

  it("renders an anonymous caller as a guest with a sign-in affordance, fetched tokenless", async () => {
    installMiddleware(() => {}) // passthrough: no bootstrap account, so no renewal
    const s = renderApp({ signedIn: false })
    await flush()
    expect(s.has("Guest")).toBe(true)
    expect(s.button("Sign in")).toBeTruthy()
    expect(s.has("Sign in again")).toBe(false)
    expect(fetchLog()[0]?.url).toBe(`${API_ORIGIN}/api/me`)
    expect(fetchLog()[0]?.authorization).toBeNull()
  })

  it("names the stand-in user when no sign-in is configured", async () => {
    installMiddleware(() => {})
    const s = renderApp({ signedIn: false, signIn: undefined })
    await flush()
    expect(s.has("Jane Doe")).toBe(true)
    expect(s.has("Guest")).toBe(false)
  })

  it("sends the browser's guest session with every request", async () => {
    installMiddleware(() => {})
    const s = renderApp({ signedIn: false })
    await flush()
    await s.ask("Show my tickets")
    expect(guestHeaders.length).toBeGreaterThanOrEqual(2)
    expect(guestHeaders[0]).toMatch(/^g-[0-9a-f-]{36}$/)
    expect(new Set(guestHeaders).size).toBe(1)
  })

  it("renders a signed-in identity with a sign-out affordance", async () => {
    installSignedInMiddleware()
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.has("Jane Doe")).toBe(true)
    expect(s.button("Sign out")).toBeTruthy()
    expect(s.has("Sign in")).toBe(false)
    expect(fetchLog()[0]?.authorization).toBe("Bearer token-123")
    await s.ask("How do I reset my password?")
    expect(fetchLog().at(-1)?.url).toBe(`${API_ORIGIN}/api/chat`)
    expect(fetchLog().at(-1)?.authorization).toBe("Bearer token-123")
  })

  it("waits for the signed-in profile instead of flashing guest chrome", async () => {
    const pendingMe: { resolve: ((response: Response) => void) | null } = { resolve: null }
    installSignedInMiddleware()
    setFetchImpl((request) =>
      new URL(request.url).pathname === "/api/me"
        ? new Promise<Response>((resolve) => {
            pendingMe.resolve = resolve
          })
        : jsonResponse({}, 404),
    )
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.has("Loading your profile…")).toBe(true)
    expect(s.has("Guest")).toBe(false)
    expect(s.has("Sign in")).toBe(false)
    pendingMe.resolve?.(jsonResponse(PROFILE))
    await flush()
    expect(s.has("Jane Doe")).toBe(true)
    expect(s.has("Loading your profile…")).toBe(false)
  })

  it("explains a consent hold and retries the profile on demand", async () => {
    installSignedInMiddleware()
    let meCalls = 0
    setFetchImpl((request) => {
      if (new URL(request.url).pathname !== "/api/me") return jsonResponse({}, 404)
      meCalls += 1
      return meCalls === 1 ? jsonResponse({ code: "consent_required" }, 503) : jsonResponse(PROFILE)
    })
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.alert()).toContain("one-time admin consent")
    expect(s.has("Jane Doe")).toBe(false)
    await s.click("Try again")
    expect(meCalls).toBe(2)
    expect(s.has("Jane Doe")).toBe(true)
    expect(s.alert()).toBeNull()
  })

  it("shows the generic profile error and recovers through retry", async () => {
    installSignedInMiddleware()
    let meCalls = 0
    setFetchImpl((request) => {
      if (new URL(request.url).pathname !== "/api/me") return jsonResponse({}, 404)
      meCalls += 1
      return meCalls === 1 ? jsonResponse({ code: "unavailable" }, 503) : jsonResponse(PROFILE)
    })
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.alert()).toContain("Could not load your profile.")
    await s.click("Try again")
    expect(s.has("Jane Doe")).toBe(true)
  })

  it("keeps profile and auth alerts outside the conversation feed", async () => {
    installSignedInMiddleware()
    setFetchImpl(() => jsonResponse({ code: "unavailable" }, 503))
    renderApp({ signedIn: true })
    await flush()
    const alert = container?.querySelector('[role="alert"]')
    expect(alert).toBeTruthy()
    expect(alert?.closest('[role="feed"]')).toBeNull()
    expect(alert?.closest("main")).toBeTruthy()
  })

  it("surfaces an explicit choice and blocks the request when renewal fails", async () => {
    installMiddleware(() => {
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.button("Sign in again")).toBeTruthy()
    expect(s.button("Continue as guest")).toBeTruthy()
    expect(s.button("Sign out")).toBeTruthy()
    expect(s.has("Could not load your profile.")).toBe(false)
    expect(fetchLog()).toHaveLength(0)
  })

  it("an ask blocked at the auth boundary shows the choice, not a generic error", async () => {
    installMiddleware(({ request }) => {
      if (new URL(request.url).pathname === "/api/chat") throw new ReauthRequiredError("blocked")
      request.headers.set("Authorization", "Bearer token-123")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    await s.ask("How do I reset my password?")
    expect(s.button("Sign in again")).toBeTruthy()
    expect(s.has("Sign in again to continue.")).toBe(true)
    expect(s.has("Could not get an answer")).toBe(false)
    expect(chatBodies).toHaveLength(0)
  })

  it("opens on the recovery choice when the login redirect itself failed", async () => {
    // A failed redirect must not paint the guest chrome on top: the
    // explicit choices answer it.
    installMiddleware(() => {})
    const s = renderApp({ signedIn: false, initialAuthError: true })
    await flush()
    expect(s.button("Sign in again")).toBeTruthy()
    expect(s.button("Continue as guest")).toBeTruthy()
    expect(s.button("Sign out")).toBeTruthy()
    expect(s.has("Guest")).toBe(false)
  })

  it("continue as guest clears the choice, and later requests travel tokenless by choice", async () => {
    let guest = false
    continueAsGuest.mockImplementation(() => {
      guest = true
    })
    installMiddleware(() => {
      if (guest) return
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    await s.click("Continue as guest")
    expect(continueAsGuest).toHaveBeenCalledTimes(1)
    expect(s.has("Sign in again")).toBe(false)
    expect(s.has("Guest")).toBe(true)
    expect(s.button("Sign in")).toBeTruthy()
    await s.ask("How do I reset my password?")
    // The profile fetch was blocked and never left the app; the guest ask does.
    expect(fetchLog()).toHaveLength(1)
    expect(fetchLog()[0]?.url).toBe(`${API_ORIGIN}/api/chat`)
    expect(fetchLog()[0]?.authorization).toBeNull()
    expect(s.has("Reset it in Settings")).toBe(true)
  })

  it("sign in again re-runs the interactive sign-in", async () => {
    installMiddleware(() => {
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    await s.click("Sign in again")
    expect(signIn).toHaveBeenCalledTimes(1)
  })

  it("sign out from the choice is a deliberate navigation", async () => {
    installMiddleware(() => {
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    await s.click("Sign out")
    expect(signOut).toHaveBeenCalledTimes(1)
  })

  it("header sign out clears the identity at once and fetches nothing more", async () => {
    installSignedInMiddleware()
    const s = renderApp({ signedIn: true })
    await flush()
    expect(s.has("Jane Doe")).toBe(true)
    await s.click("Sign out")
    expect(signOut).toHaveBeenCalledTimes(1)
    expect(s.has("Jane Doe")).toBe(false)
    expect(s.has("Sign out")).toBe(false)
    expect(fetchLog()).toHaveLength(1)
  })

  it("a late profile result does not repaint a deliberate guest choice", async () => {
    let guest = false
    continueAsGuest.mockImplementation(() => {
      guest = true
    })
    const pendingMe: { resolve: ((response: Response) => void) | null } = {
      resolve: null,
    }
    installMiddleware(({ request }) => {
      if (new URL(request.url).pathname === "/api/me") {
        return new Promise<Response>((resolve) => {
          pendingMe.resolve = resolve
        })
      }
      if (guest) return
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush()
    await s.ask("How do I reset my password?") // fails: the choice card appears
    await s.click("Continue as guest")
    expect(s.has("Guest")).toBe(true)
    pendingMe.resolve?.(jsonResponse(PROFILE)) // the pre-choice fetch lands late
    await flush()
    expect(s.has("Jane Doe")).toBe(false)
    expect(s.has("Sign out")).toBe(false)
    expect(s.has("Guest")).toBe(true)
  })

  it("a late profile result does not repaint after a sign-out choice", async () => {
    const pendingMe: { resolve: ((response: Response) => void) | null } = {
      resolve: null,
    }
    installMiddleware(({ request }) => {
      if (new URL(request.url).pathname === "/api/me") {
        return new Promise<Response>((resolve) => {
          pendingMe.resolve = resolve
        })
      }
      throw new ReauthRequiredError("blocked")
    })
    const s = renderApp({ signedIn: true })
    await flush() // the profile fetch is still pending
    await s.ask("How do I reset my password?") // fails: the choice card appears
    // The header has no sign-out while the profile is pending; the choice card does.
    await s.click("Sign out")
    expect(signOut).toHaveBeenCalledTimes(1)
    pendingMe.resolve?.(jsonResponse(PROFILE)) // the pre-choice fetch lands late
    await flush()
    expect(s.has("Jane Doe")).toBe(false)
  })

  it("keeps the FluentProvider root above the app surface", () => {
    installMiddleware(() => {})
    renderApp({ signedIn: false })
    const provider = document.querySelector(".fui-FluentProvider")
    expect(provider).not.toBeNull()
    expect(document.querySelectorAll(".fui-FluentProvider")).toHaveLength(1)
    expect(provider?.querySelector("textarea")).not.toBeNull()
  })

  it("labels the question field and keeps the composer outside the feed", () => {
    installMiddleware(() => {})
    renderApp({ signedIn: false })
    const area = container?.querySelector("textarea")
    const label = container?.querySelector(`label[for="${area?.id}"]`)
    expect(label?.textContent).toBe("Your IT question")
    expect(area?.getAttribute("aria-describedby")).toBe("composer-hint")
    expect(area?.closest('[role="feed"]')).toBeNull()
  })

  describe("the conversation feed (APG feed pattern, ADR 0007)", () => {
    /** Renders and finishes `count` turns, so the feed holds that many articles. */
    async function withTurns(count: number) {
      installMiddleware(() => {})
      const s = renderApp({ signedIn: false })
      await flush()
      for (let i = 1; i <= count; i += 1) await s.ask(`Question ${i}`)
      const articles = s.articles()
      expect(articles).toHaveLength(count)
      return { s, articles }
    }

    it("opens as a labelled feed holding one labelled welcome article", () => {
      installMiddleware(() => {})
      renderApp({ signedIn: false })
      const workspace = document.querySelector("main")
      expect(workspace?.hasAttribute("tabindex")).toBe(false)
      expect(workspace?.getAttribute("aria-label")).toBe("IT support workspace")
      const feed = workspace?.querySelector('[role="feed"]')
      expect(feed?.getAttribute("aria-label")).toBe("IT support conversation")
      const articles = [...(feed?.querySelectorAll("[data-feed-index]") ?? [])]
      expect(articles).toHaveLength(1)
      expect(articles[0]?.tagName).toBe("ARTICLE")
      expect(articles[0]?.getAttribute("aria-posinset")).toBe("1")
      expect(articles[0]?.getAttribute("aria-setsize")).toBe("1")
      expect(
        document.getElementById(articles[0]?.getAttribute("aria-labelledby") ?? "")?.textContent,
      ).toBe("How can IT help today?")
    })

    it("gives each turn a labelled, positioned article that is not a tab stop", async () => {
      const { articles } = await withTurns(3)
      articles.forEach((article, index) => {
        expect(article.tagName).toBe("ARTICLE")
        expect(article.getAttribute("tabindex")).toBe("-1")
        expect(article.getAttribute("aria-posinset")).toBe(String(index + 1))
        expect(article.getAttribute("aria-setsize")).toBe("3")
        expect(article.getAttribute("aria-busy")).toBe("false")
        const label = document.getElementById(article.getAttribute("aria-labelledby") ?? "")
        expect(label?.textContent).toBe(`You asked: Question ${index + 1}`)
      })
    })

    it("moves focus to the answer article when a turn completes", async () => {
      const { s, articles } = await withTurns(1)
      expect(document.activeElement).toBe(articles[0])
      expect(s.status()).toBe("Answer ready.")
    })

    it("roves feed focus between articles with ArrowDown, ArrowUp, Home, and End", async () => {
      const { articles } = await withTurns(3)
      act(() => articles[0]?.focus())
      await key(articles[0], { key: "ArrowDown" })
      expect(document.activeElement).toBe(articles[1])
      await key(articles[1], { key: "ArrowUp" })
      expect(document.activeElement).toBe(articles[0])
      await key(articles[0], { key: "End" })
      expect(document.activeElement).toBe(articles[2])
      await key(articles[2], { key: "Home" })
      expect(document.activeElement).toBe(articles[0])
    })

    it("moves feed focus a page at a time with PageDown and PageUp", async () => {
      const { articles } = await withTurns(2)
      act(() => articles[0]?.focus())
      await key(articles[0], { key: "PageDown" })
      expect(document.activeElement).toBe(articles[1])
      await key(articles[1], { key: "PageUp" })
      expect(document.activeElement).toBe(articles[0])
    })

    it("roves from a control inside an article and clamps at the feed edges", async () => {
      const { articles } = await withTurns(3)
      const regenerate = [...(articles[2]?.querySelectorAll("button") ?? [])].find(
        (b) => b.textContent?.trim() === "Regenerate",
      )
      expect(regenerate).toBeTruthy()
      await key(regenerate, { key: "ArrowUp" })
      expect(document.activeElement).toBe(articles[1])
      await key(articles[0], { key: "ArrowUp" })
      expect(document.activeElement).toBe(articles[0])
      await key(articles[2], { key: "ArrowDown" })
      expect(document.activeElement).toBe(articles[2])
    })

    it("leaves caret keys inside the question textarea and form fields to the editor", async () => {
      installMiddleware(() => {})
      routeChat(() => sseResponse(DRAFT_EVENTS))
      const s = renderApp({ signedIn: false })
      await flush()
      const area = container?.querySelector("textarea") as HTMLTextAreaElement
      act(() => area.focus())
      await key(area, { key: "ArrowDown" })
      expect(document.activeElement).toBe(area)
      await key(area, { key: "PageDown" })
      expect(document.activeElement).toBe(area)
      await s.ask("Open a ticket")
      const field = s.articles()[0]?.querySelector("input") as HTMLInputElement
      act(() => field.focus())
      await key(field, { key: "Home" })
      expect(document.activeElement).toBe(field)
    })

    it("Control+Home exits the feed to the focusable element before it", async () => {
      const { articles } = await withTurns(2)
      act(() => articles[1]?.focus())
      await key(articles[1], { key: "Home", ctrlKey: true })
      const header = document.querySelector("header")
      expect(header?.contains(document.activeElement)).toBe(true)
      expect(document.activeElement?.tagName).toBe("BUTTON")
    })

    it("Control+End exits the feed to the question that follows it", async () => {
      const { articles } = await withTurns(2)
      act(() => articles[0]?.focus())
      await key(articles[0], { key: "End", ctrlKey: true })
      expect(document.activeElement).toBe(container?.querySelector("textarea"))
    })

    it("gives feed articles a visible keyboard focus indication", () => {
      installMiddleware(() => {})
      renderApp({ signedIn: false })
      const article = document.querySelector("[data-feed-index]")
      expect(article).toBeTruthy()
      const focusRules = [...document.styleSheets]
        .flatMap((sheet) => [...sheet.cssRules])
        .filter(
          (rule): rule is CSSStyleRule =>
            rule instanceof CSSStyleRule && rule.selectorText.includes(":focus-visible"),
        )
      // jsdom cannot evaluate :focus-visible at matches() time, so assert
      // the linkage structurally: a :focus-visible rule must target a class
      // the articles actually carry, and that rule must paint a solid
      // outline.
      const articleRules = focusRules.filter((rule) =>
        [...(article?.classList ?? [])].some((cls) =>
          rule.selectorText.startsWith(`.${cls}:focus-visible`),
        ),
      )
      expect(articleRules.length).toBeGreaterThan(0)
      // Griffel's atomic CSS gives each declaration its own class, so collect
      // the declared value per outline property across the article's rules.
      const valueFor = (prop: string) =>
        articleRules
          .find((rule) => rule.style.getPropertyValue(prop) !== "")
          ?.style.getPropertyValue(prop)
      expect(valueFor("outline-width")).toBe("2px")
      expect(valueFor("outline-style")).toBe("solid")
      expect(valueFor("outline-color")).toContain("colorBrandStroke1")
    })
  })
})
