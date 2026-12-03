import { Search } from 'lucide-react';

export function Glyph({ icon: Icon, tone = 'blue', className = '' }) {
  return <span className={`ui-glyph ${className}`} data-tone={tone} aria-hidden="true"><Icon size={19} strokeWidth={1.75} /></span>;
}

export function Panel({ children, className = '', label, id }) {
  return <section className={`ui-panel ${className}`} aria-label={label} id={id}>{children}</section>;
}

export function PanelHeading({ title, description, actions }) {
  return <header className="ui-panel-heading"><div><h2>{title}</h2>{description && <p>{description}</p>}</div>{actions}</header>;
}

export function SectionNav({ label, sections, value, onChange }) {
  return (
    <div className="ui-section-nav" role="group" aria-label={label}>
      {sections.map(({ id, label: title, icon: Icon, count }) => (
        <button key={id} type="button" aria-pressed={value === id} onClick={() => onChange(id)}>
          {Icon && <Icon size={16} aria-hidden="true" />}
          <span>{title}</span>
          {count !== undefined && <span className="ui-section-count">{count}</span>}
        </button>
      ))}
    </div>
  );
}

export function SearchField({ value, onChange, placeholder }) {
  return <label className="ui-search"><Search size={17} aria-hidden="true" /><input type="search" aria-label={placeholder} placeholder={placeholder} value={value} onChange={event => onChange(event.target.value)} /></label>;
}

export function ScrollTable({ children, label }) {
  return <div className="ui-table-scroll" role="region" aria-label={label} tabIndex={0}>{children}</div>;
}

export function RowTitle({ title, description, icon, tone = 'blue' }) {
  return <span className="ui-row-title">
    {icon && <Glyph icon={icon} tone={tone} className="ui-glyph-small" />}
    <span><strong>{title}</strong>{description && <small>{description}</small>}</span>
  </span>;
}
