import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";

const html = await readFile(new URL("../dist/index.html", import.meta.url), "utf8");

async function mount(page, { locale = "en-US", theme = "light", structuredLists = true, ownedTelegram = false } = {}) {
  await page.setContent("<style>body{margin:0}iframe{border:0;width:100%;height:100vh}</style><iframe title='Message Inbox' sandbox='allow-scripts'></iframe>");
  await page.evaluate(({ html, locale, theme, structuredLists, ownedTelegram }) => {
    const frame = document.querySelector("iframe");
    const scopes = [
      { provider: "discord", conversation_id: "100", label: "Synthetic engineering", allow_reply: true, coverage: "channel-history" },
      { provider: "telegram", conversation_id: "-100", label: "Synthetic notices", allow_reply: false, coverage: ownedTelegram ? "pending-and-session-retained" : "pending-bot-updates" }
    ];
    window.recordedCalls = [];
    window.hostMessages = [];
    window.completedCalls = [];
    function message(scope, id, value) {
      return { provider: scope.provider, conversation_id: scope.conversation_id, message_id: id, sender: "Example sender", timestamp: "2026-01-02T03:04:00Z", text: value };
    }
    const messages = {
      "100": [message(scopes[0], "20", "Synthetic release is ready. <img src=x onerror=alert(1)>"), message(scopes[0], "19", "Synthetic second message")],
      "-100": [message(scopes[1], "20", "Synthetic Telegram pending update")]
    };
    let prepared;
    const reply = (event, id, result) => event.source.postMessage({ jsonrpc: "2.0", id, result }, "*");
    const structured = (value) => ({ content: [], structuredContent: value });
    const list = (value) => ({ content: value.map((item) => ({ type: "text", text: JSON.stringify(item) })),
      ...(structuredLists ? { structuredContent: { result: value } } : {}) });
    window.addEventListener("message", (event) => {
      if (event.source !== frame.contentWindow) return;
      const { id, method, params } = event.data;
      window.hostMessages.push(method);
      if (method === "ui/initialize") {
        reply(event, id, { protocolVersion: params.protocolVersion, hostInfo: { name: "Synthetic host", version: "1" },
          hostCapabilities: { serverTools: {} }, hostContext: { locale, theme } });
      }
      if (method === "ui/notifications/size-changed" && params?.height) {
        frame.style.height = Math.max(850, params.height) + "px";
      }
      if (method !== "tools/call") return;
      const { name, arguments: args } = params;
      window.recordedCalls.push({ name, args });
      if (name === "list_providers") return reply(event, id, list(scopes.map((scope) => ({ provider: scope.provider, status: "configured" }))));
      if (name === "list_conversations") return reply(event, id, list(scopes));
      if (name === "list_messages" || name === "search_messages") {
        if (window.failNextCursor && args.cursor) {
          window.failNextCursor = false;
          return reply(event, id, { isError: true, content: [{ type: "text", text: "Synthetic page failure" }] });
        }
        const rows = messages[args.conversation_id];
        if (window.updatedFirstPage && args.provider === "discord" && !args.cursor) {
          rows[0].text = "Synthetic release refreshed";
        }
        const result = { provider: args.provider, conversation_id: args.conversation_id, messages: name === "search_messages" ? rows.filter((row) => row.text.includes(args.query)) : args.cursor ? rows.slice(1) : rows.slice(0, 1),
          scanned: rows.length, next_cursor: args.cursor || args.provider === "telegram" ? null : "discord:100:20", pending_queue_limit_reached: args.provider === "telegram" };
        const delay = window.delayDiscord && args.provider === "discord" ? 250 : 0;
        return setTimeout(() => {
          reply(event, id, { content: [{ type: "text", text: JSON.stringify(result) }] });
          window.completedCalls.push({ name, args });
        }, delay);
      }
      if (name === "read_message") {
        return reply(event, id, { content: [{ type: "text", text: JSON.stringify(messages[args.conversation_id].find((row) => row.message_id === args.message_id)) }] });
      }
      if (name === "prepare_reply") {
        prepared = { ...args, source_message_id: args.message_id, thread_id: null, draft_id: "synthetic-draft", status: "pending_confirmation" };
        return reply(event, id, structured(prepared));
      }
      if (name === "send_reply") {
        return reply(event, id, structured({ draft_id: prepared.draft_id, status: "uncertain" }));
      }
      if (name === "reply_status") {
        return reply(event, id, structured({ draft_id: prepared.draft_id, status: "uncertain" }));
      }
    });
    frame.srcdoc = html;
  }, { html, locale, theme, structuredLists, ownedTelegram });
  return page.frameLocator('iframe[title="Message Inbox"]');
}

test("actual built resource browses explicit scopes, searches, paginates, and requests one confirmed reply", async ({ page }) => {
  const output = [];
  page.on("console", (message) => output.push(message.text()));
  const frame = await mount(page);
  const calls = () => page.evaluate(() => window.recordedCalls);
  const scope = frame.getByRole("button", { name: /Synthetic engineering/ });
  await expect(scope).toBeVisible();
  expect((await calls()).map((call) => call.name).sort()).toEqual(["list_conversations", "list_providers"]);
  await scope.focus();
  await scope.press("Enter");
  await expect(frame.getByText(/Synthetic release is ready/)).toBeVisible();
  await frame.getByRole("button", { name: "Next page" }).click();
  await expect(frame.getByText("Synthetic second message")).toBeVisible();
  expect((await calls()).find((call) => call.args.cursor)?.args.cursor).toBe("discord:100:20");
  await frame.getByLabel("Search this conversation").fill("release");
  await frame.getByRole("button", { name: "Search", exact: true }).click();
  await frame.getByRole("button", { name: /Synthetic release is ready/ }).click();
  await expect(frame.locator("#detail")).toContainText("<img src=x onerror=alert(1)>");
  await expect(frame.locator("#detail img")).toHaveCount(0);
  await frame.getByLabel("Reply text").fill("Synthetic reply");
  await frame.getByRole("button", { name: "Prepare reply" }).click();
  await expect(frame.getByRole("heading", { name: "Prepared reply" })).toBeVisible();
  expect((await calls()).filter((call) => call.name === "send_reply")).toHaveLength(0);
  await frame.getByRole("button", { name: "Request confirmation" }).click();
  await expect(frame.getByText(/Outcome uncertain/)).toBeVisible();
  await expect(frame.getByRole("button", { name: "Request confirmation" })).toBeHidden();
  await frame.getByRole("button", { name: "Check status" }).click();
  await expect(frame.getByText(/Outcome uncertain/)).toBeVisible();
  expect((await calls()).filter((call) => call.name === "send_reply")).toEqual([{ name: "send_reply", args: { draft_id: "synthetic-draft" } }]);
  await frame.getByRole("button", { name: "Dismiss" }).click();
  await frame.getByRole("button", { name: /Synthetic notices/ }).click();
  await expect(frame.getByText(/Telegram pending bot updates only/)).toBeVisible();
  await expect(frame.getByText(/Pending update limit reached/)).toBeVisible();
  await frame.getByRole("button", { name: /Synthetic Telegram pending update/ }).click();
  await expect(frame.getByLabel("Reply text")).toBeHidden();
  expect(output.join(" ")).not.toContain("Synthetic release is ready");
  expect(await page.evaluate(() => window.hostMessages)).not.toContain("ui/update-model-context");
  expect(await page.evaluate(() => window.hostMessages)).not.toContain("ui/message");
});

test("rejects stale responses and respects Korean host language, theme and settings override", async ({ page }) => {
  const frame = await mount(page, { locale: "ko-KR", theme: "dark", structuredLists: false });
  await expect(frame.getByRole("heading", { name: "대화" })).toBeVisible();
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.evaluate(() => {
    const intruder = document.createElement("iframe");
    intruder.hidden = true;
    intruder.srcdoc = "<script>parent.frames[0].postMessage({jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{locale:'en-US',theme:'light'}},'*');parent.postMessage('synthetic spoof attempted','*');<\/script>";
    window.addEventListener("message", (event) => {
      if (event.source === intruder.contentWindow && event.data === "synthetic spoof attempted") {
        window.spoofAttempted = true;
      }
    });
    document.body.append(intruder);
  });
  await expect.poll(() => page.evaluate(() => window.spoofAttempted)).toBe(true);
  await expect(frame.getByRole("heading", { name: "대화" })).toBeVisible();
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.evaluate(() => { window.delayDiscord = true; });
  await frame.getByRole("button", { name: /Synthetic engineering/ }).click();
  await frame.getByRole("button", { name: /Synthetic notices/ }).click();
  await expect(frame.getByText("Synthetic Telegram pending update")).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.completedCalls.filter((call) => call.name === "list_messages").length)).toBe(2);
  await expect(frame.getByText("Synthetic release is ready", { exact: false })).toHaveCount(0);
  await frame.getByRole("button", { name: "설정" }).click();
  await frame.getByLabel("언어").selectOption("en");
  await frame.getByRole("button", { name: "Done" }).click();
  await expect(frame.getByRole("dialog")).toBeHidden();
  await expect(frame.getByRole("heading", { name: "Conversations" })).toBeVisible();
  await expect(frame.getByText("Synthetic Telegram pending update")).toBeVisible();
});

for (const width of [320, 768, 1280]) {
  test(`rendered ${width}px layout has no horizontal clipping`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 850 });
    const frame = await mount(page, { locale: width === 768 ? "ko-KR" : "fr-FR", theme: width === 768 ? "dark" : "light" });
    await frame.getByRole("button", { name: /Synthetic engineering/ }).click();
    await frame.getByRole("button", { name: /Synthetic release is ready/ }).click();
    await expect(frame.locator("#detail")).toContainText("Synthetic release");
    expect(await frame.locator("html").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await expect(frame.locator("html")).toHaveAttribute("lang", width === 768 ? "ko" : "en");
    await page.screenshot({ path: testInfo.outputPath("inbox.png"), fullPage: true });
  });
}

test("opted-in Telegram coverage identifies session retention without acknowledging on read", async ({ page }) => {
  const frame = await mount(page, { ownedTelegram: true });
  await frame.getByRole("button", { name: /Synthetic notices/ }).click();
  await expect(frame.getByText(/Telegram pending updates and session-retained text/)).toBeVisible();
  await frame.getByRole("button", { name: /Synthetic Telegram pending update/ }).click();
  await expect(frame.locator("#detail")).toContainText("Synthetic Telegram pending update");
  expect((await page.evaluate(() => window.recordedCalls)).map((call) => call.name).sort()).toEqual(
    ["list_conversations", "list_messages", "list_providers", "read_message"]);
});

test("previous refetches the scoped cursor, failed navigation preserves position, and search resets history", async ({ page }) => {
  const frame = await mount(page);
  const previous = frame.getByRole("button", { name: "Previous page" });
  const next = frame.getByRole("button", { name: "Next page" });
  await frame.getByRole("button", { name: /Synthetic engineering/ }).click();
  await expect(frame.getByText(/Synthetic release is ready/)).toBeVisible();
  await expect(previous).toBeDisabled();
  await page.evaluate(() => { window.failNextCursor = true; });
  await next.click();
  await expect(frame.getByText("Could not load the selection. Try selecting it again.")).toBeVisible();
  await expect(frame.getByText(/Synthetic release is ready/)).toBeVisible();
  await expect(previous).toBeDisabled();
  await expect(next).toBeEnabled();
  await next.click();
  await expect(frame.getByText("Synthetic second message")).toBeVisible();
  await expect(frame.locator("#page-info")).toContainText("Page 2");
  await expect(previous).toBeEnabled();

  await page.evaluate(() => { window.updatedFirstPage = true; });
  await previous.focus();
  await previous.press("Enter");
  await expect(frame.getByText("Synthetic release refreshed")).toBeVisible();
  await expect(frame.locator("#page-info")).toContainText("Page 1");
  await expect(previous).toBeDisabled();
  expect((await page.evaluate(() => window.recordedCalls.filter((call) => call.name === "list_messages"))).map((call) => call.args.cursor ?? null)).toEqual(
    [null, "discord:100:20", "discord:100:20", null]);

  await next.click();
  await expect(previous).toBeEnabled();
  await frame.getByLabel("Search this conversation").fill("release");
  await frame.getByRole("button", { name: "Search", exact: true }).click();
  await expect(frame.getByText("Synthetic release refreshed")).toBeVisible();
  await expect(previous).toBeDisabled();
  await next.click();
  await expect(previous).toBeEnabled();
  await frame.getByRole("button", { name: /Synthetic notices/ }).click();
  await expect(frame.getByText("Synthetic Telegram pending update")).toBeVisible();
  await expect(previous).toBeDisabled();
  await expect(frame.getByLabel("Search this conversation")).toHaveValue("");
});

test("a late next-page response cannot restore another conversation's cursor history", async ({ page }) => {
  const frame = await mount(page);
  await frame.getByRole("button", { name: /Synthetic engineering/ }).click();
  await expect(frame.getByText(/Synthetic release is ready/)).toBeVisible();
  await page.evaluate(() => { window.delayDiscord = true; });
  await frame.getByRole("button", { name: "Next page" }).click();
  await frame.getByRole("button", { name: /Synthetic notices/ }).click();
  await expect(frame.getByText("Synthetic Telegram pending update")).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.completedCalls.filter((call) => call.name === "list_messages").length)).toBe(3);
  await expect(frame.getByText("Synthetic second message")).toHaveCount(0);
  await expect(frame.getByRole("button", { name: "Previous page" })).toBeDisabled();
  await expect(frame.locator("#page-info")).toContainText("Page 1");
});
