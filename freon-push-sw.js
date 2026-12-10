self.addEventListener('push',event=>{
  let data;
  try{data=event.data?.json();}catch{}
  const title=data?.title||'Freon: kiểm tra ca trực';
  event.waitUntil(self.registration.showNotification(title,{
    body:data?.body||'',tag:data?.tag||'freon',icon:'./freon-icon.png',
    data:{url:new URL('./?page=freon',self.registration.scope).href}
  }));
});
self.addEventListener('notificationclick',event=>{
  event.notification.close();
  event.waitUntil((async()=>{
    const target=new URL('./?page=freon',self.registration.scope).href;
    for(const client of await self.clients.matchAll({type:'window',includeUncontrolled:true})){
      if(client.url===target){await client.focus();return;}
    }
    await self.clients.openWindow(target);
  })());
});
