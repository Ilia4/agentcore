import type { ComponentPropsWithoutRef, ReactNode } from "react";

type Props = { children: ReactNode };

export function Button({
  variant = "default",
  className = "",
  ...props
}: ComponentPropsWithoutRef<"button"> & {
  variant?: "default" | "primary" | "quiet";
}) {
  return (
    <button
      type="button"
      className={`button ${variant} ${className}`}
      {...props}
    />
  );
}

export function Input({
  className = "",
  ...props
}: ComponentPropsWithoutRef<"input">) {
  return <input className={`control ${className}`} {...props} />;
}

export function Select({
  className = "",
  ...props
}: ComponentPropsWithoutRef<"select">) {
  return <select className={`control ${className}`} {...props} />;
}

export function PageHeader({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <header className="page-heading">
      <h1>{title}</h1>
      {children}
    </header>
  );
}

export function Card({
  children,
  className = "",
}: Props & { className?: string }) {
  return <section className={`pattern-card ${className}`}>{children}</section>;
}

export function Badge({
  children,
  tone = "neutral",
}: Props & { tone?: "neutral" | "positive" | "attention" | "critical" }) {
  return <span className={`ui-badge ${tone}`}>{children}</span>;
}

export function Table({ children }: Props) {
  return (
    <div className="pipeline-table-wrap ui-table-scroll">
      <table className="pipeline-table">{children}</table>
    </div>
  );
}

export function EmptyState({ children }: Props) {
  return <p className="ui-empty">{children}</p>;
}

export function Skeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-label={label} className="ui-skeleton">
      <span aria-hidden="true" />
      <span aria-hidden="true" />
      <span aria-hidden="true" />
    </div>
  );
}

export function Toast({
  children,
  error = false,
}: Props & { error?: boolean }) {
  return (
    <p
      className={error ? "feedback error" : "feedback"}
      role={error ? "alert" : "status"}
    >
      {children}
    </p>
  );
}

export function Pagination({
  page,
  pages,
  changed,
}: {
  page: number;
  pages: number;
  changed: (next: number) => void;
}) {
  return (
    <nav aria-label="Страницы" className="ui-pagination">
      <Button disabled={page === 0} onClick={() => changed(page - 1)}>
        Назад
      </Button>
      <span>
        {page + 1} из {pages}
      </span>
      <Button disabled={page + 1 >= pages} onClick={() => changed(page + 1)}>
        Далее
      </Button>
    </nav>
  );
}
