import { Check, CirclePause, ShieldAlert, Radio } from 'lucide-react'

const tones = {
  APPROVE: { className: 'decision-approve', Icon: Check },
  HOLD: { className: 'decision-hold', Icon: CirclePause },
  DECLINE: { className: 'decision-decline', Icon: ShieldAlert },
  ACK: { className: 'decision-ack', Icon: Radio },
}

export default function DecisionBadge({ decision }) {
  const tone = tones[decision] || tones.ACK
  const { Icon } = tone
  return <span className={`decision-badge ${tone.className}`}><Icon size={14} strokeWidth={2.2} />{decision}</span>
}