import AxeBuilder from "@axe-core/playwright"
import { expect, type Page, test } from "@playwright/test"

// Screenshots are written only when SCREENSHOT_DIR is set (the PR's
// evidence); the assertions run either way.
const SCREENSHOT_DIR = process.env.SCREENSHOT_DIR

async function shot(page: Page, name: string) {
  if (SCREENSHOT_DIR) await page.screenshot({ path: `${SCREENSHOT_DIR}/${name}.png` })
}

async function expectAccessible(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze()
  expect(
    results.violations.map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.target.join(" ")) })),
  ).toEqual([])
}

async function ask(page: Page, question: string) {
  const input = page.getByLabel("Your IT question")
  await input.fill(question)
  await input.press("Enter")
}

const status = (page: Page) => page.getByRole("status").filter({ hasText: /./ }).last()

test.beforeEach(async ({ page }) => {
  // A fresh guest session per test, so ticket lists start empty.
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("e2e-init")) {
      sessionStorage.setItem("e2e-init", "1")
      localStorage.setItem("itsupport.guestSession", `e2e-${crypto.randomUUID()}`)
      localStorage.setItem("itsupport.theme", "light")
    }
  })
  await page.goto("/")
  await expect(page.getByRole("heading", { name: "How can IT help today?" })).toBeVisible()
})

test("the empty state offers suggestions and passes axe", async ({ page }) => {
  await expect(page.getByRole("feed", { name: "IT support conversation" })).toBeVisible()
  await expect(
    page.getByRole("list", { name: "Suggested questions" }).getByRole("button"),
  ).toHaveCount(6)
  await expectAccessible(page)
  await shot(page, "01-empty-state")
})

test("an answer streams with its steps, sources, checklist and follow-ups", async ({ page }) => {
  await ask(page, "How do I connect to the VPN?")
  // Mid-stream: the steps are visible and the article is busy.
  await expect(page.getByRole("list", { name: "Steps" })).toBeVisible()
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible()
  await shot(page, "02-streaming")
  await expect(page.getByText("Answer ready.")).toBeVisible({ timeout: 20_000 })
  const article = page.getByRole("article").last()
  await expect(article).toBeFocused()
  await expect(article.getByRole("heading", { name: "Sources" })).toBeVisible()
  await expect(
    article.getByRole("listitem", { name: /^Source 1: Connect to the VPN/ }),
  ).toBeVisible()
  await expect(article.getByRole("link", { name: /^Source 1:/ }).first()).toBeVisible()
  await expect(article.getByRole("heading", { name: /^Steps: / })).toBeVisible()
  await expect(article.getByRole("button", { name: /How I answered: 6 steps/ })).toHaveAttribute(
    "aria-expanded",
    "false",
  )
  await article.getByRole("button", { name: /How I answered/ }).click()
  await expect(article.getByRole("list", { name: "Steps" }).getByRole("listitem")).toHaveCount(6)
  await expect(article.getByRole("heading", { name: "Ask next" })).toBeVisible()
  await article
    .getByRole("link", { name: /^Source 1:/ })
    .first()
    .click()
  await expect(article.getByRole("listitem", { name: /^Source 1:/ })).toBeFocused()
  await expectAccessible(page)
  await article.getByRole("heading", { name: "Sources" }).scrollIntoViewIfNeeded()
  await shot(page, "03-answer-with-sources")
})

test("a ticket is drafted, confirmed and listed", async ({ page }) => {
  await ask(page, "Please open a ticket: my laptop won't start")
  const draft = page.getByRole("region", { name: "Ticket draft" })
  await expect(draft).toBeVisible({ timeout: 20_000 })
  await expect(status(page)).toHaveText("Ticket draft ready. Review it and confirm.")
  await expect(draft.getByLabel("Short description")).toHaveValue("My laptop won't start")
  await draft.getByLabel("Short description").fill("Laptop does not start after update")
  await draft.getByRole("radio", { name: /^High/ }).check()
  await expectAccessible(page)
  await shot(page, "04-ticket-draft")
  await draft.getByRole("button", { name: "Confirm and open ticket" }).click()
  const created = page.getByRole("region", { name: /^Ticket IT-\d{8}-[0-9A-Z]{4} opened$/ })
  await expect(created).toBeVisible({ timeout: 20_000 })
  await expect(created).toContainText("Laptop does not start after update")
  await expect(created).toContainText("High")
  await expect(draft).toContainText("Confirmed. The ticket is open.")
  await created.scrollIntoViewIfNeeded()
  await shot(page, "05-ticket-confirmed")
  await expectAccessible(page)

  await ask(page, "Show my tickets")
  // Without Entra (Development) every caller is the one development user,
  // so the list is that user's; a guest sees "Tickets opened in this browser".
  const table = page.getByRole("region", { name: "Your tickets" })
  await expect(table).toBeVisible({ timeout: 20_000 })
  await expect(
    table.getByRole("cell", { name: "Laptop does not start after update" }).first(),
  ).toBeVisible()
  await table.scrollIntoViewIfNeeded()
  await expectAccessible(page)
  await shot(page, "06-tickets-table")
})

test("cancelling a draft opens nothing", async ({ page }) => {
  await ask(page, "open a ticket: printer jams")
  const draft = page.getByRole("region", { name: "Ticket draft" })
  await draft.getByRole("button", { name: "Cancel" }).click()
  await expect(draft).toContainText("Cancelled. No ticket was opened.")
  await expect(page.getByRole("region", { name: /^Ticket IT-/ })).toHaveCount(0)
  await ask(page, "show my tickets")
  const table = page.getByRole("region", { name: "Your tickets" })
  await expect(table).toBeVisible({ timeout: 20_000 })
  await expect(table.getByText("printer jams")).toHaveCount(0)
})

test("service status is labelled as demo data", async ({ page }) => {
  await ask(page, "Is Teams down?")
  const card = page.getByRole("region", { name: "Service status" })
  await expect(card).toBeVisible({ timeout: 20_000 })
  await expect(card.getByText("Demo data", { exact: true })).toBeVisible()
  await expect(card).toContainText("Simulated")
})

test("stop ends the stream and regenerate answers again", async ({ page }) => {
  await ask(page, "How do I reset a forgotten password?")
  await page.getByRole("button", { name: "Stop" }).click()
  await expect(page.getByText("Stopped. The answer above is incomplete.")).toBeVisible()
  await expect(page.getByLabel("Your IT question")).toBeFocused()
  await page.getByRole("button", { name: "Regenerate" }).click()
  await expect(page.getByText("Answer ready.")).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole("article")).toHaveCount(1)
  await expect(page.getByText("Stopped. The answer above is incomplete.")).toHaveCount(0)
})

test("the feed is navigable with the keyboard", async ({ page }) => {
  await ask(page, "How do I add an office printer?")
  await expect(page.getByText("Answer ready.")).toBeVisible({ timeout: 20_000 })
  await ask(page, "Do I need the VPN for email?")
  await expect(page.getByRole("article")).toHaveCount(2)
  await expect(page.getByRole("article").nth(1)).toBeFocused({ timeout: 20_000 })
  await page.keyboard.press("ArrowUp")
  await expect(page.getByRole("article").first()).toBeFocused()
  await page.keyboard.press("End")
  await expect(page.getByRole("article").nth(1)).toBeFocused()
  await page.keyboard.press("Control+End")
  await expect(page.getByLabel("Your IT question")).toBeFocused()
})

test("the layout holds at 390 px and passes axe", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await expectAccessible(page)
  await shot(page, "07-mobile-empty")
  await ask(page, "How do I connect to the VPN?")
  await expect(page.getByText("Answer ready.")).toBeVisible({ timeout: 20_000 })
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  await expectAccessible(page)
  await page.getByRole("heading", { name: "Sources" }).scrollIntoViewIfNeeded()
  await shot(page, "08-mobile-answer")
})

test("dark mode passes axe", async ({ page }) => {
  await page.getByRole("button", { name: "Use the dark theme" }).click()
  await expect(page.getByRole("button", { name: "Use the light theme" })).toBeVisible()
  // The toggle's tooltip is open now; its portal must not cover the app.
  const uncovered = await page.evaluate(() =>
    document.getElementById("root")?.contains(document.elementFromPoint(640, 450)),
  )
  expect(uncovered).toBe(true)
  await expectAccessible(page)
  await ask(page, "I'm getting a new phone. How do I move my 2FA?")
  await expect(page.getByText("Answer ready.")).toBeVisible({ timeout: 20_000 })
  await expectAccessible(page)
  await shot(page, "09-dark-answer")
})
