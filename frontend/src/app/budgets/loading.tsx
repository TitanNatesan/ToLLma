import { LoadingState } from "@/components/ui";

export default function BudgetsLoading() {
  return <LoadingState message="Loading budget pools…" className="flex-1 py-16" />;
}
