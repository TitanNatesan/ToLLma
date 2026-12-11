// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { DataTable, type DataTableColumn } from "../DataTable";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

interface Row {
  id: string;
  name: string;
  n: number;
}

const COLUMNS: Array<DataTableColumn<Row>> = [
  { key: "name", header: "Name", render: (r) => r.name, sortValue: (r) => r.name },
  { key: "n", header: "N", render: (r) => String(r.n), sortValue: (r) => r.n },
];

const ROWS: Row[] = [
  { id: "b", name: "b", n: 10 },
  { id: "a", name: "a", n: 9 },
  { id: "c", name: "c", n: 100 },
];

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function renderTable(props: Record<string, unknown>) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(DataTable, props as never));
  });
  return host!;
}

function firstColumnCells(scope: ParentNode): string[] {
  return [...scope.querySelectorAll("tbody tr")].map(
    (tr) => tr.children[0]?.textContent ?? "",
  );
}

function headerAt(scope: ParentNode, index: number): HTMLElement {
  return scope.querySelectorAll("thead th")[index] as HTMLElement;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  host = null;
  document.body.innerHTML = "";
});

const BASE = {
  columns: COLUMNS,
  rows: ROWS,
  rowKey: (r: Row) => r.id,
};

describe("DataTable sorting and states (FE-11 extensions)", () => {
  it("preserves input order until a header is clicked", () => {
    const scope = renderTable({ ...BASE });
    expect(firstColumnCells(scope)).toEqual(["b", "a", "c"]);
  });

  it("sorts descending first, then toggles to ascending", () => {
    const scope = renderTable({ ...BASE, testId: "t" });
    act(() => {
      headerAt(scope, 0).click();
    });
    expect(firstColumnCells(scope)).toEqual(["c", "b", "a"]);
    expect(headerAt(scope, 0).textContent).toContain("↓");
    act(() => {
      headerAt(scope, 0).click();
    });
    expect(firstColumnCells(scope)).toEqual(["a", "b", "c"]);
    expect(headerAt(scope, 0).textContent).toContain("↑");
  });

  it("sorts numbers numerically, not lexicographically", () => {
    const scope = renderTable({ ...BASE });
    act(() => {
      headerAt(scope, 1).click();
    });
    // Lexicographic desc would be 9, 100, 10.
    expect(firstColumnCells(scope)).toEqual(["c", "b", "a"]);
    expect(
      [...scope.querySelectorAll("tbody tr")].map((tr) => tr.children[1]?.textContent),
    ).toEqual(["100", "10", "9"]);
  });

  it("honours initialSortKey with a desc default", () => {
    const scope = renderTable({ ...BASE, initialSortKey: "n" });
    expect(firstColumnCells(scope)).toEqual(["c", "b", "a"]);
  });

  it("compact empty renders testId-empty with the empty label", () => {
    const scope = renderTable({ ...BASE, rows: [], compact: true, testId: "t", emptyLabel: "Nothing here" });
    const empty = scope.querySelector('[data-testid="t-empty"]')!;
    expect(empty.textContent).toBe("Nothing here");
  });

  it("compact empty falls back to the default empty message", () => {
    const scope = renderTable({ ...BASE, rows: [], compact: true, testId: "t" });
    expect(scope.querySelector('[data-testid="t-empty"]')!.textContent).toBe(
      "No data in this range",
    );
  });

  it("non-compact empty keeps the table shell with the message row", () => {
    const scope = renderTable({ ...BASE, rows: [], testId: "t" });
    expect(scope.querySelector('[data-testid="t"] table')).not.toBeNull();
    expect(scope.querySelector("tbody td")!.textContent).toBe("No data in this range");
  });

  it("fires row click and keyboard activation with the row", () => {
    const onRowClick = vi.fn();
    const scope = renderTable({
      ...BASE,
      testId: "t",
      onRowClick,
      rowTestId: (r: Row) => `row-${r.id}`,
    });
    const row = scope.querySelector('[data-testid="row-a"]') as HTMLElement;
    act(() => {
      row.click();
    });
    expect(onRowClick).toHaveBeenCalledTimes(1);
    expect(onRowClick.mock.calls[0][0]).toMatchObject({ id: "a" });
    act(() => {
      row.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    expect(onRowClick).toHaveBeenCalledTimes(2);
  });
});
