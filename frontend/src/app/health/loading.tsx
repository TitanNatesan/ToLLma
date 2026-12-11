import { LoadingState } from "@/components/ui";

export default function HealthLoading() {
  return <LoadingState message="Checking health…" className="flex-1 py-16" />;
}
