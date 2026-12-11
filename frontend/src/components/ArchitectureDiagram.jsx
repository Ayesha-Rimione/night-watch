import { Activity, ArrowRight, Database, Network, ShieldCheck } from 'lucide-react'

const steps = [
  { label: 'BANKING EVENT', sub: 'Transfer / login', Icon: Activity },
  { label: 'FACT ENGINE', sub: 'Behavior + context', Icon: Database },
  { label: 'RULE EVALUATOR', sub: 'Compiled ruleset', Icon: Network },
  { label: 'DECISION', sub: 'Approve / hold / decline', Icon: ShieldCheck },
]

export default function ArchitectureDiagram() {
  return (
    <div className="architecture" aria-label="Event to decision architecture diagram">
      {steps.map(({ label, sub, Icon }, index) => (
        <div className="architecture-part" key={label}>
          <div className={`architecture-node ${index === 3 ? 'architecture-node-final' : ''}`}>
            <Icon size={21} strokeWidth={1.7} />
            <div><strong>{label}</strong><span>{sub}</span></div>
          </div>
          {index < steps.length - 1 && <ArrowRight className="architecture-arrow" size={17} />}
        </div>
      ))}
    </div>
  )
}