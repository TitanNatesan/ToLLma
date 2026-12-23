import type { VisualStep } from "./visual-types";

/* Step copy lives apart from geometry: these strings are the only words the
   visuals show or announce. */

export const SECURITY_STEPS: readonly VisualStep[] = [
  {
    id: "issue",
    label: "Issue key",
    readout: "Issue key",
    description:
      "Key token resting on its dispenser pedestal, shown once and stored as a SHA-256 hash.",
  },
  {
    id: "scope",
    label: "Scope",
    readout: "Scope check",
    description:
      "Two pillars and a lintel mark the scope gate for IP rules and model allow-lists.",
  },
  {
    id: "vault",
    label: "Vault",
    readout: "Credential vault",
    description:
      "Rounded vault with a top dial holds encrypted provider credentials.",
  },
  {
    id: "revoke",
    label: "Revoke",
    readout: "Deny / revoke",
    description:
      "A coral side branch ends at a stop block for denied requests and revoked keys.",
  },
];

export const SECURITY_DESCRIPTION =
  "Isometric security flow: a key dispenser feeds a scope gate and a credential vault, with a coral side branch to a stop block for denied or revoked keys. Use the step buttons to highlight each part.";

export const POLICY_STEPS: readonly VisualStep[] = [
  {
    id: "request",
    label: "Request",
    readout: "Request",
    description:
      "A request token waits on its plinth at the start of the policy path.",
  },
  {
    id: "budget",
    label: "Budget",
    readout: "Budget hold",
    description:
      "A clamped stack of coins reserves spend in PostgreSQL before the provider call.",
  },
  {
    id: "hooks",
    label: "Hooks",
    readout: "Pre/post hooks",
    description:
      "A pillared guardrail gate with evaluator pins marks the pre/post policy hooks around the provider call.",
  },
  {
    id: "outcomes",
    label: "Outcomes",
    readout: "Policy outcomes",
    description:
      "Three outcome trays branch off the gate: Monitor / allow with a mint marker, Warn with an amber marker, and Block on a coral branch.",
  },
];

export const POLICY_DESCRIPTION =
  "Isometric policy flow: a request token passes a clamped budget hold and a guardrail gate, then forks to Monitor / allow, Warn, and Block outcome trays. Use the step buttons, or hover an outcome tray, to highlight each part.";

export const OBSERVABILITY_STEPS: readonly VisualStep[] = [
  {
    id: "request",
    label: "Request",
    readout: "Request",
    description:
      "A request token rests on its plinth and feeds into the canonical ledger.",
  },
  {
    id: "ledger",
    label: "Ledger",
    readout: "usage_ledger",
    description:
      "The canonical ledger is a thick book with a spine and entry dots on its cover.",
  },
  {
    id: "holds",
    label: "Holds",
    readout: "budget_holds",
    description:
      "A clamped bar on a base pad holds durable budget reservations.",
  },
  {
    id: "logs",
    label: "Logs",
    readout: "Request logs",
    description: "A fanned stack of thin sheets holds request logs.",
  },
  {
    id: "analytics",
    label: "Analytics",
    readout: "Analytics",
    description:
      "An isometric bar chart on a plinth reads usage and cost from the ledger and logs.",
  },
];

export const OBSERVABILITY_DESCRIPTION =
  "Isometric observability flow: a request token feeds a canonical usage_ledger book, which branches to a budget_holds clamp, a stack of request log sheets, and an analytics bar chart. Use the step buttons to highlight each part.";
