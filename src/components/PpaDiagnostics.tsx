export type DiagnosticMetrics = {area_um2?:number|null;delay_ps?:number|null;power_uw?:number|null;slack_ps?:number|null};

export function PpaDiagnostics({metrics}:{metrics?:DiagnosticMetrics}) {
  const cards:[keyof DiagnosticMetrics,string,string][]=[
    ['area_um2','Area','µm²'],['delay_ps','Delay','ps'],['power_uw','Power','µW'],['slack_ps','Slack','ps'],
  ];
  return <section className="ppa-panel" aria-label="Diagnostic PPA measurements">
    <div className="ppa-heading"><strong>Diagnostic PPA</strong><small>Tool reported values; independent acceptance still required</small></div>
    <div className="ppa-grid">{cards.map(([key,label,unit])=><div className="ppa-card" key={key}><span>{label}</span><strong>{metrics?.[key]==null?'Not measured':`${metrics[key]?.toLocaleString()} ${unit}`}</strong></div>)}</div>
  </section>;
}
