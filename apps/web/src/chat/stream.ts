import { api } from "../api/client"
import type { components } from "../api/schema"

type Schemas = components["schemas"]
export type ChatEvent = Schemas["ChatEvent"]
export type ChatRequest = Schemas["ChatRequest"]

/**
 * Reads a text/event-stream body into its `data:` payloads. Events are
 * separated by a blank line; a payload may span several `data:` lines.
 */
export async function* readEventStream(body: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = body
    .pipeThrough(new TextDecoderStream() as unknown as ReadableWritablePair<string, Uint8Array>)
    .getReader()
  let buffer = ""
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += value.replace(/\r\n/g, "\n")
      let boundary = buffer.indexOf("\n\n")
      while (boundary !== -1) {
        const block = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        const data = dataOf(block)
        if (data !== null) yield data
        boundary = buffer.indexOf("\n\n")
      }
    }
    const tail = dataOf(buffer)
    if (tail !== null) yield tail
  } finally {
    reader.releaseLock()
  }
}

function dataOf(block: string): string | null {
  const lines = block
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).replace(/^ /, ""))
  return lines.length ? lines.join("\n") : null
}

export class ChatHttpError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`The chat request failed with HTTP ${status}`)
    this.status = status
  }
}

/**
 * Runs one turn: posts the request through the typed client (so the auth
 * and guest-session middleware apply) and yields the contract's events as
 * they arrive. Aborting the signal stops the stream.
 */
export async function* streamChat(
  body: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const { response } = await api.POST("/chat", { body, parseAs: "stream", signal })
  if (!response.ok || !response.body) throw new ChatHttpError(response.status)
  for await (const data of readEventStream(response.body)) {
    try {
      yield JSON.parse(data) as ChatEvent
    } catch {
      // A malformed frame is skipped rather than ending the turn.
    }
  }
}
