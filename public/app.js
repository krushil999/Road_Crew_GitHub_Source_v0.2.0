'use strict';
const $ = id => document.getElementById(id);
const KEY = 'road-crew-session-v2';
const native = window.RoadCrewAndroid;
let nativeFirstFix;
let me, crew, conn, watch = null, pulse, latest, sent, sentAt = 0, geoBusy = false, generation = 0, shareEpoch = 0, pendingShare, rec, recordingTimer, micBusy, playing, audioUrl, staleTick;
let wake, fixPending = false, nextTry = 0;
let streets = false, zoom = 13, center = [0,0], fitted = false, drag, tilesCache = new Map();
const TILE = 256;
const labels = {live:'LIVE',connecting:'CONNECTING',offline:'RECONNECTING',private:'PRIVATE'};
const status = x => {$('connection').textContent = labels[x]; $('connection').dataset.state=x;};
const notice = x => {$('notice').textContent=x;};
const el = (tag,text,cls) => {const x=document.createElement(tag); if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x;};
const auth = token => ({Authorization:'Bearer '+token});
async function req(path, data, token, keepalive=false) {
  const o = {headers:token?auth(token):{},keepalive};
  if(data!==undefined){o.method='POST';o.headers['Content-Type']='application/json';o.body=JSON.stringify(data);}
  const res=await fetch(path,o);
  if(!res.ok){
    let msg;try{msg=(await res.json()).error;}catch{}
    throw Object.assign(new Error(msg||'Server request failed.'),{status:res.status});
  }
  return res;
}
const api = action => '/api/'+me.code+'/'+action;
function keep(){try{sessionStorage.setItem(KEY,JSON.stringify(me));}catch{}}
function enter(info){
  me=info;keep(); $('lobby').hidden=true;$('waiting-approval').hidden=!info.pending;$('trip').hidden=!!info.pending;$('leave').textContent=me.owner?'End convoy':'Leave convoy'; notice('');
  status('connecting'); fitted=false; zoom=13; center=[0,0]; watch=null; sent=null; latest=null; updateGpsControls();
  clearInterval(staleTick);staleTick=setInterval(()=>{if(crew){renderCrew(); renderMap();}},15000);
  listen(++generation);
}
function stopSharedLoc(){
  shareEpoch++;
  wake?.release().catch(()=>{});wake=null;fixPending=false;
  clearTimeout(nativeFirstFix);
  if(watch==='native')native?.stopLocation();
  else if(watch!==null)navigator.geolocation.clearWatch(watch);
  watch=null; clearInterval(pulse); pulse=null; latest=null; sent=null; sentAt=0;nextTry=0; updateGpsControls();
}
function stopAudio(){
  if(playing)playing.pause();
  if(audioUrl)URL.revokeObjectURL(audioUrl);
  audioUrl=null;playing=null;
}
function exit(message){
  generation++; conn?.abort();conn=null;clearInterval(staleTick);
  stopSharedLoc();cancelRecording();stopAudio();me=null;crew=null;
  try{sessionStorage.removeItem(KEY);}catch{}
  tilesCache.clear();$('tiles').replaceChildren();$('markers').replaceChildren();$('crew').replaceChildren();$('clips').replaceChildren();$('trip-title').textContent='';$('trip').hidden=true;$('waiting-approval').hidden=true;$('lobby').hidden=false; status('private');notice(message);
}
async function listen(gen){
  let backoff=1000;
  let watchdog;
  while(me&&gen===generation){
    conn=new AbortController();
    const currentConn=conn;let timedOut=false;
    const arm=()=>{clearTimeout(watchdog);watchdog=setTimeout(()=>{timedOut=true;currentConn.abort();},55000);};arm();
    try{
      const res=await fetch(api('events'),{headers:auth(me.token),signal:conn.signal,cache:'no-store'});
      if(gen!==generation)return;
      if(res.status===401){exit('This convoy has ended or you are no longer a member.');return;}
      if(!res.ok||!res.body)throw Error('Stream unavailable');
      const reader=res.body.getReader(), decoder=new TextDecoder();
      let buffer='';
      for(;;){
        const {done,value}=await reader.read();
        if(done||gen!==generation)break;
        arm();
        buffer+=decoder.decode(value,{stream:true});
        let i;
        while((i=buffer.indexOf('\n\n'))>=0){
          const line=buffer.slice(0,i);buffer=buffer.slice(i+2);
          if(line.startsWith('data: ')){
            const next=JSON.parse(line.slice(6));
            if(!next){exit('The convoy ended or your access was removed.');return;}
            status('live'); backoff=1000;
            me.pending=!!next.pending;
            $('waiting-approval').hidden=!me.pending;$('trip').hidden=me.pending;
            if(!me.pending){crew=next;render();}
          }
        }
      }
    }catch(e){if((e.name==='AbortError'&&!timedOut)||gen!==generation)return;}
    finally{clearTimeout(watchdog);}
    if(gen!==generation)return;
    status('offline');
    await new Promise(r=>setTimeout(r,backoff+Math.random()*400));
    backoff=Math.min(backoff*2,15000);
  }
}
for(const action of ['create','join']){
  $(action).addEventListener('submit',async e=>{
    e.preventDefault(); const button=e.submitter; if(button.disabled||me)return;
    for(const f of ['create','join'])$(f).querySelector('button').disabled=true;
    try{
      const data=Object.fromEntries(new FormData(e.target));
      if(data.hours)data.hours=Number(data.hours);
      const res=await req('/api/'+action,data);
      const info=await res.json();
      if(location.hash)history.replaceState(null,'',location.pathname);
      e.target.reset();enter(info);
    }catch(err){notice(err.message);}
    finally{for(const f of ['create','join'])$(f).querySelector('button').disabled=false;}
  });
}
const dated = seconds => Math.floor(Date.now()/1000-seconds);
function crewWithLoc(){return crew?.members.filter(x=>x.loc&&dated(x.loc.at)<180)||[];}
function render(){
  $('trip-title').textContent=crew.title;
  $('trip-meta').textContent=crew.members.length+' in the convoy · Ends '+new Date(crew.ends*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
  $('meeting').hidden=$('directions').hidden=!crew.meeting;
  $('meeting').textContent=crew.meeting?'Meeting point: '+crew.meeting:'';
  if(crew.meeting)$('directions').href='https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(crew.meeting);
  renderCrew();renderClips();renderHost();
  if(!fitted&&crewWithLoc().length) fit(); else renderMap();
}
function renderCrew(){
  const rows=crew.members.map(m=>{
    const row=el('div',undefined,'row');row.append(el('b',m.name+(m.id===me.id?' (you)':'')));
    let desc='Not sharing a current location';
    if(m.loc&&dated(m.loc.at)<180){
      const age=Math.max(0,dated(m.loc.at));
      desc=(age>65?'Last known · ':'Updated ')+(age<10?'just now':age+'s ago');
      if(m.loc.speed!==null && age<=65)desc+=' · '+Math.round(m.loc.speed*3.6)+' km/h';
    }
    row.append(el('small',desc));return row;
  });
  $('crew').replaceChildren(...rows);
}
function merc(lat,lng,z){
  const c=Math.max(-85.0511,Math.min(85.0511,lat))*Math.PI/180, world=TILE*2**z;
  return [(lng+180)/360*world,(1-Math.asinh(Math.tan(c))/Math.PI)*world/2];
}
const roll = (x,n)=>((x%n)+n)%n;
function fit(){
  const points=crewWithLoc(); if(!points.length){renderMap();return;}
  fitted=true;
  const worldAt0=TILE, xy=points.map(m=>merc(m.loc.lat,m.loc.lng,0));
  const ref=xy[0][0];for(const p of xy)p[0]=ref+roll(p[0]-ref+worldAt0/2,worldAt0)-worldAt0/2;
  const xs=xy.map(p=>p[0]),ys=xy.map(p=>p[1]); const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
  center=[(x0+x1)/2,(y0+y1)/2];
  zoom=Math.min(16,Math.max(2,Math.floor(Math.log2(Math.min(Math.max(70,$('map').clientWidth-100)/Math.max(.0001,x1-x0),Math.max(70,$('map').clientHeight-100)/Math.max(.0001,y1-y0))))));
  renderMap();
}
function renderMap(){
  if(!me)return;
  const map=$('map'),w=map.clientWidth,h=map.clientHeight,s=2**zoom,world=TILE*s;
  if(!w||!h)return;
  const left=center[0]*s-w/2,top=center[1]*s-h/2;
  const points=crewWithLoc();
  $('map-empty').hidden=points.length>0; $('attrib').hidden=!(streets&&fitted);
  const used=new Set();
  if(streets&&fitted){
    for(let x=Math.floor(left/TILE);x<=Math.floor((left+w)/TILE);x++){
      for(let y=Math.max(0,Math.floor(top/TILE));y<=Math.min(s-1,Math.floor((top+h)/TILE));y++){
        const key=zoom+'/'+x+'/'+y;used.add(key);
        let img=tilesCache.get(key);
        if(!img){img=el('img',undefined,'tile');img.alt='';img.draggable=false;img.src='https://tile.openstreetmap.org/'+zoom+'/'+roll(x,s)+'/'+y+'.png';tilesCache.set(key,img);$('tiles').append(img);}
        img.style.left=(x*TILE-left)+'px';img.style.top=(y*TILE-top)+'px';
      }
    }
  }
  for(const [key,img] of tilesCache)if(!used.has(key)){img.remove();tilesCache.delete(key);}
  $('markers').replaceChildren(...points.map(m=>{
    const [x,y]=merc(m.loc.lat,m.loc.lng,zoom),cx=center[0]*s;
    const pin=el('span','🚘 '+(m.id===me.id?'You':m.name),'pin'+(m.id===me.id?'':' friend')+(dated(m.loc.at)>65?' stale':''));
    pin.style.left=(cx+roll(x-cx+world/2,world)-world/2-left)+'px';pin.style.top=(y-top)+'px';return pin;
  }));
}
$('fit').onclick=fit;
for(const [id,step] of [['zoom-in',1],['zoom-out',-1]])$(id).onclick=()=>{zoom=Math.min(18,Math.max(2,zoom+step));renderMap();};
$('street').onclick=()=>{streets=!streets;$('street').setAttribute('aria-pressed',streets);$('street').textContent=streets?'Hide streets':'Show streets';renderMap();};
$('map').addEventListener('pointerdown',e=>{if(e.target.closest('button,a'))return;drag=[e.clientX,e.clientY,...center];$('map').setPointerCapture(e.pointerId);});
$('map').addEventListener('pointermove',e=>{if(!drag)return;const s=2**zoom;center=[roll(drag[2]-(e.clientX-drag[0])/s,TILE),Math.max(0,Math.min(TILE,drag[3]-(e.clientY-drag[1])/s))]; renderMap();});
for(const ev of ['pointerup','pointercancel','lostpointercapture'])$('map').addEventListener(ev,()=>drag=null);
new ResizeObserver(renderMap).observe($('map'));
function meters(a,b){
  const d=Math.PI/180, lat=(b.lat-a.lat)*d,lng=(b.lng-a.lng)*d;
  const h=Math.sin(lat/2)**2+Math.cos(a.lat*d)*Math.cos(b.lat*d)*Math.sin(lng/2)**2;
  return 12742000*Math.asin(Math.sqrt(Math.min(1,h)));
}
function shouldSend(last,next,elapsed,age){
  return age<60000 && (!last || ((elapsed>=5000 && meters(last,next)>=20) || elapsed>=45000));
}
async function sendLocation(){
  if(!me||watch===null||!latest||geoBusy||Date.now()<nextTry||!shouldSend(sent,latest,Date.now()-sentAt,Date.now()-latest.fixAt))return;
  const sample=latest,now=Date.now(),gen=generation,epoch=shareEpoch;geoBusy=true;nextTry=now+5000;
  let operation;
  try{
    const {fixAt,...data}=sample;
    operation=req(api('location'),data,me.token);
    pendingShare=operation;
    await operation;
    if(gen===generation&&epoch===shareEpoch){sent=sample;sentAt=now;$('gps').textContent='Sharing live location · accuracy about '+Math.round(sample.accuracy)+' m. Keep the app open.';}
  }catch(e){
    if(gen===generation&&epoch===shareEpoch)$('gps').textContent='Location update failed. Check your connection.';
  }finally{if(pendingShare===operation)pendingShare=null;geoBusy=false;}
}
async function lockScreen(){
  if(watch===null||wake||document.hidden||!navigator.wakeLock)return;
  const epoch=shareEpoch;
  try{
    const lock=await navigator.wakeLock.request('screen');
    if(epoch!==shareEpoch){await lock.release();return;}
    wake=lock;lock.addEventListener('release',()=>{if(wake===lock)wake=null;});
  }catch{}
}
document.addEventListener('visibilitychange',lockScreen);
function updateGpsControls(){
  $('share').textContent=watch===null?'Share live location':'Stop sharing';
  $('share').setAttribute('aria-pressed',watch!==null);
  $('gps').textContent=watch===null?'Location sharing is off. Keep this page open while sharing.':'Waiting for GPS…';
}
async function stopAndClear(){
  const path=api('stop'), token=me.token;
  stopSharedLoc();
  try {await pendingShare;}catch{}
  try {await req(path,{},token,true);}catch{notice('Could not clear your last fix immediately. It expires automatically in up to 3 minutes.');}
}
$('share').onclick=async()=>{
  if(!me)return;
  if(watch!==null){$('share').disabled=true;try{await stopAndClear();}finally{$('share').disabled=false;}return;}
  if(!native&&(!window.isSecureContext||!navigator.geolocation)){notice('Open the private HTTPS address to share location.');return;}
  notice('');
  const epoch=++shareEpoch;
  if(native){
    watch='native';updateGpsControls();
    nativeFirstFix=setTimeout(()=>{if(watch==='native'&&!latest)$('gps').textContent='Still looking for GPS. Try outside with a clear view of the sky, and check Precise location.';},21000);
    native.startLocation();
    pulse=setInterval(sendLocation,5000);
    return;
  }
  const accept=p=>{
    if(watch===null||epoch!==shareEpoch)return;
    if(p.coords.accuracy>150){$('gps').textContent='GPS accuracy is weak. Waiting for a better fix.';return;}
    latest={lat:p.coords.latitude,lng:p.coords.longitude,accuracy:p.coords.accuracy,speed:null,fixAt:p.timestamp};
    sendLocation();
  };
  watch=navigator.geolocation.watchPosition(accept,err=>{
    if(epoch!==shareEpoch)return;
    if(err.code===1){stopAndClear();notice('Location permission was denied.');}
    else $('gps').textContent='Waiting for a usable location fix.';
  },{enableHighAccuracy:true,maximumAge:5000,timeout:20000});
  pulse=setInterval(()=>{
    sendLocation();
    if(fixPending || watch===null || epoch!==shareEpoch || !latest || Date.now()-latest.fixAt<40000)return;
    fixPending=true;
    navigator.geolocation.getCurrentPosition(p=>{if(epoch===shareEpoch)fixPending=false;accept(p);},()=>{if(epoch===shareEpoch)fixPending=false;},{enableHighAccuracy:false,maximumAge:5000,timeout:12000});
  },5000);
  lockScreen();

  updateGpsControls();
};
$('invite').onclick=async()=>{
  if(!me)return;
  if(!crew?.invite){notice('No active invite. Rotate invite to make a new link.');return;}
  const invite=location.origin+'/#join='+crew.invite;
  try{await navigator.clipboard.writeText(invite);notice('Invite copied. Only send it to trusted friends.');}
  catch{notice('Invite code: '+crew.invite);}
};
$('leave').onclick=async()=>{
  if(!me)return;
  const owner=me.owner;if(owner&&!confirm('End for everyone and erase shared locations and voice messages?'))return;
  $('leave').disabled=true;
  try{await req(api(owner?'end':'leave'),{},me.token);if(me)exit(owner?'Convoy ended.':'You left the convoy.');}
  catch(e){if(e.status===401)exit('This convoy has ended.');else notice(e.message);}
  finally{$('leave').disabled=false;}
};
$('cancel-waiting').onclick=()=>$('leave').click();
function renderHost(){
  $('invite').hidden=!me.owner;
  $('host-tools').hidden=!me.owner;
  if(!me.owner)return;
  const actionButton=(title,action,id)=>{
    const button=el('button',title,action==='reject'||action==='remove'?'danger':'');button.type='button';
    button.onclick=async()=>{
      if(action==='remove'&&!confirm('Remove this member and clear their last location and voice messages?'))return;
      button.disabled=true;
      try{await req(api(action),{id},me.token);}
      catch(e){notice(e.message);}
      finally{button.disabled=false;}
    };
    return button;
  };
  const pending=(crew.pendingMembers||[]).map(m=>{
    const row=el('div',undefined,'row');row.append(el('strong',m.name));
    const controls=el('div',undefined,'member-actions');
    controls.append(actionButton('Approve','approve',m.id),actionButton('Reject','reject',m.id));row.append(controls);return row;
  });
  $('pending-list').replaceChildren(...(pending.length?pending:[el('p','No one is waiting to join.','muted')]));
  $('member-tools').replaceChildren(...crew.members.filter(m=>m.id!==me.id).map(m=>{
    const row=el('div',undefined,'row');row.append(el('strong',m.name),actionButton('Remove','remove',m.id));return row;
  }));
}
$('rotate-invite').onclick=async()=>{
  if(!me?.owner||!confirm('Replace the invite? Previous links and pending join requests will stop working.'))return;
  const btn=$('rotate-invite');btn.disabled=true;
  try{
    const r=await req(api('rotate'),{},me.token);
    const {invite}=await r.json(); if(crew)crew.invite=invite;
    notice('New invite ready. Tap Copy invite.');
  }
  catch(e){notice(e.message);}
  finally{btn.disabled=false;}
};
const hostField=$('host-key');
async function checkHostConfig(){
  if(!hostField)return;
  try{
    const r=await req('/api/version'), config=await r.json();
    if(config.version!==2)throw Error('Wrong server version');
    const wrapper=hostField.closest('label');
    if(wrapper)wrapper.hidden=!config.hostKeyRequired;
    else hostField.hidden=!config.hostKeyRequired;
    hostField.required=!!config.hostKeyRequired;
    hostField.disabled=!config.hostKeyRequired;
  }catch(_){
    if(native)notice('Could not reach a Road Crew v2 server. Check your connection or use Server settings to change the address.');
  }
}
checkHostConfig();
if(native){
  $('app-settings').hidden=false;$('app-settings').onclick=()=>native.serverSettings();
  $('directions').addEventListener('click',e=>{if(crew?.meeting){e.preventDefault();native.openMeeting(crew.meeting);}});
}
window.roadCrewNativeFix=fix=>{
  if(watch!=='native'||!fix||!Number.isFinite(fix.fixAt))return;
  clearTimeout(nativeFirstFix);
  if(!Number.isFinite(fix.accuracy)||fix.accuracy>120){
    $('gps').textContent='Weak GPS ('+Math.round(fix.accuracy)+' m). Waiting for a more precise fix.';return;
  }
  latest={lat:fix.lat,lng:fix.lng,accuracy:fix.accuracy,speed:null,fixAt:fix.fixAt};sendLocation();
};
window.roadCrewNativeEvent=(kind,msg)=>{
  if(kind==='gps-error'||kind==='gps-paused'){
    if(me&&watch==='native')stopAndClear();
    notice(msg);
  }
};
function cancelRecording(){
  clearTimeout(recordingTimer);
  if(rec){rec.onstop=null;if(rec.state!=='inactive')rec.stop();rec.stream.getTracks().forEach(t=>t.stop());rec=null;}
  $('record').textContent='Record voice message';
}
$('record').onclick=async()=>{
  if(!me||micBusy)return;
  if(rec){if(rec.state==='recording')rec.stop();return;}
  if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){notice('Voice needs a supported browser on the private HTTPS address.');return;}
  const gen=generation;
  micBusy=true;
  try{
    const mic=await navigator.mediaDevices.getUserMedia({audio:true});
    if(gen!==generation){mic.getTracks().forEach(t=>t.stop());return;}
    try{
      const allowed=['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus','audio/webm','audio/ogg'];
      const mimeType=allowed.find(x=>MediaRecorder.isTypeSupported(x));
      if(!mimeType)throw Error('No supported voice recording format.');
      const r=new MediaRecorder(mic,{mimeType,audioBitsPerSecond:64000}), chunks=[];
      rec=r;r.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
      r.onstop=async()=>{
        clearTimeout(recordingTimer);mic.getTracks().forEach(t=>t.stop());if(rec===r)rec=null;
        $('record').textContent='Record voice message';
        if(gen!==generation||!chunks.length)return;
        try{
          const fullType=r.mimeType.toLowerCase().replace(/\s/g,''), type=allowed.includes(fullType)?fullType:mimeType;
          const raw=await new Blob(chunks,{type}).arrayBuffer();
          if(raw.byteLength>600000)throw Error('Voice message is too large.');
          const arr=new Uint8Array(raw);let str='';
          for(let i=0;i<arr.length;i+=8192)str+=String.fromCharCode(...arr.subarray(i,i+8192));
          await req(api('voice'),{mime:type,audio:btoa(str)},me.token);
          notice('Voice message sent.');
        }catch(e){if(gen===generation)notice(e.message);}
      };
      r.onerror=()=>{cancelRecording();notice('Could not record this message.');};
      r.start();$('record').textContent='Stop & send';notice('Recording…');
      recordingTimer=setTimeout(()=>{if(r.state==='recording')r.stop();},10000);
    }catch(e){mic.getTracks().forEach(t=>t.stop());throw e;}
  }catch(e){if(gen===generation)notice(e.name==='NotAllowedError'?'Microphone permission was denied.':e.message);}
  finally{micBusy=false;}
};
function renderClips(){
  $('clips').replaceChildren(...crew.voices.slice().reverse().map(c=>{
    const row=el('div',undefined,'row voice');
    const label=el('span',c.sender+' · '+new Date(c.at*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}));
    const play=el('button','Play');play.onclick=async()=>{
      const gen=generation;play.disabled=true;
      try{
        const res=await req(api('voice/'+c.id),undefined,me.token);
        const audio=await res.blob();
        if(gen!==generation)return;
        stopAudio();audioUrl=URL.createObjectURL(audio);playing=new Audio(audioUrl);await playing.play();
      }catch(e){if(gen===generation)notice('Could not play this recording. '+e.message);}
      finally{play.disabled=false;}
    };
    row.append(label,play);return row;
  }));
}
window.addEventListener('pagehide',()=>{if(me&&watch!==null)stopAndClear();cancelRecording();});
window.addEventListener('pageshow', e=>{if(e.persisted&&me){conn?.abort();listen(++generation);}});
try{
  const fromLink=new URLSearchParams(location.hash.slice(1)).get('join');
  if(fromLink){$('join').elements.code.value=fromLink;}
  else {const saved=JSON.parse(sessionStorage.getItem(KEY)||'null');if(saved?.token&&saved?.code)enter(saved);}
}catch{}
if(typeof module!=='undefined')module.exports={meters,shouldSend,merc};
