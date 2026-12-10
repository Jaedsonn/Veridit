"use client";

import { useActionState, useId, useRef, useState, type DragEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { cn } from "@/components/ui/cn";
import { FormField } from "@/components/ui/form-field";
import { FileCheckIcon, HashIcon, LockIcon } from "@/components/ui/icons";
import { RadioGroup } from "@/components/ui/radio-group";
import { ResultState } from "@/components/ui/result-state";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { MAX_VERIFY_FILE_BYTES, normalizeSha256, sha256Hex } from "@/lib/sha256";

import { verifyAction, type VerifyState } from "./actions";

type Mode = "file" | "hash";

const MODE_OPTIONS = [
  { value: "file", label: "Arquivo da prova", description: "O hash é calculado aqui, no seu navegador." },
  { value: "hash", label: "Hash SHA-256", description: "Cole o hash que aparece no laudo ou no e-mail." },
];

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "long",
  timeStyle: "short",
  timeZone: "America/Sao_Paulo",
});

const KINDS = {
  screenshot: "captura de tela",
  video: "gravação de navegação",
  html: "código HTML da página",
  // O hash da prova inteira: o SHA-256 do manifest.json do pacote
  manifest: "manifest da prova",
} as const;

function formatBytes(n: number): string {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
}

function Result({ state, onReset }: { state: Extract<VerifyState, { status: "done" }>; onReset: () => void }) {
  const again = (
    <Button variant="secondary" onClick={onReset}>
      Verificar outra prova
    </Button>
  );
  if (state.result.found) {
    return (
      <ResultState tone="success" title="Prova autêntica" actions={again}>
        <p role="status">
          Registrada no Veriditi em {dateTime.format(new Date(state.result.registered_at))} (horário de
          Brasília), como {KINDS[state.result.kind]}. O arquivo é idêntico ao registrado.
        </p>
        <p className="mt-3 font-mono text-xs break-all text-on-surface-3">SHA-256: {state.sha256}</p>
      </ResultState>
    );
  }
  return (
    <ResultState tone="warning" title="Nenhum registro encontrado" actions={again}>
      <p role="status">
        Não há prova registrada no Veriditi com este hash. Se você esperava encontrá-la, o arquivo pode ter sido
        alterado depois do registro: qualquer mudança, até de um único byte, gera outro hash.
      </p>
      <p className="mt-3 font-mono text-xs break-all text-on-surface-3">SHA-256: {state.sha256}</p>
    </ResultState>
  );
}

/** Verificação pública (RF17, #32): só o hash sai do navegador, nunca o arquivo. */
export function VerifyForm() {
  const [formKey, setFormKey] = useState(0);
  return <VerifyFormInner key={formKey} onReset={() => setFormKey((k) => k + 1)} />;
}

function VerifyFormInner({ onReset }: { onReset: () => void }) {
  const [state, formAction, pending] = useActionState(verifyAction, { status: "idle" } as VerifyState);
  const [mode, setMode] = useState<Mode>("file");
  const [file, setFile] = useState<{ name: string; size: number; sha256: string } | null>(null);
  const [hashing, setHashing] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [pasted, setPasted] = useState("");
  const [pastedTouched, setPastedTouched] = useState(false);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const dropId = useId();

  if (state.status === "done") return <Result state={state} onReset={onReset} />;

  async function pick(selected: File | undefined) {
    setFile(null);
    setFileError(null);
    if (!selected) return;
    if (selected.size > MAX_VERIFY_FILE_BYTES) {
      setFileError(`O arquivo tem ${formatBytes(selected.size)}; o limite é de 200 MB.`);
      return;
    }
    setHashing(true);
    try {
      const sha256 = await sha256Hex(await selected.arrayBuffer());
      setFile({ name: selected.name, size: selected.size, sha256 });
    } catch {
      setFileError("Não foi possível ler o arquivo. Tente de novo ou cole o hash.");
    } finally {
      setHashing(false);
    }
  }

  function onDrop(e: DragEvent<HTMLLabelElement>) {
    e.preventDefault();
    setDragging(false);
    void pick(e.dataTransfer.files[0]);
  }

  const pastedHash = normalizeSha256(pasted);
  const pastedError =
    pastedTouched && pasted.trim() && !pastedHash
      ? "Um hash SHA-256 tem 64 caracteres, de 0 a 9 e de a a f."
      : undefined;
  const sha256 = mode === "file" ? file?.sha256 : pastedHash;

  return (
    <form action={formAction} className="flex flex-col gap-5">
      {(state.status === "error" || state.status === "invalid") && <Alert tone="error">{state.message}</Alert>}

      <FormField id="mode" label={<span className="sr-only">Como verificar</span>} group>
        <RadioGroup
          name="mode"
          options={MODE_OPTIONS}
          value={mode}
          onValueChange={(v) => setMode(v as Mode)}
          columns={2}
        />
      </FormField>

      {mode === "file" ? (
        <div className="flex flex-col gap-2">
          <label
            htmlFor={dropId}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={cn(
              "flex min-h-36 cursor-pointer flex-col items-center justify-center gap-2 rounded-3 border-2 border-dashed px-4 py-6 text-center transition-colors",
              "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-focus",
              dragging ? "border-brand bg-brand-soft" : "border-border-2 bg-surface-container-2 hover:border-border-3",
            )}
          >
            <FileCheckIcon className="size-8 text-on-surface-3" />
            <span className="font-bold text-on-surface-1">Arraste o arquivo aqui ou clique para escolher</span>
            <span className="text-body-sm">Imagem, vídeo ou manifesto da prova, até 200 MB</span>
            <input
              ref={inputRef}
              id={dropId}
              type="file"
              className="sr-only"
              aria-describedby={`${dropId}-privacy`}
              onChange={(e) => void pick(e.target.files?.[0])}
            />
          </label>
          <p id={`${dropId}-privacy`} className="flex items-start gap-2 text-body-sm">
            <LockIcon className="mt-0.5 size-4 text-on-surface-3" />
            Só o hash é enviado. Para conferir um ZIP, extraia e verifique os arquivos do pacote.
          </p>
          <div aria-live="polite">
            {hashing && <Spinner label="Calculando o hash do arquivo" />}
            {fileError && <p className="text-sm font-medium text-error">{fileError}</p>}
            {file && (
              <div className="flex flex-col gap-1 rounded-3 border border-border-1 bg-surface-container-1 p-3 text-sm">
                <span className="font-bold break-all text-on-surface-1">
                  {file.name} · {formatBytes(file.size)}
                </span>
                <span className="flex items-start gap-1.5 font-mono text-xs break-all text-on-surface-2">
                  <HashIcon className="mt-px size-3.5 shrink-0" />
                  {file.sha256}
                </span>
              </div>
            )}
          </div>
        </div>
      ) : (
        <FormField id="sha256-input" label="Hash SHA-256:" error={pastedError} required>
          <Textarea
            mono
            rows={3}
            value={pasted}
            onChange={(e) => setPasted(e.target.value)}
            onBlur={() => setPastedTouched(true)}
            placeholder="ex.: 3f1c9a5e0b7d…"
            spellCheck={false}
            autoComplete="off"
            className="resize-none break-all"
          />
        </FormField>
      )}

      <input type="hidden" name="sha256" value={sha256 ?? ""} />
      <Button type="submit" pending={pending} pendingLabel="Verificando" disabled={!sha256 || hashing} fullWidth>
        Verificar prova
      </Button>
    </form>
  );
}
