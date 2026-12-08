import { useId } from "react";

type Field = {
  type: string;
  description?: string;
  enum?: string[];
};

export type Parameters = Record<string, unknown>;
export type FormFields = Record<string, string>;

export function jsonObject(value: unknown): value is Parameters {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseObject(text: string): Parameters {
  const value: unknown = JSON.parse(text);
  if (!jsonObject(value))
    throw new Error("Параметры должны быть JSON-объектом.");
  return value;
}

export function formSchema(schema: Parameters) {
  const { properties, required = [] } = schema;
  if (
    schema.type !== "object" ||
    schema.additionalProperties !== false ||
    !jsonObject(properties) ||
    !Array.isArray(required) ||
    !Object.keys(schema).every((key) =>
      [
        "$schema",
        "type",
        "properties",
        "required",
        "additionalProperties",
      ].includes(key),
    )
  )
    return null;

  if (
    !Object.values(properties).every(
      (field) =>
        jsonObject(field) &&
        typeof field.type === "string" &&
        ["string", "integer", "number", "boolean", "object", "array"].includes(
          field.type,
        ) &&
        (field.enum === undefined ||
          (field.type === "string" &&
            Array.isArray(field.enum) &&
            field.enum.every(
              (value) => typeof value === "string" && value !== "",
            ))),
    )
  )
    return null;

  return { properties: properties as Record<string, Field>, required };
}

type Schema = NonNullable<ReturnType<typeof formSchema>>;

export function toFields(parameters: Parameters, schema: Schema): FormFields {
  if (
    !Object.keys(parameters).every((key) =>
      Object.hasOwn(schema.properties, key),
    ) ||
    !Object.entries(parameters).every(([key, value]) => {
      const field = schema.properties[key];
      if (field.type === "array") return Array.isArray(value);
      if (field.type === "object") return jsonObject(value);
      if (field.type === "integer") return Number.isInteger(value);
      return typeof value === field.type;
    })
  )
    throw new Error("Значения не подходят для простой формы.");
  return Object.fromEntries(
    Object.entries(parameters).map(([key, value]) => [
      key,
      typeof value === "string" ? value : JSON.stringify(value, null, 2),
    ]),
  );
}

export function fromFields(fields: FormFields, schema: Schema): Parameters {
  return Object.fromEntries(
    Object.entries(fields)
      .filter(([, value]) => value !== "")
      .map(([name, value]) => {
        const type = schema.properties[name].type;
        return [name, type === "string" ? value : JSON.parse(value)];
      }),
  );
}

export function Fields({
  schema,
  values,
  change,
}: {
  schema: Schema;
  values: FormFields;
  change: (values: FormFields) => void;
}) {
  const prefix = useId();
  return (
    <div className="play-fields">
      {Object.entries(schema.properties).map(([name, field]) => {
        const value = values[name] ?? "";
        const required = schema.required.includes(name);
        const onChange = (next: string) => change({ ...values, [name]: next });
        const choices =
          field.enum ?? (field.type === "boolean" ? ["true", "false"] : null);
        const nested = field.type === "object" || field.type === "array";
        const numeric = field.type === "integer" || field.type === "number";
        return (
          <label
            key={name}
            htmlFor={`${prefix}-${name}`}
            className={nested ? "play-wide" : undefined}
          >
            <span>
              <code>{name}</code>
              {required && " *"}
            </span>
            {choices ? (
              <select
                id={`${prefix}-${name}`}
                value={value}
                required={required}
                onChange={(event) => onChange(event.target.value)}
              >
                <option value="">Выберите значение</option>
                {choices.map((choice) => (
                  <option key={choice}>{choice}</option>
                ))}
              </select>
            ) : nested ? (
              <textarea
                id={`${prefix}-${name}`}
                value={value}
                rows={4}
                required={required}
                spellCheck={false}
                placeholder={field.type === "array" ? "[]" : "{}"}
                onChange={(event) => onChange(event.target.value)}
              />
            ) : (
              <input
                id={`${prefix}-${name}`}
                value={value}
                required={required}
                type={numeric ? "number" : "text"}
                step={field.type === "number" ? "any" : undefined}
                onChange={(event) => onChange(event.target.value)}
              />
            )}
            {typeof field.description === "string" && (
              <small>{field.description}</small>
            )}
          </label>
        );
      })}
    </div>
  );
}
