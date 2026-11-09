"use client";

import { Wrench } from "lucide-react";
import { PageContainer, PageHeader } from "@/components/ui";
import { useOrgStore } from "@/store/org";
import { RegistrySection } from "./components/RegistrySection";
import { McpSection } from "./components/McpSection";
import { SecretsSection } from "./components/SecretsSection";

export default function ToolsPage() {
  const context = useOrgStore((s) => s.context);
  const isOrg = context.type === "org";
  const orgId = isOrg ? context.orgId : null;

  return (
    <PageContainer
      header={
        <PageHeader
          title="Tools"
          subtitle={
            isOrg
              ? `Organization tools, MCP servers, and secrets · ${context.orgName}`
              : "Tool registry, MCP servers, and write-only secrets"
          }
        />
      }
      testId="tools-page"
    >
      <div className="flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
        <Wrench className="size-3.5" aria-hidden />
        <span>
          {isOrg
            ? "Scoped to this organization — same-scope binding applies to agents."
            : "Personal scope — agents you own bind these resources."}
        </span>
      </div>
      <RegistrySection ownerOrgId={orgId} />
      <McpSection ownerOrgId={orgId} />
      <SecretsSection ownerOrgId={orgId} />
    </PageContainer>
  );
}
