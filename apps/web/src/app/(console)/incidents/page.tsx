"use client";
import { useApi, ago, short } from "@/lib/api";
import { A, Badge, Card, ErrorNote, Loading, PageHeader, Table } from "@/components/ui";

export default function Incidents() {
  const { data, error } = useApi<any[]>("/api/incidents", 8000);
  return (
    <div>
      <PageHeader title="Incidents" subtitle="Unknown outcomes, failed workflows and blocked attempts. Open one to see its timeline, an AI summary and a side-effect-free replay." />
      {error ? <ErrorNote e={error} /> : !data ? <Loading /> : (
        <Card><Table cols={["Incident", "Kind", "Severity", "Status", "Operation", "When"]} rows={data.map((i) => [i.title, i.kind, <Badge key="v" v={i.severity} />, <Badge key="s" v={i.status} />,
          i.operation_id ? <A key="o" href={`/incidents/${i.operation_id}`}>{short(i.operation_id)}</A> : "—", ago(i.created_at)])} /></Card>)}
    </div>
  );
}
