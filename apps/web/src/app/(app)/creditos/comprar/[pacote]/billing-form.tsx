"use client";

import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Select } from "@/components/ui/select";
import { initialFormState } from "@/lib/form-state";
import { UFS, billingSchema, formatCepInput, formatPhoneInput } from "@/lib/validation/billing";
import { formatCpfInput } from "@/lib/validation/cpf";

import { createOrderAction } from "../../actions";

type Props = {
  packageCode: string;
  idempotencyKey: string;
  defaults: { name: string; email: string };
};

export function BillingForm({ packageCode, idempotencyKey, defaults }: Props) {
  const [state, formAction, pending] = useActionState(createOrderAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(billingSchema, state.fieldErrors);
  const v = state.values ?? {};
  // Controlados por causa das máscaras; o CPF não volta do servidor (publicValues)
  const [cpf, setCpf] = useState("");
  const [phone, setPhone] = useState(v.phone ?? "");
  const [cep, setCep] = useState(v.cep ?? "");
  const [uf, setUf] = useState(v.state ?? "");
  // Chave nova só quando o provedor falhou: um clique duplo reaproveita a mesma
  const key = typeof state.meta?.idempotencyKey === "string" ? state.meta.idempotencyKey : idempotencyKey;

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-6">
      {state.message && <Alert tone="error">{state.message}</Alert>}
      <input type="hidden" name="packageCode" value={packageCode} />
      <input type="hidden" name="idempotencyKey" value={key} />

      <fieldset className="flex flex-col gap-4">
        <legend className="mb-4 text-base font-extrabold text-on-surface-1">Dados pessoais</legend>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <FormField id="name" label="Nome completo:" error={errors.name} required>
              <Input name="name" autoComplete="name" defaultValue={v.name ?? defaults.name} maxLength={120} />
            </FormField>
          </div>
          <FormField id="email" label="E-mail:" error={errors.email} required>
            <Input name="email" type="email" autoComplete="email" defaultValue={v.email ?? defaults.email} />
          </FormField>
          <FormField id="phone" label="Telefone:" error={errors.phone} required>
            <Input
              name="phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel-national"
              placeholder="(00) 00000-0000"
              maxLength={15}
              value={phone}
              onChange={(e) => setPhone(formatPhoneInput(e.target.value))}
            />
          </FormField>
          <FormField id="cpf" label="CPF:" error={errors.cpf} required>
            <Input
              name="cpf"
              inputMode="numeric"
              autoComplete="off"
              placeholder="000.000.000-00"
              maxLength={14}
              value={cpf}
              onChange={(e) => setCpf(formatCpfInput(e.target.value))}
            />
          </FormField>
        </div>
      </fieldset>

      <div aria-hidden="true" className="border-t border-border-1" />

      <fieldset className="flex flex-col gap-4">
        <legend className="mb-4 text-base font-extrabold text-on-surface-1">Endereço</legend>
        <div className="grid gap-4 sm:grid-cols-2">
          <FormField id="cep" label="CEP:" error={errors.cep} required>
            <Input
              name="cep"
              inputMode="numeric"
              autoComplete="postal-code"
              placeholder="00000-000"
              maxLength={9}
              value={cep}
              onChange={(e) => setCep(formatCepInput(e.target.value))}
            />
          </FormField>
          <div className="sm:col-span-2">
            <FormField id="street" label="Endereço:" error={errors.street} required>
              <Input name="street" autoComplete="address-line1" defaultValue={v.street} maxLength={120} />
            </FormField>
          </div>
          <FormField id="number" label="Número:" error={errors.number} required>
            <Input name="number" autoComplete="off" defaultValue={v.number} maxLength={10} />
          </FormField>
          <FormField id="complement" label="Complemento (opcional):" error={errors.complement}>
            <Input name="complement" autoComplete="address-line2" defaultValue={v.complement} maxLength={60} />
          </FormField>
          <FormField id="district" label="Bairro:" error={errors.district} required>
            <Input name="district" autoComplete="address-level3" defaultValue={v.district} maxLength={60} />
          </FormField>
          <FormField id="city" label="Cidade:" error={errors.city} required>
            <Input name="city" autoComplete="address-level2" defaultValue={v.city} maxLength={60} />
          </FormField>
          <FormField id="state" label="Estado:" error={errors.state} required>
            <Select name="state" autoComplete="address-level1" value={uf} onChange={(e) => setUf(e.target.value)}>
              <option value="" disabled>
                UF
              </option>
              {UFS.map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </Select>
          </FormField>
        </div>
      </fieldset>

      <div aria-hidden="true" className="border-t border-border-1" />

      <FormField id="paymentMethod" group label="Forma de pagamento:" error={errors.paymentMethod} required>
        <RadioGroup
          name="paymentMethod"
          defaultValue={v.paymentMethod === "mercadopago" ? "mercadopago" : "pix"}
          options={[
            {
              value: "pix",
              label: "PIX na plataforma",
              description: "Você paga com o QR Code ou o código PIX, sem sair do Veriditi.",
            },
            {
              value: "mercadopago",
              label: "Pagar no Mercado Pago",
              description: "Você vai ao ambiente do Mercado Pago e volta quando o pagamento for confirmado.",
            },
          ]}
        />
      </FormField>

      <Button type="submit" pending={pending} pendingLabel="Criando pedido" fullWidth>
        Continuar para o pagamento
      </Button>
    </form>
  );
}
