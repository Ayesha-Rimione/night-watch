export default function StatCard({ label, value, note, icon: Icon, tone = 'blue', tag }) {
  return (
    <article className="stat-card">
      <div className={`stat-icon stat-icon-${tone}`}><Icon size={18} strokeWidth={1.8} /></div>
      {tag && <span className="demo-tag">{tag}</span>}
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      <div className="stat-note">{note}</div>
    </article>
  )
}