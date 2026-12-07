import { Stepper } from "@/components/ui/stepper";

const PURCHASE_STEPS = [
  { id: "pacote", label: "Pacote" },
  { id: "faturamento", label: "Faturamento" },
  { id: "pagamento", label: "Pagamento" },
];

/** Etapas da compra de créditos (REQ05). `current` vai de 1 a 3; 4 marca tudo como concluído. */
export function PurchaseStepper({ current }: { current: 1 | 2 | 3 | 4 }) {
  return <Stepper steps={PURCHASE_STEPS} current={current} label="Etapas da compra" />;
}
