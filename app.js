import { App, applyDocumentTheme, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import { JSONRPCMessageSchema } from "@modelcontextprotocol/core";
import dictionaries from "./locale.json";
import "./app.css";

const $ = (id) => document.getElementById(id);
const app = new App({ name: "Message Inbox", version: "0.4.0" }, {}, { strict: true, autoResize: true, webMcpBridge: false });
// The SDK's default transport logs full JSON-RPC payloads to the console.
// Only accept host-window messages and never log message contents.
const transport = {
  async start() { window.addEventListener("message", this.receive); },
  async send(message) { window.parent.postMessage(message, "*"); },
  async close() { window.removeEventListener("message", this.receive); this.onclose?.(); },
  receive: (event) => {
    if (event.source !== window.parent) return;
    const parsed = JSONRPCMessageSchema.safeParse(event.data);
    if (parsed.success) transport.onmessage?.(parsed.data);
  }
};
let preference = "system";
try { preference = localStorage.getItem("message-inbox-language") || "system"; } catch {}
if (!["system", "en", "ko"].includes(preference)) preference = "system";
let locale = "en";
let scopes = [];
let providers = [];
let scope = null;
let page = null;
let cursorHistory = [null];
let selected = null;
let draft = null;
let scopeRevision = 0;
let detailRevision = 0;
let query = "";
let busy = false;
let replyBusy = false;
let attempted = false;
let notice = "choose";
let detailNotice = "selectMessage";
let replyNotice = "";

const t = (key) => dictionaries[locale][key] ?? dictionaries.en[key] ?? key;
const providerName = (provider) => provider === "discord" ? "Discord" : "Telegram";
const sameScope = (a, b) => a?.provider === b?.provider && a?.conversation_id === b?.conversation_id;
const text = (tag, value, cls) => {
  const element = document.createElement(tag);
  element.textContent = value ?? "";
  if (cls) element.className = cls;
  return element;
};
function fields(container, entries) {
  container.replaceChildren();
  for (const [key, value] of entries) {
    if (value !== null && value !== undefined) container.append(text("dt", t(key)), text("dd", value));
  }
}
function updateLocale(context = app.getHostContext()) {
  const system = context?.locale ?? navigator.language;
  locale = preference === "system" ? (/^ko(?:-|$)/i.test(system) ? "ko" : "en") : preference;
  document.documentElement.lang = locale;
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  applyContext(context);
  render();
}
function applyContext(context) {
  if (context?.theme) applyDocumentTheme(context.theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
}
function dateText(timestamp) {
  const date = new Date(timestamp);
  return Number.isNaN(date.valueOf()) ? timestamp : new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

async function call(name, args = {}) {
  const result = await app.callServerTool({ name, arguments: args });
  if (result.isError) throw new Error("Tool failed");
  const isList = name === "list_providers" || name === "list_conversations";
  if (isList && Array.isArray(result.structuredContent?.result)) return result.structuredContent.result;
  if (!isList && result.structuredContent != null) return result.structuredContent;
  const items = result.content.filter((item) => item.type === "text").map((item) => JSON.parse(item.text));
  if (isList) {
    return items.length === 1 && Array.isArray(items[0]) ? items[0] : items;
  }
  if (items.length !== 1) throw new Error("Unexpected response");
  return items[0];
}
function row(title, meta, preview, active, onClick, disabled = false) {
  const li = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.disabled = disabled;
  button.setAttribute("aria-pressed", String(active));
  button.append(text("span", title, "row-title"), text("span", meta, "row-meta"));
  if (preview !== undefined) button.append(text("span", preview, "row-preview"));
  button.addEventListener("click", onClick);
  li.append(button);
  return li;
}
function render() {
  $("notice").textContent = t(notice);
  $("providers").replaceChildren(...providers.map((entry) => text("li", `${providerName(entry.provider)} · ${t(entry.status)}`)));
  $("conversations").replaceChildren(...scopes.map((entry) => row(
    entry.label, `${providerName(entry.provider)} · ${t(entry.allow_reply ? "replyEnabled" : "readOnly")}`, undefined,
    sameScope(scope, entry), () => chooseScope(entry)
  )));
  if (!scopes.length && providers.length) $("conversations").append(text("li", t("emptyScopes"), "muted"));
  $("message-heading").textContent = scope ? scope.label : t("messages");
  $("coverage").textContent = scope ? t(scope.coverage === "pending-and-session-retained" ? "telegramRetained" : scope.provider === "telegram" ? "telegramCoverage" : "discordCoverage") : "";
  $("query").disabled = !scope || busy || !!draft || replyBusy;
  $("search-button").disabled = $("query").disabled;
  $("clear").disabled = $("query").disabled;
  $("previous").disabled = busy || cursorHistory.length < 2 || !!draft || replyBusy;
  $("next").disabled = busy || !page?.next_cursor || !!draft || replyBusy;
  $("page-info").textContent = busy ? t("loading") : page ? `${t("page")} ${cursorHistory.length} · ${t("pageSummary")}: ${page.messages.length} / ${page.scanned}${page.pending_queue_limit_reached ? " · " + t("queueLimit") : ""}` : "";
  $("messages").replaceChildren(...(page?.messages ?? []).map((message) => row(
    message.sender || t("sender"), dateText(message.timestamp), message.text || t("noText"),
    selected?.message_id === message.message_id, () => chooseMessage(message), busy
  )));
  if (page && !page.messages.length) $("messages").append(text("li", t("emptyMessages"), "muted"));
  const details = $("detail");
  details.replaceChildren();
  if (selected) {
    const dl = document.createElement("dl");
    fields(dl, [
      ["provider", providerName(selected.provider)], ["conversationId", selected.conversation_id],
      ["messageId", selected.message_id], ["threadId", selected.thread_id], ["sender", selected.sender],
      ["time", dateText(selected.timestamp)]
    ]);
    details.append(dl, text("p", selected.text || t("noText"), "message-text"));
  } else details.append(text("p", t(detailNotice), "muted"));
  $("reply-form").hidden = !selected || !scope?.allow_reply || !!draft;
  $("reply").disabled = replyBusy;
  $("prepare").disabled = replyBusy;
  $("draft").hidden = !draft;
  if (draft) {
    fields($("draft-target"), [["provider", providerName(draft.provider)], ["conversationId", draft.conversation_id],
      ["messageId", draft.source_message_id], ["threadId", draft.thread_id]]);
    $("draft-text").textContent = draft.text;
    $("send").hidden = attempted;
    $("send").disabled = replyBusy;
    $("status").hidden = !attempted;
    $("status").disabled = replyBusy;
    $("cancel").disabled = replyBusy;
    $("reply-status").textContent = t(replyNotice);
  } else {
    $("draft-target").replaceChildren();
    $("draft-text").textContent = "";
    $("reply-status").textContent = "";
  }
}
function blockDraft() {
  if (!draft && !replyBusy) return false;
  notice = "blocked";
  render();
  return true;
}
function clearDetails() {
  detailRevision++;
  selected = null;
  detailNotice = "selectMessage";
  $("reply").value = "";
}
async function chooseScope(entry) {
  if (blockDraft()) return;
  scope = entry;
  query = "";
  $("query").value = "";
  const revision = scopeRevision + 1;
  await loadPage([null], true);
  if (revision === scopeRevision) $("message-heading").focus();
}
async function loadPage(nextHistory, reset = false) {
  if (!scope) return false;
  const revision = ++scopeRevision;
  const target = scope;
  const cursor = nextHistory.at(-1);
  clearDetails();
  if (reset) {
    page = null;
    cursorHistory = [null];
  }
  busy = true;
  notice = "loading";
  render();
  try {
    const args = { provider: target.provider, conversation_id: target.conversation_id, limit: 20 };
    if (cursor) args.cursor = cursor;
    if (query) args.query = query;
    const result = await call(query ? "search_messages" : "list_messages", args);
    if (revision !== scopeRevision) return false;
    const next = result.next_cursor;
    const prefix = `${target.provider}:${target.conversation_id}:`;
    if (!sameScope(result, target) || !Array.isArray(result.messages) ||
        result.messages.some((message) => !sameScope(message, target)) ||
        (next !== null && (typeof next !== "string" || !next.startsWith(prefix) || nextHistory.includes(next)))) {
      throw new Error("Wrong scope or cursor");
    }
    page = result;
    cursorHistory = nextHistory;
    notice = "";
    return true;
  } catch {
    if (revision === scopeRevision) notice = "readError";
    return false;
  } finally {
    if (revision === scopeRevision) { busy = false; render(); }
  }
}
async function chooseMessage(message) {
  if (blockDraft() || busy || !sameScope(message, scope)) return;
  clearDetails();
  const revision = detailRevision;
  detailNotice = "loading";
  render();
  try {
    const record = await call("read_message", { provider: message.provider, conversation_id: message.conversation_id, message_id: message.message_id });
    if (revision !== detailRevision) return;
    if (!sameScope(record, scope) || record.message_id !== message.message_id) throw new Error("Wrong message");
    selected = record;
  } catch { if (revision === detailRevision) detailNotice = "readError"; }
  if (revision === detailRevision) { render(); $("detail-heading").focus(); }
}
function search() {
  if (blockDraft() || !scope || busy) return;
  query = $("query").value.trim();
  void loadPage([null], true);
}
$("search-form").addEventListener("submit", (event) => { event.preventDefault(); search(); });
$("search-button").addEventListener("click", search);
$("query").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  search();
});
$("clear").addEventListener("click", () => {
  if (blockDraft() || !scope || busy) return;
  $("query").value = "";
  query = "";
  void loadPage([null], true);
});
async function navigatePage(nextHistory, button) {
  const revision = scopeRevision + 1;
  const loaded = await loadPage(nextHistory);
  if (revision === scopeRevision) {
    if (loaded) $("message-heading").focus();
    else button.focus();
  }
}
$("previous").addEventListener("click", () => {
  if (!blockDraft() && !busy && cursorHistory.length > 1) void navigatePage(cursorHistory.slice(0, -1), $("previous"));
});
$("next").addEventListener("click", () => {
  if (!blockDraft() && !busy && page?.next_cursor) void navigatePage([...cursorHistory, page.next_cursor], $("next"));
});
async function prepareReply() {
  if (!selected || !scope?.allow_reply || replyBusy || draft || !$("reply-form").reportValidity()) return;
  const target = selected;
  const content = $("reply").value;
  replyBusy = true;
  render();
  try {
    const prepared = await call("prepare_reply", { provider: target.provider, conversation_id: target.conversation_id, message_id: target.message_id, text: content });
    if (!sameScope(prepared, target) || prepared.source_message_id !== target.message_id ||
        prepared.text !== content || (prepared.thread_id ?? null) !== (target.thread_id ?? null) ||
        prepared.status !== "pending_confirmation" || typeof prepared.draft_id !== "string") throw new Error("Wrong draft");
    draft = prepared;
    attempted = false;
    replyNotice = "pending_confirmation";
    notice = "";
  } catch { notice = "prepareError"; }
  finally { replyBusy = false; render(); if (draft) $("send").focus(); }
}
$("reply-form").addEventListener("submit", (event) => { event.preventDefault(); void prepareReply(); });
$("prepare").addEventListener("click", () => void prepareReply());
function replyOutcome(result) {
  const states = ["pending_confirmation", "dispatching", "sent", "rejected", "uncertain", "not_confirmed", "unavailable"];
  return result.draft_id === draft?.draft_id && states.includes(result.status) ? result.status : "confirmationError";
}
$("send").addEventListener("click", async () => {
  if (!draft || attempted || replyBusy) return;
  attempted = true;
  replyBusy = true;
  replyNotice = "dispatching";
  render();
  try {
    const result = await call("send_reply", { draft_id: draft.draft_id });
    replyNotice = replyOutcome(result);
  } catch { replyNotice = "confirmationError"; }
  finally { replyBusy = false; render(); $("status").focus(); }
});
$("status").addEventListener("click", async () => {
  if (!draft || !attempted || replyBusy) return;
  replyBusy = true;
  render();
  try {
    const result = await call("reply_status", { draft_id: draft.draft_id });
    replyNotice = replyOutcome(result);
  } catch { replyNotice = "confirmationError"; }
  finally { replyBusy = false; render(); }
});
$("cancel").addEventListener("click", () => {
  if (replyBusy) return;
  draft = null;
  attempted = false;
  replyNotice = "";
  $("reply").value = "";
  notice = "";
  render();
  $("reply").focus();
});
$("settings").addEventListener("click", () => { $("locale").value = preference; $("settings-dialog").showModal(); });
$("settings-close").addEventListener("click", () => $("settings-dialog").close());
$("locale").addEventListener("change", () => {
  preference = $("locale").value;
  try { localStorage.setItem("message-inbox-language", preference); } catch {}
  updateLocale();
});
app.onhostcontextchanged = () => updateLocale();
updateLocale();
try {
  await app.connect(transport);
  updateLocale();
  [providers, scopes] = await Promise.all([call("list_providers"), call("list_conversations")]);
  render();
} catch { notice = "connectionError"; render(); }
