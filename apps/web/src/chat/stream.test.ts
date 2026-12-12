import { describe, expect, it } from "vitest"
import { readEventStream } from "./stream"

function bodyOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

async function collect(chunks: string[]): Promise<string[]> {
  const out: string[] = []
  for await (const data of readEventStream(bodyOf(chunks))) out.push(data)
  return out
}

describe("readEventStream", () => {
  it("yields each event's data, across chunk boundaries", async () => {
    expect(await collect(['data: {"a":1}\n\ndata: {"b"', ":2}\n", "\n"])).toEqual([
      '{"a":1}',
      '{"b":2}',
    ])
  })

  it("joins multi-line data and ignores comments and other fields", async () => {
    expect(await collect([": keep-alive\n\nevent: x\nid: 3\ndata: one\ndata: two\n\n"])).toEqual([
      "one\ntwo",
    ])
  })

  it("accepts CRLF line endings and a final event without a blank line", async () => {
    expect(await collect(["data: first\r\n\r\ndata:second"])).toEqual(["first", "second"])
  })

  it("yields nothing for an empty body", async () => {
    expect(await collect([])).toEqual([])
  })
})
