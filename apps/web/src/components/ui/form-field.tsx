import { cloneElement, isValidElement, type ReactElement, type ReactNode } from "react";

type ControlProps = {
  id?: string;
  invalid?: boolean;
  required?: boolean;
  "aria-describedby"?: string;
};

type Props = {
  id: string;
  /** Rótulo. Omita quando o próprio controle já traz o texto (ex.: `Checkbox`). */
  label?: ReactNode;
  error?: string;
  hint?: ReactNode;
  /** Mostra o indicador de obrigatório e repassa `required` ao controle. */
  required?: boolean;
  /**
   * Grupo de controles (radios, checkboxes): usa `<fieldset>` + `<legend>` no lugar de
   * `<label>`, e o controle filho só recebe `invalid`.
   */
  group?: boolean;
  /** Ação curta alinhada à direita do rótulo (ex.: "Esqueci minha senha"). */
  labelAction?: ReactNode;
  children: ReactElement<ControlProps>;
};

/**
 * Label + controle + dica + erro. Liga a dica e o erro ao campo com `aria-describedby`
 * para leitores de tela (#12); o erro usa `role="alert"` para ser anunciado ao aparecer.
 */
export function FormField({ id, label, error, hint, required, group, labelAction, children }: Props) {
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;

  const control = isValidElement(children)
    ? cloneElement(
        children,
        group
          ? { invalid: Boolean(error) }
          : { id, invalid: Boolean(error), required: required || children.props.required, "aria-describedby": describedBy },
      )
    : children;

  const labelContent = label && (
    <>
      {label}
      {required && (
        <>
          <span aria-hidden="true" className="ml-0.5 text-error">
            *
          </span>
          <span className="sr-only"> (obrigatório)</span>
        </>
      )}
    </>
  );

  const messages = (
    <>
      {hint && (
        <div id={hintId} className="text-body-sm">
          {hint}
        </div>
      )}
      {error && (
        <p id={errorId} role="alert" className="text-sm font-medium text-error">
          {error}
        </p>
      )}
    </>
  );

  if (group) {
    return (
      <fieldset aria-describedby={describedBy} aria-required={required || undefined} className="flex flex-col gap-1.5">
        {labelContent && <legend className="label-mono mb-1.5">{labelContent}</legend>}
        {control}
        {messages}
      </fieldset>
    );
  }

  return (
    <div className="flex flex-col gap-1.5">
      {labelContent &&
        (labelAction ? (
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
            <label htmlFor={id} className="label-mono">
              {labelContent}
            </label>
            <div className="text-sm">{labelAction}</div>
          </div>
        ) : (
          <label htmlFor={id} className="label-mono">
            {labelContent}
          </label>
        ))}
      {control}
      {messages}
    </div>
  );
}
