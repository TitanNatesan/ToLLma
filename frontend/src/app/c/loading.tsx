import { LoadingState } from "@/components/ui";

export default function ConversationLoading() {
  return <LoadingState message="Loading conversation…" className="flex-1 py-16" />;
}
