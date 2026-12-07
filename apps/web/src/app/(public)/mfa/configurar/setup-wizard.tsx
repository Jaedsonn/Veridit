"use client";

import Link from "next/link";
import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { AuthHeader } from "@/components/layout/auth-card";
import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { CheckIcon, CopyIcon, ShieldCheckIcon } from "@/components/ui/icons";
import { OtpInput } from "@/components/ui/otp-input";
import { ResultState } from "@/components/ui/result-state";
import { Stepper } from "@/components/ui/stepper";
import { initialFormState } from "@/lib/form-state";
import { recoveryCodesText } from "@/lib/mfa-challenge";
import { mfaConfirmSchema } from "@/lib/validation/auth";

import { confirmSetupAction, startSetupAction } from "./actions";

const STEPS = [
  { id: "app", label: "App" },
  { id: "qr", label: "QR Code" },
  { id: "codigo", label: "Código" },
  { id: "recuperacao", label: "Recuperação" },
];

export function SetupWizard({ alreadyEnabled }: { alreadyEnabled: boolean }) {
  const [step, setStep] = useState(1);
  const [setupState, startSetup, starting] = useActionState(startSetupAction, initialFormState);
  const [confirmState, confirm, confirming] = useActionState(confirmSetupAction, initialFormState);

  const recoveryCodes = confirmState.meta?.recoveryCodes as string[] | undefined;
  const next = (confirmState.meta?.next as string | undefined) ?? "/painel";
  const qr = setupState.meta?.qr as string | undefined;
  const secret = setupState.meta?.secret as string | undefined;

  // O QR chegou: avança uma vez para a etapa 2
  const [handledSetup, setHandledSetup] = useState(setupState);
  if (setupState !== handledSetup) {
    setHandledSetup(setupState);
    if (setupState.status === "success") setStep(2);
  }

  if (recoveryCodes) return <RecoveryCodes codes={recoveryCodes} next={next} />;
  if (alreadyEnabled) {
    return (
      <ResultState
        tone="success"
        titleAs="h1"
        title="Verificação em duas etapas ativa"
        actions={
          <Link href="/painel" className={buttonClasses("primary", true)}>
            Ir para o painel
          </Link>
        }
      >
        <p>Sua conta já pede o código do app autenticador ao entrar.</p>
      </ResultState>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <AuthHeader
        icon={<ShieldCheckIcon />}
        title="Proteja sua conta"
        description="Provas têm valor jurídico: além da senha, o Veriditi pede um código do seu celular ao entrar."
      />
      <Stepper steps={STEPS} current={step} label="Etapas da configuração" />

      {step === 1 && (
        <form action={startSetup} className="flex flex-col gap-5">
          <div className="flex flex-col gap-2 text-sm">
            <p className="font-bold text-on-surface-1">1. Instale um app autenticador no celular</p>
            <p className="text-body-sm">
              Google Authenticator, Microsoft Authenticator, Authy ou qualquer app compatível com TOTP.
            </p>
          </div>
          {setupState.status === "error" && setupState.message && <Alert tone="error">{setupState.message}</Alert>}
          <Button type="submit" pending={starting} pendingLabel="Gerando QR Code" fullWidth>
            Já tenho o app
          </Button>
        </form>
      )}

      {step === 2 && qr && secret && (
        <div className="flex flex-col gap-5">
          <p className="text-sm font-bold text-on-surface-1">2. Leia o QR Code com o app</p>
          {/* eslint-disable-next-line @next/next/no-img-element -- SVG gerado no servidor, data URI */}
          <img
            src={qr}
            alt="QR Code para cadastrar o Veriditi no app autenticador"
            width={208}
            height={208}
            className="mx-auto size-52 rounded-3 border border-border-1 bg-white p-2 shadow-1"
          />
          <ManualKey secret={secret} />
          <Button onClick={() => setStep(3)} fullWidth>
            Continuar
          </Button>
        </div>
      )}

      {step === 3 && <ConfirmCode action={confirm} pending={confirming} state={confirmState} onBack={() => setStep(2)} />}
    </div>
  );
}

function ManualKey({ secret }: { secret: string }) {
  const [copied, setCopied] = useState(false);
  const grouped = secret.match(/.{1,4}/g)?.join(" ") ?? secret;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="flex flex-col gap-2 rounded-3 bg-surface-container-2 p-4">
      <p className="label-mono">Não consegue ler? Digite a chave no app:</p>
      <p className="break-all font-mono text-sm font-bold text-on-surface-1">{grouped}</p>
      <Button variant="secondary" onClick={copy} className="self-start">
        {copied ? <CheckIcon className="size-4 text-success" /> : <CopyIcon className="size-4" />}
        {copied ? "Copiada!" : "Copiar chave"}
      </Button>
      <span className="sr-only" aria-live="polite">
        {copied ? "Chave copiada." : ""}
      </span>
    </div>
  );
}

function ConfirmCode({
  action,
  pending,
  state,
  onBack,
}: {
  action: (form: FormData) => void;
  pending: boolean;
  state: typeof initialFormState;
  onBack: () => void;
}) {
  const { errors, onSubmit } = useClientValidation(mfaConfirmSchema, state.fieldErrors);
  return (
    <form action={action} onSubmit={onSubmit} noValidate className="flex flex-col gap-5">
      <p className="text-sm font-bold text-on-surface-1">3. Digite o código de 6 dígitos que o app mostra</p>
      {state.status === "error" && state.message && <Alert tone="error">{state.message}</Alert>}
      <div className="flex flex-col gap-1.5">
        <OtpInput
          name="code"
          align="center"
          label="Código do app autenticador"
          invalid={Boolean(errors.code) || state.status === "error"}
          describedBy={errors.code ? "code-error" : undefined}
        />
        {errors.code && (
          <p id="code-error" role="alert" className="text-center text-sm font-medium text-error">
            {errors.code}
          </p>
        )}
      </div>
      <Button type="submit" pending={pending} pendingLabel="Ativando" fullWidth>
        Ativar verificação em duas etapas
      </Button>
      <Button variant="ghost" onClick={onBack}>
        Voltar ao QR Code
      </Button>
    </form>
  );
}

function RecoveryCodes({ codes, next }: { codes: string[]; next: string }) {
  const [saved, setSaved] = useState(false);

  const download = () => {
    const blob = new Blob([recoveryCodesText(codes, new Date())], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "veriditi-codigos-de-recuperacao.txt";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex flex-col gap-6">
      <AuthHeader
        icon={<ShieldCheckIcon />}
        title="Guarde seus códigos de recuperação"
        description="Se perder o celular, cada código abre a conta uma única vez. Eles não serão mostrados de novo."
      />
      <Stepper steps={STEPS} current={4} label="Etapas da configuração" />
      <ol
        aria-label="Códigos de recuperação"
        className="grid grid-cols-2 gap-2 rounded-3 bg-surface-container-2 p-4 font-mono text-sm font-bold text-on-surface-1"
      >
        {codes.map((c) => (
          <li key={c} className="text-center tracking-wider">
            {c}
          </li>
        ))}
      </ol>
      <Button variant="secondary" onClick={download} fullWidth>
        Baixar .txt
      </Button>
      <Checkbox
        id="guardei"
        checked={saved}
        onChange={(e) => setSaved(e.target.checked)}
        label="Guardei meus códigos de recuperação em um lugar seguro"
      />
      {saved ? (
        <Link href={next} className={buttonClasses("primary", true)}>
          Continuar
        </Link>
      ) : (
        <Button disabled fullWidth>
          Continuar
        </Button>
      )}
    </div>
  );
}
