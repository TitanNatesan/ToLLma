"use client";

import {
  Children,
  Fragment,
  isValidElement,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import { cn } from "@/lib/utils";

export interface ParsedSelectOption {
  value: string;
  label: string;
  disabled?: boolean;
  /** Explicit per-option test id; falls back to the derived `${trigger}-option-${value}`. */
  testId?: string;
}

function optionText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(optionText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return optionText(node.props.children);
  return "";
}

/**
 * Flatten `<option value=...>` children (fragments included) into plain data.
 * Exported so unit tests can cover the parsing without a DOM.
 */
export function parseSelectOptions(children: ReactNode): ParsedSelectOption[] {
  const options: ParsedSelectOption[] = [];
  const visit = (node: ReactNode): void => {
    Children.forEach(node, (child) => {
      if (!isValidElement(child)) return;
      if (child.type === Fragment) {
        visit((child.props as { children?: ReactNode }).children);
        return;
      }
      if (child.type !== "option") return;
      const props = child.props as {
        value?: string | number;
        disabled?: boolean;
        children?: ReactNode;
        "data-testid"?: string;
      };
      options.push({
        value: props.value === undefined || props.value === null ? "" : String(props.value),
        label: optionText(props.children).trim(),
        disabled: props.disabled,
        testId: props["data-testid"],
      });
    });
  };
  visit(children);
  return options;
}

/**
 * Case-insensitive label/value filter for the dropdown search box.
 * Exported so unit tests can cover the matching without a DOM.
 */
export function filterSelectOptions(options: ParsedSelectOption[], query: string): ParsedSelectOption[] {
  const q = query.trim().toLowerCase();
  if (!q) return options;
  return options.filter(
    (option) => option.label.toLowerCase().includes(q) || option.value.toLowerCase().includes(q),
  );
}

export interface SelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {
  sizeVariant?: "default" | "sm";
  wrapperClassName?: string;
  "data-testid"?: string;
}

function fireChange(
  onChange: SelectProps["onChange"],
  value: string,
) {
  onChange?.({ target: { value } } as React.ChangeEvent<HTMLSelectElement>);
}

function enabledButtons(list: HTMLDivElement | null): HTMLButtonElement[] {
  if (!list) return [];
  return Array.from(list.querySelectorAll<HTMLButtonElement>('[role="option"]:not([disabled])'));
}

/**
 * Custom dropdown replacing the native `<select>`: button trigger + listbox,
 * full keyboard support (arrows/Home/End/Enter/Escape), dark-theme styled.
 * Keeps the old `SelectProps` contract — `children` stay
 * `<option value=...>` elements and `onChange` still receives a
 * `{ target: { value } }`-shaped event — so existing call sites work unchanged.
 *
 * The listbox renders in normal flow inside the relative wrapper (absolute,
 * trigger-width via `inset-x-0`, directly below the input), so the menu
 * always appears under the relevant field — in normal pages, inside Radix
 * dialogs, and inside scrollable sidebars — with no portal. Viewport space
 * is measured once per open to flip the menu above the trigger when room
 * below is insufficient; the menu itself scrolls internally.
 */
export function Select({
  className,
  wrapperClassName,
  sizeVariant = "default",
  children,
  disabled,
  value,
  onChange,
  id,
  "aria-label": ariaLabel,
  "aria-labelledby": ariaLabelledBy,
  "data-testid": testId,
  autoFocus,
  tabIndex,
  title,
}: SelectProps) {
  const [open, setOpen] = useState(false);
  const [flipUp, setFlipUp] = useState(false);
  const [query, setQuery] = useState("");
  const controlId = useId();
  const listboxId = `${controlId}-listbox`;
  const listRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const options = useMemo(() => parseSelectOptions(children), [children]);
  const stringValue = value === undefined || value === null ? "" : String(value);
  const selected = options.find((option) => option.value === stringValue) ?? null;
  const visible = useMemo(
    () => filterSelectOptions(options, query),
    [options, query],
  );

  const widthClasses = className
    ?.split(/\s+/)
    .filter((c) => /^(w-|max-w-|min-w-|flex-)/.test(c))
    .join(" ");

  // Measure viewport space once per open; flip above when room below is short.
  function measureFlip() {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect || typeof window === "undefined") {
      setFlipUp(false);
      return;
    }
    const needed = 240;
    const below = window.innerHeight - rect.bottom;
    setFlipUp(below < needed && rect.top > below);
  }

  function openMenu() {
    if (disabled) return;
    setQuery("");
    measureFlip();
    setOpen(true);
  }

  // On open, focus the search box for immediate filtering (no timers).
  useEffect(() => {
    if (open) searchRef.current?.focus();
  }, [open ]);

  // Close on outside pointerdown + Escape. All listeners removed on close/unmount.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open ]);

  function commit(next: string) {
    if (next !== stringValue) fireChange(onChange, next);
    setOpen(false);
    triggerRef.current?.focus();
  }

  function onListKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      // Stop Radix dialogs underneath (e.g. the provider wizard) from closing.
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === "Tab") {
      setOpen(false);
      return;
    }
    const items = enabledButtons(listRef.current);
    if (items.length === 0) return;
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      (current < 0 ? items[0] : items[(current + 1) % items.length])?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      (current <= 0 ? items[items.length - 1] : items[current - 1])?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      items[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      items[items.length - 1]?.focus();
    }
  }

  function onTriggerKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>) {
    if (disabled) return;
    if (
      event.key === "ArrowDown" ||
      event.key === "ArrowUp" ||
      event.key === "Enter" ||
      event.key === " " ||
      event.key === "Home" ||
      event.key === "End"
    ) {
      event.preventDefault();
      if (!open) openMenu();
    }
  }

  function onSearchKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      enabledButtons(listRef.current)[0]?.focus();
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      const items = enabledButtons(listRef.current);
      items[items.length - 1]?.focus();
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      const first = visible.find((option) => !option.disabled);
      if (first) commit(first.value);
    }
  }

  return (
    <div
      ref={rootRef}
      className={cn(
        "relative inline-flex items-center",
        widthClasses || "w-full",
        disabled && "opacity-50",
        wrapperClassName,
      )}
    >
      <button
        ref={triggerRef}
        id={id ?? `${controlId}-trigger`}
        type="button"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-haspopup="listbox"
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        disabled={disabled}
        data-testid={testId}
        autoFocus={autoFocus}
        tabIndex={tabIndex}
        title={title ?? selected?.label}
        onClick={() => {
          if (disabled) return;
          if (open) setOpen(false);
          else openMenu();
        }}
        onKeyDown={onTriggerKeyDown}
        className={cn(
          "flex w-full items-center justify-between gap-2 rounded-[var(--radius-md,14px)] border text-zinc-900 transition-colors cursor-pointer",
          "border-zinc-300 bg-white hover:border-zinc-400 shadow-xs",
          "dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:border-zinc-600",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--glass-focus-ring,rgba(6,110,9,0.6))] focus-visible:border-tollma-500",
          "disabled:cursor-not-allowed",
          !selected && "text-zinc-400 dark:text-zinc-500",
          sizeVariant === "sm" ? "h-8 pl-2.5 pr-2 text-xs" : "h-9 pl-3 pr-2.5 text-sm",
          className,
        )}
      >
        <span className="min-w-0 flex-1 truncate text-left">{selected?.label ?? ""}</span>
        <ChevronDown
          aria-hidden="true"
          className={cn(
            "shrink-0 text-zinc-400 dark:text-zinc-500 transition-transform motion-reduce:transition-none",
            open && "rotate-180",
            sizeVariant === "sm" ? "size-3.5" : "size-4",
          )}
        />
      </button>
      {open && (
        <div
          ref={listRef}
          id={listboxId}
          role="listbox"
          aria-label={ariaLabel ?? title ?? selected?.label}
          aria-labelledby={ariaLabelledBy}
          onKeyDown={onListKeyDown}
          className={cn(
            "absolute inset-x-0 z-50 max-h-60 overflow-y-auto rounded-[var(--radius-xl,26px)] border border-zinc-200 bg-white p-1 shadow-xl",
            "dark:border-zinc-800 dark:bg-zinc-900",
            flipUp ? "bottom-full mb-1" : "top-full mt-1",
          )}
        >
          <div className="sticky top-0 flex items-center gap-1.5 rounded-[var(--radius-sm,10px)] bg-white px-2 py-1.5 dark:bg-zinc-900">
            <Search className="size-3.5 shrink-0 text-zinc-400" aria-hidden="true" />
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onSearchKeyDown}
              placeholder="Search…"
              aria-label="Search options"
              data-testid={testId ? `${testId}-search` : undefined}
              className="w-full rounded bg-transparent text-xs text-zinc-900 outline-none placeholder:text-zinc-400 focus-visible:bg-zinc-100 dark:text-zinc-100 dark:focus-visible:bg-zinc-800"
            />
          </div>
          {visible.length === 0 ? (
            <p className="px-2 py-3 text-center text-xs text-zinc-400">No matches</p>
          ) : (
            visible.map((option) => {
              const active = option.value === stringValue;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="option"
                  aria-selected={active}
                  disabled={option.disabled}
                  data-testid={option.testId ?? (testId ? `${testId}-option-${option.value}` : undefined)}
                  data-dropdown-option={option.value}
                  title={option.label}
                  onClick={() => commit(option.value)}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-[var(--radius-sm,10px)] px-2 py-1.5 text-left text-xs transition-colors",
                    "focus-visible:bg-zinc-100 focus-visible:outline-none dark:focus-visible:bg-zinc-800",
                    active
                      ? "bg-tollma-50 text-tollma-800 dark:bg-tollma-950/50 dark:text-tollma-200"
                      : "text-zinc-700 dark:text-zinc-300",
                    option.disabled && "pointer-events-none opacity-50",
                  )}
                >
                  <span
                    className={cn(
                      "flex size-3.5 shrink-0 items-center justify-center",
                      active ? "text-tollma-600 dark:text-tollma-400" : "text-transparent",
                    )}
                  >
                    <Check className="size-3.5" aria-hidden="true" />
                  </span>
                  <span className="min-w-0 flex-1 truncate font-medium">{option.label}</span>
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}
