import { Spinner } from "@/components/ui/spinner";

export default function AppLoading() {
  return (
    <div className="flex min-h-48 items-center justify-center text-brand">
      <Spinner label="Carregando página" className="[&_svg]:size-8" />
    </div>
  );
}
