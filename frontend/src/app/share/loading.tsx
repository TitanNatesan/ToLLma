import { LoadingState } from "@/components/ui";

export default function ShareLoading() {
  return <LoadingState message="Loading shared conversation…" className="flex-1 py-16" />;
}
