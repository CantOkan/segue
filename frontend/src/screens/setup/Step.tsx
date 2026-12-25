import type { ReactNode } from "react";

/** One step: what it is called, what there is to know, and what there is to do. */
export function Step({ title, children }: { title: string; children: ReactNode }) {
  return (
    <li>
      <h3>{title}</h3>
      {children}
    </li>
  );
}

/** What to enter in a form on another page, field by field, with the names that it uses. */
export function FormValues({ values }: { values: [field: string, value: ReactNode][] }) {
  return (
    <dl className="form-values">
      {values.map(([field, value]) => (
        <div key={field}>
          <dt>{field}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** For the few who need it. It stays closed, so that nobody else has to read it. */
export function IfItFails({ service, children }: { service: string; children: ReactNode }) {
  return (
    <details>
      <summary>If {service} shows an error</summary>
      <p>{children}</p>
    </details>
  );
}
