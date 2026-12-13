import { invoke, isTauri } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { open, save } from '@tauri-apps/plugin-dialog';
import type { Config, Dashboard, DesignPriorities, LoopEvent, Report, Stage } from './types';
export const desktop = isTauri();
const role = {base_url:'',model:'opencode/deepseek-v4.1-flash-free',fallback_model:'',key_env:'',provider:'opencode' as const,json_mode:'json_object' as const};
export const initialConfig:Config = {roles:{planner:{...role},worker:{...role},verifier:{...role}},max_iterations:3,max_calls:24,max_tokens:4096,min_call_interval_s:0,timeout:120,wall_timeout:900,max_retries:4,workers:3,run_tools:true,agent_mode:true,agent_backend:'code_agent_v2',unlimited_agent:true,max_agent_steps:16,image:'ghcr.io/zesun33/asic:configured',pdk_root:'',pdk:'sky130A',profile_path:''};
let previewCancelled = false;
let previewEvents:LoopEvent[] = [];
let previewReport:Report|undefined;
const subscribers = new Set<(event:LoopEvent)=>void>();
export async function dashboard():Promise<Dashboard> {
  if (desktop) return invoke('backend_request',{action:'dashboard',request:{}});
  return {config:initialConfig,history:previewReport?[previewReport]:[],data_dir:'Desktop app stores runs locally',health:{python:'desktop only',pdf:false,docker:false}};
}
export async function subscribe(onEvent:(e:LoopEvent)=>void,onExit:(ok:boolean)=>void,onClosing:(s:string)=>void) {
  if (!desktop) { subscribers.add(onEvent); return ()=>{subscribers.delete(onEvent);}; }
  const off = await Promise.all([listen<LoopEvent>('loop:event',e=>onEvent(e.payload)),listen<{terminal:boolean}>('loop:exit',e=>onExit(e.payload.terminal)),listen<string>('loop:closing',e=>onClosing(e.payload))]);
  return ()=>off.forEach(f=>f());
}
export async function start(prompt:string,config:Config,references:string[],demo:boolean,imagePaths:string[]=[],ecoReportPath?:string,designPriorities:DesignPriorities={area:50,speed:50,power:50}) {
  if (desktop) return invoke('start_run',{request:{prompt,config,references,demo,image_paths:imagePaths,eco_report_path:ecoReportPath||null,design_priorities:designPriorities,targets:designPriorities}});
  if (!demo) throw new Error('Open the desktop app to run models and local EDA tools. The browser provides a walkthrough only.');
  previewCancelled = false; previewEvents=[];
  const id = crypto.randomUUID().replaceAll('-','').slice(0,16);
  const stages:Stage[]=['intake','plan','workers','join','tools','verify','repair','join','verify'];
  const messages=['Request captured','Compile a structured circuit specification','Topology · physical design · verification','Merge scoped worker recommendations','Walkthrough: no EDA tools executed','Example review requests a sizing adjustment','One bounded repair iteration','Candidate revision 02','Walkthrough complete — no verification claimed'];
  const push = (e:LoopEvent)=>{previewEvents.push(e);subscribers.forEach(fn=>fn(e));};
  void (async()=>{
    for(let i=0;i<stages.length;i++) {
      if(previewCancelled) break;
      push({run_id:id,seq:previewEvents.length+1,time:Date.now()/1000,stage:stages[i],status:'running',message:messages[i],demo:true,iteration:i>6?2:1});
      await new Promise(r=>setTimeout(r,750));
      if(previewCancelled) break;
      push({run_id:id,seq:previewEvents.length+1,time:Date.now()/1000,stage:stages[i],status:'done',message:messages[i],demo:true});
    }
    previewReport={id,title:prompt.slice(0,80),created_at:Date.now()/1000,status:previewCancelled?'cancelled':'demo_complete',mode:'demo',verified:false,tokens:0,iterations:[]};
    push({run_id:id,seq:previewEvents.length+1,time:Date.now()/1000,stage:'answer',status:previewCancelled?'blocked':'done',message:'Walkthrough only. No models called or EDA checks executed.',report:previewReport,demo:true});
  })();
}
export async function cancel() { if(desktop) return invoke('cancel_run'); previewCancelled=true; }
export async function pickReferences():Promise<string[]> {
  if(!desktop) throw new Error('Attach local references in the desktop app. Browser walkthroughs do not upload files.');
  const paths=await open({multiple:true,directory:false,filters:[{name:'Design references and sketches',extensions:['pdf','txt','md','json','spice','cir','v','sv','sdc','rpt','log','png','jpg','jpeg']}]});
  return paths ? (Array.isArray(paths)?paths:[paths]) : [];
}
export async function pickImages():Promise<string[]> {
  if(!desktop) throw new Error('Attach a sketch image in the desktop app. Browser walkthroughs do not upload files.');
  const paths=await open({multiple:true,directory:false,filters:[{name:'Sketch or reference image',extensions:['png','jpg','jpeg']}]});
  return paths ? (Array.isArray(paths)?paths:[paths]) : [];
}
export async function pickEcoReport():Promise<string|null> {
  if(!desktop) throw new Error('Attach an OpenROAD ECO report in the desktop app.');
  const path=await open({multiple:false,directory:false,filters:[{name:'ECO / timing report',extensions:['rpt','log','txt','json','sdc']}]});
  return path ? String(path) : null;
}
export async function readRun(id:string):Promise<{report:Report;events:LoopEvent[]}> {
  if(desktop) return invoke('backend_request',{action:'read',request:{id}});
  if(!previewReport) throw new Error('No walkthrough available');
  return {report:previewReport,events:previewEvents};
}
export async function exportRun(id:string) {
  if(!desktop) throw new Error('Evidence bundles are available for runs made in the desktop app.');
  const destination=await save({defaultPath:`loop-${id}.zip`,filters:[{name:'Evidence bundle',extensions:['zip']}]});
  if(destination) await invoke('backend_request',{action:'export',request:{id,destination}});
  return destination;
}

export async function exportArtifact(id:string, artifact:string) {
  if(!desktop) throw new Error('Artifacts are available for runs made in the desktop app.');
  const extension=(artifact.split('.').pop()||'dat').toLowerCase();
  const destination=await save({defaultPath:`loop-${id}.${extension}`,filters:[{name:`${extension.toUpperCase()} artifact`,extensions:[extension]}]});
  if(destination) await invoke('backend_request',{action:'export_artifact',request:{id,artifact,destination}});
  return destination;
}

export async function exportGds(id:string, gds?:string) {
  if(!desktop) throw new Error('GDS files are available for runs made in the desktop app.');
  const destination=await save({defaultPath:`loop-${id}.gds`,filters:[{name:'GDSII layout',extensions:['gds']}]});
  if(destination) await invoke('backend_request',{action:'export_gds',request:{id,gds,destination}});
  return destination;
}

export async function resume(id:string,spec:Record<string,unknown>) {
  if(!desktop) throw new Error('Resume a saved live run in the desktop app.');
  return invoke('start_run',{request:{resume_from:id,spec}});
}
export async function capabilities(config:Config):Promise<unknown> {
  if(!desktop) throw new Error('Inspect the installed PDK and Docker tools in the desktop app.');
  return invoke('backend_request',{action:'capabilities',request:{config}});
}
