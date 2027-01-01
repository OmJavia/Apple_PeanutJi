// Shared by every Orders page.
const esc = v => String(v ?? "").replace(/[&<>"']/g, ch => `&#${ch.charCodeAt(0)};`);
const $ = id => document.getElementById(id);

function toast(message, url) {
  const box = $("toast");
  box.innerHTML = url ? `${esc(message)} <a href="${esc(url)}">Open</a>` : esc(message);
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, url ? 12000 : 5000);
}

async function send(url, body = {}) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (res.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search); throw new Error("Sign in first."); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const first = data.detail?.[0];
    throw new Error(data.error || (first ? `Check "${first.loc.at(-1)}": ${first.msg}` : "Not saved. Please try again."));
  }
  return data;
}

// One press, one request: the button is off until the answer is here.
async function press(btn, work) {
  btn.disabled = true;
  try { await work(); }
  catch (error) { toast(error instanceof TypeError ? "No connection. Please try again." : error.message); }
  btn.disabled = false;
}

// ---- Alerts on this device
const KEY = document.body.dataset.pushKey;
const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const installed = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
let installer, device;
addEventListener("beforeinstallprompt", e => { e.preventDefault(); installer = e; document.querySelectorAll("[data-install]").forEach(b => { b.hidden = false; }); });

const toKey = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), ch => ch.charCodeAt(0));
const fromKey = raw => btoa(String.fromCharCode(...new Uint8Array(raw))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function deviceName() {
  const a = navigator.userAgent;
  const kind = ios ? "iPhone or iPad" : /Android/.test(a) ? "Android phone" : /Mac/.test(a) ? "Mac" : /Windows/.test(a) ? "Windows" : "Computer";
  return kind + (installed ? ", app" : ", browser");
}

async function register(sub) {
  const { endpoint, keys } = sub.toJSON();
  await send("/api/orders/push/on", { endpoint, ...keys, name: deviceName() });
  device = sub;
}

async function alertState() {
  if (ios && !installed) return "ios";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "unsupported";
  if (Notification.permission === "denied") return "blocked";
  await navigator.serviceWorker.register("/sw.js");
  const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
  if (!sub || Notification.permission !== "granted") return "off";
  const key = sub.options.applicationServerKey;
  if (key && fromKey(key) !== KEY) { await sub.unsubscribe(); return "off"; } // the server has a new key
  await register(sub); // again each time, in case the server lost it
  return "on";
}

async function showAlertState() {
  const box = $("alerts");
  if (!box) return;
  let state = "unsupported";
  try { state = await alertState(); } catch (error) { console.error(error); }
  box.querySelectorAll("[data-state]").forEach(part => { part.hidden = part.dataset.state !== state; });
  box.hidden = state === "on" && box.hasAttribute("data-quiet");
}

const turnOn = btn => press(btn, async () => {
  const answer = await Notification.requestPermission(); // must come first: iPhones allow it only right after a tap
  if (answer === "granted") {
    toast("Turning alerts on. The first time can take half a minute.");
    const worker = await navigator.serviceWorker.ready;
    await register(await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toKey(KEY) }));
    await send("/api/orders/push/test", { endpoint: device.endpoint });
    toast("Alerts are on. A test alert is on its way.");
  }
  await showAlertState();
});
const testAlert = btn => press(btn, async () => { await send("/api/orders/push/test", { endpoint: device.endpoint }); toast("Test alert sent."); });
const turnOff = btn => press(btn, async () => {
  await send("/api/orders/push/off", { endpoint: device.endpoint });
  await device.unsubscribe();
  await showAlertState();
});
const install = btn => press(btn, async () => { await installer.prompt(); });

// ---- Keep what is on the screen fresh
navigator.serviceWorker?.addEventListener("message", e => {
  if (e.data?.type !== "new-order" || e.data.tag === "test") return;
  if (location.pathname === "/orders") location.reload();
  else toast("New order received.", e.data.url);
});
let left = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) left = Date.now();
  else if (location.pathname === "/orders" && Date.now() - left > 30000) location.reload();
});
const unread = Number(document.body.dataset.unread);
if (navigator.setAppBadge) (unread ? navigator.setAppBadge(unread) : navigator.clearAppBadge()).catch(() => {});
showAlertState();
