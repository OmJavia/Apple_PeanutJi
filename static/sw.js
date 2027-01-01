// Runs when the app is closed: shows the alert the server sends, and opens the order when it is tapped.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(clients.claim()));

const windows = () => clients.matchAll({ type: "window", includeUncontrolled: true });

self.addEventListener("push", e => e.waitUntil((async () => {
  let m = { title: "New Order Received!", body: "Tap to open your orders.", url: "/orders", tag: "order" };
  try { m = { ...m, ...e.data.json() }; } catch { /* an unreadable message still has to be shown */ }
  await self.registration.showNotification(m.title, {
    body: m.body,
    tag: m.tag, // one order is one alert, even if it arrives twice
    renotify: m.tag === "test",
    icon: "/static/icon-192.png",
    badge: "/static/badge-96.png",
    vibrate: [200, 100, 200],
    data: { url: m.url }
  });
  if (m.unread && navigator.setAppBadge) await navigator.setAppBadge(m.unread).catch(() => {});
  (await windows()).forEach(w => w.postMessage({ type: "new-order", url: m.url, tag: m.tag }));
})()));

self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil((async () => {
    const url = new URL(e.notification.data?.url || "/orders", self.location.origin).href;
    const open = (await windows())[0];
    if (open) {
      try {
        await open.focus();
        if (await open.navigate(url)) return;
      } catch { /* this window can't be moved: open a new one */ }
    }
    await clients.openWindow(url);
  })());
});

// The browser sometimes changes a device's address. Tell the server, or alerts stop.
self.addEventListener("pushsubscriptionchange", e => e.waitUntil((async () => {
  const key = e.oldSubscription?.options.applicationServerKey;
  const next = e.newSubscription || (key && await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }));
  if (!next) return;
  const { endpoint, keys } = next.toJSON();
  await fetch("/api/orders/push/on", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint, ...keys }) });
})()));
