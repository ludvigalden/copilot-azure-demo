import createClient from "openapi-fetch"
import type { components, paths } from "./schema"

type Schemas = components["schemas"]
export type AuthConfig = Schemas["AuthConfig"]
export type ClientConfig = Schemas["ClientConfig"]
export type Ticket = Schemas["Ticket"]
export type Urgency = Schemas["Urgency"]
export type UserProfile = Schemas["UserProfile"]

export const api = createClient<paths>({ baseUrl: "/api" })

const GUEST_SESSION_KEY = "itsupport.guestSession"

/**
 * The browser's guest session: a random id kept in localStorage and sent
 * as X-Guest-Session, so a guest sees the tickets this browser opened and
 * no one else's. The API ignores it for a signed-in caller.
 */
function guestSession(storage: Pick<Storage, "getItem" | "setItem"> | null = safeStorage()) {
  const existing = storage?.getItem(GUEST_SESSION_KEY)
  if (existing && /^[A-Za-z0-9_-]{8,64}$/.test(existing)) return existing
  const fresh = `g-${crypto.randomUUID()}`
  storage?.setItem(GUEST_SESSION_KEY, fresh)
  return fresh
}

function safeStorage(): Storage | null {
  try {
    return globalThis.localStorage ?? null
  } catch {
    return null
  }
}

api.use({
  onRequest({ request }) {
    request.headers.set("X-Guest-Session", guestSession())
    return request
  },
})

/** True only when /api/config returned a non-null auth block. */
export function needsAuth(
  config: ClientConfig | null | undefined,
): config is ClientConfig & { auth: AuthConfig } {
  return config?.auth != null
}

/**
 * Thrown at the client's auth boundary when a signed-in account's token
 * cannot be renewed silently. The request is blocked: it must not travel
 * without credentials and have the API answer as a guest by accident. The
 * UI catches this and offers an explicit re-auth, continue-as-guest or
 * sign-out choice.
 */
export class ReauthRequiredError extends Error {}
