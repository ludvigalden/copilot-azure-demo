import {
  Avatar,
  Button,
  makeStyles,
  mergeClasses,
  Spinner,
  shorthands,
  Tooltip,
  tokens,
} from "@fluentui/react-components"
import {
  Add16Regular,
  ArrowUp20Filled,
  ChatHelp20Regular,
  ChevronRight16Regular,
  Laptop16Regular,
  Person16Regular,
  Phone16Regular,
  Pulse20Regular,
  ShieldKeyhole16Regular,
  Status16Regular,
  Stop16Filled,
  TaskListSquareLtr16Regular,
  TicketDiagonal20Regular,
  WeatherMoon20Regular,
  WeatherSunny20Regular,
  Wrench20Regular,
} from "@fluentui/react-icons"
import {
  type FormEvent,
  type KeyboardEvent,
  type ReactElement,
  useCallback,
  useEffect,
  useReducer,
  useRef,
  useState,
} from "react"
import { api, ReauthRequiredError, type UserProfile } from "./api/client"
import { emptyConversation, historyOf, reduce, type Turn } from "./chat/conversation"
import type { DraftDecision } from "./chat/parts"
import { ChatHttpError, type ChatRequest, streamChat } from "./chat/stream"
import { TurnView } from "./chat/TurnView"
import { teal } from "./theme"
import { useThemeMode } from "./themeMode"
import { COLUMN, GUTTER, mono, panel, rule, space, type } from "./ui"

const ASK_ERROR = "Could not get an answer. Try again."
const BUSY_ERROR = "Too many requests right now. Wait a minute and try again."
const PROFILE_ERROR = "Could not load your profile."
const TICKET_ERROR = "Could not open the ticket. Try again."

const SUGGESTION_GROUPS: {
  title: string
  icon: ReactElement
  questions: { text: string; icon: ReactElement }[]
}[] = [
  {
    title: "Fix it yourself",
    icon: <Wrench20Regular />,
    questions: [
      { text: "How do I connect to the VPN?", icon: <ShieldKeyhole16Regular /> },
      { text: "I'm getting a new phone. How do I move my 2FA?", icon: <Phone16Regular /> },
    ],
  },
  {
    title: "Get help from IT",
    icon: <TicketDiagonal20Regular />,
    questions: [
      { text: "Open a ticket: my laptop won't start", icon: <Laptop16Regular /> },
      { text: "Show my tickets", icon: <TaskListSquareLtr16Regular /> },
    ],
  },
  {
    title: "Look something up",
    icon: <Pulse20Regular />,
    questions: [
      { text: "Is Teams down?", icon: <Status16Regular /> },
      { text: "Who is my manager?", icon: <Person16Regular /> },
    ],
  },
]

/** How an answer is made: the agent's own steps (ADR 0008), in a visitor's words. */
const PIPELINE: { title: string; text: string }[] = [
  { title: "Rewrite", text: "Your question becomes search queries." },
  { title: "Search", text: "The help centre, by keyword and by meaning, reranked." },
  { title: "Check", text: "Do the passages answer you? If not, search again." },
  { title: "Answer", text: "With the passages it used, so you can check them." },
]

function greeting(name: string | undefined): string {
  const hour = new Date().getHours()
  const part =
    hour < 5
      ? "Good evening"
      : hour < 12
        ? "Good morning"
        : hour < 18
          ? "Good afternoon"
          : "Good evening"
  const first = name?.split(/\s+/)[0]
  return first ? `${part}, ${first}` : "IT service desk"
}

const column = {
  width: "100%",
  maxWidth: `calc(${COLUMN} + 2 * ${GUTTER})`,
  marginInline: "auto",
  paddingInline: GUTTER,
} as const

/** The room a bar's fade takes beside it. */
const FADE = "40px"

/**
 * A bar's fade into the content beside it, always drawn and never
 * scripted. At rest it lies over the room the page keeps for it, where a
 * fade of the ground's own colour draws nothing.
 */
const fade = (to: "top" | "bottom") =>
  ({
    content: '""',
    position: "absolute",
    insetInline: 0,
    height: FADE,
    backgroundImage: `linear-gradient(to ${to}, ${tokens.colorNeutralBackground2}, transparent)`,
    pointerEvents: "none",
  }) as const

const useStyles = makeStyles({
  root: {
    display: "flex",
    flexDirection: "column",
    height: "100dvh",
    overflowWrap: "anywhere",
    color: tokens.colorNeutralForeground1,
  },
  scroller: {
    flex: "1 1 auto",
    minHeight: 0,
    overflowY: "auto",
    scrollbarGutter: "stable both-edges",
  },
  banner: {
    margin: 0,
    paddingBlock: "6px",
    paddingInline: GUTTER,
    // The same deep teal in both themes: the strip is the demo's, not the page's.
    backgroundColor: teal[20],
    color: teal[150],
    ...type.micro,
    textAlign: "center",
  },
  bannerStrong: {
    color: "#ffffff",
    fontWeight: tokens.fontWeightSemibold,
  },
  header: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    gap: space.m,
    minHeight: "56px",
    paddingInline: GUTTER,
    // The bars stand on the page's own ground, apart from the conversation
    // passing beneath them by a fade of that colour, not a surface, a rule
    // or a shadow (as in Tanima's shell).
    position: "relative",
    zIndex: 1,
    backgroundColor: tokens.colorNeutralBackground2,
    "::after": { ...fade("bottom"), insetBlockStart: "100%" },
  },
  brand: { display: "flex", alignItems: "center", gap: "10px", minWidth: 0 },
  mark: {
    flexShrink: 0,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    width: "32px",
    height: "32px",
    borderRadius: tokens.borderRadiusLarge,
    backgroundColor: tokens.colorBrandBackground,
    color: tokens.colorNeutralForegroundOnBrand,
  },
  title: {
    margin: 0,
    ...type.body,
    fontWeight: tokens.fontWeightSemibold,
    letterSpacing: "-0.01em",
    whiteSpace: "nowrap",
  },
  titleQuiet: { fontWeight: tokens.fontWeightRegular, color: tokens.colorNeutralForeground3 },
  actions: { display: "flex", alignItems: "center", gap: space.xs, flexShrink: 0 },
  identity: {
    display: "flex",
    alignItems: "center",
    gap: space.s,
    marginInlineEnd: space.xs,
    ...type.meta,
    color: tokens.colorNeutralForeground2,
  },
  name: { "@media (max-width: 600px)": { display: "none" } },
  narrowHidden: {
    "@media (max-width: 600px)": {
      position: "absolute",
      width: "1px",
      height: "1px",
      overflow: "hidden",
      clip: "rect(0 0 0 0)",
      whiteSpace: "nowrap",
    },
  },
  headerButton: { ...type.meta, minHeight: "32px", minWidth: "32px" },
  // An icon button whose label hides on phones: there it must lay out as
  // icon-only, square and centred, which Fluent does only without children.
  newButton: {
    "@media (max-width: 600px)": { width: "32px", paddingInline: 0, columnGap: 0 },
  },
  newIcon: { "@media (max-width: 600px)": { marginInlineEnd: 0 } },
  workspace: {
    ...column,
    display: "flex",
    flexDirection: "column",
    gap: space.xl,
    // Each end keeps a fade's room, so nothing at rest lies under one.
    paddingBlockStart: FADE,
    paddingBlockEnd: FADE,
    minWidth: 0,
  },
  feed: { display: "flex", flexDirection: "column", gap: space.xxl, minWidth: 0 },
  article: {
    borderRadius: tokens.borderRadiusXLarge,
    scrollMarginBlock: space.xl,
    "&:focus-visible": {
      outlineWidth: "2px",
      outlineStyle: "solid",
      outlineColor: tokens.colorBrandStroke1,
      outlineOffset: "6px",
    },
  },
  welcome: {
    display: "flex",
    flexDirection: "column",
    gap: space.xl,
    paddingBlockStart: "clamp(8px, 6vh, 64px)",
  },
  intro: { display: "flex", flexDirection: "column", gap: space.m },
  eyebrow: {
    margin: 0,
    ...type.label,
    fontWeight: tokens.fontWeightSemibold,
    color: tokens.colorBrandForeground1,
  },
  welcomeTitle: { margin: 0, ...type.display, textWrap: "balance" },
  lede: { margin: 0, maxWidth: "36rem", ...type.body, color: tokens.colorNeutralForeground2 },
  groups: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 13.5rem), 1fr))",
    gap: space.m,
    margin: 0,
    padding: 0,
    listStyleType: "none",
  },
  group: {
    display: "flex",
    flexDirection: "column",
    gap: space.s,
    padding: space.l,
    paddingBlockEnd: space.s,
    backgroundColor: tokens.colorNeutralBackground1,
    borderRadius: tokens.borderRadiusXLarge,
    boxShadow: `0 0 0 1px ${tokens.colorNeutralStroke3}, ${tokens.shadow2}`,
  },
  groupHead: {
    display: "flex",
    alignItems: "center",
    gap: space.m,
    margin: 0,
    paddingBlockEnd: space.xs,
    ...type.label,
    fontWeight: tokens.fontWeightSemibold,
  },
  groupIcon: {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    flexShrink: 0,
    width: "32px",
    height: "32px",
    borderRadius: tokens.borderRadiusLarge,
    backgroundColor: tokens.colorBrandBackground2,
    color: tokens.colorBrandForeground2,
  },
  questions: {
    display: "flex",
    flexDirection: "column",
    margin: 0,
    padding: 0,
    listStyleType: "none",
  },
  question: {
    ...rule("BlockStart"),
  },
  suggestion: {
    display: "grid",
    gridTemplateColumns: "16px minmax(0, 1fr) 16px",
    alignItems: "start",
    columnGap: space.s,
    width: "100%",
    minHeight: "44px",
    paddingBlock: space.s,
    paddingInline: 0,
    border: "none",
    background: "none",
    cursor: "pointer",
    textAlign: "start",
    fontFamily: "inherit",
    ...type.label,
    color: tokens.colorNeutralForeground1,
    // Icons sit on the first line: (20px line - 16px icon) / 2.
    "& > svg": { color: tokens.colorNeutralForeground3, marginBlockStart: "2px" },
    "& > svg:last-child": {
      opacity: 0,
      transitionProperty: "opacity, transform",
      transitionDuration: "120ms",
    },
    "&:hover": { color: tokens.colorBrandForeground1 },
    "&:hover > svg": { color: tokens.colorBrandForeground1 },
    "&:hover > svg:last-child": { opacity: 1, transform: "translateX(2px)" },
    "&:focus-visible": {
      outlineWidth: "2px",
      outlineStyle: "solid",
      outlineColor: tokens.colorStrokeFocus2,
      outlineOffset: "2px",
      borderRadius: tokens.borderRadiusMedium,
    },
    "&:focus-visible > svg:last-child": { opacity: 1 },
    "&:disabled": { cursor: "default", color: tokens.colorNeutralForegroundDisabled },
    "@media (hover: none)": { "& > svg:last-child": { opacity: 1 } },
    "@media (prefers-reduced-motion: reduce)": {
      "& > svg:last-child": { transitionDuration: "0s" },
    },
  },
  pipeline: {
    display: "flex",
    flexDirection: "column",
    gap: space.m,
    margin: 0,
    paddingBlockStart: space.l,
    ...rule("BlockStart"),
  },
  pipelineTitle: {
    margin: 0,
    ...type.meta,
    fontWeight: tokens.fontWeightSemibold,
    color: tokens.colorNeutralForeground2,
  },
  stages: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 9.5rem), 1fr))",
    gap: `${space.m} ${space.l}`,
    margin: 0,
    padding: 0,
    listStyleType: "none",
  },
  stage: {
    display: "flex",
    flexDirection: "column",
    gap: "2px",
    ...type.meta,
    color: tokens.colorNeutralForeground3,
  },
  stageTitle: {
    display: "flex",
    alignItems: "baseline",
    gap: space.s,
    ...type.label,
    fontWeight: tokens.fontWeightSemibold,
    color: tokens.colorNeutralForeground1,
  },
  stageNumber: { ...mono, ...type.micro, color: tokens.colorBrandForeground1 },
  notice: {
    ...panel,
    ...type.label,
  },
  noticeActions: { display: "flex", flexWrap: "wrap", gap: space.s },
  composerBar: {
    flexShrink: 0,
    position: "relative",
    zIndex: 1,
    "::before": { ...fade("top"), insetBlockEnd: "100%" },
    paddingBlockStart: space.s,
    paddingBlockEnd: space.m,
    backgroundColor: tokens.colorNeutralBackground2,
  },
  composer: { ...column, display: "flex", flexDirection: "column", gap: "6px" },
  box: {
    display: "flex",
    alignItems: "flex-end",
    gap: space.s,
    paddingBlock: space.s,
    paddingInlineStart: space.l,
    paddingInlineEnd: space.s,
    backgroundColor: tokens.colorNeutralBackground1,
    border: `1px solid ${tokens.colorNeutralStroke1}`,
    borderRadius: "14px",
    boxShadow: tokens.shadow4,
    ":focus-within": {
      ...shorthands.borderColor(tokens.colorBrandStroke1),
      boxShadow: `0 0 0 1px ${tokens.colorBrandStroke1}, ${tokens.shadow4}`,
    },
  },
  input: {
    flex: "1 1 auto",
    minWidth: 0,
    maxHeight: "168px",
    marginBlock: "6px",
    padding: 0,
    border: "none",
    outlineStyle: "none",
    resize: "none",
    background: "none",
    color: tokens.colorNeutralForeground1,
    fontFamily: tokens.fontFamilyBase,
    ...type.body,
    "::placeholder": { color: tokens.colorNeutralForeground3 },
  },
  send: {
    flexShrink: 0,
    minWidth: "36px",
    width: "36px",
    height: "36px",
    padding: 0,
  },
  foot: {
    display: "flex",
    justifyContent: "center",
    alignItems: "center",
    gap: "6px",
    minHeight: "16px",
    ...type.micro,
    color: tokens.colorNeutralForeground3,
    textAlign: "center",
  },
  pendingIndicator: {
    "@media (prefers-reduced-motion: reduce)": {
      animationName: "none",
      animationDuration: "0s",
      animationIterationCount: "1",
      "&::before, &::after": { animationName: "none", animationDuration: "0s" },
    },
  },
})

const FEED_ARTICLE_SELECTOR = "[data-feed-index]"

const FOCUSABLE_AFTER_FEED_SELECTOR =
  "a[href], button:not([disabled]), textarea, input:not([type='hidden']), select, [tabindex]:not([tabindex='-1'])"

/**
 * Move focus to the first focusable element after (or, for `after = false`,
 * the last focusable element before) the feed, the APG feed pattern's exit
 * convention for Control+End / Control+Home.
 */
function focusFeedExit(feed: HTMLElement, after: boolean): void {
  const candidates = Array.from(
    document.querySelectorAll<HTMLElement>(FOCUSABLE_AFTER_FEED_SELECTOR),
  ).filter((el) => el !== feed && !feed.contains(el))
  let exit: HTMLElement | null = null
  if (after) {
    exit =
      candidates.find((el) =>
        Boolean(feed.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING),
      ) ?? null
  } else {
    for (let i = candidates.length - 1; i >= 0; i -= 1) {
      const candidate = candidates[i]
      if (candidate && candidate.compareDocumentPosition(feed) & Node.DOCUMENT_POSITION_FOLLOWING) {
        exit = candidate
        break
      }
    }
  }
  exit?.focus()
}

/** Grow the composer with its text, up to its maximum height. */
function fitToContent(field: HTMLTextAreaElement): void {
  field.style.height = "auto"
  field.style.height = `${field.scrollHeight}px`
}

let turnCounter = 0
function nextTurnId(): string {
  turnCounter += 1
  return `turn-${turnCounter}-${Math.random().toString(36).slice(2, 7)}`
}

function finishedStatus(turn: Turn): string {
  if (turn.phase === "interrupted") return "Ticket draft ready. Review it and confirm."
  if (turn.phase === "error") return turn.error?.message ?? ASK_ERROR
  if (turn.phase === "stopped") return "Stopped."
  if (turn.error?.code === "draft_expired")
    return "The draft expired. You can open the ticket directly."
  return "Answer ready."
}

export function App({
  signedIn = false,
  initialAuthError = false,
  signIn,
  signOut,
  continueAsGuest,
}: {
  /** True when an account existed once the redirect callback resolved. */
  signedIn?: boolean
  /** True when the login redirect itself failed; opens on the recovery choice. */
  initialAuthError?: boolean
  signIn?: () => void
  signOut?: () => void
  continueAsGuest?: () => void
}) {
  const styles = useStyles()
  const theme = useThemeMode()
  const [profile, setProfile] = useState<UserProfile | null>(null)
  const [guest, setGuest] = useState(false)
  const [authError, setAuthError] = useState(initialAuthError)
  // The kinds are distinguished so the consent case can say exactly what
  // is missing instead of a shrug.
  const [profileError, setProfileError] = useState<"consent" | "failed" | null>(null)
  const [message, setMessage] = useState("")
  const [conversation, dispatch] = useReducer(reduce, emptyConversation)
  const [busyTurn, setBusyTurn] = useState<string | null>(null)
  const [status, setStatus] = useState("Ready for your question.")
  // A deliberate guest or sign-out choice must hold: a profile fetch in
  // flight when the choice was made must not repaint a signed-in identity.
  const profileEpoch = useRef(0)
  const guestRef = useRef(false)
  const feedRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const focusTurn = useRef<string | null>(null)
  const announced = useRef<string>("")
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const pinned = useRef(true)

  const loadProfile = useCallback(() => {
    if (guestRef.current) return
    const current = ++profileEpoch.current
    // Sign-in is optional: the API answers this anonymous with the guest profile.
    api.GET("/me").then(
      ({ data, error: body, response }) => {
        if (profileEpoch.current !== current) return
        if (response.ok) {
          setProfile(data ?? null)
          setProfileError(null)
        } else if (response.status === 503 && body?.code === "consent_required") {
          setProfileError("consent")
        } else {
          setProfileError("failed")
        }
      },
      (err: unknown) => {
        if (profileEpoch.current !== current) return
        if (err instanceof ReauthRequiredError) setAuthError(true)
        else setProfileError("failed")
      },
    )
  }, [])

  useEffect(() => {
    loadProfile()
  }, [loadProfile])

  const turns = conversation.turns
  const busy = busyTurn !== null

  // Announce each step as it starts, and the outcome when the turn ends.
  useEffect(() => {
    const turn = turns.find((t) => t.id === busyTurn)
    if (!turn) return
    const running = [...turn.activities].reverse().find((a) => a.status === "running")
    if (running && announced.current !== running.id) {
      announced.current = running.id
      setStatus(`${running.label}…`)
    }
  }, [turns, busyTurn])

  // Follow the stream while the reader is at the bottom; scrolling up to
  // read stops the following until they return.
  useEffect(() => {
    const scroller = scrollRef.current
    if (!scroller) return
    const onScroll = () => {
      pinned.current = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80
    }
    scroller.addEventListener("scroll", onScroll, { passive: true })
    return () => scroller.removeEventListener("scroll", onScroll)
  }, [])
  useEffect(() => {
    const scroller = scrollRef.current
    if (scroller && busyTurn && pinned.current && turns.length > 0) {
      scroller.scrollTop = scroller.scrollHeight
    }
  }, [turns, busyTurn])

  // When an answer arrives the application moves focus to it (APG feed
  // pattern, ADR 0007); a stopped turn returns focus to the composer.
  useEffect(() => {
    const id = focusTurn.current
    if (!id || busyTurn === id) return
    const turn = turns.find((t) => t.id === id)
    if (!turn || turn.phase === "streaming") return
    focusTurn.current = null
    setStatus(finishedStatus(turn))
    if (turn.phase === "stopped") {
      inputRef.current?.focus()
      return
    }
    feedRef.current
      ?.querySelector<HTMLElement>(`[data-turn-id="${id}"]`)
      // The move is for screen readers; the ring shows once the reader moves through the feed.
      ?.focus({ preventScroll: true, focusVisible: false } as FocusOptions)
  }, [turns, busyTurn])

  const chooseGuest = () => {
    continueAsGuest?.()
    profileEpoch.current += 1
    guestRef.current = true
    setProfile(null)
    setGuest(true)
    setAuthError(false)
    setProfileError(null)
  }

  const chooseSignOut = () => {
    profileEpoch.current += 1
    guestRef.current = true
    setProfile(null)
    setProfileError(null)
    // logoutRedirect navigates the whole page; the local clears only keep
    // the render honest for the moment before the navigation lands.
    signOut?.()
  }

  const run = async (turnId: string, body: ChatRequest) => {
    const controller = new AbortController()
    abortRef.current = controller
    focusTurn.current = turnId
    setBusyTurn(turnId)
    setStatus("Working on it…")
    let ended = false
    try {
      for await (const event of streamChat(body, controller.signal)) {
        if (event.type === "RUN_FINISHED" || event.type === "RUN_ERROR") ended = true
        dispatch({ type: "event", turnId, event, at: Date.now() })
      }
      if (!ended) dispatch({ type: "failed", turnId, message: ASK_ERROR, at: Date.now() })
    } catch (err) {
      if (controller.signal.aborted) {
        dispatch({ type: "stopped", turnId, at: Date.now() })
      } else if (err instanceof ReauthRequiredError) {
        setAuthError(true)
        dispatch({ type: "failed", turnId, message: "Sign in again to continue.", at: Date.now() })
      } else {
        const text = err instanceof ChatHttpError && err.status === 429 ? BUSY_ERROR : ASK_ERROR
        dispatch({ type: "failed", turnId, message: text, at: Date.now() })
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      setBusyTurn(null)
    }
  }

  const ask = (text: string) => {
    const question = text.trim()
    if (!question || busy) return
    const turnId = nextTurnId()
    const history = historyOf(turns)
    pinned.current = true
    dispatch({ type: "ask", turnId, question, at: Date.now() })
    setMessage("")
    void run(turnId, { threadId: conversation.threadId, message: question, history })
  }

  const regenerate = () => {
    const last = turns.at(-1)
    if (!last || busy) return
    const history = historyOf(turns.slice(0, -1))
    dispatch({ type: "replace", turnId: last.id, question: last.question, at: Date.now() })
    void run(last.id, { threadId: conversation.threadId, message: last.question, history })
  }

  const stop = () => abortRef.current?.abort()

  const decide = (turnId: string, runId: string, decision: DraftDecision) => {
    if (busy) return
    dispatch({
      type: "decide",
      turnId,
      runId,
      state: decision.action === "confirm" ? "submitting" : "cancelled",
    })
    dispatch({ type: "resume", turnId, at: Date.now() })
    void run(turnId, {
      threadId: conversation.threadId,
      resume: {
        runId,
        action: decision.action,
        shortDescription: decision.shortDescription,
        description: decision.description || null,
        urgency: decision.urgency,
      },
    })
  }

  // The draft's checkpoint is gone (a restart or a cold start): the form
  // still holds what the person checked, so it opens the ticket directly.
  const openDirectly = async (turnId: string, runId: string, decision: DraftDecision) => {
    dispatch({ type: "decide", turnId, runId, state: "submitting" })
    try {
      const { data, response } = await api.POST("/tickets", {
        body: {
          shortDescription: decision.shortDescription,
          description: decision.description || null,
          urgency: decision.urgency,
        },
      })
      if (!response.ok || !data) throw new Error(String(response.status))
      dispatch({ type: "decide", turnId, runId, state: "confirmed" })
      dispatch({
        type: "local",
        turnId,
        component: { component: "ticket_created", ticket: data },
        text: `Ticket ${data.number} is open. Quote the number if you contact the service desk.`,
      })
      setStatus(`Ticket ${data.number} opened.`)
    } catch (err) {
      dispatch({ type: "decide", turnId, runId, state: "expired" })
      if (err instanceof ReauthRequiredError) setAuthError(true)
      setStatus(TICKET_ERROR)
    }
  }

  const newConversation = () => {
    if (busy) abortRef.current?.abort()
    dispatch({ type: "reset" })
    setStatus("New conversation.")
    inputRef.current?.focus()
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    ask(message)
  }

  const onComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      ask(message)
    }
  }

  // APG feed roving: Arrow/PageUp/Down step between articles, Home/End
  // jumps first/last, Ctrl+Home/End exits. No article is a tab stop:
  // Tab walks the articles' own controls; only editor keys pass through.
  const onFeedKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const feed = feedRef.current
    if (!feed) return
    const target = event.target as HTMLElement | null
    if (target?.closest("textarea, input, select, [role='radiogroup']")) return
    const current = target?.closest<HTMLElement>(FEED_ARTICLE_SELECTOR)
    if (!current) return
    const articles = Array.from(feed.querySelectorAll<HTMLElement>(FEED_ARTICLE_SELECTOR))
    const currentIndex = articles.indexOf(current)
    if (currentIndex === -1) return
    const focusArticle = (index: number) => {
      const clamped = Math.max(0, Math.min(articles.length - 1, index))
      articles[clamped]?.focus()
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "Home") {
      event.preventDefault()
      focusFeedExit(feed, false)
      return
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "End") {
      event.preventDefault()
      focusFeedExit(feed, true)
      return
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return
    switch (event.key) {
      case "ArrowDown":
      case "PageDown":
        event.preventDefault()
        focusArticle(currentIndex + 1)
        return
      case "ArrowUp":
      case "PageUp":
        event.preventDefault()
        focusArticle(currentIndex - 1)
        return
      case "Home":
        event.preventDefault()
        focusArticle(0)
        return
      case "End":
        event.preventDefault()
        focusArticle(articles.length - 1)
        return
    }
  }

  const showWelcome = turns.length === 0
  const setSize = turns.length + (showWelcome ? 1 : 0)

  return (
    <div className={styles.root}>
      <p className={styles.banner}>
        <span className={styles.bannerStrong}>Demo</span> · a fictional company and sample data
      </p>
      <header className={styles.header}>
        <div className={styles.brand}>
          <span className={styles.mark} aria-hidden="true">
            <ChatHelp20Regular />
          </span>
          <h1 className={styles.title}>
            IT Support <span className={styles.titleQuiet}>Assistant</span>
          </h1>
        </div>
        <div className={styles.actions}>
          {!authError &&
            // Only a bootstrap account with a fetched profile is an identity.
            // Without a sign-in configured (local development) the API
            // answers as its stand-in user, so the header names that user.
            (guest || (!signedIn && (signIn || !profile)) ? (
              <>
                <span className={styles.identity}>Guest</span>
                {signIn && (
                  <Button appearance="subtle" className={styles.headerButton} onClick={signIn}>
                    Sign in
                  </Button>
                )}
              </>
            ) : profile ? (
              <>
                <span className={styles.identity}>
                  <Avatar name={profile.displayName} size={24} aria-hidden="true" />
                  <span className={styles.name}>{profile.displayName}</span>
                </span>
                {signOut && (
                  <Button
                    appearance="subtle"
                    className={styles.headerButton}
                    onClick={chooseSignOut}
                  >
                    Sign out
                  </Button>
                )}
              </>
            ) : profileError ? null : (
              // Signed in, profile still in flight: the identity waits for
              // the fetch rather than flashing a guest or an empty header.
              <span className={styles.identity}>Loading your profile…</span>
            ))}
          {turns.length > 0 && (
            <Button
              appearance="subtle"
              className={mergeClasses(styles.headerButton, styles.newButton)}
              icon={{ children: <Add16Regular />, className: styles.newIcon }}
              onClick={newConversation}
            >
              <span className={styles.narrowHidden}>New conversation</span>
            </Button>
          )}
          <Tooltip
            content={theme.mode === "dark" ? "Use the light theme" : "Use the dark theme"}
            relationship="label"
          >
            <Button
              appearance="subtle"
              className={styles.headerButton}
              icon={theme.mode === "dark" ? <WeatherSunny20Regular /> : <WeatherMoon20Regular />}
              onClick={theme.toggle}
            />
          </Tooltip>
        </div>
      </header>
      <div className={styles.scroller} ref={scrollRef}>
        <main className={styles.workspace} aria-label="IT support workspace">
          {authError && (
            <div className={styles.notice}>
              <p role="alert" style={{ margin: 0 }}>
                Your signed-in session could not be renewed. Choose how to continue.
              </p>
              <div className={styles.noticeActions}>
                {signIn && (
                  <Button appearance="primary" onClick={signIn}>
                    Sign in again
                  </Button>
                )}
                <Button onClick={chooseGuest}>Continue as guest</Button>
                {signOut && <Button onClick={chooseSignOut}>Sign out</Button>}
              </div>
            </div>
          )}
          {profileError && (
            <div className={styles.notice}>
              <p role="alert" style={{ margin: 0 }}>
                {profileError === "consent"
                  ? "Your profile needs a one-time admin consent for directory access. Ask your administrator to grant it, then try again."
                  : PROFILE_ERROR}
              </p>
              <div className={styles.noticeActions}>
                <Button onClick={loadProfile}>Try again</Button>
              </div>
            </div>
          )}
          {/* The conversation itself is one APG feed; auth errors and alerts
            stay outside it so an alert is never read as a feed article. */}
          <div
            ref={feedRef}
            role="feed"
            aria-label="IT support conversation"
            aria-busy={busy}
            className={styles.feed}
            onKeyDown={onFeedKeyDown}
          >
            {showWelcome && (
              <article
                className={mergeClasses(styles.article, styles.welcome)}
                aria-labelledby="welcome-heading"
                tabIndex={-1}
                aria-posinset={1}
                aria-setsize={setSize}
                data-feed-index={1}
              >
                <div className={styles.intro}>
                  <p className={styles.eyebrow}>
                    {greeting(guest ? undefined : profile?.displayName)}
                  </p>
                  <h2 id="welcome-heading" className={styles.welcomeTitle}>
                    How can IT help today?
                  </h2>
                  <p className={styles.lede}>
                    Ask in your own words. I answer from the help centre and show the passages I
                    used, draft tickets for you to confirm, and look up your tickets, your profile
                    and service status.
                  </p>
                </div>
                <ul className={styles.groups} aria-label="Suggested questions">
                  {SUGGESTION_GROUPS.map((group) => (
                    <li key={group.title} className={styles.group}>
                      <h3 className={styles.groupHead}>
                        <span className={styles.groupIcon} aria-hidden="true">
                          {group.icon}
                        </span>
                        {group.title}
                      </h3>
                      <ul className={styles.questions}>
                        {group.questions.map((question) => (
                          <li key={question.text} className={styles.question}>
                            <button
                              type="button"
                              className={styles.suggestion}
                              disabled={busy}
                              onClick={() => ask(question.text)}
                            >
                              {question.icon}
                              <span>{question.text}</span>
                              <ChevronRight16Regular aria-hidden="true" />
                            </button>
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
                <section className={styles.pipeline} aria-labelledby="pipeline-heading">
                  <h3 id="pipeline-heading" className={styles.pipelineTitle}>
                    How an answer is made
                  </h3>
                  <ol className={styles.stages}>
                    {PIPELINE.map((stage, index) => (
                      <li key={stage.title} className={styles.stage}>
                        <span className={styles.stageTitle}>
                          <span className={styles.stageNumber} aria-hidden="true">
                            {String(index + 1).padStart(2, "0")}
                          </span>
                          {stage.title}
                        </span>
                        {stage.text}
                      </li>
                    ))}
                  </ol>
                </section>
              </article>
            )}
            {turns.map((turn, index) => {
              const headingId = `${turn.id}-heading`
              return (
                <article
                  key={turn.id}
                  className={styles.article}
                  aria-labelledby={headingId}
                  aria-busy={turn.phase === "streaming"}
                  tabIndex={-1}
                  aria-posinset={index + 1}
                  aria-setsize={setSize}
                  data-feed-index={index + 1}
                  data-turn-id={turn.id}
                >
                  <TurnView
                    turn={turn}
                    headingId={headingId}
                    isLast={index === turns.length - 1}
                    busy={busy}
                    onAsk={ask}
                    onRegenerate={regenerate}
                    onDecide={(runId, decision) => decide(turn.id, runId, decision)}
                    onOpenDirectly={(runId, decision) => openDirectly(turn.id, runId, decision)}
                  />
                </article>
              )
            })}
          </div>
        </main>
      </div>
      <div className={styles.composerBar}>
        <form className={styles.composer} onSubmit={submit} aria-label="Ask the assistant">
          <label htmlFor="composer-input" className="visually-hidden">
            Your IT question
          </label>
          <div className={styles.box}>
            <textarea
              id="composer-input"
              ref={inputRef}
              className={styles.input}
              value={message}
              onChange={(event) => {
                setMessage(event.target.value)
                fitToContent(event.target)
              }}
              onKeyDown={onComposerKeyDown}
              placeholder="Ask an IT question"
              rows={1}
              maxLength={2000}
              aria-describedby="composer-hint"
            />
            {busy ? (
              <Button
                type="button"
                appearance="secondary"
                className={styles.send}
                icon={<Stop16Filled />}
                onClick={stop}
                aria-label="Stop"
              />
            ) : (
              <Button
                type="submit"
                appearance="primary"
                className={styles.send}
                icon={<ArrowUp20Filled />}
                disabled={!message.trim()}
                aria-label="Ask"
              />
            )}
          </div>
          <div className={styles.foot}>
            {busy ? (
              <>
                <Spinner
                  size="extra-tiny"
                  aria-hidden="true"
                  spinner={{ className: styles.pendingIndicator }}
                  spinnerTail={{ className: styles.pendingIndicator }}
                />
                <span aria-hidden="true">Working on it…</span>
              </>
            ) : (
              <span id="composer-hint">
                <span className="visually-hidden">Enter sends, Shift+Enter adds a line. </span>
                Answers can be wrong: check the sources.
              </span>
            )}
            <span role="status" aria-live="polite" aria-atomic="true" className="visually-hidden">
              {status}
            </span>
          </div>
        </form>
      </div>
    </div>
  )
}
