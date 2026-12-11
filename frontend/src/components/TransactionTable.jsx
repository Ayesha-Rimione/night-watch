import { ArrowDownUp, ChevronDown, Clock3 } from 'lucide-react'
import DecisionBadge from './DecisionBadge.jsx'

export default function TransactionTable({ rows, filter, onFilterChange, demo = false }) {
  return (
    <section className="panel table-panel" id="monitoring">
      <div className="panel-heading table-heading">
        <div><span className="eyebrow">MONITORING</span><h2>{demo ? 'Recent activity' : 'Live event log'}</h2></div>
        <div className="table-tools">
          {demo && <span className="demo-tag">DEMO DATA</span>}
          {!demo && <label className="filter-select"><ArrowDownUp size={14} /><select value={filter} onChange={(event) => onFilterChange(event.target.value)} aria-label="Filter decisions"><option value="ALL">All decisions</option><option value="APPROVE">Approve</option><option value="HOLD">Hold</option><option value="DECLINE">Decline</option></select><ChevronDown size={13} /></label>}
        </div>
      </div>
      {rows.length ? <div className="table-scroll"><table><thead><tr><th>TRANSACTION</th><th>ACCOUNT</th><th>AMOUNT</th><th>DECISION</th><th>REASON</th><th><Clock3 size={12} /> TIMESTAMP</th></tr></thead><tbody>
        {rows.map((row) => <tr key={row.id}><td className="mono cell-primary">{row.id}</td><td className="mono">{row.account}</td><td className="amount-cell">৳ {Number(row.amount).toLocaleString('en-BD')}</td><td><DecisionBadge decision={row.decision} /></td><td className="reason-cell">{row.reason}</td><td className="mono timestamp-cell">{row.timestamp}</td></tr>)}
      </tbody></table></div> : <div className="empty-state"><span className="empty-mark">0</span><strong>No live events yet</strong><span>Initialize a session and run a test to populate this table from actual API responses.</span></div>}
      <div className="table-foot"><span>{demo ? 'Illustrative entries only' : `${rows.length} event${rows.length === 1 ? '' : 's'} received in this browser session`}</span><span className="live-source"><i />{demo ? 'NOT CONNECTED TO API' : 'LIVE API RESPONSES'}</span></div>
    </section>
  )
}