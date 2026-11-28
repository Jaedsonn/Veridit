import { describe, expect, it } from "vitest";

import { initialFormState, type FormState } from "./form-state";
import { verifyEmailView } from "./verify-email-view";

const A = "conta-a@exemplo.com.br";
const B = "conta-b@exemplo.com.br";

/** Estado que `verifyEmailAction` devolve depois de confirmar a conta A. */
const verifiedA: FormState = { status: "success", values: { email: A }, meta: { verifiedEmail: A } };

describe("verifyEmailView", () => {
  it("mostra o formulário para quem ainda não confirmou", () => {
    expect(verifyEmailView(initialFormState, B)).toEqual({ kind: "form", email: B });
  });

  it("mostra a confirmação para a conta que acabou de ser verificada", () => {
    expect(verifyEmailView(verifiedA, A)).toEqual({ kind: "success", email: A });
  });

  it("não reaproveita o sucesso da conta A quando a URL já é da conta B", () => {
    // Com cacheComponents o Next guarda /verificar-email num <Activity> escondido:
    // o mesmo componente (e o mesmo useActionState) volta para ?email=B.
    expect(verifyEmailView(verifiedA, B)).toEqual({ kind: "form", email: B });
  });

  it("compara e-mails sem diferenciar maiúsculas nem espaços", () => {
    expect(verifyEmailView(verifiedA, ` ${A.toUpperCase()} `).kind).toBe("success");
  });

  it("sem ?email= na URL, usa o e-mail digitado no formulário", () => {
    expect(verifyEmailView(verifiedA, "")).toEqual({ kind: "success", email: A });
    const failed: FormState = { status: "error", values: { email: B } };
    expect(verifyEmailView(failed, "")).toEqual({ kind: "form", email: B });
  });

  it("um erro antigo de A não troca o e-mail que a URL pede (B)", () => {
    const failedA: FormState = { status: "error", message: "Código incorreto.", values: { email: A } };
    expect(verifyEmailView(failedA, B)).toEqual({ kind: "form", email: B });
  });
});
