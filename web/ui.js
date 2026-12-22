import { W, locales, months, dateNum, clockWords } from './words.js';
import { record } from './recording.js';
import { initAccount } from './account.js';

const $ = (id) => document.getElementById(id);
const messages = $('messages'), input = $('text'), mic = $('mic'), sound = $('sound');
const langButtons = [...document.querySelectorAll('[data-lang]')];
const recognitionType = window.SpeechRecognition || window.webkitSpeechRecognition;
const policy = document.permissionsPolicy || document.featurePolicy;
const micAllowed = Boolean(recognitionType && window.isSecureContext && (policy?.allowsFeature('microphone') ?? true));
const storeKey = 'aavjo-session-v1';
const app = { language:'gu', session:null, today:null, draft:null, bookings:[], busy:false, sound:false, recognition:null, last:null };
let audioContext, clipSource, cue = 0;
const selector=$('backend');
const canRecord=()=>Boolean(isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder && (policy?.allowsFeature('microphone') ?? true));
const micOK=()=>selector.value==='browser'?micAllowed:canRecord();
let capture=null, captureVersion=0;
let clipsPromise;
const audioCache = new Map();
const status = (message) => { $('speech-status').textContent = message; };
const languageName = { gu:'Gujarati', hi:'Hindi', en:'English' };
const clock = (n) => `${String(Math.floor(n/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;
const jump = (day, n) => new Date(Date.parse(`${day}T00:00:00Z`) + n*86400000).toISOString().slice(0,10);
const dateLabel = (day, language) => { const [,m,d] = day.split('-').map(Number); return `${d} ${months[language][m-1]}`; };
const el = (tag, className, text) => { const node = document.createElement(tag); if(className) node.className=className; if(text) node.textContent=text; return node; };
const button = (label, handler) => { const b=el('button','chip',label); b.type='button';b.addEventListener('click',handler);return b; };
const defaultStatus = () => status(!micOK() ? 'Microphone unavailable. Type a message instead.' : selector.value==='sarvam' ? 'The mic sends this clip to Sarvam for transcription. Type to skip.' : selector.value==='local' ? 'The mic sends this clip to the local server for transcription.' : 'Type anytime. The browser mic may need internet.');

function stopOutput() {
  ++cue;
  window.speechSynthesis?.cancel();
  try { clipSource?.stop(); } catch { /* already finished */ }
  clipSource=null;
}
function unlockOutput() {
  if (!app.sound) return;
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (Context) { audioContext ||= new Context(); if (audioContext.state === 'suspended') void audioContext.resume().catch(() => {}); }
  } catch { /* voice output is optional */ }
}
async function play(reply) {
  if (!app.sound || !reply) return;
  stopOutput();
  const turn = cue;
  const locale = locales[reply.lang];
  const synth = window.speechSynthesis;
  const voices = synth?.getVoices() || [];
  const voice = voices.find(v => v.lang.toLowerCase() === locale.toLowerCase()) || voices.find(v => v.lang.toLowerCase().startsWith(`${reply.lang}-`));
  if (voice && window.SpeechSynthesisUtterance) {
    const utterance = new SpeechSynthesisUtterance(reply.text);
    utterance.lang = locale; utterance.voice = voice; utterance.rate = 0.95;
    utterance.onstart = () => { if (turn === cue) status(`${languageName[reply.lang]} voice playing.`); };
    utterance.onend = () => { if (turn === cue) defaultStatus(); };
    utterance.onerror = () => { if (turn === cue) void playClips(reply, turn); };
    synth.speak(utterance);
  } else await playClips(reply, turn);
}
async function playClips(reply, turn) {
  try {
    if (!audioContext || audioContext.state === 'suspended') throw new Error('Audio not enabled');
    clipsPromise ||= import('./voice-clips.js').then(m => m.default);
    const clips = (await clipsPromise)[reply.lang];
    const buffers = await Promise.all(reply.parts.map(key => {
      const id = `${reply.lang}/${key}`;
      if (!audioCache.has(id)) {
        const bytes = Uint8Array.from(atob(clips[key]), c => c.charCodeAt(0));
        audioCache.set(id, audioContext.decodeAudioData(bytes.buffer));
      }
      return audioCache.get(id);
    }));
    if (turn !== cue) return;
    const total = buffers.reduce((s,b) => s + b.length, 0);
    const joined = audioContext.createBuffer(1,total,audioContext.sampleRate);
    let offset = 0;
    for(const b of buffers) { joined.copyToChannel(b.getChannelData(0),0,offset); offset+=b.length; }
    clipSource = audioContext.createBufferSource(); clipSource.buffer = joined;
    clipSource.connect(audioContext.destination);
    clipSource.onended = () => { if (turn === cue) defaultStatus(); };
    status(`${languageName[reply.lang]} synthetic audio playing.`);
    clipSource.start();
  } catch { if (turn === cue) status('Audio could not play. The full reply is in the transcript.'); }
}
function stopMic() {
  ++captureVersion;
  if(capture){capture.cancel();capture=null;mic.classList.remove('listening');mic.setAttribute('aria-label','Use microphone');}
  if (!app.recognition) return;
  const current=app.recognition; app.recognition=null;
  try { current.abort(); } catch { /* already stopped */ }
  mic.classList.remove('listening'); mic.setAttribute('aria-label','Use microphone');
}
async function startServerMic(){
  if(capture){capture.stop();return;}
  if(!micOK()||app.busy||!app.session)return;
  stopOutput();
  const id=++captureVersion, backend=selector.value, language=app.language;
  status('Starting the microphone…');
  try {
    await record({
      ready(stop,cancel){
        if(id!==captureVersion){cancel();return;}
        capture={stop,cancel};mic.classList.add('listening');mic.setAttribute('aria-label','Finish recording');
        status('Recording. Press the mic to finish, or wait 14 seconds.');
      },
      async onStop(wav){
        if(id!==captureVersion)return;
        capture=null;mic.classList.remove('listening');mic.setAttribute('aria-label','Use microphone');
        const form=new FormData();form.append('backend',backend);form.append('language',language);form.append('file',wav,'clip.wav');
        status('Transcribing…');pending(true);
        try{
          const response=await fetch('./api/speech',{method:'POST',body:form});
          const data=await response.json();
          if(id!==captureVersion)return;
          if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'Speech is unavailable. Type instead.');
          input.value=data.text;status(`Transcribed in ${data.elapsed_ms} ms. Check the words before sending.`);
        }catch(e){if(id===captureVersion)status(e.message||'Speech failed. Type instead.');}
        finally{pending(false);}
      },
      onError(){if(id===captureVersion){stopMic();status('Could not read that recording. Type instead.');}},
    });
  }catch{if(id===captureVersion){stopMic();status('Could not use the microphone. Type instead.');}}
}
function startMic() {
  if(selector.value!=='browser'){void startServerMic();return;}
  if (app.recognition) { stopMic(); defaultStatus(); return; }
  if (!micAllowed || app.busy || !app.session) { defaultStatus(); return; }
  stopOutput();
  const r=new recognitionType(); app.recognition=r; r.lang=locales[app.language];
  r.continuous=false; r.interimResults=true; r.maxAlternatives=1;
  mic.classList.add('listening'); mic.setAttribute('aria-label','Stop microphone');
  status(`Starting ${languageName[app.language]} microphone…`);
  let failed=false, gotResult=false;
  r.onstart=()=>{ if(app.recognition===r) status(`Listening in ${languageName[app.language]}…`); };
  r.onresult=(event)=>{
    if(app.recognition!==r) return;
    const item=event.results[event.resultIndex]; if(!item) return;
    input.value=item[0].transcript.slice(0,280);
    if(item.isFinal) {
      gotResult=true; stopMic();
      status('Speech transcribed. Check the words, then press Send.');
    }
  };
  r.onerror=(event)=> {
    if(app.recognition!==r) return;
    failed=true;
    const detail = {
      'not-allowed':'Microphone permission is blocked.', 'service-not-allowed':'Speech service is blocked.',
      'audio-capture':'No microphone is available.', 'network':'Could not reach the browser speech service.',
      'language-not-supported':'This browser does not provide recognition for this language.',
      'no-speech':'No speech detected.', 'aborted':'Microphone stopped.',
    }[event.error] || 'Speech recognition did not start.';
    status(`${detail} You can type instead.`);
  };
  r.onend=()=>{
    if(app.recognition!==r) return;
    app.recognition=null; mic.classList.remove('listening');mic.setAttribute('aria-label','Use microphone');
    if(!failed&&!gotResult) status('No final transcript. Try the mic again or type your reply.');
  };
  try{r.start();}catch{stopMic(); status('Could not start the microphone. You can type instead.');}
}

function speakable(lang, keys, slot) {
  const parts=[keys[0]];
  let text=W[lang][keys[0]];
  if(slot){
    const [,month,day]=slot.day.split('-').map(Number);
    parts.push(slot.service, `d${day}`, `m${month}`, `t${slot.minute}`);
    const spoken = `${W[lang][slot.service]}, ${dateNum(lang,day)} ${months[lang][month-1]}, ${clockWords(lang,slot.minute)}`;
    text+=` ${spoken}.`;
  }
  for(const key of keys.slice(1)){parts.push(key);text+=` ${W[lang][key]}`;}
  return {lang, parts, text};
}
function message(text, who, lang){
  const item=el('div',`turn ${who}`);
  item.append(el('p','speaker',who==='guest'?'YOU':'RECEPTION'));
  const bubble=el('p','bubble',text); bubble.lang=lang;
  item.append(bubble);messages.append(item); // Keep the initial content and latest turns inspectable.
  if (messages.childElementCount>61) messages.children[1].remove();
  messages.scrollTop=messages.scrollHeight;
}
function reply(keys, slot=null, read=true){
  app.last=speakable(app.language,keys,slot);
  message(app.last.text,'agent',app.language);if(read)void play(app.last);
}
function renderBookings(){
  const active=app.bookings.filter(row=>!row.seed);
  $('count').textContent=`${active.length} saved`;
  const list=$('bookings');list.replaceChildren();
  for(const row of app.bookings){
    const item=el('div','slot');item.setAttribute('role','listitem');
    const heading=el('div','slot-main');
    heading.append(el('strong',null,W[app.language][row.service]),el('span',row.seed?'tag seed':'tag confirmed',row.seed?'Sample · taken':'Confirmed'));
    item.append(heading,el('p','caption',`${dateLabel(row.day,app.language)} · ${clock(row.minute)} IST${row.seed?'':` · #${row.id}`}`));
    list.append(item);
  }
}
function renderSuggestions(){
  const box=$('suggestions');box.replaceChildren();
  if(!app.session||app.busy||!app.draft)return;
  const lang=app.language, labels=W[lang];
  let choices=[];
  if(app.draft.pending) choices=[[labels.yes,labels.yes],[labels.no,labels.no]];
  else if(!app.draft.service) choices=['haircut','beard','facial'].map(x=>[labels[x],labels[x]]);
  else if(!app.draft.day || ['ambiguous','dateBad'].includes(app.draft.ask)) choices=[1,2].map(n=>{
    const day=jump(app.today,n);return [dateLabel(day,lang),day];
  });
  else choices=['11:00','15:00','17:30'].map(x=>[x,x]);
  for(const [label,text] of choices){const b=button(label,()=>void send(text));b.lang=lang;box.append(b);}
}
function setLanguage(language){
  app.language=language;
  for(const b of langButtons)b.setAttribute('aria-pressed',String(b.dataset.lang===language));
  input.placeholder=W[language].placeholder; input.lang=language;
  $('send').textContent=W[language].send;$('send').lang=language;
  renderBookings();renderSuggestions();
}
function pending(busy){
  app.busy=busy;$('send').disabled=busy||!app.session;mic.disabled=busy||!app.session||!micOK();
  $('new').disabled=busy;
  renderSuggestions();
}
async function request(path, body){
  const response=await fetch(`./api/${path}`,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!response.ok) throw Object.assign(new Error('Request failed'),{status:response.status});
  return await response.json();
}
async function session(reset){
  stopMic();stopOutput();pending(true);status('Opening the demo schedule…');
  try{
    let data, saved=null;
    try {if(!reset)saved=localStorage.getItem(storeKey);} catch { /* private browsing */ }
    if(saved) try{data=await request(`sessions/${encodeURIComponent(saved)}`);}catch(e){if(e.status!==404&&e.status!==422)throw e;}
    data ||= await request('sessions',{});
    app.session=data.id;app.today=data.today;app.bookings=data.bookings;app.draft=data.draft;
    try {localStorage.setItem(storeKey, app.session);} catch { /* works without browser storage */ }
    messages.replaceChildren();
    if(app.draft.pending)reply(['recap','confirm'],app.draft);
    else reply(['greet']);
    renderBookings();defaultStatus();
  }catch {status('Could not open the demo schedule. Press New session to retry.');}
  finally {pending(false);}
}
async function send(value){
  const text=value.trim().slice(0,280);
  if(!text||!app.session)return;
  if(app.busy){status('Still sending the previous message. Try again in a moment.');return;}
  unlockOutput();stopMic();stopOutput();pending(true);
  message(text,'guest', /[\u0a80-\u0aff]/u.test(text)?'gu':/[\u0900-\u097f]/u.test(text)?'hi':app.language);
  input.value='';
  try{
    const data=await request(`sessions/${app.session}/turns`,{text,language:app.language});
    app.bookings=data.bookings;app.today=data.today;app.draft=data.draft;
    setLanguage(data.language); defaultStatus(); reply(data.keys,data.details); void refreshAccount();
  }catch(e){
    if(e.status===404){app.session=null;status('This demo session expired. Start a new session.');}
    else status('The connection dropped. Reload to check the schedule before retrying.');
  }finally {pending(false);}
}
$('composer').addEventListener('submit',(e)=>{e.preventDefault();void send(input.value);});
for(const b of langButtons)b.addEventListener('click',()=>{stopMic();stopOutput();setLanguage(b.dataset.lang);defaultStatus();if(messages.childElementCount<=1){messages.replaceChildren();reply(['greet']);}});
mic.addEventListener('click',startMic);
sound.addEventListener('click',()=>{app.sound=!app.sound;sound.textContent=app.sound?'Sound on':'Sound off';sound.setAttribute('aria-pressed',String(app.sound));if(app.sound){stopMic();unlockOutput();void play(app.last);}else{stopOutput();defaultStatus();}});
$('new').addEventListener('click',()=>void session(true));
selector.addEventListener('change',()=>{stopMic();pending(app.busy);defaultStatus();});
void fetch('./api/speech').then(r=>r.ok?r.json():{}).then(data=>{for(const mode of (data.modes||[])){if(mode==='browser')continue;const option=el('option',null,mode==='local'?'Local open model':'Sarvam');option.value=mode;selector.append(option);} $('speech-choice').hidden=selector.options.length<=1;}).catch(()=>{});
let account=null;
const refreshAccount=()=>account?.refresh().catch(()=>{});
setLanguage('gu');void session(false);
account=initAccount({getGuestId:()=>app.session,onSchedule:async()=>{try{const data=await request('schedule');app.bookings=data.bookings;renderBookings();}catch{/* keep the last view */}}});
