import { type ComponentPropsWithRef, type ReactNode, useState } from "react";
import { useText } from "./locale";

type Props = { children: ReactNode };

export function Button({
  variant = "default",
  className = "",
  ...props
}: ComponentPropsWithRef<"button"> & {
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
}: ComponentPropsWithRef<"input">) {
  return <input className={`control ${className}`} {...props} />;
}

export function Select({
  className = "",
  ...props
}: ComponentPropsWithRef<"select">) {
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

export function CopyId({ value }: { value: string }) {
  const t = useText();
  const [copied, setCopied] = useState<boolean>();
  return (
    <span className="ui-copy-id">
      <code title={value}>
        {value.length > 12 ? `${value.slice(0, 8)}…` : value}
      </code>
      <Button
        variant="quiet"
        aria-label={t(["Копировать идентификатор", "Copy identifier"])}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(value);
            setCopied(true);
          } catch {
            setCopied(false);
          }
        }}
      >
        {t(["Копировать", "Copy"])}
      </Button>
      {copied !== undefined && (
        <span role={copied ? "status" : "alert"}>
          {copied
            ? t(["Скопировано", "Copied"])
            : t(["Копирование недоступно", "Could not copy"])}
        </span>
      )}
    </span>
  );
}

export function CodeDiff({ lines }: { lines: string[] }) {
  return (
    <pre className="script-code pipeline-diff">
      <code>
        {lines.map((line, position) => (
          <span
            // biome-ignore lint/suspicious/noArrayIndexKey: line position is part of diff identity
            key={`${position}:${line}`}
            className={
              line.startsWith("+")
                ? "line-add"
                : line.startsWith("-")
                  ? "line-remove"
                  : undefined
            }
          >
            {line}
            {"\n"}
          </span>
        ))}
      </code>
    </pre>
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
  const t = useText();
  return (
    <nav aria-label={t(["Страницы", "Pages"])} className="ui-pagination">
      <Button disabled={page === 0} onClick={() => changed(page - 1)}>
        {t(["Назад", "Previous"])}
      </Button>
      <span>{t([`${page + 1} из ${pages}`, `${page + 1} of ${pages}`])}</span>
      <Button disabled={page + 1 >= pages} onClick={() => changed(page + 1)}>
        {t(["Далее", "Next"])}
      </Button>
    </nav>
  );
}
