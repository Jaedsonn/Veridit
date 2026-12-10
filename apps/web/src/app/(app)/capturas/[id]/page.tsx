import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { getCapture } from "@/lib/captures";
import { isUuid } from "@/lib/evidences";

import { CaptureTracker } from "./capture-tracker";

export const metadata: Metadata = { title: "Acompanhar captura · Veriditi" };

async function Tracker({ params }: { params: PageProps<"/capturas/[id]">["params"] }) {
  const { id } = await params;
  if (!isUuid(id)) notFound();
  const capture = await getCapture(id);
  if (!capture) notFound();
  return <CaptureTracker initialCapture={capture} />;
}

export default function CapturaPage(props: PageProps<"/capturas/[id]">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Acompanhar captura" back={{ href: "/provas", label: "Voltar para minhas provas" }} />
      <Suspense fallback={<Skeleton className="h-72 rounded-4" />}>
        <Tracker params={props.params} />
      </Suspense>
    </div>
  );
}
