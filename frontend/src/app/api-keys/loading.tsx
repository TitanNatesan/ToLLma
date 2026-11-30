import { LoadingState } from "@/components/ui";

export default function ApiKeysLoading() {
  return <LoadingState message="Loading API keys..." className="flex-1 py-16" />;
}
