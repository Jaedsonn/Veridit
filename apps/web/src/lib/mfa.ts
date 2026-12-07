import "server-only";

import { cookies } from "next/headers";
import QRCode from "qrcode";

import { decodeChallenge, encodeChallenge, MFA_COOKIE, MFA_MAX_AGE_S, type MfaChallenge } from "./mfa-challenge";

/** Só em Server Actions e Route Handlers (o Next não grava cookie no render). */
export async function setMfaChallenge(challenge: MfaChallenge): Promise<void> {
  (await cookies()).set(MFA_COOKIE, encodeChallenge(challenge), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: MFA_MAX_AGE_S,
  });
}

export async function getMfaChallenge(): Promise<MfaChallenge | null> {
  return decodeChallenge((await cookies()).get(MFA_COOKIE)?.value);
}

export async function clearMfaChallenge(): Promise<void> {
  (await cookies()).delete(MFA_COOKIE);
}

/** QR Code gerado no servidor como SVG, servido como data URI (o navegador não executa nada). */
export async function qrCodeDataUri(otpauthUri: string): Promise<string> {
  const svg = await QRCode.toString(otpauthUri, { type: "svg", errorCorrectionLevel: "M", margin: 1 });
  return `data:image/svg+xml;base64,${Buffer.from(svg).toString("base64")}`;
}
