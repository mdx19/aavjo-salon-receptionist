// Capture locally, convert to short 16-bit PCM WAV, then hand it to the selected server adapter.
export async function record({ready, onStop, onError}) {
  const stream=await navigator.mediaDevices.getUserMedia({audio:true});
  let recorder, timer, killed=false;
  function release(){clearTimeout(timer);stream.getTracks().forEach(t=>t.stop());}
  try {
    recorder=new MediaRecorder(stream);
    const pieces=[];
    const stop=()=>{if(recorder.state==='recording')recorder.stop();};
    const cancel=()=>{killed=true;stop();release();};
    recorder.ondataavailable=e=>{if(e.data.size)pieces.push(e.data);};
    recorder.onerror=()=>{release();if(!killed)onError();};
    recorder.onstop=async()=>{
      release();if(killed)return;
      try{onStop(await wav(new Blob(pieces,{type:recorder.mimeType})));}catch{onError();}
    };
    recorder.start();timer=setTimeout(stop,14000);ready(stop,cancel);
  } catch(err){release();throw err;}
}

async function wav(blob){
  const ctx=new AudioContext();let input;
  try{input=await ctx.decodeAudioData(await blob.arrayBuffer());}finally{await ctx.close();}
  const n=Math.min(15*16000,Math.ceil(input.duration*16000));
  const offline=new OfflineAudioContext(1,n,16000);
  const source=offline.createBufferSource();source.buffer=input;source.connect(offline.destination);source.start();
  const samples=(await offline.startRendering()).getChannelData(0);
  const buf=new ArrayBuffer(44+samples.length*2), view=new DataView(buf);
  const str=(offset,s)=>{for(let i=0;i<s.length;i++)view.setUint8(offset+i,s.charCodeAt(i));};
  const u16=(i,x)=>view.setUint16(i,x,true),u32=(i,x)=>view.setUint32(i,x,true);
  str(0,'RIFF');u32(4,buf.byteLength-8);str(8,'WAVE');str(12,'fmt ');u32(16,16);u16(20,1);u16(22,1);u32(24,16000);u32(28,32000);u16(32,2);u16(34,16);str(36,'data');u32(40,samples.length*2);
  for(let i=0;i<samples.length;i++)view.setInt16(44+i*2,Math.round(Math.max(-1,Math.min(1,samples[i]))*32767),true);
  return new Blob([buf],{type:'audio/wav'});
}
