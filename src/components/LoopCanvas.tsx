import { useMemo, useState } from 'react';
import { Check, Pause, Play, ShieldCheck, Workflow } from 'lucide-react';
import type { Config, LoopEvent, Report, Stage } from '../types';

type PhaseKey = 'context' | 'act' | 'verify' | 'learn';
type PhaseState = 'waiting' | 'active' | 'done' | 'blocked';

const phases: { key: PhaseKey; num: string; title: string; stages: Stage[] }[] = [
  { key: 'context', num: '01', title: 'CONTEXT', stages: ['intake', 'plan'] },
  { key: 'act', num: '02', title: 'ACT', stages: ['workers', 'join', 'tools'] },
  { key: 'verify', num: '03', title: 'VERIFY', stages: ['verify', 'repair'] },
  { key: 'learn', num: '04', title: 'LEARN', stages: ['answer'] },
];

const stateLabel: Record<PhaseState, string> = { active: 'running', done: 'complete', blocked: 'blocked', waiting: 'queued' };
const short = (value: string, max = 30) => value.length > max ? `${value.slice(0, max - 1)}…` : value;
const tone = (stage: string) => {
  if (stage === 'verify' || stage === 'repair') return 'amber';
  if (stage === 'tools' || stage === 'answer') return 'mint';
  if (stage === 'plan' || stage === 'intake') return 'blue';
  return 'violet';
};

const idleQueue = [
  { label: 'compile intent', stage: 'plan' },
  { label: 'parallel review', stage: 'workers' },
  { label: 'merge candidate', stage: 'join' },
  { label: 'tool checks', stage: 'tools' },
  { label: 'signoff review', stage: 'verify' },
];

export function LoopCanvas({ events, report, running, demo, config, iteration, phaseStatus }: {
  events: LoopEvent[];
  report?: Report;
  running: boolean;
  demo: boolean;
  config: Config;
  iteration: number;
  phaseStatus: string;
}) {
  const [paused, setPaused] = useState(false);
  const live = useMemo(() => events.filter(event => event.stage !== 'usage'), [events]);

  const phaseStates = useMemo(() => {
    const latest = new Map<string, LoopEvent>();
    for (const event of live) latest.set(event.stage, event);
    const stageState = (stage: Stage): PhaseState => {
      const event = latest.get(stage);
      if (!event) return 'waiting';
      if (event.status === 'blocked' || event.status === 'failed' || event.status === 'error') return 'blocked';
      if (event.status === 'running') return 'active';
      if (event.status === 'done') return 'done';
      return 'waiting';
    };
    return phases.map(phase => {
      const values = phase.stages.map(stageState);
      if (values.includes('blocked')) return 'blocked' as PhaseState;
      if (values.includes('active')) return 'active' as PhaseState;
      if (values.every(value => value === 'done')) return 'done' as PhaseState;
      if (values.includes('done')) return 'active' as PhaseState;
      return 'waiting' as PhaseState;
    });
  }, [live]);

  const activeIndex = phaseStates.findIndex(value => value === 'active');
  const doneIndex = phaseStates.findIndex(value => value === 'done');
  const currentIndex = activeIndex >= 0 ? activeIndex : doneIndex >= 0 ? Math.min(doneIndex + 1, phases.length - 1) : 0;
  const current = phases[currentIndex];

  const queue = live.length
    ? live.slice(-5).map(event => ({ key: `${event.run_id}:${event.seq}`, label: short(event.message), stage: event.stage as string, status: event.status }))
    : idleQueue.map((item, index) => ({ key: `idle-${index}`, label: item.label, stage: item.stage, status: 'queued' }));
  const decision = [...queue].reverse()[0];
  const verifyState = phaseStates[2];
  const lessons = Math.max(live.filter(event => event.stage === 'repair').length, report?.iterations?.length || 0);

  return <div className={`loopviz lc-root ${paused ? 'is-paused' : ''} ${running ? 'is-running' : ''}`}>
    <header className="lc-head">
      <div className="lc-title"><span className="lc-mark"><Workflow size={15}/></span><div><b>LOOP ENGINE</b><small>one continuous design thread</small></div></div>
      <div className="lc-head-right">
        {demo && <span className="lc-demo">walkthrough</span>}
        <span className={`lc-live ${running ? 'on' : ''}`}><i/>{running ? 'running' : 'idle'}</span>
      </div>
    </header>

    <div className="lc-stage">
      <aside className="lc-queue" aria-label="Work queue">
        <div className="lc-rail-head"><span>QUEUE</span><b>{queue.length}</b></div>
        <div className="lc-tasks">{queue.map(item => <div key={item.key} className={`lc-task ${tone(item.stage)} ${item.status === 'running' ? 'active' : item.status === 'done' ? 'done' : ''}`} title={item.label}><i/><span>{item.label}</span></div>)}</div>
        <div className="lc-queue-foot">next task starts further ahead</div>
      </aside>

      <section className="lc-orbit" aria-label="Loop phases">
        <svg className="lc-track" viewBox="0 0 400 400" aria-hidden="true">
          <circle className="lc-track-bg" cx="200" cy="200" r="150"/>
          <circle className="lc-track-flow" cx="200" cy="200" r="150" pathLength={100}/>
          <circle className="lc-track-inner" cx="200" cy="200" r="118" pathLength={100}/>
        </svg>
        <div className="lc-rotator" aria-hidden="true"><span className="lc-packet"/></div>
        <div className="lc-nodes">
          {phases.map((phase, index) => <div key={phase.key} className={`lc-node lc-node-${index} ${phaseStates[index]}`}>
            <span className="lc-node-index">{phase.num}</span>
            <b>{phase.title}</b>
            <small>{stateLabel[phaseStates[index]]}</small>
          </div>)}
        </div>
        <div className="lc-core">
          <span className="lc-core-kicker">CURRENT PHASE</span>
          <strong>{current.title}</strong>
          <span className="lc-core-status">{phaseStatus}</span>
          <div className="lc-core-meta"><span>r{iteration}</span><span>{config.workers} workers</span></div>
        </div>
      </section>

      <aside className="lc-side" aria-label="Loop controls">
        <div className="lc-card">
          <span className="lc-rail-head">DECISION</span>
          <div className="lc-decision">{decision ? short(decision.label, 24) : 'awaiting work'}</div>
          <small>one task enters review at a time</small>
        </div>
        <div className={`lc-card lc-gate ${verifyState} ${report?.verified ? 'done' : ''}`}>
          <div className="lc-gate-icon">{report?.verified || verifyState === 'done' ? <Check size={17}/> : <ShieldCheck size={17}/>}</div>
          <b>Review gate</b>
          <small>a person decides</small>
        </div>
        <div className="lc-card lc-lessons">
          <div className="lc-lesson-head"><span>LESSONS</span><b>{lessons}</b></div>
          <div className="lc-lesson-tiles">{Array.from({ length: 20 }, (_, index) => <i key={index} className={index < Math.min(20, lessons) ? 'filled' : ''}/>)}</div>
        </div>
      </aside>
    </div>

    <footer className="lc-foot">
      <div className="lc-legend"><span><i className="active"/>Active</span><span><i className="done"/>Complete</span><span><i/>Queued</span></div>
      <span className="lc-foot-status">{phaseStatus} · iteration {iteration}</span>
      <button type="button" className="lc-pause" onClick={() => setPaused(value => !value)}>{paused ? <Play size={12}/> : <Pause size={12}/>} {paused ? 'Resume' : 'Pause'}</button>
    </footer>
  </div>;
}
