import type { ReactNode } from "react";

import { cn } from "./cn";

export type DataTableColumn<Row> = {
  key: string;
  header: string;
  cell: (row: Row) => ReactNode;
  align?: "left" | "right";
  /** Classes extras da célula (ex.: cor por valor). Evite conflitar com as da tabela. */
  cellClassName?: (row: Row) => string | undefined;
};

/**
 * Tabela semântica. A partir de `sm` é uma `<table>` com cabeçalho em `surface-container-2`;
 * no celular vira uma lista de cartões (rótulo + valor). Cada versão fica em `display: none`
 * quando não está em uso, então os leitores de tela veem só uma delas.
 */
export function DataTable<Row>({
  caption,
  columns,
  rows,
  getRowKey,
}: {
  caption: string;
  columns: DataTableColumn<Row>[];
  rows: Row[];
  getRowKey: (row: Row) => string;
}) {
  return (
    <>
      <div className="hidden overflow-x-auto rounded-3 border border-border-1 bg-surface-container-1 sm:block">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">{caption}</caption>
          <thead className="bg-surface-container-2">
            <tr className="border-b border-border-1">
              {columns.map((c) => (
                <th key={c.key} scope="col" className={cn("label-mono px-4 py-3", c.align === "right" && "text-right")}>
                  {c.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border-1">
            {rows.map((row) => (
              <tr key={getRowKey(row)}>
                {columns.map((c) => (
                  <td key={c.key} className={cn("px-4 py-3", c.align === "right" && "text-right", c.cellClassName?.(row))}>
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <ul aria-label={caption} className="flex flex-col gap-3 sm:hidden">
        {rows.map((row) => (
          <li key={getRowKey(row)} className="rounded-3 border border-border-1 bg-surface-container-1 p-4">
            <dl className="flex flex-col gap-2 text-sm">
              {columns.map((c) => (
                <div key={c.key} className="flex items-baseline justify-between gap-4">
                  <dt className="label-mono shrink-0">{c.header}</dt>
                  <dd className={cn("min-w-0 text-right", c.cellClassName?.(row))}>{c.cell(row)}</dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>
    </>
  );
}
