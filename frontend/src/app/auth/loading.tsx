import { LoadingState } from "@/components/ui";

export default function AuthLoading() {
  return <LoadingState message="Loading authentication…" className="flex-1 py-16" />;
}
