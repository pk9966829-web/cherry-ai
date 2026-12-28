export {};
type VoiceCredential={device_id:string;device_token:string;platform:string};
type RecognitionInstance={lang:string;continuous:boolean;interimResults:boolean;maxAlternatives:number;onresult:((event:any)=>void)|null;onerror:((event:any)=>void)|null;onend:(()=>void)|null;start:()=>void;stop:()=>void};
type RecognitionConstructor=new()=>RecognitionInstance;
declare global{interface Window{__TAURI__?:any;SpeechRecognition?:RecognitionConstructor;webkitSpeechRecognition?:RecognitionConstructor}}
const API="http://127.0.0.1:8001";
const invoke=window.__TAURI__?.core?.invoke as ((command:string,args?:Record<string,unknown>)=>Promise<any>)|undefined;
const statusElement=document.getElementById("status"),transcriptBox=document.getElementById("transcript"),replyBox=document.getElementById("reply"),approvalCard=document.getElementById("approval-card");
const talkButton=document.getElementById("talk") as HTMLButtonElement|null,stopButton=document.getElementById("stop-speaking") as HTMLButtonElement|null,closeButton=document.getElementById("close") as HTMLButtonElement|null;
const textForm=document.getElementById("text-form") as HTMLFormElement|null,textInput=document.getElementById("text-input") as HTMLInputElement|null,voiceOrb=document.getElementById("voice-orb");
let recognition:RecognitionInstance|null=null,busy=false;
function setStatus(message:string){if(statusElement)statusElement.textContent=message}
function setListening(active:boolean){voiceOrb?.classList.toggle("listening",active);if(talkButton){talkButton.disabled=active||busy;talkButton.textContent=active?"Listening...":"Start speaking"}}
async function readDesktopCredential():Promise<VoiceCredential>{
 if(!invoke)throw new Error("Open CHERRY AI in its Windows desktop app to use voice.");
 const raw=await invoke("load_agent_device_credential");if(!raw)throw new Error("This PC is not paired yet. Pair it in CHERRY AI Connectors first.");
 let credential:VoiceCredential;try{credential=JSON.parse(String(raw)) as VoiceCredential}catch{throw new Error("Saved PC pairing is invalid. Disconnect and pair this PC again.")}
 if(!credential.device_token||credential.platform!=="desktop")throw new Error("A valid paired Windows PC credential is required.");return credential
}
let localSpeech: HTMLAudioElement | null = null;
let localSpeechUrl = "";
function stopLocalSpeech(){if(localSpeech){localSpeech.pause();localSpeech.src=""} if(localSpeechUrl)URL.revokeObjectURL(localSpeechUrl); localSpeech=null; localSpeechUrl=""; window.speechSynthesis?.cancel()}
const speechApproval=document.getElementById("speech-approval"),speechQuestion=document.getElementById("speech-question"),speakResponseButton=document.getElementById("speak-response") as HTMLButtonElement|null,dismissSpeechButton=document.getElementById("dismiss-speech") as HTMLButtonElement|null;
let pendingSpeech="",speechGeneration=0,speechBusy=false;
function speechMode(){try{const saved=JSON.parse(localStorage.getItem("vosi.settings.v1")||"{}");const mode=String(saved.speechMode||"");return mode==="text"||mode==="manual"?mode:"ask"}catch{return "ask"}}
function offerCompanionSpeech(text:string){
 pendingSpeech="";speechGeneration+=1;stopLocalSpeech();
 const clean=text.trim();const mode=speechMode();
 if(!speechApproval||!clean||mode==="text"){if(speechApproval)speechApproval.hidden=true;return}
 pendingSpeech=clean;speechApproval.hidden=false;
 if(speechQuestion)speechQuestion.hidden=mode!=="ask";
 if(dismissSpeechButton)dismissSpeechButton.hidden=mode!=="ask";
 if(speakResponseButton){speakResponseButton.disabled=false;speakResponseButton.textContent="Speak"}
}
async function approveCompanionSpeech(){
 if(!pendingSpeech||speechBusy)return;speechBusy=true;const generation=speechGeneration;const text=pendingSpeech;if(speakResponseButton)speakResponseButton.disabled=true;
 try{await speak(text);if(generation!==speechGeneration)return;if(speakResponseButton){speakResponseButton.disabled=false;speakResponseButton.textContent="Stop"}}
 catch{if(speakResponseButton)speakResponseButton.disabled=false}
 finally{speechBusy=false}
}
async function speak(text:string){
 const clean=text.trim(); if(!clean)return; stopLocalSpeech();
 let voice="divya", language="auto", rate="moderate", device="auto";
 try{const saved=JSON.parse(localStorage.getItem("vosi.settings.v1")||"{}"); voice=String(saved.localVoice||voice); language=String(saved.ttsLanguage||language); rate=String(saved.speakingRate||rate); device=String(saved.ttsDevice||device)}catch{/* keep defaults */}
 void reportVoice("voice.speak","STARTED","Speaking");
 try{
  const response=await fetch(API+"/tts/speak",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:clean.slice(0,800),voice,language,speaking_rate:rate,device,emotion:"neutral"})});
  if(!response.ok)throw new Error("Local speech failed");
  const url=URL.createObjectURL(await response.blob()); localSpeechUrl=url; const audio=new Audio(url); localSpeech=audio;
  audio.onended=()=>{if(localSpeechUrl===url){URL.revokeObjectURL(url); localSpeechUrl=""; localSpeech=null} void reportVoice("voice.speak","COMPLETED","Finished speaking")};
  audio.onerror=()=>{void reportVoice("voice.speak","FAILED","Speech playback failed")};
  await audio.play();
 }catch{void reportVoice("voice.speak","FAILED","Local voice could not speak"); setStatus("Local voice could not speak. Browser voice was not used.")}
}
async function reportVoice(action:"voice.listen"|"voice.speak"|"voice.think",status:"STARTED"|"COMPLETED"|"FAILED",description:string){
 try{const credential=await readDesktopCredential();await fetch(API+"/agent/action-events",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token,"Content-Type":"application/json"},body:JSON.stringify({action_name:action,status,description,application:"Windows"})})}
 catch{/* A voice event must not interrupt the conversation. */}
}
let approvalTimer=0;
function approvalIdOk(value:string){return /^[A-Za-z0-9_.:-]{1,100}$/.test(value)}
function renderPendingApprovals(approvals:any[],credential:VoiceCredential){
 if(!approvalCard)return;approvalCard.replaceChildren();
 const safe=approvals.filter((item)=>item&&approvalIdOk(String(item.task_id||""))&&approvalIdOk(String(item.step_id||""))&&/^[a-f0-9]{64}$/.test(String(item.confirmation_digest||""))).slice(0,6);
 if(!safe.length){approvalCard.hidden=true;return}
 approvalCard.hidden=false;
 const heading=document.createElement("h2");heading.textContent="Waiting for your approval";approvalCard.append(heading);
 const note=document.createElement("p");note.textContent="Nothing runs until you approve the next step. This stays here if you close the panel, and the next step appears when it is ready.";approvalCard.append(note);
 for(const item of safe){
  const block=document.createElement("div");
  const goal=document.createElement("p");goal.textContent=String(item.goal||"CHERRY AI task").slice(0,180);block.append(goal);
  const title=document.createElement("p");title.textContent=String(item.title||item.capability||"Step").slice(0,180);block.append(title);
  const actions=document.createElement("div");actions.className="decision";
  const approve=document.createElement("button");approve.type="button";approve.className="approve";approve.textContent="Approve";
  const reject=document.createElement("button");reject.type="button";reject.className="reject";reject.textContent="Reject";
  const sendDecision=async(kind:"approve"|"reject")=>{
   approve.disabled=true;reject.disabled=true;setStatus(kind==="approve"?"Approving this step...":"Rejecting this step...");
   const taskId=String(item.task_id);const stepId=String(item.step_id);
   const path=`/agent/tasks/${taskId}/steps/${stepId}/${kind==="approve"?"approve-origin":"reject-origin"}`;
   const response=await fetch(API+path,{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token,...(kind==="approve"?{"Content-Type":"application/json"}:{})},...(kind==="approve"?{body:JSON.stringify({confirmation_digest:String(item.confirmation_digest)})}:{})});
   const payload=await response.json().catch(()=>({}));
   if(!response.ok)throw new Error(String(payload.detail||"Could not update this step."));
   setStatus(kind==="approve"?"Approved. The computer can run this step.":"Rejected. This step will not run.");
   await loadPendingApprovals(credential);
  };
  approve.addEventListener("click",()=>{void sendDecision("approve").catch((error)=>{setStatus(error instanceof Error?error.message:String(error));approve.disabled=false;reject.disabled=false})});
  reject.addEventListener("click",()=>{void sendDecision("reject").catch((error)=>{setStatus(error instanceof Error?error.message:String(error));approve.disabled=false;reject.disabled=false})});
  actions.append(approve,reject);block.append(actions);approvalCard.append(block);
 }
}
async function loadPendingApprovals(credential:VoiceCredential){
 const response=await fetch(API+"/agent/tasks/pending-approvals",{headers:{"Authorization":"Bearer "+credential.device_token}});
 const payload=await response.json().catch(()=>({}));
 if(!response.ok)return;
 renderPendingApprovals(Array.isArray(payload.approvals)?payload.approvals:[],credential);
}
function watchPendingApprovals(credential:VoiceCredential){
 void loadPendingApprovals(credential).catch(()=>{});
 if(approvalTimer)return;
 approvalTimer=window.setInterval(()=>{void loadPendingApprovals(credential).catch(()=>{})},8000);
}
async function sendToCHERRYAI(message:string){
 const clean=message.trim();if(!clean||busy)return;busy=true;if(talkButton)talkButton.disabled=true;if(textInput)textInput.disabled=true;if(transcriptBox)transcriptBox.textContent=clean;setStatus("CHERRY AI is thinking...");void reportVoice("voice.think","STARTED","Thinking");
 try{const credential=await readDesktopCredential();const response=await fetch(API+"/companion/voice",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token,"Content-Type":"application/json"},body:JSON.stringify({transcript:clean})});const payload=await response.json().catch(()=>({}));if(!response.ok)throw new Error(String(payload.detail||"CHERRY AI backend returned HTTP "+response.status));const answer=String(payload.response||"I couldn't prepare a reply.");if(replyBox)replyBox.textContent=answer;watchPendingApprovals(credential);setStatus(payload.success?"CHERRY AI replied":"AI provider needs attention");offerCompanionSpeech(answer)}
 catch(error){const messageText=error instanceof Error?error.message:String(error);if(replyBox)replyBox.textContent=messageText;setStatus("Connection or pairing issue");void reportVoice("voice.think","FAILED","Voice turn failed")}
 finally{busy=false;if(talkButton)talkButton.disabled=false;if(textInput)textInput.disabled=false}
}
function startListening(){
 const SpeechRecognitionApi=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SpeechRecognitionApi){setStatus("Speech recognition is unavailable here. Type your message below instead.");return}if(busy||recognition)return;
 try{const activeRecognition=new SpeechRecognitionApi();recognition=activeRecognition;activeRecognition.lang="en-IN";activeRecognition.continuous=false;activeRecognition.interimResults=false;activeRecognition.maxAlternatives=1;
 activeRecognition.onresult=(event:any)=>{const result=event.results?.[event.results.length-1]?.[0];const spoken=String(result?.transcript||"").trim();if(spoken)void sendToCHERRYAI(spoken)};
 activeRecognition.onerror=(event:any)=>{const reason=String(event.error||"unknown");setStatus(reason==="not-allowed"?"Microphone permission was denied. Allow it in Windows privacy settings.":"Speech recognition stopped: "+reason);void reportVoice("voice.listen","FAILED","Listening failed")};
 activeRecognition.onend=()=>{recognition=null;setListening(false);void reportVoice("voice.listen","COMPLETED","Listening finished");if(!busy&&statusElement?.textContent==="Listening...")setStatus("Ready when you are")};setListening(true);setStatus("Listening...");void reportVoice("voice.listen","STARTED","Listening");activeRecognition.start()}
 catch(error){recognition=null;setListening(false);setStatus("Could not start speech recognition: "+String(error))}
}
talkButton?.addEventListener("click",startListening);
speakResponseButton?.addEventListener("click",()=>{if(speakResponseButton?.textContent==="Stop"){speechGeneration+=1;stopLocalSpeech();pendingSpeech="";if(speechApproval)speechApproval.hidden=true;return}void approveCompanionSpeech()});
dismissSpeechButton?.addEventListener("click",()=>{pendingSpeech="";if(speechQuestion)speechQuestion.hidden=true;if(dismissSpeechButton)dismissSpeechButton.hidden=true});
stopButton?.addEventListener("click",()=>{speechGeneration+=1;stopLocalSpeech()});
textForm?.addEventListener("submit",(event)=>{event.preventDefault();const message=textInput?.value||"";if(textInput)textInput.value="";void sendToCHERRYAI(message)});
closeButton?.addEventListener("click",async()=>{recognition?.stop();stopLocalSpeech();if(invoke){try{await invoke("hide_voice_companion")}catch(error){setStatus("Could not close voice panel: "+String(error))}}});
if(!invoke)setStatus("Open CHERRY AI in the Windows desktop app to connect your paired PC.");
else void readDesktopCredential().then((credential)=>{watchPendingApprovals(credential);setStatus("PC paired. Ready when you are.")}).catch(error=>setStatus(error instanceof Error?error.message:String(error)));
