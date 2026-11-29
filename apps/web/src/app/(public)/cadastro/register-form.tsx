"use client";

import { startTransition, useActionState, useState, type FormEvent } from "react";

import { PasswordStrength } from "@/components/auth/password-strength";
import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/password-input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Select } from "@/components/ui/select";
import { TextLink } from "@/components/ui/text-link";
import { initialFormState } from "@/lib/form-state";
import { registerSchema, type UserType } from "@/lib/validation/auth";
import { cpfDigits, cpfLiveError, formatCpfInput } from "@/lib/validation/cpf";
import { OAB_KINDS, OAB_UFS } from "@/lib/validation/oab";

import { registerAction } from "./actions";

const USER_TYPE_OPTIONS: { value: UserType; label: string; hint: string }[] = [
  { value: "common", label: "Pessoa", hint: "Para acompanhar seus próprios processos." },
  { value: "lawyer", label: "Advogado(a)", hint: "Informe sua inscrição na OAB." },
];

export function RegisterForm() {
  const [state, formAction, pending] = useActionState(registerAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(registerSchema, state.fieldErrors);
  const [password, setPassword] = useState("");
  const v = state.values ?? {};
  // Controlados: o CPF não volta do servidor (publicValues) e o tipo decide o bloco da OAB
  const [userType, setUserType] = useState<UserType>(v.userType === "lawyer" ? "lawyer" : "common");
  const [cpf, setCpf] = useState("");
  const [cpfBlurred, setCpfBlurred] = useState(false);
  // CPF do último envio: o erro do envio (inclusive "já cadastrado") some quando o CPF muda
  const [submittedCpf, setSubmittedCpf] = useState<string | null>(null);
  const [oabUf, setOabUf] = useState(v.oabUf ?? "");
  const [oabKind, setOabKind] = useState(v.oabKind ?? "principal");

  const cpfError = cpfLiveError(cpf, cpfBlurred) ?? (cpf === submittedCpf ? errors.cpf : undefined);
  const cpfOk = !cpfError && cpfDigits(cpf) !== null;

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    setSubmittedCpf(cpf);
    onSubmit(e);
    if (e.defaultPrevented) return;
    // Sem o reset automático do <form action>: ele desmarcaria o rádio e os selects controlados
    // depois de um erro do servidor, com o bloco da OAB ainda na tela
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    startTransition(() => formAction(data));
  }

  return (
    <form action={formAction} onSubmit={handleSubmit} noValidate className="flex flex-col gap-5">
      {state.message === "conflict" ? (
        <Alert tone="error" title="Este e-mail já está cadastrado.">
          <TextLink href="/entrar">Entrar</TextLink> ou <TextLink href="/esqueci-senha">Recuperar senha</TextLink>
        </Alert>
      ) : (
        state.message && <Alert tone="error">{state.message}</Alert>
      )}

      <FormField id="userType" label="Tipo de conta:" error={errors.userType} group>
        <RadioGroup
          name="userType"
          options={USER_TYPE_OPTIONS.map((o) => ({
            value: o.value,
            label: o.label,
            description: o.hint,
          }))}
          value={userType}
          onValueChange={(value) => setUserType(value as UserType)}
          columns={2}
        />
      </FormField>

      <FormField id="name" label="Nome completo:" error={errors.name} required>
        <Input name="name" autoComplete="name" defaultValue={v.name} maxLength={120} />
      </FormField>

      <FormField id="email" label="E-mail:" error={errors.email} required>
        <Input name="email" type="email" autoComplete="email" defaultValue={v.email} />
      </FormField>

      <FormField
        id="cpf"
        label="CPF:"
        error={cpfError}
        required
        hint={cpfOk ? <span className="text-success">CPF válido.</span> : undefined}
      >
        <Input
          name="cpf"
          inputMode="numeric"
          autoComplete="off"
          placeholder="000.000.000-00"
          maxLength={14}
          value={cpf}
          onChange={(e) => setCpf(formatCpfInput(e.target.value))}
          onBlur={() => setCpfBlurred(true)}
        />
      </FormField>

      {userType === "lawyer" && (
        <fieldset className="flex flex-col gap-4 rounded-3 border border-border-1 bg-surface-container-2 p-4">
          <legend className="label-mono">Inscrição na OAB:</legend>
          <div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
            <FormField id="oabNumber" label="Número:" error={errors.oabNumber} required>
              <Input
                name="oabNumber"
                inputMode="numeric"
                pattern="[0-9]*"
                autoComplete="off"
                maxLength={6}
                defaultValue={v.oabNumber}
              />
            </FormField>
            <FormField id="oabUf" label="UF:" error={errors.oabUf} required>
              <Select name="oabUf" value={oabUf} onChange={(e) => setOabUf(e.target.value)}>
                <option value="" disabled>
                  UF
                </option>
                {OAB_UFS.map((uf) => (
                  <option key={uf} value={uf}>
                    {uf}
                  </option>
                ))}
              </Select>
            </FormField>
          </div>
          <FormField id="oabKind" label="Tipo de inscrição:" error={errors.oabKind} required>
            <Select name="oabKind" value={oabKind} onChange={(e) => setOabKind(e.target.value)}>
              {OAB_KINDS.map((kind) => (
                <option key={kind.value} value={kind.value}>
                  {kind.label}
                </option>
              ))}
            </Select>
          </FormField>
          <p className="text-body-sm">
            Por enquanto conferimos só o formato; a inscrição fica registrada como informada por você.
          </p>
        </fieldset>
      )}

      <FormField
        id="password"
        label="Senha:"
        error={errors.password}
        required
        hint={<PasswordStrength value={password} />}
      >
        <PasswordInput
          name="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </FormField>

      <FormField id="confirmPassword" label="Confirmar senha:" error={errors.confirmPassword} required>
        <PasswordInput name="confirmPassword" autoComplete="new-password" />
      </FormField>

      <FormField id="terms" error={errors.terms}>
        <Checkbox name="terms" label="Li e aceito os termos de uso e a política de privacidade." />
      </FormField>

      <Button type="submit" pending={pending} pendingLabel="Criando conta" fullWidth>
        Criar conta
      </Button>
    </form>
  );
}
