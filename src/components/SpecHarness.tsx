import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, ListChecks, Play, RotateCcw, Sparkles, Wand2, X } from 'lucide-react';
import { buildBrief, buildSteps, defaults, detectRoute, missingFields, routeMeta, type HarnessAnswers, type HarnessRoute, type HarnessStep } from '../harness';

export function SpecHarness({ open, seed, onClose, onLaunch }: {
  open: boolean;
  seed: string;
  onClose: () => void;
  onLaunch: (brief: string) => void;
}) {
  const [route, setRoute] = useState<HarnessRoute>(() => detectRoute(seed));
  const [answers, setAnswers] = useState<HarnessAnswers>(() => defaults(detectRoute(seed), seed));
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (!open) return;
    const nextRoute = detectRoute(seed);
    setRoute(nextRoute);
    setAnswers(defaults(nextRoute, seed));
    setStep(0);
  }, [open, seed]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const steps = useMemo(() => buildSteps(route), [route]);
  const missing = useMemo(() => missingFields(route, answers), [route, answers]);
  const total = useMemo(() => steps.flatMap(item => item.fields).filter(field => field.id !== 'notes').length, [steps]);
  const readiness = total ? Math.round(((total - missing.length) / total) * 100) : 100;
  const current = steps[Math.min(step, steps.length - 1)];

  if (!open) return null;

  const setValue = (id: string, value: string) => setAnswers(prev => ({ ...prev, [id]: value }));
  const chooseRoute = (next: HarnessRoute) => {
    setRoute(next);
    setAnswers(prev => {
      const nextDefaults = defaults(next, prev.intent || seed);
      return { ...nextDefaults, intent: prev.intent || nextDefaults.intent, notes: prev.notes };
    });
    setStep(0);
  };
  const stepMissing = (item: HarnessStep) => item.fields.some(field => field.id !== 'notes' && !answers[field.id]?.trim());
  const brief = buildBrief(route, answers);

  return <div className="harness-backdrop" onClick={onClose}>
    <section className="harness-modal" role="dialog" aria-modal="true" aria-labelledby="harness-title" onClick={event => event.stopPropagation()}>
      <header className="harness-head">
        <div className="harness-title">
          <span className="harness-mark"><Wand2 size={20}/></span>
          <div>
            <span className="eyebrow">SHORT PROMPT → COMPLETE CONTRACT</span>
            <h2 id="harness-title">Spec harness</h2>
            <p>“{seed || 'No prompt yet'}”</p>
          </div>
        </div>
        <div className="harness-head-right">
          <span className={`harness-ready ${readiness === 100 ? 'complete' : ''}`}><span className="harness-meter"><i style={{ width: `${readiness}%` }}/></span>{readiness}% specific</span>
          <button className="icon-button" aria-label="Close spec harness" onClick={onClose}><X size={20}/></button>
        </div>
      </header>

      <div className="harness-pipeline" aria-label="Harness stages">
        <span className="harness-pipe done"><i>1</i>Short request</span>
        <span className="harness-pipe live"><i>2</i>Ask for specificity</span>
        <span className="harness-pipe"><i>3</i>Compile contract</span>
        <span className="harness-pipe"><i>4</i>Run the loop</span>
        <span className="harness-dot" aria-hidden="true"/>
      </div>

      <div className="harness-body">
        <nav className="harness-steps" aria-label="Harness steps">
          {steps.map((item, index) => <button key={item.id} type="button" onClick={() => setStep(index)} className={`harness-step ${index === step ? 'current' : ''} ${index < step ? 'visited' : ''}`}>
            <span>{stepMissing(item) && index !== steps.length - 1 ? <i className="harness-gap"/> : <Check size={12}/>}</span>
            <b>{String(index + 1).padStart(2, '0')} {item.title}</b>
          </button>)}
        </nav>

        <div className="harness-main">
          {step === 0 && <div className="harness-routes" role="radiogroup" aria-label="Design route">
            {(Object.keys(routeMeta) as HarnessRoute[]).map(key => <button key={key} type="button" role="radio" aria-checked={route === key} className={`harness-route ${route === key ? 'chosen' : ''}`} onClick={() => chooseRoute(key)}>
              <span>{routeMeta[key].short}</span>
              <strong>{routeMeta[key].label}</strong>
              <small>{routeMeta[key].blurb}</small>
            </button>)}
          </div>}

          {current.id !== 'review' ? <>
            <div className="harness-question">
              <div className="harness-question-head"><span className="harness-kicker">ASK {String(step + 1).padStart(2, '0')}</span><h3>{current.title}</h3><p>{current.blurb}</p></div>
              <div className="harness-fields">
                {current.fields.map(field => <label className={`harness-field ${field.kind === 'textarea' ? 'wide' : ''}`} key={field.id}>
                  <span>{field.label}{field.id === 'notes' && <em>optional</em>}</span>
                  {field.kind === 'textarea'
                    ? <textarea value={answers[field.id] || ''} onChange={event => setValue(field.id, event.target.value)} placeholder={field.placeholder} rows={field.id === 'rtl' ? 6 : 3} spellCheck={false}/>
                    : field.kind === 'select'
                      ? <select value={answers[field.id] || ''} onChange={event => setValue(field.id, event.target.value)}>{(field.options || []).map(option => <option key={option} value={option}>{option}</option>)}</select>
                      : <input value={answers[field.id] || ''} onChange={event => setValue(field.id, event.target.value)} placeholder={field.placeholder}/>}
                </label>)}
              </div>
              <div className="harness-hint"><Sparkles size={13}/><span>Leave a field blank and the harness will keep asking. Suggested values are already filled so you can move fast.</span></div>
            </div>
          </> : <div className="harness-review">
            <div className="harness-question-head"><span className="harness-kicker">READ THE CONTRACT</span><h3>Review & launch</h3><p>The short request is now a complete, evidence-oriented brief. Missing fields are listed first; jump back only if something is wrong.</p></div>
            {missing.length > 0 ? <div className="harness-gaps">
              <strong><ListChecks size={14}/> {missing.length} field{missing.length === 1 ? '' : 's'} still unspecified</strong>
              <div>{missing.map(item => <button type="button" key={item.id} onClick={() => setStep(item.step)}>{item.label}<ArrowRight size={11}/></button>)}</div>
            </div> : <div className="harness-complete"><Check size={16}/><div><strong>Contract complete</strong><span>Every required input is specified. Launching sends this brief to the planner, workers, and verifier.</span></div></div>}
            <pre className="harness-brief">{brief}</pre>
            <div className="harness-review-actions">
              <button type="button" className="text-button" onClick={() => { setRoute(detectRoute(seed)); setAnswers(defaults(detectRoute(seed), seed)); setStep(0); }}><RotateCcw size={13}/>Reset suggested answers</button>
              <button type="button" className="text-button" onClick={() => setStep(steps.length - 2)}>Add another detail</button>
            </div>
          </div>}
        </div>

        <aside className="harness-preview" aria-label="Compiled brief preview">
          <div className="harness-preview-head"><span>LIVE BRIEF</span><b>{routeMeta[route].short}</b></div>
          <pre>{brief}</pre>
        </aside>
      </div>

      <footer className="harness-foot">
        <span className="harness-foot-note">{missing.length ? `${missing.length} item${missing.length === 1 ? '' : 's'} left before the contract is complete.` : 'Contract is complete. Launch when ready.'}</span>
        <div className="harness-foot-actions">
          <button type="button" className="button secondary" onClick={onClose}>Cancel</button>
          {step > 0 && <button type="button" className="button secondary" onClick={() => setStep(Math.max(0, step - 1))}><ArrowLeft size={15}/>Back</button>}
          {step < steps.length - 1 && <button type="button" className="button primary" disabled={stepMissing(current)} onClick={() => setStep(Math.min(steps.length - 1, step + 1))}>Next<ArrowRight size={15}/></button>}
          {step === steps.length - 1 && <>
            <button type="button" className="text-button" disabled={!seed} onClick={() => onLaunch(seed)}>Run raw prompt</button>
            <button type="button" className="button primary" disabled={missing.length > 0} onClick={() => onLaunch(brief)}><Play size={14}/>Launch detailed run</button>
          </>}
        </div>
      </footer>
    </section>
  </div>;
}
