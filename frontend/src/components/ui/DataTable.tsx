"use client";

import { useMemo, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface DataTableColumn<T> {
  key: string;
  header: string;
  align?: "left" | "right";
  className?: string;
  render: (row: T) => ReactNode;
  /** Enables header-click sorting; return the comparable value. */
  sortValue?: (row: T) => number | string;
}

interface DataTableProps<T> {
  columns: Array<DataTableColumn<T>>;
  rows: T[];
  rowKey: (row: T) => string;
  emptyMessage?: string;
  /** Compact density (tighter padding); defaults to the message when unset. */
  emptyLabel?: string;
  testId?: string;
  /** Row activation (details drawer, etc). Adds hover + pointer affordance,
   *  keyboard activation and an optional per-row test id. */
  onRowClick?: (row: T) => void;
  rowTestId?: (row: T) => string;
  /** Pre-selected sort column; sorting is enabled when set or when any
   *  column defines `sortValue`. New columns sort descending first. */
  initialSortKey?: string;
  defaultSortDir?: "asc" | "desc";
  /** Analytics density: tighter cell padding, outside-table empty hint. */
  compact?: boolean;
}

interface SortState {
  key: string;
  dir: "asc" | "desc";
}

function sortRows<T>(
  rows: T[],
  columns: Array<DataTableColumn<T>>,
  sort: SortState | null,
): T[] {
  if (!sort) return rows;
  const column = columns.find((candidate) => candidate.key === sort.key);
  if (!column?.sortValue) return rows;
  const getValue = column.sortValue;
  return [...rows].sort((a, b) => {
    const av = getValue(a);
    const bv = getValue(b);
    const cmp =
      typeof av === "number" && typeof bv === "number"
        ? av - bv
        : String(av).localeCompare(String(bv));
    return sort.dir === "asc" ? cmp : -cmp;
  });
}

/** Dense admin table shell: uppercase micro headers, hairline rows. */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  emptyMessage = "No data in this range",
  emptyLabel,
  testId,
  onRowClick,
  rowTestId,
  initialSortKey,
  defaultSortDir = "desc",
  compact = false,
}: DataTableProps<T>) {
  const clickable = typeof onRowClick === "function";
  const sortable = initialSortKey !== undefined || columns.some((column) => column.sortValue !== undefined);
  const [sort, setSort] = useState<SortState | null>(
    initialSortKey ? { key: initialSortKey, dir: defaultSortDir } : null,
  );
  const sorted = useMemo(() => sortRows(rows, columns, sort), [rows, columns, sort]);

  function toggleSort(column: DataTableColumn<T>) {
    if (!column.sortValue) return;
    setSort((current) =>
      current?.key === column.key
        ? { key: column.key, dir: current.dir === "asc" ? "desc" : "asc" }
        : { key: column.key, dir: "desc" },
    );
  }

  if (rows.length === 0) {
    if (compact) {
      return (
        <p className="py-8 text-center text-xs text-zinc-400" data-testid={testId ? `${testId}-empty` : undefined}>
          {emptyLabel ?? emptyMessage}
        </p>
      );
    }
    return (
      <div className="overflow-x-auto rounded-[var(--radius-lg,20px)]" data-testid={testId}>
        <table className="w-full min-w-[560px] border-collapse text-xs">
          <thead>
            <tr className="border-b border-zinc-200 text-left text-[10px] uppercase tracking-wider text-zinc-400 dark:border-zinc-800">
              {columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={cn("py-2 pr-3 font-medium first:pl-3", column.align === "right" && "text-right", column.className)}
                >
                  {column.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td colSpan={columns.length} className="py-6 text-center text-zinc-400">
                {emptyLabel ?? emptyMessage}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    );
  }

  if (compact) {
    return (
      <div className="min-w-0 overflow-x-auto" data-testid={testId}>
        <table className="w-full min-w-full text-left text-xs">
          <thead>
            <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-400 dark:border-zinc-800">
              {columns.map((column) => {
                const active = sort?.key === column.key;
                return (
                  <th
                    key={column.key}
                    scope="col"
                    className={cn(
                      "whitespace-nowrap px-2 py-1.5 font-medium",
                      column.align === "right" ? "text-right" : "text-left",
                      column.sortValue && "cursor-pointer select-none hover:text-zinc-600 dark:hover:text-zinc-200",
                    )}
                    onClick={column.sortValue ? () => toggleSort(column) : undefined}
                  >
                    {column.header}
                    {active && <span className="ml-1">{sort?.dir === "asc" ? "↑" : "↓"}</span>}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {sorted.map((row) => (
              <tr
                key={rowKey(row)}
                className="border-b border-zinc-100 transition-colors last:border-0 hover:bg-zinc-50/70 dark:border-zinc-900 dark:hover:bg-zinc-900/40"
              >
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={cn(
                      "px-2 py-1.5 align-middle",
                      column.align === "right" ? "text-right" : "text-left",
                      column.className,
                    )}
                  >
                    {column.render(row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-[var(--radius-lg,20px)]" data-testid={testId}>
      <table className="w-full min-w-[560px] border-collapse text-xs">
        <thead>
          <tr className="border-b border-zinc-200 text-left text-[10px] uppercase tracking-wider text-zinc-400 dark:border-zinc-800">
            {columns.map((column) => {
              const active = sortable && sort?.key === column.key;
              return (
                <th
                  key={column.key}
                  scope="col"
                  className={cn(
                    "py-2 pr-3 font-medium first:pl-3",
                    column.align === "right" && "text-right",
                    column.sortValue && "cursor-pointer select-none hover:text-zinc-600 dark:hover:text-zinc-200",
                    column.className,
                  )}
                  onClick={column.sortValue ? () => toggleSort(column) : undefined}
                >
                  {column.header}
                  {active && <span className="ml-1">{sort?.dir === "asc" ? "↑" : "↓"}</span>}
                </th>
              );
            })}
            </tr>
          </thead>
          <tbody>
            {sorted.map((row) => (
              <tr
                key={rowKey(row)}
                onClick={clickable ? () => onRowClick(row) : undefined}
                onKeyDown={
                  clickable
                    ? (event) => {
                        if (event.target !== event.currentTarget) return;
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          onRowClick(row);
                        }
                      }
                    : undefined
                }
                tabIndex={clickable ? 0 : undefined}
                data-testid={rowTestId?.(row)}
                className={cn(
                  "border-b border-zinc-100 transition-colors last:border-0 hover:bg-zinc-50 dark:border-zinc-900 dark:hover:bg-zinc-900/50",
                  clickable &&
                    "cursor-pointer hover:bg-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--glass-focus-ring,rgba(6,110,9,0.6))] dark:hover:bg-zinc-800/50",
                )}
              >
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={cn(
                      "py-2 pr-3 text-zinc-600 first:pl-3 dark:text-zinc-300",
                      column.align === "right" && "text-right font-mono tabular-nums",
                      column.className,
                    )}
                  >
                    {column.render(row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
  );
}
