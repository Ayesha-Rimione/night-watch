import { CircleHelp, LockKeyhole } from 'lucide-react'
import {
  Area, AreaChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'

const sampleDecisionData = [
  { name: 'Approve', value: 74, color: '#41d99b' },
  { name: 'Hold', value: 18, color: '#f5bc57' },
  { name: 'Decline', value: 8, color: '#ff647c' },
]
const sampleTrendData = [
  { time: '18:00', events: 18, protected: 42000 },
  { time: '19:00', events: 31, protected: 58000 },
  { time: '20:00', events: 25, protected: 74000 },
  { time: '21:00', events: 48, protected: 116000 },
  { time: '22:00', events: 39, protected: 162000 },
  { time: '23:00', events: 62, protected: 214000 },
  { time: '00:00', events: 45, protected: 280000 },
]

function money(value) {
  return `৳ ${Number(value || 0).toLocaleString('en-BD')}`
}

export default function AnalyticsCharts({ allActual, counts, liveRows }) {
  const decisionData = counts.total ? [
    { name: 'Approve', value: counts.APPROVE, color: '#41d99b' },
    { name: 'Hold', value: counts.HOLD, color: '#f5bc57' },
    { name: 'Decline', value: counts.DECLINE, color: '#ff647c' },
  ] : sampleDecisionData
  const trendData = counts.total ? liveRows.slice(-12).map((row, index) => ({
    time: row.timestamp.slice(0, 5),
    events: index + 1,
    protected: liveRows.slice(0, index + 1).reduce((sum, item) => sum + (item.decision === 'DECLINE' ? item.amount : 0), 0),
  })) : sampleTrendData

  return <>
    <div className="analytics-grid">
      <div className="panel chart-panel distribution-panel">
        <div className="panel-heading"><div><span className="eyebrow">DECISION MIX</span><h3>Outcome distribution</h3></div><span className={`chart-source ${allActual ? 'source-live' : ''}`}>{allActual ? 'LIVE · THIS SESSION' : 'DEMO SCENARIO'}</span></div>
        <div className="chart-content"><div className="donut-wrap"><ResponsiveContainer width="100%" height="100%"><PieChart><Pie data={decisionData} dataKey="value" nameKey="name" innerRadius="68%" outerRadius="91%" paddingAngle={4} stroke="none">{decisionData.map((item) => <Cell key={item.name} fill={item.color} />)}</Pie><Tooltip contentStyle={{ background: '#101e2c', border: '1px solid #26394a', borderRadius: 8, color: '#eef5fb' }} /></PieChart></ResponsiveContainer><div className="donut-center"><strong>{allActual ? counts.total : '10.4k'}</strong><span>{allActual ? 'DECISIONS' : 'DEMO EVENTS'}</span></div></div><div className="chart-legend">{decisionData.map((item) => <div key={item.name}><i style={{ background: item.color }} /><span>{item.name}</span><strong>{allActual ? item.value : `${item.value}%`}</strong></div>)}</div></div>
      </div>
      <div className="panel chart-panel trend-panel">
        <div className="panel-heading"><div><span className="eyebrow">EVENT ACTIVITY</span><h3>Transaction flow</h3></div><span className={`chart-source ${allActual ? 'source-live' : ''}`}>{allActual ? 'LIVE · THIS SESSION' : 'DEMO SCENARIO'}</span></div>
        <div className="line-legend"><span><i className="legend-blue" />Cumulative events</span><span><i className="legend-cyan" />Declined amount · BDT</span></div>
        <div className="trend-chart"><ResponsiveContainer width="100%" height="100%"><AreaChart data={trendData} margin={{ top: 8, right: 12, left: -20, bottom: 0 }}><defs><linearGradient id="eventsFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#48a9ff" stopOpacity={0.28} /><stop offset="100%" stopColor="#48a9ff" stopOpacity={0} /></linearGradient><linearGradient id="savedFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#46d9ce" stopOpacity={0.16} /><stop offset="100%" stopColor="#46d9ce" stopOpacity={0} /></linearGradient></defs><CartesianGrid stroke="#203244" vertical={false} /><XAxis dataKey="time" tick={{ fill: '#8295a8', fontSize: 10 }} axisLine={false} tickLine={false} /><YAxis yAxisId="events" tick={{ fill: '#8295a8', fontSize: 10 }} axisLine={false} tickLine={false} /><YAxis yAxisId="amount" orientation="right" hide /><Tooltip contentStyle={{ background: '#101e2c', border: '1px solid #26394a', borderRadius: 8, color: '#eef5fb' }} /><Area yAxisId="events" type="monotone" dataKey="events" name="Events" stroke="#48a9ff" strokeWidth={2} fill="url(#eventsFill)" /><Area yAxisId="amount" type="monotone" dataKey="protected" name="Declined amount" stroke="#46d9ce" strokeWidth={1.5} fill="url(#savedFill)" /></AreaChart></ResponsiveContainer></div>
      </div>
    </div>
    <div className="analytics-footer"><div className="protected-metric"><div className="protected-icon"><LockKeyhole size={17} /></div><div><span>AMOUNT PROTECTED · BDT</span><strong>{allActual ? money(counts.saved) : '৳ 2,840,000'}</strong></div><small className={allActual ? 'source-live' : ''}>{allActual ? 'LIVE · FRAUD REASON DECLINES' : 'DEMO FIGURE'}</small></div><div className="analytics-note"><CircleHelp size={15} /><span>{allActual ? 'Computed from DECLINE events carrying a recognized fraud reason in this browser session. Not a backend aggregate.' : 'Illustrative values only. Backend currently exposes /health and /decide, not a history or analytics endpoint.'}</span></div></div>
  </>
}