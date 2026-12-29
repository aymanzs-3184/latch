import { messages } from '@/lib/messages';
import { getRiskLevel, riskLevels } from '@/lib/risk';
import type { Report } from '@/lib/timeline';

// `label` names this report's regions when a page shows more than one report (e.g. "old lease").
export function ReportView({ report, sample = false, label }: { report: Report; sample?: boolean; label?: string }) {
  const t = messages;
  return <div className="report-content">
    <div className={`verdict-banner verdict-${report.verdict}`}><p className="eyebrow">{sample ? t.reportLabel : t.reportTitle}</p><h2>{report.headline}</h2><p>{report.summary}</p></div>
    {report.items.length > 0 && <section className="risk-guide" aria-label={label ? `${t.riskGuideTitle}: ${label}` : t.riskGuideTitle}>
      <h3>{t.riskGuideTitle}</h3><p>{t.riskGuideIntro}</p>
      <dl className="risk-guide-levels">{riskLevels.map(level => <div key={level}>
        <dt><span className={`status-pill risk-${level}`}>{t.risk[level]}</span></dt>
        <dd>{t.riskGuide[level]}</dd>
      </div>)}</dl>
      <p className="risk-guide-note">{t.riskGuideNote}</p>
    </section>}
    <div className="report-items">{report.items.map((item, index) => {
      const level = getRiskLevel(item.severity);
      return <article className="report-item" key={item.flag_id}>
        <div className="item-heading"><span className="item-number">{String(index + 1).padStart(2, '0')}</span>
          <span className={`status-pill risk-${level ?? 'unavailable'}`}>{level ? t.risk[level] : t.riskUnavailable}</span>
        </div>
        <h3>{item.title}</h3>
        <div className="item-assessment"><p className="outcome-label">{item.outcome === 'breach' ? t.breach : t.review}</p>
          <p>{item.outcome === 'breach' ? t.breachExplanation : t.reviewExplanation}</p>
        </div>
        <p>{item.body}</p>
        {item.quoted_clause && <blockquote><span>{t.clause}</span>{item.quoted_clause}</blockquote>}
        <div className="next-action"><h4>{t.next}</h4><p>{item.next_action}</p></div>
        {item.citation_label && <div className="citation"><p>{item.citation_label}</p>{item.citation_excerpt && <details><summary>{t.reference}</summary><p>{item.citation_excerpt}</p></details>}</div>}
      </article>;
    })}</div>
    <div className="scope-grid"><section><h3>{t.checked}</h3>{report.checked.length ? <ul>{report.checked.map(text => <li key={text}>{text}</li>)}</ul> : <p>{t.noChecks}</p>}</section>
      <section><h3>{t.notChecked}</h3><ul>{report.not_checked.map(text => <li key={text}>{text}</li>)}</ul></section></div>
    <section className="referrals"><h3>{t.help}</h3>{report.referrals.map(referral => <a key={referral.key} href={referral.url} target="_blank" rel="noopener noreferrer"><span>{referral.name}<span aria-hidden="true"> ↗</span></span><small>{referral.reason}</small></a>)}</section>
    <p className="disclaimer">{report.disclaimer}</p>
  </div>;
}
