import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

/** Esqueleto no formato das páginas da área logada: cabeçalho e dois cards. */
export default function AppLoading() {
  return (
    <div className="flex flex-col gap-8">
      <Spinner label="Carregando página" className="sr-only" />
      <div className="flex flex-col gap-3">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="h-5 w-full max-w-md" />
      </div>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i} className="flex flex-col gap-5 rounded-4 border border-border-1 bg-surface-container-1 p-6 shadow-1 sm:p-8">
            <div className="flex items-center gap-3">
              <Skeleton className="size-10 rounded-3" />
              <div className="flex flex-1 flex-col gap-2">
                <Skeleton className="h-5 w-40" />
                <Skeleton className="h-4 w-full max-w-60" />
              </div>
            </div>
            <Skeleton className="h-20 rounded-3" />
            <div className="flex gap-3">
              <Skeleton className="h-11 w-36" />
              <Skeleton className="h-11 w-28" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
