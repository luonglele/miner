self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('push', event => {
  let data;
  try { data = event.data?.json(); } catch {}
  event.waitUntil(self.registration.showNotification(data?.title || 'Thông báo', {
    body: data?.body || '',
    tag: data?.tag || 'notice',
    data: {page:data?.page},
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const page = event.notification.data?.page === 'noi-lua-len-em' ? 'noi-lua-len-em' : 'thong-bao';
    const target = new URL('../?page=' + page, self.registration.scope).href;
    for (const client of await self.clients.matchAll({type:'window', includeUncontrolled:true})) {
      if (client.url === target) { await client.focus(); return; }
    }
    await self.clients.openWindow(target);
  })());
});
