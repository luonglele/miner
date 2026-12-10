(() => {
  const base='https://freon-push.buluududu.workers.dev';
  const storageKey='rc_freon_ticket_v2', oldKey='rc_freon_push_config_v1';
  const el=id=>document.getElementById('fr-push-'+id);
  const validTicket=x=>typeof x==='string'&&/^[0-9a-f]{32}\.[A-Za-z0-9_-]{43}$/.test(x);
  const validPair=x=>typeof x==='string'&&/^[0-9a-f]{32}\.[0-9a-f]{48}$/.test(x);
  let ticket='', cfg, configPromise=null, turnstilePromise=null, pairWatcher=null;
  try{const old=localStorage.getItem(storageKey);if(validTicket(old))ticket=old;}catch{}
  function display(s){if(el('message'))el('message').textContent=s;}
  function store(value){if(!validTicket(value))throw Error('Dịch vụ gửi mã kết nối không hợp lệ.');
    localStorage.setItem(storageKey,value);ticket=value;
  }
  async function api(path,data={},key=ticket){
    const headers={'Content-Type':'application/json'};
    if(key)headers.Authorization='Bearer '+key;
    let res;
    try {res=await fetch(base+path,{method:'POST',headers,body:JSON.stringify(data),signal:AbortSignal.timeout(8500),redirect:'error'});}
    catch{throw Error((path==='/config'?'Không tải được cấu hình Freon':'Không kết nối được Worker Freon')+'. Kiểm tra mạng rồi thử lại.');}
    let response;
    try{response=await res.json();}catch{throw Error('Worker trả về lỗi HTTP '+res.status+' tại '+path+'.');}
    if(!res.ok||!response.ok)throw Error(response.error||'Worker báo lỗi HTTP '+res.status+' tại '+path+'.');
    return response;
  }
  function config(){
    if(cfg)return Promise.resolve(cfg);
    if(!configPromise)configPromise=api('/config',{},'').then(c=>cfg=c).finally(()=>{configPromise=null;});
    return configPromise;
  }
  function supported(){
    if(!('serviceWorker' in navigator)||!('PushManager' in window)||!('Notification' in window))
      throw Error('Trên iPhone/iPad, thêm Freon vào Màn hình chính rồi mở từ biểu tượng đó. Hoặc thử Chrome trên Android.');
  }
  function reg(){return navigator.serviceWorker.register('./freon-push-sw.js',{scope:'./'});}
  function bytes(key){
    return Uint8Array.from(atob(key.replace(/-/g,'+').replace(/_/g,'/')+'='.repeat((4-key.length%4)%4)),c=>c.charCodeAt(0));
  }
  function busy(fn){return async function(){
    if(this.disabled)return;
    this.disabled=true;
    try{await fn();}catch(e){display(e.message||'Không kết nối được thông báo.');}
    finally{this.disabled=false;}
  };}
  function turnstile(){
    if(typeof window.turnstile?.render==='function')return Promise.resolve(window.turnstile);
    if(!turnstilePromise)turnstilePromise=new Promise((resolve,reject)=>{
      const script=document.createElement('script'), callback='rcFreonTurnstileLoaded';
      let settled=false;
      const finish=(error)=>{
        if(settled)return;settled=true;clearTimeout(timeout);delete window[callback];
        if(error){script.remove();reject(Error(error));}else resolve(window.turnstile);
      };
      const timeout=setTimeout(()=>finish('Không tải được khung Cloudflare sau 12 giây. Thử đổi Wi-Fi hoặc 4G.'),12000);
      window[callback]=()=>{
        if(typeof window.turnstile?.render==='function')finish();
        else finish('Cloudflare tải xong nhưng chưa mở được khung xác minh.');
      };
      script.src='https://challenges.cloudflare.com/turnstile/v0/api.js?onload='+callback+'&render=explicit';
      script.async=true;
      script.onerror=()=>finish('Trình duyệt không tải được khung Cloudflare. Thử đổi Wi-Fi hoặc 4G.');
      document.head.appendChild(script);
    }).catch(e=>{turnstilePromise=null;throw e;});
    return turnstilePromise;
  }
  async function human(siteKey){
    display('Đang mở khung xác minh Cloudflare…');
    const t=await turnstile();
    display('Xác nhận trong khung Cloudflare nếu được hỏi.');
    return new Promise((resolve,reject)=>{
      let handle=null, finished=false;
      const close=(err,value)=>{
        if(finished)return;finished=true;clearTimeout(timeout);
        if(handle!==null){try{t.remove(handle);}catch{}}
        err?reject(Error(err)):resolve(value);
      };
      const timeout=setTimeout(()=>close('Khung xác minh không phản hồi trong 45 giây. Thử lại hoặc đổi Wi-Fi/4G.'),45000);
      try{
        handle=t.render(el('challenge'),{sitekey:siteKey,action:'freon_enroll',appearance:'always',size:'flexible',language:'vi',retry:'never',
          'refresh-expired':'never','refresh-timeout':'never',
          callback:value=>close(null,value),
          'error-callback':code=>{close('Cloudflare không xác minh được'+(/^[0-9]+$/.test(String(code))?' (mã '+code+')':'')+'. Thử lại.');return true;},
          'expired-callback':()=>close('Mã xác minh đã hết hạn. Thử lại.'),
          'timeout-callback':()=>close('Đã hết thời gian xác minh. Thử lại.'),
          'unsupported-callback':()=>close('Trình duyệt không hỗ trợ xác minh Cloudflare.')});
      }catch(e){close('Không mở được khung xác minh Cloudflare.'+(e?.message?' '+e.message:''));}
    });
  }
  async function ensure(){
    if(ticket)return (await api('/key')).publicKey;
    display('Đang tải cấu hình thông báo…');
    const c=await config(), proof=await human(c.siteKey);
    display('Cloudflare đã xác minh. Đang tạo kết nối Freon…');
    const r=await api('/new',{proof},'');store(r.ticket);return r.publicKey;
  }
  function findPair(text){
    const raw=String(text||'').trim();if(validPair(raw))return raw;
    try{const url=new URL(raw);if(url.origin!==location.origin)return '';
      const code=new URLSearchParams(url.hash.slice(1)).get('freon_pair');return validPair(code)?code:'';
    }catch{return '';}
  }
  const pendingPair=()=>findPair(el('incoming').value)||findPair(location.href);
  async function claim(code){
    const [room,pass]=code.split('.');
    const r=await api('/claim',{room,code:pass},'');
    store(r.ticket);el('incoming').value='';
    if(findPair(location.href)){const u=new URL(location.href);u.hash='';history.replaceState(null,'',u.href);}
    return r.publicKey;
  }
  async function updateStatus(){
    if(!ticket)return;
    try{const r=await api('/status');el('devices').textContent=r.devices?'Thiết bị nhận báo đã kết nối: '+r.devices+'.':'Chưa có thiết bị nhận báo.';return r.devices;}catch{}
  }
  function watchPair(before){
    if(pairWatcher!==null)clearInterval(pairWatcher);
    const stopAt=Date.now()+120000;
    const stop=()=>{clearInterval(pairWatcher);pairWatcher=null;};
    pairWatcher=setInterval(async()=>{
      if(Date.now()>=stopAt){stop();return;}
      if(document.hidden)return;
      const count=await updateStatus();
      if(Number.isInteger(count)&&count>before){stop();el('qrcode').hidden=true;el('pair-url').value='';display('Đã ghép điện thoại. Bạn có thể bấm Bắt đầu trên máy tính.');}
    },6500);
  }
  function randomId(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');}
  function boot(){
    if(!el('enable'))return;
    const fromLink=findPair(location.href);
    if(fromLink){el('box').open=true;el('incoming').value=location.href;display('Bấm Bật thông báo để ghép điện thoại này.');}
    el('box').addEventListener('toggle',()=>{if(el('box').open)updateStatus();});
    el('enable').onclick=busy(async()=>{
      try{supported();}catch(e){
        if(pendingPair())throw Error(e.message+' Sau đó dán lại liên kết ghép trong mục Có liên kết ghép.');
        throw e;
      }
      // Called directly from the click, before the network request.
      if(await Notification.requestPermission()!=='granted')throw Error('Chưa có quyền thông báo. Hãy cho phép trong cài đặt thiết bị.');
      const code=pendingPair(), typed=!!el('incoming').value.trim();
      if(typed&&!code)throw Error('Liên kết ghép không hợp lệ.');
      if(code&&ticket&&!confirm('Ghép với lịch trên máy tính thay cho kết nối hiện tại của trình duyệt này?'))return;
      const sw=await reg();
      const ready=sw.active?sw:await navigator.serviceWorker.ready;
      let sub=await ready.pushManager.getSubscription();
      const prior=ticket;
      const vapid=code?await claim(code):await ensure();
      display('Đang đăng ký điện thoại nhận thông báo…');
      if(!sub)sub=await ready.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:bytes(vapid)});
      await api('/subscribe',{subscription:sub.toJSON()});
      if(code&&prior&&prior!==ticket){
        try{await api('/unsubscribe',{subscription:sub.toJSON()},prior);}
        catch{display('Đã bật kết nối mới, nhưng chưa xác nhận gỡ kết nối cũ.');await updateStatus();return;}
      }
      display('Đã bật báo trước 5 phút trên thiết bị này.');await updateStatus();
    });
    el('pair').onclick=busy(async()=>{
      if(!ticket)await ensure();
      const before=(await updateStatus())??0;
      const r=await api('/pair');
      if(!findPair(r.url)||typeof r.qrSvg!=='string'||!r.qrSvg.startsWith('<svg'))throw Error('Không tạo được mã ghép.');
      const qr=el('qr');
      qr.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(r.qrSvg);
      el('qrcode').hidden=false;
      el('pair-url').value=r.url;
      display('Quét mã bằng điện thoại, rồi bấm Bật thông báo. Mã dùng một lần, hết hạn sau 10 phút.');
      watchPair(before);
    });
    el('copy').onclick=busy(async()=>{
      const input=el('pair-url');if(!input.value)return;
      try{await navigator.clipboard.writeText(input.value);display('Đã sao chép liên kết ghép dùng một lần.');}catch{input.select();}
    });
    el('test').onclick=busy(async()=>{
      supported();if(!ticket)throw Error('Bật thông báo trên điện thoại này trước.');
      const sw=await reg(),sub=await sw.pushManager.getSubscription();
      if(!sub)throw Error('Bật thông báo trên điện thoại này trước.');
      await api('/test',{subscription:sub.toJSON()});display('Đã gửi thử. Kiểm tra thông báo trên thiết bị này.');
    });
    el('disable').onclick=busy(async()=>{
      supported();if(!ticket)return;
      const sw=await reg(),sub=await sw.pushManager.getSubscription();
      if(sub){await api('/unsubscribe',{subscription:sub.toJSON()});await sub.unsubscribe();}
      display('Đã tắt báo trên thiết bị này.');await updateStatus();
    });
    el('reset').onclick=busy(async()=>{
      if(!ticket)throw Error('Chưa kết nối với lịch báo.');
      if(confirm('Dừng lịch báo đang chạy trên các thiết bị đã ghép với bạn?')){
        await api('/stop',{force:true});display('Đã dừng lịch báo của bạn.');await updateStatus();
      }
    });
  }
  window.rcFreonPush={
    ready:()=>!!ticket,
    newRunId:randomId,
    async start(id,run){
      if(!ticket)throw Error('Bật thông báo hoặc ghép điện thoại trước.');
      const cap=ticket,{from,period,log}=run.plan;
      await api('/start',{id,started:run.started,from,period,log:log.map(({start,slot,name})=>({start,slot,name}))},cap);
      return {id,url:base,cap};
    },
    async stop(remote){
      if(remote.url!==base)throw Error('URL dịch vụ không khớp.');
      if(validTicket(remote.cap)){await api('/stop',{id:remote.id},remote.cap);return;}
      let legacy;try{legacy=JSON.parse(localStorage.getItem(oldKey)||'null');}catch{}
      if(legacy?.url!==base||!/^[0-9a-f]{64}$/.test(legacy.token||''))throw Error('Không tìm thấy thông tin kết nối của lịch cũ.');
      await api('/stop',{id:remote.id},legacy.token);
    },
    cancelCandidate:id=>api('/stop',{id})
  };
  boot();
})();
