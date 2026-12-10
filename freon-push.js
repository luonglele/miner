(() => {
  const storageKey='rc_freon_push_config_v1';
  const el=id=>document.getElementById('fr-push-'+id);
  let config=null;
  function clean(x){
    try{
      const u=new URL(x.url?.trim());
      if(u.protocol==='https:'&&/^[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev$/.test(u.hostname)
        &&!u.port&&!u.username&&!u.password&&u.pathname==='/'&&!u.search&&!u.hash&&/^[a-f0-9]{64}$/.test(x.token?.trim()))
        return {url:u.origin,token:x.token.trim()};
    }catch{}
    return null;
  }
  try{config=clean(JSON.parse(localStorage.getItem(storageKey)||'null'));}catch{}
  function display(message){if(el('message'))el('message').textContent=message;}
  function saved(c){
    localStorage.setItem(storageKey,JSON.stringify(c));config=c;
    el('url').value=c.url;el('token').value=c.token;
  }
  async function api(c,path,data={}){
    const res=await fetch(c.url+path,{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+c.token},
      body:JSON.stringify(data),signal:AbortSignal.timeout(8500),redirect:'error'});
    const response=await res.json();
    if(!res.ok||!response.ok)throw new Error(response.error||'Không kết nối được dịch vụ.');
    return response;
  }
  function reg(){
    if(!('serviceWorker' in navigator)||!('PushManager' in window)||!('Notification' in window))
      throw Error('Trình duyệt này chưa hỗ trợ. Trên iPhone/iPad, thêm web vào màn hình chính rồi mở từ biểu tượng Freon.');
    return navigator.serviceWorker.register('./freon-push-sw.js',{scope:'./'});
  }
  function bytes(key){
    const pad='='.repeat((4-key.length%4)%4);
    return Uint8Array.from(atob(key.replace(/-/g,'+').replace(/_/g,'/')+pad),c=>c.charCodeAt(0));
  }
  function placement(fn){return async function(){
    this.disabled=true;
    try {await fn();}catch(e){display(e.message||'Không kết nối được thông báo.');}
    finally{this.disabled=false;}
  };}
  function current(){
    if(!config)throw Error('Nhập URL dịch vụ và mã kết nối trước.');
    return config;
  }
  function randomId(){
    return Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
  }
  function boot(){
    if(!el('url'))return;
    if(config){el('url').value=config.url;el('token').value=config.token;}
    el('save').onclick=placement(async()=>{
      const c=clean({url:el('url').value,token:el('token').value});
      if(!c)throw Error('Cần URL workers.dev và mã kết nối 64 ký tự.');
      await api(c,'/key');saved(c);display('Đã lưu. Bật thông báo trên điện thoại trước khi bấm Bắt đầu.');
    });
    el('copy').onclick=placement(async()=>{
      const c=current(), msg=btoa(JSON.stringify(c));
      if(navigator.clipboard?.writeText){
        try{await navigator.clipboard.writeText(msg);display('Đã sao chép mã ghép. Chỉ gửi cho thiết bị của bạn.');return;}catch{}
      }
      el('pair').value=msg;el('pair').select();display('Sao chép mã ghép đang được chọn. Chỉ gửi cho thiết bị của bạn.');
    });
    el('import').onclick=placement(async()=>{
      let c;try{c=clean(JSON.parse(atob(el('pair').value.trim())));}catch{}
      if(!c)throw Error('Mã ghép không hợp lệ.');
      await api(c,'/key');saved(c);el('pair').value='';display('Đã ghép. Tiếp theo bấm Bật thông báo trên điện thoại này.');
    });
    el('enable').onclick=placement(async()=>{
      const c=current();
      // Request permission before awaiting a network request to preserve the user gesture.
      const pending=reg();
      const permission=await Notification.requestPermission();
      if(permission!=='granted'){await pending.catch(()=>{});throw Error('Chưa có quyền thông báo. Kiểm tra cài đặt của trình duyệt hoặc điện thoại.');}
      await pending;const active=await navigator.serviceWorker.ready;
      const key=(await api(c,'/key')).publicKey;
      const sub=await active.pushManager.getSubscription()||await active.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:bytes(key)});
      await api(c,'/subscribe',{subscription:sub.toJSON()});
      display('Đã bật thông báo trên thiết bị này.');
    });
    el('test').onclick=placement(async()=>{
      const c=current(), sw=await reg(), sub=await sw.pushManager.getSubscription();
      if(!sub)throw Error('Bật thông báo trên thiết bị này trước.');
      await api(c,'/test',{subscription:sub.toJSON()});display('Đã gửi thử. Kiểm tra thông báo trên thiết bị này.');
    });
    el('disable').onclick=placement(async()=>{
      const c=current(), sw=await reg(), sub=await sw.pushManager.getSubscription();
      if(!sub){display('Thiết bị này chưa bật thông báo.');return;}
      await api(c,'/unsubscribe',{subscription:sub.toJSON()});await sub.unsubscribe();
      display('Đã tắt thông báo trên thiết bị này.');
    });
    el('reset').onclick=placement(async()=>{
      const c=current();
      if(!confirm('Hủy lịch thông báo đang chạy trên dịch vụ?'))return;
      await api(c,'/stop',{force:true});display('Đã hủy lịch báo trên dịch vụ. Bộ đếm tại thiết bị khởi động có thể vẫn đang chạy.');
    });
  }
  window.rcFreonPush={
    ready:()=>!!config,
    newRunId:randomId,
    async start(id,run){
      const c=current();
      const {from,period,log}=run.plan;
      await api(c,'/start',{id,started:run.started,from,period,log:log.map(({start,slot,name})=>({start,slot,name}))});
      return {id,url:c.url};
    },
    async stop(remote){
      const c=current();
      if(c.url!==remote.url)throw Error('Hãy nhập lại URL dịch vụ dùng khi bắt đầu lịch.');
      await api(c,'/stop',{id:remote.id});
    }
  };
  boot();
})();
