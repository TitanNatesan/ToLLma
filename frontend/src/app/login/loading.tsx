import { LoadingState } from "@/components/ui";

export default function LoginLoading() {
  return <LoadingState message="Loading sign-in…" className="flex-1 py-16" />;
}
