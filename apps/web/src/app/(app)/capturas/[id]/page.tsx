import { notFound } from "next/navigation";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { captureLabel } from "@/lib/evidence";

import { readCapture } from "../actions";
import { CaptureProgress } from "./capture-progress";

async function Capture({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const result = await readCapture(id);
  if (!result || (!result.ok && result.error.status === 404)) notFound();
  if (!result.ok) return <Alert tone="error">{result.error.message}</Alert>;

  return (
    <>
      <PageHeader
        title={result.data.title}
        description={captureLabel[result.data.type]}
        back={{ href: "/provas", label: "Minhas provas" }}
      />
      <CaptureProgress initial={result.data} />
    </>
  );
}

export default function CapturePage({ params }: PageProps<"/capturas/[id]">) {
  return (
    <div className="flex flex-col gap-6">
      <Suspense fallback={<Spinner label="Carregando andamento do registro" />}>
        <Capture params={params} />
      </Suspense>
    </div>
  );
}
