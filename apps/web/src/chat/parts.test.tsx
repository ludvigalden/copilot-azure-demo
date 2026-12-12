// @vitest-environment jsdom
import { FluentProvider } from "@fluentui/react-components"
import { act, type ReactNode } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { appTheme } from "../theme"
import {
  Checklist,
  ProfileCard,
  ServiceStatus,
  SourceCards,
  TicketDraftForm,
  TicketTable,
} from "./parts"

let container: HTMLDivElement
let root: Root

function render(node: ReactNode): HTMLDivElement {
  act(() => root.render(<FluentProvider theme={appTheme}>{node}</FluentProvider>))
  return container
}

const CALLER = { displayName: "Jane Doe", email: "jane@contoso.com" }
const DRAFT = {
  component: "ticket_draft" as const,
  runId: "r1",
  shortDescription: "Printer jams",
  description: "Third floor",
  urgency: "low" as const,
  caller: CALLER,
  system: "servicenow" as const,
}

beforeEach(() => {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement("div")
  document.body.append(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  document.body.innerHTML = ""
})

describe("the generative UI parts", () => {
  it("renders source cards as targets for the citation links, with plain passages", () => {
    const el = render(
      <SourceCards
        turnId="t1"
        sources={[
          {
            index: 1,
            id: "vpn-0",
            title: "VPN",
            section: "Connect",
            url: "https://kb.example/vpn.md#connect",
            passage: "**Open** the [client](https://x).",
          },
          {
            index: 2,
            id: "wifi-1",
            title: "Wi-Fi",
            section: "Guests",
            url: "kb/wifi.md",
            passage: "Ask.",
          },
        ]}
      />,
    )
    const items = [...el.querySelectorAll("li")]
    expect(items.map((li) => li.getAttribute("aria-label"))).toEqual([
      "Source 1: VPN, Connect",
      "Source 2: Wi-Fi, Guests",
    ])
    expect(items[0]?.getAttribute("tabindex")).toBe("-1")
    expect(items[0]?.textContent).toContain("Open the client.")
    expect(items[0]?.querySelector("a")?.getAttribute("target")).toBe("_blank")
    // A relative link (the local stand-in) is not offered as a link.
    expect(items[1]?.querySelector("a")).toBeNull()
  })

  it("renders a checklist as an ordered list that names its source", () => {
    const el = render(
      <Checklist
        turnId="t1"
        title="Connect"
        steps={["Open the client", "Sign in"]}
        sourceIndex={1}
      />,
    )
    expect([...el.querySelectorAll("ol li, ul li")].map((li) => li.textContent?.trim())).toEqual(
      expect.arrayContaining([expect.stringContaining("Open the client")]),
    )
    expect(el.textContent).toContain("Connect")
  })

  it("lets the person edit a draft before confirming, and cancel it", async () => {
    const onDecide = vi.fn()
    const el = render(
      <TicketDraftForm
        draft={DRAFT}
        state="pending"
        onDecide={onDecide}
        onOpenDirectly={vi.fn()}
      />,
    )
    expect(el.textContent).toContain("Nothing is sent to ServiceNow until you confirm")
    const input = el.querySelector("input") as HTMLInputElement
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set
    await act(async () => {
      setter?.call(input, "  Printer jams on floor 3  ")
      input.dispatchEvent(new Event("input", { bubbles: true }))
    })
    const button = (label: string) =>
      [...el.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)
    await act(async () => button("Confirm and open ticket")?.click())
    expect(onDecide).toHaveBeenLastCalledWith({
      action: "confirm",
      shortDescription: "Printer jams on floor 3",
      description: "Third floor",
      urgency: "low",
    })
    await act(async () => button("Cancel")?.click())
    expect(onDecide).toHaveBeenLastCalledWith(expect.objectContaining({ action: "cancel" }))
  })

  it("refuses an empty summary", async () => {
    const onDecide = vi.fn()
    const el = render(
      <TicketDraftForm
        draft={DRAFT}
        state="pending"
        onDecide={onDecide}
        onOpenDirectly={vi.fn()}
      />,
    )
    const input = el.querySelector("input") as HTMLInputElement
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set
    await act(async () => {
      setter?.call(input, "   ")
      input.dispatchEvent(new Event("input", { bubbles: true }))
    })
    const confirm = [...el.querySelectorAll("button")].find((b) =>
      b.textContent?.includes("Confirm"),
    )
    expect(confirm?.disabled).toBe(true)
    expect(onDecide).not.toHaveBeenCalled()
  })

  it.each([
    ["confirmed", "Confirmed. The ticket is open."],
    ["cancelled", "Cancelled. No ticket was opened."],
  ] as const)("shows a %s draft read-only", (state, text) => {
    const el = render(
      <TicketDraftForm draft={DRAFT} state={state} onDecide={vi.fn()} onOpenDirectly={vi.fn()} />,
    )
    expect(el.textContent).toContain(text)
    expect([...el.querySelectorAll("button")].some((b) => b.textContent?.includes("Confirm"))).toBe(
      false,
    )
  })

  it("opens an expired draft directly", async () => {
    const onOpenDirectly = vi.fn()
    const el = render(
      <TicketDraftForm
        draft={DRAFT}
        state="expired"
        onDecide={vi.fn()}
        onOpenDirectly={onOpenDirectly}
      />,
    )
    const open = [...el.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Open the ticket directly",
    )
    await act(async () => open?.click())
    expect(onOpenDirectly).toHaveBeenCalledWith(expect.objectContaining({ action: "confirm" }))
  })

  it("titles a ticket table by its scope and makes the scroll region focusable", () => {
    const el = render(
      <TicketTable
        scope="guest_session"
        tickets={[
          {
            number: "IT-20261212-ABCD",
            shortDescription: "VPN down",
            caller: CALLER,
            createdAt: "2026-12-12T09:00:00Z",
            status: "in_progress",
            urgency: "high",
          },
        ]}
      />,
    )
    expect(el.querySelector("h3")?.textContent).toBe("Tickets opened in this browser")
    const region = el.querySelector('section[aria-label="Ticket list, scrollable"]')
    expect(region?.getAttribute("tabindex")).toBe("0")
    expect(el.querySelectorAll("th")).toHaveLength(5)
    expect(el.querySelector("tbody")?.textContent).toContain("In progress")
    render(<TicketTable scope="caller" tickets={[]} />)
    expect(container.textContent).toContain("Your tickets")
    expect(container.textContent).toContain("No tickets yet.")
  })

  it("labels the stand-in profile and the simulated service status as demo data", () => {
    let el = render(
      <ProfileCard
        card={{
          component: "profile_card",
          origin: "development",
          profile: {
            ...CALLER,
            department: "Finance",
            manager: { displayName: "Ann", email: "ann@contoso.com" },
          },
        }}
      />,
    )
    expect(el.textContent).toContain("Demo data")
    expect(el.textContent).toContain("Ann (ann@contoso.com)")
    el = render(
      <ProfileCard card={{ component: "profile_card", origin: "directory", profile: CALLER }} />,
    )
    expect(el.textContent).not.toContain("Demo data")
    expect(el.textContent).toContain("Microsoft Graph")
    el = render(
      <ServiceStatus
        card={{
          component: "service_status",
          demoData: true,
          services: [{ service: "VPN", status: "degraded", summary: "Slow in Europe" }],
        }}
      />,
    )
    expect(el.textContent).toContain("Demo data")
    expect(el.textContent).toContain("Simulated")
    expect(el.textContent).toContain("Degraded")
  })
})
