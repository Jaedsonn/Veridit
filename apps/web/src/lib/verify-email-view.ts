import type { FormState } from "./form-state";

export type VerifyEmailView = { kind: "success"; email: string } | { kind: "form"; email: string };

const normalize = (email: string) => email.trim().toLowerCase();

/**
 * Decide o que /verificar-email mostra a partir do estado da action e do ?email= da URL.
 *
 * Com `cacheComponents`, o Next guarda as últimas rotas visitadas num `<Activity>`
 * escondido e as reaproveita na volta: o `useActionState` de uma verificação anterior
 * (conta A) continua vivo quando a pessoa cadastra a conta B e cai em ?email=B.
 * Por isso a URL manda: o estado só vale se for do mesmo e-mail que ela pede.
 */
export function verifyEmailView(state: FormState, emailFromUrl: string): VerifyEmailView {
  const fromUrl = emailFromUrl.trim();
  const stateEmail = state.values?.email ?? "";
  const stateMatchesUrl = !fromUrl || normalize(stateEmail) === normalize(fromUrl);

  const email = fromUrl || stateEmail;
  if (!stateMatchesUrl) return { kind: "form", email };

  const verified = state.meta?.verifiedEmail;
  if (state.status === "success" && typeof verified === "string" && normalize(verified) === normalize(email)) {
    return { kind: "success", email: verified };
  }
  return { kind: "form", email };
}
