"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";

import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { UUID, type CapturePrices, type CaptureType } from "@/lib/evidence";
import { captureSite, MAX_INTERACTIVE_MEDIA_BYTES, MAX_INTERACTIVE_SECONDS } from "@/lib/interactive-capture";

const MAX_RECORDING_MS = MAX_INTERACTIVE_SECONDS * 1000;
const WEBM_FORMATS = ["video/webm;codecs=vp8", "video/webm;codecs=vp9", "video/webm"];
type PipWindow = Window & {
  documentPictureInPicture?: { requestWindow(options: { width: number; height: number }): Promise<Window> };
};
type PageDetails = { url: string; title: string };
type MediaItem = PageDetails & {
  id: string;
  type: CaptureType;
  started_at: string;
  finished_at: string;
  blob: Blob;
  preview: string;
  evidenceId?: string;
  error?: string;
};
type Props = { actorId: string; tenantId: string; tenantName: string; balance: number | null; prices: CapturePrices };

function screenshot(video: HTMLVideoElement): Promise<Blob | null> {
  if (!video.videoWidth || !video.videoHeight) return Promise.resolve(null);
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d")?.drawImage(video, 0, 0);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}

function mediaLabel(type: CaptureType) {
  return type === "screenshot" ? "Print" : "Gravação";
}

export function InteractiveCapture({ actorId, tenantId, tenantName, balance, prices }: Props) {
  const router = useRouter();
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [details, setDetails] = useState<PageDetails | null>(null);
  const [sharing, setSharing] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [ready, setReady] = useState(false);
  const [recording, setRecording] = useState(false);
  const [canRecord, setCanRecord] = useState(true);
  const [error, setError] = useState("");
  const [pending, setPending] = useState<MediaItem[]>([]);
  const [saving, setSaving] = useState<string | null>(null);
  const [pip, setPip] = useState<Window | null>(null);
  const [canFloat, setCanFloat] = useState(false);
  const [openingPip, setOpeningPip] = useState(false);
  const [localBalance, setLocalBalance] = useState(balance);
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream>(null);
  const recorder = useRef<MediaRecorder>(null);
  const timer = useRef<number>(null);
  const floatingWindow = useRef<Window>(null);
  const previews = useRef(new Set<string>());
  const generation = useRef(0);

  useEffect(() => {
    const urls = previews.current;
    return () => {
      generation.current += 1;
      if (timer.current !== null) window.clearTimeout(timer.current);
      if (recorder.current?.state === "recording") recorder.current.stop();
      stream.current?.getTracks().forEach((track) => track.stop());
      stream.current = null;
      floatingWindow.current?.close();
      for (const item of urls) URL.revokeObjectURL(item);
      urls.clear();
    };
  }, []);

  const hasUnsavedMedia = pending.some((item) => !item.evidenceId);
  useEffect(() => {
    if (!hasUnsavedMedia && !recording) return;
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [hasUnsavedMedia, recording]);

  function endSharing() {
    if (recorder.current?.state === "recording") recorder.current.stop();
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
    setSharing(false);
    setReady(false);
    floatingWindow.current?.close();
  }

  async function share(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (selecting || stream.current) return;
    const site = captureSite(url);
    if (!title.trim() || !site) {
      setError("Informe um título e um endereço que comece com http:// ou https://.");
      return;
    }
    if (!navigator.mediaDevices?.getDisplayMedia) {
      setError("O compartilhamento de aba exige um navegador compatível e uma conexão HTTPS.");
      return;
    }

    setError("");
    setSelecting(true);
    const session = generation.current;
    try {
      const selected = await navigator.mediaDevices.getDisplayMedia({
        video: { displaySurface: "browser" },
        audio: false,
        selfBrowserSurface: "exclude",
        surfaceSwitching: "exclude",
      } as DisplayMediaStreamOptions);
      if (session !== generation.current) {
        selected.getTracks().forEach((track) => track.stop());
        return;
      }
      const track = selected.getVideoTracks()[0];
      if (track?.getSettings().displaySurface !== "browser") {
        selected.getTracks().forEach((item) => item.stop());
        setError("No seletor do navegador, escolha a aba do site que deseja registrar.");
        return;
      }
      if (!video.current) {
        selected.getTracks().forEach((item) => item.stop());
        return;
      }
      stream.current = selected;
      track.addEventListener("ended", endSharing, { once: true });
      setDetails({ title: title.trim(), url: site });
      setCanRecord(typeof MediaRecorder !== "undefined" && WEBM_FORMATS.some((format) => MediaRecorder.isTypeSupported(format)));
      setCanFloat(Boolean((window as PipWindow).documentPictureInPicture));
      setSharing(true);
      video.current.srcObject = selected;
      await video.current.play();
    } catch (cause) {
      if (session !== generation.current) return;
      endSharing();
      setError(cause instanceof DOMException && cause.name === "NotAllowedError"
        ? "O compartilhamento foi cancelado. Escolha a aba para continuar."
        : "Não foi possível compartilhar a aba. Tente novamente em uma janela do Chrome ou Edge.");
    } finally {
      if (session === generation.current) setSelecting(false);
    }
  }

  function addMedia(page: PageDetails, type: CaptureType, started: number, finished: number, blob: Blob) {
    if (!blob.size || blob.size > MAX_INTERACTIVE_MEDIA_BYTES) {
      setError("O arquivo ficou vazio ou passou do limite de 16 MiB. Faça uma nova captura.");
      return;
    }
    const preview = URL.createObjectURL(blob);
    previews.current.add(preview);
    setPending((items) => [...items, {
      ...page, type, id: crypto.randomUUID(), blob, preview,
      started_at: new Date(started).toISOString(), finished_at: new Date(finished).toISOString(),
    }]);
  }

  async function takePrint() {
    if (!details || !video.current || !stream.current || !ready) return;
    setError("");
    const timestamp = Date.now();
    const session = generation.current;
    try {
      const blob = await screenshot(video.current);
      if (session !== generation.current) return;
      if (blob) addMedia(details, "screenshot", timestamp, timestamp, blob);
      else setError("A aba ainda não enviou uma imagem. Tente novamente.");
    } catch {
      if (session === generation.current) setError("Não foi possível capturar a imagem da aba.");
    }
  }

  function toggleRecording() {
    if (recorder.current) {
      if (recorder.current.state === "recording") recorder.current.stop();
      return;
    }
    if (!details || !stream.current || !ready || !canRecord) return;
    setError("");
    const mimeType = WEBM_FORMATS.find((format) => MediaRecorder.isTypeSupported(format));
    if (!mimeType) return;

    const session = generation.current;
    const started = Date.now();
    const startedTick = performance.now();
    const chunks: Blob[] = [];
    let size = 0;
    let failed = false;
    try {
      const media = new MediaRecorder(stream.current, { mimeType, videoBitsPerSecond: 1_500_000 });
      media.ondataavailable = ({ data }) => {
        if (!data.size || failed) return;
        size += data.size;
        if (size > MAX_INTERACTIVE_MEDIA_BYTES) {
          failed = true;
          if (media.state === "recording") media.stop();
          if (session === generation.current) setError("A gravação ultrapassou 16 MiB. Grave um trecho menor.");
        } else {
          chunks.push(data);
        }
      };
      media.onerror = () => {
        failed = true;
        if (session === generation.current) setError("O navegador interrompeu a gravação.");
      };
      media.onstop = () => {
        if (timer.current !== null) window.clearTimeout(timer.current);
        timer.current = null;
        recorder.current = null;
        if (session !== generation.current) return;
        const duration = Math.min(MAX_RECORDING_MS, Math.max(1, Math.round(performance.now() - startedTick)));
        setRecording(false);
        if (!failed) addMedia(details, "video", started, started + duration, new Blob(chunks, { type: "video/webm" }));
      };
      media.start(500);
      recorder.current = media;
      setRecording(true);
      timer.current = window.setTimeout(() => {
        if (media.state === "recording") media.stop();
      }, MAX_RECORDING_MS);
    } catch {
      setError("Não foi possível iniciar a gravação desta aba.");
    }
  }

  async function floatControls() {
    const api = (window as PipWindow).documentPictureInPicture;
    if (!api || openingPip || floatingWindow.current) return;
    setOpeningPip(true);
    const session = generation.current;
    try {
      const panel = await api.requestWindow({ width: 400, height: 230 });
      if (session !== generation.current || !stream.current) {
        panel.close();
        return;
      }
      panel.document.title = "Veridit · Captura interativa";
      for (const style of document.querySelectorAll("link[rel=stylesheet], style")) {
        panel.document.head.appendChild(style.cloneNode(true));
      }
      panel.document.documentElement.lang = document.documentElement.lang;
      panel.document.body.className = document.body.className;
      panel.addEventListener("pagehide", () => {
        floatingWindow.current = null;
        if (session === generation.current) setPip(null);
      }, { once: true });
      floatingWindow.current = panel;
      setPip(panel);
    } catch {
      if (session === generation.current) setError("Não foi possível abrir os controles flutuantes. Use os botões nesta aba.");
    } finally {
      if (session === generation.current) setOpeningPip(false);
    }
  }

  function discard(item: MediaItem) {
    URL.revokeObjectURL(item.preview);
    previews.current.delete(item.preview);
    setPending((items) => items.filter(({ id }) => id !== item.id));
  }

  async function save(item: MediaItem) {
    if (saving || item.evidenceId) return;
    setSaving(item.id);
    setPending((items) => items.map((current) => current.id === item.id ? { ...current, error: undefined } : current));
    try {
      const body = new FormData();
      body.set("metadata", JSON.stringify({
        tenant_id: tenantId, actor_id: actorId, type: item.type, title: item.title, url: item.url,
        started_at: item.started_at, finished_at: item.finished_at,
      }));
      body.set("media", item.blob, item.type === "video" ? "gravacao.webm" : "print.png");
      const response = await fetch("/api/captura-interativa", {
        method: "POST", body, headers: { "Idempotency-Key": item.id },
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || typeof data?.evidence_id !== "string" || !UUID.test(data.evidence_id)) {
        throw new Error(response.status === 401
          ? "Sua sessão expirou. Entre novamente em outra aba e tente salvar por aqui."
          : data?.detail?.message ?? "Não foi possível confirmar o envio. Tente salvar novamente.");
      }
      setPending((items) => items.map((current) => current.id === item.id
        ? { ...current, evidenceId: data.evidence_id }
        : current));
      setLocalBalance((previous) => previous === null ? null : Math.max(0, previous - prices[item.type]));
      router.refresh();
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Não foi possível confirmar o envio.";
      setPending((items) => items.map((current) => current.id === item.id ? { ...current, error: message } : current));
    } finally {
      setSaving(null);
    }
  }

  const site = captureSite(url);
  const controls = (
    <div className="flex flex-wrap gap-3">
      <Button variant="secondary" disabled={!ready} onClick={() => void takePrint()}>Tirar print</Button>
      <Button disabled={!ready || !canRecord} onClick={toggleRecording}>{recording ? "Parar gravação" : "Gravar vídeo"}</Button>
      <Button variant="ghost" onClick={endSharing}>Encerrar compartilhamento</Button>
    </div>
  );
  const status = recording ? "Gravando · até 60 segundos" : sharing ? "Aba compartilhada" : "Compartilhamento encerrado";

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <Card className="flex flex-col gap-5">
        <div>
          <h2 className="font-bold">Aba do site</h2>
          <p className="mt-1 text-sm text-on-surface-2">
            Abra o site em outra aba. Depois, escolha essa aba no seletor do navegador e navegue normalmente.
          </p>
        </div>
        <form onSubmit={share} className="flex flex-col gap-4">
          <label className="grid gap-1 text-sm font-semibold">
            Título do registro
            <Input value={title} onChange={(event) => setTitle(event.target.value)} required maxLength={120} disabled={sharing || selecting} />
          </label>
          <label className="grid gap-1 text-sm font-semibold">
            URL inicial declarada
            <Input value={url} onChange={(event) => setUrl(event.target.value)} type="url" required maxLength={2048}
              placeholder="https://exemplo.com" disabled={sharing || selecting} />
          </label>
          <div className="flex flex-wrap gap-3">
            {site && <a href={site} target="_blank" rel="noopener noreferrer" className={buttonClasses("secondary")}>Abrir site em nova aba</a>}
            {!sharing && <Button type="submit" pending={selecting} pendingLabel="Aguardando a seleção da aba">Compartilhar aba</Button>}
          </div>
        </form>
        {sharing && (
          <>
            <p className="text-sm font-semibold" role="status">{status}</p>
            {controls}
            {canFloat && !pip && (
              <Button variant="secondary" pending={openingPip} onClick={() => void floatControls()}>Abrir controles flutuantes</Button>
            )}
            {!canRecord && <Alert tone="warning">Este navegador permite tirar prints. Para gravar em WebM, use um navegador compatível.</Alert>}
          </>
        )}
        {error && <Alert tone="error">{error}</Alert>}
        <video ref={video} muted playsInline onPlaying={() => setReady(true)} hidden={!sharing}
          aria-label="Prévia da aba compartilhada" className="w-full rounded-2 border border-border-1" />
      </Card>
      <Card className="flex flex-col gap-4">
        <div>
          <h2 className="font-bold">Mídias da sessão</h2>
          <p className="mt-1 text-sm text-on-surface-2">
            {tenantName}{localBalance === null ? "" : ` · ${localBalance} crédito(s) disponível(is)`}
          </p>
        </div>
        {pending.length === 0 && <p className="text-sm">Tire um print ou grave um vídeo para revisar e salvar em Minhas provas.</p>}
        {pending.map((item) => (
          <article key={item.id} className="grid gap-3 rounded-2 border border-border-1 p-3">
            <p className="break-words text-sm font-semibold">{mediaLabel(item.type)} · {item.title}</p>
            {item.type === "video" ? (
              <video controls preload="metadata" src={item.preview} className="max-h-64 w-full" aria-label="Prévia da gravação" />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element -- o arquivo local é um Blob
              <img alt="Prévia do print" src={item.preview} className="max-h-64 w-full object-contain" />
            )}
            {item.error && <Alert tone="error">{item.error}</Alert>}
            {item.evidenceId ? (
              <Link href={`/provas/${item.evidenceId}`} target="_blank" rel="noopener" className={buttonClasses("secondary")}>Ver prova salva</Link>
            ) : (
              <div className="flex flex-wrap gap-3">
                <Button pending={saving === item.id} disabled={saving !== null} onClick={() => void save(item)}>
                  Salvar em Minhas provas · {prices[item.type]} crédito(s)
                </Button>
                <Button variant="ghost" disabled={saving === item.id} onClick={() => discard(item)}>Descartar</Button>
              </div>
            )}
          </article>
        ))}
      </Card>
      {pip && createPortal(
        <div className="flex flex-col gap-3 bg-canvas p-4 text-on-surface-1">
          <p className="text-sm font-bold" role="status">{status}</p>
          {controls}
          {error && <Alert tone="error">{error}</Alert>}
        </div>,
        pip.document.body,
      )}
    </div>
  );
}
