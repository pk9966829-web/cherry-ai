export {};
type VoiceCredential={device_id:string;device_token:string;platform:string};
type RecognitionInstance={lang:string;continuous:boolean;interimResults:boolean;maxAlternatives:number;onresult:((event:any)=>void)|null;onerror:((event:any)=>void)|null;onend:(()=>void)|null;start:()=>void;stop:()=>void};
type RecognitionConstructor=new()=>RecognitionInstance;
declare global{interface Window{__TAURI__?:any;SpeechRecognition?:RecognitionConstructor;webkitSpeechRecognition?:RecognitionConstructor}}
const API="http://127.0.0.1:8001";
const invoke=window.__TAURI__?.core?.invoke as ((command:string,args?:Record<string,unknown>)=>Promise<any>)|undefined;
const statusElement=document.getElementById("status"),transcriptBox=document.getElementById("transcript"),replyBox=document.getElementById("reply");
const talkButton=document.getElementById("talk") as HTMLButtonElement|null,stopButton=document.getElementById("stop-speaking") as HTMLButtonElement|null,closeButton=document.getElementById("close") as HTMLButtonElement|null,observeButton=document.getElementById("observe-once") as HTMLButtonElement|null,clearScreenButton=document.getElementById("clear-screen-cache") as HTMLButtonElement|null;
const screenStatus=document.getElementById("screen-status"),screenPreview=document.getElementById("screen-preview") as HTMLImageElement|null;
const textForm=document.getElementById("text-form") as HTMLFormElement|null,textInput=document.getElementById("text-input") as HTMLInputElement|null,voiceOrb=document.getElementById("voice-orb");
const taskPanel=document.getElementById("task-panel"),taskStatus=document.getElementById("task-status"),taskSteps=document.getElementById("task-steps"),cancelTaskButton=document.getElementById("cancel-task") as HTMLButtonElement|null,confirmTaskButton=document.getElementById("confirm-result") as HTMLButtonElement|null;
type AgentTaskUpdate={task_id:string;origin_device_id?:string;goal?:string;state:string;progress?:{completed?:number;total?:number;percent?:number};current_step?:{step_id?:string;title?:string;capability?:string;state?:string}|null;steps?:Array<{step_id:string;title?:string;state:string;expected_outcome?:string|null;verification_required?:boolean;receipt?:{verification?:{verified?:boolean;detail?:string;observed_application_name?:string;method?:string;diagnostic_code?:string|null;recommended_action?:string|null;retry_safety?:string}};error?:string|null}>;waiting_for_approval?:boolean;waiting_for_verification?:boolean;can_owner_confirm?:boolean;error?:string|null;updated_at?:string};
let recognition:RecognitionInstance|null=null,busy=false,pairedCredential:VoiceCredential|null=null,activeTaskId:string|null=null,taskPollHandle:number|null=null;
function setStatus(message:string){if(statusElement)statusElement.textContent=message}
function setListening(active:boolean){voiceOrb?.classList.toggle("listening",active);if(talkButton){talkButton.disabled=active||busy;talkButton.textContent=active?"Listening...":"Start speaking"}}
async function readDesktopCredential():Promise<VoiceCredential>{
 if(!invoke)throw new Error("Open CHERRY AI in its Windows desktop app to use voice.");
 const raw=await invoke("load_agent_device_credential");if(!raw)throw new Error("This PC is not paired yet. Pair it in CHERRY AI Connectors first.");
 let credential:VoiceCredential;try{credential=JSON.parse(String(raw)) as VoiceCredential}catch{throw new Error("Saved PC pairing is invalid. Disconnect and pair this PC again.")}
 if(!credential.device_token||credential.platform!=="desktop")throw new Error("A valid paired Windows PC credential is required.");return credential
}
function taskIsTerminal(state:string){return ["completed","failed","cancelled"].includes(state)}
function stopTaskPolling(){if(taskPollHandle!==null){window.clearTimeout(taskPollHandle);taskPollHandle=null}}
function renderTask(task:AgentTaskUpdate){
 if(!task.task_id)return;activeTaskId=task.task_id;if(taskPanel)taskPanel.hidden=false;
 const state=String(task.state||"planned"),step=task.current_step?.title||task.current_step?.capability||"";
 let message="Task "+state.replace(/_/g," ");if(step)message+=" · "+step;
 if(typeof task.progress?.percent==="number")message+=" · "+Math.max(0,Math.min(100,task.progress.percent))+"%";
 if(task.waiting_for_approval)message+=" · waiting for approval on your authorized device";if(task.waiting_for_verification)message+=" · checking the result against fresh screen evidence";
 const currentStep=task.steps?.find(item=>item.step_id===task.current_step?.step_id);
 const evidence=currentStep?.receipt?.verification;
 if(evidence?.observed_application_name)message+=" · target: "+evidence.observed_application_name;
 if(evidence?.detail)message+=" · verification: "+evidence.detail;
 if(evidence?.recommended_action)message+=" · next step: "+evidence.recommended_action;
 if(task.waiting_for_verification&&currentStep?.expected_outcome)message+=" · expected: "+currentStep.expected_outcome;
 if(task.error)message+=" · "+task.error;if(state==="cancelled")message+=" · any native action already in progress may finish; later steps are stopped";
 if(taskStatus)taskStatus.textContent=message;
 if(taskSteps){
  taskSteps.replaceChildren();
  for(const [index,item] of (task.steps||[]).entries()){
   const row=document.createElement("li");
   const title=document.createElement("span");
   title.textContent=(item.title||item.step_id||("Step "+(index+1)))+" — ";
   const status=document.createElement("span");
   status.className="step-state";
   status.textContent=String(item.state||"pending").replace(/_/g," ");
   row.append(title,status);
   const verification=item.receipt?.verification;
   const detail=verification?.recommended_action||verification?.detail||item.error||item.expected_outcome;
   if(detail){const note=document.createElement("span");note.className="step-outcome";note.textContent=String(detail);row.append(note)}
   taskSteps.append(row);
  }
 }
 const terminal=taskIsTerminal(state);if(cancelTaskButton){cancelTaskButton.hidden=terminal;cancelTaskButton.disabled=false}
 if(confirmTaskButton){confirmTaskButton.hidden=terminal||!task.waiting_for_verification||!task.can_owner_confirm;confirmTaskButton.disabled=false}
 if(terminal)stopTaskPolling();
}
function scheduleTaskRefresh(taskId:string){
 stopTaskPolling();taskPollHandle=window.setTimeout(()=>{void refreshTask(taskId)},1800);
}
async function refreshTask(taskId:string){
 const credential=pairedCredential;if(!credential||activeTaskId!==taskId)return;
 try{
  const response=await fetch(API+"/agent/tasks/updates",{headers:{"Authorization":"Bearer "+credential.device_token}});
  const payload=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(String(payload.detail||"Task status is unavailable."));
  const updates=Array.isArray(payload.updates)?payload.updates as AgentTaskUpdate[]:[];
  const task=updates.find(item=>item.task_id===taskId);
  if(task){renderTask(task);if(!taskIsTerminal(task.state))scheduleTaskRefresh(taskId);return}
 }catch(error){if(taskStatus)taskStatus.textContent="Task status temporarily unavailable: "+(error instanceof Error?error.message:String(error))}
 if(activeTaskId===taskId)scheduleTaskRefresh(taskId);
}
function startTaskTracking(task:AgentTaskUpdate,credential:VoiceCredential){
 pairedCredential=credential;renderTask(task);if(!taskIsTerminal(task.state))scheduleTaskRefresh(task.task_id);
}
async function restoreActiveTask(credential:VoiceCredential){
 try{
  const response=await fetch(API+"/agent/tasks/updates",{headers:{"Authorization":"Bearer "+credential.device_token}});
  const payload=await response.json().catch(()=>({}));if(!response.ok)return;
  const updates=Array.isArray(payload.updates)?payload.updates as AgentTaskUpdate[]:[];
  const active=updates.filter(item=>item.origin_device_id===credential.device_id&&!taskIsTerminal(String(item.state))).sort((a,b)=>String(b.updated_at||"").localeCompare(String(a.updated_at||"")))[0];
  if(active)startTaskTracking(active,credential);
 }catch{/* Task restoration is best-effort; voice remains available. */}
}
function speak(text:string){if(!("speechSynthesis"in window)||!text.trim())return;window.speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(text);utterance.lang="en-IN";utterance.rate=1;window.speechSynthesis.speak(utterance)}
async function sendToCHERRYAI(message:string){
 const clean=message.trim();if(!clean||busy)return;busy=true;if(talkButton)talkButton.disabled=true;if(textInput)textInput.disabled=true;if(transcriptBox)transcriptBox.textContent=clean;setStatus("CHERRY AI is thinking...");
 try{const credential=await readDesktopCredential();pairedCredential=credential;const response=await fetch(API+"/companion/voice",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token,"Content-Type":"application/json"},body:JSON.stringify({transcript:clean})});const payload=await response.json().catch(()=>({}));if(!response.ok)throw new Error(String(payload.detail||"CHERRY AI backend returned HTTP "+response.status));const answer=String(payload.response||"I couldn't prepare a reply.");if(replyBox)replyBox.textContent=answer;setStatus(payload.success?"CHERRY AI replied":"AI provider needs attention");if(payload.task&&typeof payload.task.task_id==="string")startTaskTracking(payload.task as AgentTaskUpdate,credential);speak(answer)}
 catch(error){const messageText=error instanceof Error?error.message:String(error);if(replyBox)replyBox.textContent=messageText;setStatus("Connection or pairing issue")}
 finally{busy=false;if(talkButton)talkButton.disabled=false;if(textInput)textInput.disabled=false}
}
function startListening(){
 const SpeechRecognitionApi=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SpeechRecognitionApi){setStatus("Speech recognition is unavailable here. Type your message below instead.");return}if(busy||recognition)return;
 try{const activeRecognition=new SpeechRecognitionApi();recognition=activeRecognition;activeRecognition.lang="en-IN";activeRecognition.continuous=false;activeRecognition.interimResults=false;activeRecognition.maxAlternatives=1;
 activeRecognition.onresult=(event:any)=>{const result=event.results?.[event.results.length-1]?.[0];const spoken=String(result?.transcript||"").trim();if(spoken)void sendToCHERRYAI(spoken)};
 activeRecognition.onerror=(event:any)=>{const reason=String(event.error||"unknown");setStatus(reason==="not-allowed"?"Microphone permission was denied. Allow it in Windows privacy settings.":"Speech recognition stopped: "+reason)};
 activeRecognition.onend=()=>{recognition=null;setListening(false);if(!busy&&statusElement?.textContent==="Listening...")setStatus("Ready when you are")};setListening(true);setStatus("Listening...");activeRecognition.start()}
 catch(error){recognition=null;setListening(false);setStatus("Could not start speech recognition: "+String(error))}
}
async function observeScreenOnce(){
 if(!invoke){if(screenStatus)screenStatus.textContent="Screen observation requires the Windows CHERRY AI desktop app.";return}
 if(!window.confirm("CHERRY AI will capture one image of your entire primary display. Close or hide password managers, payment pages, private messages and other sensitive content first. Continue?"))return;
 if(observeButton)observeButton.disabled=true;
 if(screenStatus)screenStatus.textContent="Capturing the primary display once...";
 try{
  const credential=await readDesktopCredential();
  const observation=await invoke("capture_primary_screen") as {image_data_url:string;captured_at_unix_ms:number;width:number;height:number;display_width:number;display_height:number;monitor_left:number;monitor_top:number};
  if(!observation?.image_data_url?.startsWith("data:image/jpeg;base64,"))throw new Error("The desktop returned an invalid screen image.");
  if(screenPreview){screenPreview.src=observation.image_data_url;screenPreview.hidden=false}
  if(screenStatus)screenStatus.textContent="Captured "+observation.display_width+"×"+observation.display_height+" display (analysis image "+observation.width+"×"+observation.height+"). Sending this one frame to your local CHERRY AI backend...";
  const blob=await (await fetch(observation.image_data_url)).blob();
  const form=new FormData();form.append("file",blob,"cherry-screen-observation.jpg");
  const response=await fetch(API+"/screen",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token},body:form});
  const payload=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(String(payload.detail||"Screen analysis failed with HTTP "+response.status));
  const summary=typeof payload.summary==="string"?payload.summary:typeof payload.description==="string"?payload.description:JSON.stringify(payload);
  if(replyBox)replyBox.textContent=summary.slice(0,5000);
  if(screenStatus)screenStatus.textContent="Screen observed and submitted for analysis. The image was captured once; continuous observation remains off.";
 }catch(error){if(screenStatus)screenStatus.textContent="Screen observation failed: "+(error instanceof Error?error.message:String(error))}
 finally{if(observeButton)observeButton.disabled=false}
}
async function clearRecentScreenImages(){
 if(!invoke){if(screenStatus)screenStatus.textContent="Screen cache cleanup requires the Windows CHERRY AI desktop app.";return}
 if(clearScreenButton)clearScreenButton.disabled=true;
 if(screenStatus)screenStatus.textContent="Clearing recent local screen images...";
 try{
  const credential=pairedCredential||await readDesktopCredential();
  const response=await fetch(API+"/screen/recent",{method:"DELETE",headers:{"Authorization":"Bearer "+credential.device_token}});
  const payload=await response.json().catch(()=>({}));
  if(!response.ok||payload.success!==true)throw new Error(String(payload.detail||"Some recent screen images could not be cleared."));
  if(screenPreview){screenPreview.removeAttribute("src");screenPreview.hidden=true}
  if(screenStatus)screenStatus.textContent="Cleared "+Number(payload.deleted_files||0)+" recent screen image file(s). Screen metadata and task history were kept.";
 }catch(error){if(screenStatus)screenStatus.textContent="Could not clear screen images: "+(error instanceof Error?error.message:String(error))}
 finally{if(clearScreenButton)clearScreenButton.disabled=false}
}
clearScreenButton?.addEventListener("click",()=>void clearRecentScreenImages());
observeButton?.addEventListener("click",()=>void observeScreenOnce());
talkButton?.addEventListener("click",startListening);
stopButton?.addEventListener("click",()=>window.speechSynthesis?.cancel());
textForm?.addEventListener("submit",(event)=>{event.preventDefault();const message=textInput?.value||"";if(textInput)textInput.value="";void sendToCHERRYAI(message)});
confirmTaskButton?.addEventListener("click",async()=>{
 const taskId=activeTaskId;if(!taskId||!confirmTaskButton)return;
 if(!window.confirm("Only continue if you have personally checked the PC screen and confirmed the expected result. This records your manual confirmation."))return;
 confirmTaskButton.disabled=true;if(taskStatus)taskStatus.textContent="Recording your manual confirmation...";
 try{
  const credential=pairedCredential||await readDesktopCredential();
  const updatesResponse=await fetch(API+"/agent/tasks/updates",{headers:{"Authorization":"Bearer "+credential.device_token}});
  const updatesPayload=await updatesResponse.json().catch(()=>({}));
  if(!updatesResponse.ok)throw new Error(String(updatesPayload.detail||"Task status is unavailable."));
  const task=(Array.isArray(updatesPayload.updates)?updatesPayload.updates as AgentTaskUpdate[]:[]).find(item=>item.task_id===taskId);
  const stepId=task?.current_step?.step_id;
  if(!task||!task.waiting_for_verification||!task.can_owner_confirm||!stepId)throw new Error("This task is no longer waiting for an owner confirmation.");
  const response=await fetch(API+"/agent/tasks/"+encodeURIComponent(taskId)+"/steps/"+encodeURIComponent(stepId)+"/verify",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token,"Content-Type":"application/json"},body:JSON.stringify({method:"owner.manual_confirmation",evidence:"I visually confirmed the expected outcome.",observed_at:new Date().toISOString()})});
  const payload=await response.json().catch(()=>({}));if(!response.ok)throw new Error(String(payload.detail||"Manual confirmation was rejected."));
  if(taskStatus)taskStatus.textContent="Manual confirmation recorded. Updating task...";
  await refreshTask(taskId);
 }catch(error){if(taskStatus)taskStatus.textContent="Could not confirm the result: "+(error instanceof Error?error.message:String(error));confirmTaskButton.disabled=false}
});
cancelTaskButton?.addEventListener("click",async()=>{
 const button=cancelTaskButton;if(!button)return;const taskId=activeTaskId;if(!taskId)return;button.disabled=true;if(taskStatus)taskStatus.textContent="Sending stop request...";
 try{const credential=pairedCredential||await readDesktopCredential();const response=await fetch(API+"/agent/tasks/"+encodeURIComponent(taskId)+"/cancel/origin",{method:"POST",headers:{"Authorization":"Bearer "+credential.device_token}});const payload=await response.json().catch(()=>({}));if(!response.ok)throw new Error(String(payload.detail||"CHERRY AI could not stop this task."));if(payload.task)renderTask(payload.task as AgentTaskUpdate);else if(taskStatus)taskStatus.textContent="Stop request accepted.";stopTaskPolling()}
 catch(error){if(taskStatus)taskStatus.textContent="Could not stop task: "+(error instanceof Error?error.message:String(error));button.disabled=false}
});
closeButton?.addEventListener("click",async()=>{recognition?.stop();window.speechSynthesis?.cancel();stopTaskPolling();if(invoke){try{await invoke("hide_voice_companion")}catch(error){setStatus("Could not close voice panel: "+String(error))}}});
if(!invoke)setStatus("Open CHERRY AI in the Windows desktop app to connect your paired PC.");
else void readDesktopCredential().then(credential=>{pairedCredential=credential;setStatus("PC paired. Ready when you are.");void restoreActiveTask(credential)}).catch(error=>setStatus(error instanceof Error?error.message:String(error)));
