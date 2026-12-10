// Gateway MOCK para desenvolver a web sem o backend (#12: "pode começar com o gateway mockado").
// Implementa em memória os contratos da Sprint 1 (#7, #8, #9, #10, #11), a recuperação de senha (#19)
// o cadastro com tipo, CPF e OAB (#60) e o MFA (#18). O CPF nunca vai para o console.
// MOCK_MFA_ENFORCED=0 desliga o setup obrigatório no 1º login (padrão: ligado).
// NÃO usar em produção. Uso: npm run mock:gateway -w @veriditi/web  (porta 8080)
// Os códigos de verificação e os links de redefinição aparecem no console (no lugar do Mailpit).

import { createServer } from "node:http";
import { createHmac, randomBytes, randomInt, randomUUID } from "node:crypto";

const PORT = Number(process.env.MOCK_GATEWAY_PORT ?? 8080);
const ACCESS_TTL_S = Number(process.env.MOCK_ACCESS_TTL_S ?? 900);

const users = new Map(); // email -> user
const codes = new Map(); // email -> { code, expiresAt, attempts }
const access = new Map(); // token -> { userId, exp }
const refresh = new Map(); // token -> { userId, family, revoked, exp }
const loginHits = new Map(); // ip|email -> timestamps
const resetTokens = new Map(); // token -> { email, expiresAt, used }
const forgotHits = new Map(); // email -> timestamps
const WEB_URL = process.env.MOCK_WEB_URL ?? "http://localhost:3000";
// Provas que a verificação pública do mock reconhece (hash -> registro)
const DEMO_EVIDENCES = new Map([
  [
    "7cce0efc80039bb2998af53e78242ce71b6197e02d17f66716721e02dd82c29d",
    { registered_at: "2026-11-20T15:00:00Z", kind: "screenshot" },
  ],
]);
let nextId = 1;
let nextRegistrationId = 1;

// Contexto de tenant (#111): uma organização de demonstração, pra testar o seletor sem
// precisar de telas de organização (ainda não existem no mock). Todo cadastro novo entra
// nela como member, então dá pra ver o "Comprar créditos" sumir ao trocar de contexto.
const DEMO_ORG = { id: 900001, legal_name: "Escritório Demo Ltda.", trade_name: "Escritório Demo" };
const orgMembers = new Map([[DEMO_ORG.id, new Map()]]); // orgId -> Map(userId -> role)

const organizationsOf = (userId) => {
  const out = [];
  for (const [orgId, members] of orgMembers) {
    const role = members.get(userId);
    if (role && orgId === DEMO_ORG.id) {
      out.push({ id: DEMO_ORG.id, legal_name: DEMO_ORG.legal_name, trade_name: DEMO_ORG.trade_name, role });
    }
  }
  return out;
};

const activeTenantOf = (userId, tenantId) => {
  if (tenantId === userId) return { id: userId, kind: "personal", role: "admin" };
  const role = orgMembers.get(tenantId)?.get(userId) ?? "admin";
  return { id: tenantId, kind: "organization", role };
};

// MFA (#18): desafios do mfa_token, TOTP (RFC 6238) e códigos de recuperação
const MFA_ENFORCED = process.env.MOCK_MFA_ENFORCED !== "0";
const challenges = new Map(); // mfa_token -> { userId, kind, failures, exp, used }
const mfaEmailCodes = new Map(); // userId -> { code, expiresAt }
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
const base32Secret = () => [...randomBytes(32)].map((b) => B32[b % 32]).join("");
const base32Decode = (s) => {
  let bits = "";
  for (const c of s) bits += B32.indexOf(c).toString(2).padStart(5, "0");
  return Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
};
const totpAt = (secret, step) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const h = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const o = h[19] & 0xf;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
};
const matchingStep = (secret, code) => {
  const now = Math.floor(Date.now() / 30_000);
  return [now, now - 1, now + 1].find((s) => totpAt(secret, s) === code) ?? null;
};
const recoveryCodes = () =>
  Array.from({ length: 10 }, () => {
    const raw = [...randomBytes(8)].map((b) => "ABCDEFGHJKMNPQRSTUVWXYZ23456789"[b % 31]).join("");
    return `${raw.slice(0, 4)}-${raw.slice(4)}`;
  });
const openChallenge = (userId, kind) => {
  const token = `mfa.${randomBytes(24).toString("base64url")}`;
  challenges.set(token, { userId, kind, failures: 0, exp: Date.now() + 300_000, used: false });
  return token;
};
const challengeFor = (res, token, kind) => {
  const c = challenges.get(token);
  if (c && c.used && c.failures >= 5) {
    fail(res, 401, "mfa_locked", "Muitas tentativas. Entre novamente.");
    return null;
  }
  if (!c || c.used || c.kind !== kind || c.exp < Date.now()) {
    fail(res, 401, "invalid_mfa_token", "A verificação expirou. Entre novamente.");
    return null;
  }
  return c;
};
const mfaFailure = (res, c) => {
  c.failures += 1;
  if (c.failures >= 5) {
    c.used = true;
    return fail(res, 401, "mfa_locked", "Muitas tentativas com código incorreto. Entre novamente.");
  }
  return fail(res, 400, "invalid_mfa_code", "Código incorreto.", { attempts_remaining: 5 - c.failures });
};
const userById = (id) => [...users.values()].find((u) => u.id === id);
const enableTotp = (user, step) => {
  const codes = recoveryCodes();
  user.mfa = { ...user.mfa, enabled: true, lastStep: step, recovery: new Set(codes) };
  console.log(`[mock] MFA ativado para ${user.email}`);
  return codes;
};
const startTotp = (res, user) => {
  if (user.mfa?.enabled) return fail(res, 409, "mfa_already_enabled", "A verificação em duas etapas já está ativa.");
  const secret = base32Secret();
  user.mfa = { secret, enabled: false, lastStep: null, recovery: new Set() };
  console.log(`\n[mock] segredo TOTP de ${user.email}: ${secret} (código atual: ${totpAt(secret, Math.floor(Date.now() / 30_000))})\n`);
  send(res, 200, {
    secret,
    otpauth_uri: `otpauth://totp/Veriditi:${encodeURIComponent(user.email)}?secret=${secret}&issuer=Veriditi`,
  });
};

const send = (res, status, body, headers = {}) => {
  res.writeHead(status, { "Content-Type": "application/json", ...headers });
  res.end(body === undefined ? "" : JSON.stringify(body));
};
const fail = (res, status, code, message, extra = {}, headers = {}) =>
  send(res, status, { detail: { code, message, ...extra } }, headers);
const invalid = (res, field, msg) =>
  send(res, 422, { detail: [{ loc: ["body", ...field.split(".")], msg, type: "value_error" }] });

const readBody = (req) =>
  new Promise((resolve) => {
    let data = "";
    req.on("data", (c) => (data += c));
    req.on("end", () => {
      try {
        resolve(data ? JSON.parse(data) : {});
      } catch {
        resolve(null);
      }
    });
  });

const publicUser = (u, tenantId = u.id) => ({
  id: u.id,
  name: u.name,
  email: u.email,
  status: u.status,
  email_verified_at: u.emailVerifiedAt,
  created_at: u.createdAt,
  user_type: u.userType,
  cpf_masked: `***.${u.cpf.slice(3, 6)}.${u.cpf.slice(6, 9)}-**`,
  oab: u.oabRegistrations.find((r) => r.kind === "principal" && r.status !== "rejected") ?? null,
  oab_registrations: u.oabRegistrations,
  mfa_enabled: Boolean(u.mfa?.enabled),
  active_tenant: activeTenantOf(u.id, tenantId),
  organizations: organizationsOf(u.id),
});

// Inscrição nova sempre pending (#64); a conferência é do operador, pela CLI do auth
const newRegistration = (number, uf, kind) => ({
  id: nextRegistrationId++,
  number,
  uf,
  kind,
  status: "pending",
  situation: "active",
  inscribed_at: null,
  verified_at: null,
});

// Versão curta do value object Cpf do auth; os vetores completos estão em cpf-vectors.json
const cpfDigits = (raw) => {
  if (typeof raw !== "string" || !/^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$/.test(raw.trim())) return null;
  const d = raw.trim().replace(/[.-]/g, "");
  if (/^(\d)\1{10}$/.test(d)) return null;
  const dv = (s) => ([...s].reduce((t, c, i) => t + Number(c) * (s.length + 1 - i), 0) * 10) % 11 % 10;
  const first = dv(d.slice(0, 9));
  return d.slice(9) === `${first}${dv(d.slice(0, 9) + first)}` ? d : null;
};

const OAB_UFS = "AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split(" ");
// Na entrada só principal (cadastro) e suplementar (perfil), como o auth (#64, D-U8a)
const OAB_KINDS = ["principal", "suplementar"];

const newCode = (email) => {
  const code = String(randomInt(0, 1_000_000)).padStart(6, "0");
  codes.set(email, { code, expiresAt: Date.now() + 15 * 60_000, attempts: 0, sentAt: Date.now() });
  console.log(`\n[mock] código de verificação para ${email}: ${code}\n`);
};

const issueTokens = (userId, family = randomUUID(), tenantId = userId) => {
  const at = randomBytes(24).toString("base64url");
  const rt = randomBytes(32).toString("base64url");
  access.set(at, { userId, tenantId, exp: Date.now() + ACCESS_TTL_S * 1000 });
  refresh.set(rt, { userId, family, revoked: false, exp: Date.now() + 7 * 86400_000 });
  return { access_token: at, refresh_token: rt, expires_in: ACCESS_TTL_S };
};

const accessEntryOf = (req) => {
  const token = (req.headers.authorization ?? "").replace(/^Bearer /, "");
  const entry = access.get(token);
  return entry && entry.exp >= Date.now() ? entry : null;
};

const authUser = (req) => {
  const entry = accessEntryOf(req);
  return entry ? (userById(entry.userId) ?? null) : null;
};

const passwordProblem = (p) => {
  if (typeof p !== "string" || p.length < 10) return "A senha deve ter pelo menos 10 caracteres.";
  if (!/\p{L}/u.test(p)) return "A senha deve conter pelo menos 1 letra.";
  if (!/\d/.test(p)) return "A senha deve conter pelo menos 1 número.";
  return null;
};

const routes = {
  "GET /health/ready": (_req, res) => send(res, 200, { status: "ok", services: { auth: "up" } }),

  "POST /api/auth/register": async (req, res, b) => {
    const email = String(b.email ?? "").trim().toLowerCase();
    const name = String(b.name ?? "").trim();
    if (!name) return invalid(res, "name", "Informe seu nome.");
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return invalid(res, "email", "E-mail inválido.");
    const pw = passwordProblem(b.password);
    if (pw) return invalid(res, "password", pw);
    if (!["common", "lawyer"].includes(b.user_type)) return invalid(res, "user_type", "Escolha o tipo de conta.");
    const cpf = cpfDigits(b.cpf);
    if (!cpf) return invalid(res, "cpf", "CPF inválido.");
    let oab = null;
    if (b.user_type === "common" && b.oab != null) return invalid(res, "oab", "Só advogados informam OAB.");
    if (b.user_type === "lawyer") {
      if (!b.oab || typeof b.oab !== "object") return invalid(res, "oab", "Informe a inscrição na OAB.");
      const number = String(b.oab.number ?? "").trim();
      const uf = String(b.oab.uf ?? "").trim().toUpperCase();
      const kind = String(b.oab.kind ?? "").trim().toLowerCase();
      if (!/^\d{1,6}$/.test(number) || Number(number) === 0)
        return invalid(res, "oab.number", "Informe o número da OAB com até 6 dígitos.");
      if (!OAB_UFS.includes(uf)) return invalid(res, "oab.uf", "Escolha a UF da seccional.");
      if (kind && kind !== "principal") return invalid(res, "oab.kind", "No cadastro, informe a inscrição principal.");
      oab = { number: String(Number(number)), uf, kind: "principal" };
    }
    const all = [...users.values()];
    if (users.has(email)) return fail(res, 409, "email_already_registered", "E-mail já cadastrado.", { field: "email" });
    if (all.some((u) => u.cpf === cpf))
      return fail(res, 409, "cpf_already_registered", "Este CPF já está cadastrado.", { field: "cpf" });
    // OAB de outra conta não dá 409: vira reivindicação pendente (D-U6)
    const user = {
      id: nextId++,
      name,
      email,
      password: b.password,
      status: "pending_verification",
      emailVerifiedAt: null,
      createdAt: new Date().toISOString(),
      userType: b.user_type,
      cpf,
      oabRegistrations: oab ? [newRegistration(oab.number, oab.uf, oab.kind)] : [],
    };
    users.set(email, user);
    orgMembers.get(DEMO_ORG.id).set(user.id, "member");
    newCode(email);
    send(res, 201, { id: user.id, email, status: user.status, user_type: user.userType });
  },

  "POST /api/auth/verify-email": async (_req, res, b) => {
    const email = String(b.email ?? "").trim().toLowerCase();
    const entry = codes.get(email);
    const user = users.get(email);
    if (!entry || !user) return fail(res, 400, "code_expired", "Código expirado.");
    if (entry.expiresAt < Date.now()) return fail(res, 400, "code_expired", "Código expirado.");
    if (entry.attempts >= 5) return fail(res, 400, "too_many_attempts", "Código bloqueado.");
    if (entry.code !== b.code) {
      entry.attempts += 1;
      return fail(res, 400, "invalid_code", "Código incorreto.", { attempts_remaining: 5 - entry.attempts });
    }
    codes.delete(email);
    user.status = "active";
    user.emailVerifiedAt = new Date().toISOString();
    send(res, 200, { status: "active" });
  },

  "POST /api/auth/verify-email/resend": async (_req, res, b) => {
    const email = String(b.email ?? "").trim().toLowerCase();
    const user = users.get(email);
    const last = codes.get(email);
    if (last && Date.now() - last.sentAt < 60_000) {
      const wait = Math.ceil((60_000 - (Date.now() - last.sentAt)) / 1000);
      return send(res, 429, { detail: "Aguarde para reenviar." }, { "Retry-After": String(wait) });
    }
    if (user?.status === "pending_verification") newCode(email);
    send(res, 202, { status: "accepted" });
  },

  "POST /api/auth/login": async (req, res, b) => {
    const email = String(b.email ?? "").trim().toLowerCase();
    const key = `${req.socket.remoteAddress}|${email}`;
    const hits = (loginHits.get(key) ?? []).filter((t) => Date.now() - t < 60_000);
    if (hits.length >= 5) {
      const wait = Math.ceil((60_000 - (Date.now() - hits[0])) / 1000);
      return send(res, 429, { detail: "Muitas tentativas." }, { "Retry-After": String(wait) });
    }
    loginHits.set(key, [...hits, Date.now()]);
    const user = users.get(email);
    if (!user || user.password !== b.password)
      return fail(res, 401, "invalid_credentials", "E-mail ou senha incorretos.");
    if (user.status === "pending_verification")
      return send(res, 403, { code: "email_not_verified", detail: "E-mail não verificado." });
    if (user.mfa?.enabled)
      return send(res, 200, {
        mfa_required: true,
        mfa_token: openChallenge(user.id, "verify"),
        methods: ["totp", "email", "recovery_code"],
      });
    if (MFA_ENFORCED)
      return send(res, 200, { mfa_setup_required: true, mfa_token: openChallenge(user.id, "setup") });
    send(res, 200, issueTokens(user.id));
  },

  "POST /api/auth/mfa/totp/setup": async (_req, res, b) => {
    const c = challengeFor(res, b.mfa_token, "setup");
    if (c) startTotp(res, userById(c.userId));
  },

  "POST /api/auth/mfa/totp/confirm": async (_req, res, b) => {
    const c = challengeFor(res, b.mfa_token, "setup");
    if (!c) return;
    const user = userById(c.userId);
    if (!user.mfa) return fail(res, 400, "mfa_setup_not_started", "Gere o QR Code antes.");
    const step = matchingStep(user.mfa.secret, String(b.code ?? ""));
    if (step === null) return mfaFailure(res, c);
    c.used = true;
    send(res, 200, { ...issueTokens(user.id), recovery_codes: enableTotp(user, step) });
  },

  "POST /api/auth/mfa/email/send": async (_req, res, b) => {
    const c = challengeFor(res, b.mfa_token, "verify");
    if (!c) return;
    const code = String(randomInt(0, 1_000_000)).padStart(6, "0");
    mfaEmailCodes.set(c.userId, { code, expiresAt: Date.now() + 15 * 60_000 });
    console.log(`\n[mock] código de MFA por e-mail para ${userById(c.userId).email}: ${code}\n`);
    send(res, 202);
  },

  "POST /api/auth/mfa/verify": async (_req, res, b) => {
    const c = challengeFor(res, b.mfa_token, "verify");
    if (!c) return;
    const user = userById(c.userId);
    const code = String(b.code ?? "");
    let ok = false;
    if (b.method === "totp") {
      const step = matchingStep(user.mfa.secret, code);
      ok = step !== null && (user.mfa.lastStep === null || step > user.mfa.lastStep);
      if (ok) user.mfa.lastStep = step;
    } else if (b.method === "email") {
      const sent = mfaEmailCodes.get(user.id);
      ok = Boolean(sent && sent.expiresAt > Date.now() && sent.code === code);
      if (ok) mfaEmailCodes.delete(user.id);
    } else if (b.method === "recovery_code") {
      const raw = code.toUpperCase().replace(/[^A-Z0-9]/g, "");
      const normalized = `${raw.slice(0, 4)}-${raw.slice(4)}`;
      ok = user.mfa.recovery.delete(normalized);
    } else {
      return invalid(res, "method", "Método inválido.");
    }
    if (!ok) return mfaFailure(res, c);
    c.used = true;
    send(res, 200, issueTokens(user.id));
  },

  "POST /api/me/mfa/totp/setup": (req, res) => {
    const user = authUser(req);
    if (!user) return fail(res, 401, "unauthorized", "Não autenticado.");
    startTotp(res, user);
  },

  "POST /api/me/mfa/totp/confirm": async (req, res, b) => {
    const user = authUser(req);
    if (!user) return fail(res, 401, "unauthorized", "Não autenticado.");
    if (!user.mfa || user.mfa.enabled) return fail(res, 400, "mfa_setup_not_started", "Gere o QR Code antes.");
    const step = matchingStep(user.mfa.secret, String(b.code ?? ""));
    if (step === null) return fail(res, 400, "invalid_mfa_code", "Código incorreto.");
    send(res, 200, { recovery_codes: enableTotp(user, step) });
  },

  // Verificação pública (#28/#32): sem o armazenamento, só a prova de demonstração existe.
  // O hash abaixo é o SHA-256 do texto "prova de exemplo do Veriditi" (sem quebra de linha).
  "POST /api/verify": async (_req, res, b) => {
    const sha256 = String(b.sha256 ?? "");
    if (!/^[0-9a-f]{64}$/.test(sha256)) return invalid(res, "sha256", "Informe um hash SHA-256 válido.");
    const demo = DEMO_EVIDENCES.get(sha256);
    send(res, 200, demo ? { found: true, ...demo } : { found: false });
  },
  "POST /api/auth/password/forgot": async (_req, res, b) => {
    const email = String(b.email ?? "").trim().toLowerCase();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return invalid(res, "email", "Informe um e-mail válido.");
    // 3 por hora por e-mail, como o gateway real (#19).
    const hits = (forgotHits.get(email) ?? []).filter((t) => Date.now() - t < 3_600_000);
    if (hits.length >= 3) {
      const wait = Math.ceil((3_600_000 - (Date.now() - hits[0])) / 1000);
      return send(res, 429, { detail: "Muitas tentativas." }, { "Retry-After": String(wait) });
    }
    forgotHits.set(email, [...hits, Date.now()]);
    // 202 sempre: só conta ativa recebe link, e um pedido novo invalida os anteriores.
    if (users.get(email)?.status === "active") {
      for (const entry of resetTokens.values()) if (entry.email === email) entry.used = true;
      const token = randomBytes(32).toString("base64url");
      resetTokens.set(token, { email, expiresAt: Date.now() + 30 * 60_000, used: false });
      console.log(`\n[mock] link de redefinição para ${email}: ${WEB_URL}/redefinir-senha?token=${token}\n`);
    }
    send(res, 202, { status: "accepted" });
  },

  "POST /api/auth/password/reset": async (_req, res, b) => {
    const entry = resetTokens.get(String(b.token ?? ""));
    const pw = passwordProblem(b.new_password);
    if (pw) return invalid(res, "new_password", pw);
    if (!entry || entry.used || entry.expiresAt < Date.now() || users.get(entry.email)?.status !== "active")
      return fail(res, 400, "invalid_reset_token", "Link inválido ou expirado. Solicite um novo.");
    const user = users.get(entry.email);
    if (b.new_password === user.password)
      return invalid(res, "new_password", "A nova senha deve ser diferente da atual.");
    entry.used = true;
    user.password = b.new_password;
    // Todas as sessões do usuário caem, como no auth.
    for (const r of refresh.values()) if (r.userId === user.id) r.revoked = true;
    for (const [at, a] of access) if (a.userId === user.id) access.delete(at);
    console.log(`[mock] senha de ${user.email} redefinida; sessões revogadas`);
    send(res, 204);
  },

  "POST /api/auth/refresh": async (_req, res, b) => {
    const entry = refresh.get(b.refresh_token);
    if (!entry || entry.exp < Date.now()) return fail(res, 401, "invalid_refresh", "Refresh inválido.");
    if (entry.revoked) {
      // Reuso detectado: revoga a família inteira (#9).
      for (const r of refresh.values()) if (r.family === entry.family) r.revoked = true;
      console.log("[mock] reuso de refresh token detectado; sessões revogadas");
      return fail(res, 401, "refresh_reuse_detected", "Sessão revogada.");
    }
    entry.revoked = true;
    send(res, 200, issueTokens(entry.userId, entry.family));
  },

  "POST /api/auth/logout": async (req, res, b) => {
    if (!authUser(req)) return fail(res, 401, "unauthorized", "Não autenticado.");
    const entry = refresh.get(b.refresh_token);
    if (entry) entry.revoked = true;
    send(res, 204);
  },

  "GET /api/me": (req, res) => {
    const entry = accessEntryOf(req);
    const user = entry && userById(entry.userId);
    if (!entry || !user) return fail(res, 401, "unauthorized", "Não autenticado.");
    send(res, 200, publicUser(user, entry.tenantId));
  },

  "PATCH /api/me": async (req, res, b) => {
    const entry = accessEntryOf(req);
    const user = entry && userById(entry.userId);
    if (!entry || !user) return fail(res, 401, "unauthorized", "Não autenticado.");
    if (b.name !== undefined) {
      const name = String(b.name).trim();
      if (!name || name.length > 120) return invalid(res, "name", "Nome inválido.");
      user.name = name;
    }
    send(res, 200, publicUser(user, entry.tenantId));
  },

  // Troca o tenant ativo da sessão (#105/#111): só emite um access token novo.
  "POST /api/auth/context": async (req, res, b) => {
    const entry = accessEntryOf(req);
    const user = entry && userById(entry.userId);
    if (!entry || !user) return fail(res, 401, "unauthorized", "Não autenticado.");
    const orgId = Number(b.organization_id);
    if (!Number.isInteger(orgId) || orgId <= 0) return invalid(res, "organization_id", "Organização inválida.");
    const refreshEntry = refresh.get(b.refresh_token);
    if (!refreshEntry || refreshEntry.revoked || refreshEntry.exp < Date.now() || refreshEntry.userId !== user.id)
      return fail(res, 401, "unauthorized", "Sessão inválida.");
    if (orgId !== user.id && !orgMembers.get(orgId)?.has(user.id)) {
      return fail(res, 403, "not_a_member", "Você não é membro desta organização.");
    }
    const at = randomBytes(24).toString("base64url");
    access.set(at, { userId: user.id, tenantId: orgId, exp: Date.now() + ACCESS_TTL_S * 1000 });
    send(res, 200, { access_token: at, token_type: "Bearer", expires_in: ACCESS_TTL_S });
  },

  "GET /api/me/oab-registrations": (req, res) => {
    const user = authUser(req);
    if (!user) return fail(res, 401, "unauthorized", "Não autenticado.");
    send(res, 200, user.oabRegistrations);
  },

  "POST /api/me/oab-registrations": async (req, res, b) => {
    const user = authUser(req);
    if (!user) return fail(res, 401, "unauthorized", "Não autenticado.");
    if (user.userType !== "lawyer") return invalid(res, "number", "Só advogados informam OAB.");
    const number = String(b.number ?? "").trim();
    const uf = String(b.uf ?? "").trim().toUpperCase();
    const kind = String(b.kind ?? "").trim().toLowerCase();
    if (!/^\d{1,6}$/.test(number) || Number(number) === 0)
      return invalid(res, "number", "Informe o número da OAB com até 6 dígitos.");
    if (!OAB_UFS.includes(uf)) return invalid(res, "uf", "Escolha a UF da seccional.");
    if (!OAB_KINDS.includes(kind)) return invalid(res, "kind", "Categoria de inscrição não aceita.");
    const live = user.oabRegistrations.filter((r) => r.status !== "rejected");
    const principal = live.find((r) => r.kind === "principal");
    if (kind === "principal" && principal)
      return fail(res, 409, "principal_exists", "Para mudar de seccional, peça a transferência.");
    if (kind === "suplementar" && !principal) return invalid(res, "kind", "Informe antes a inscrição principal.");
    if (kind === "suplementar" && principal.uf === uf) return invalid(res, "uf", "A suplementar é em outra seccional.");
    const normalized = String(Number(number));
    if (live.some((r) => r.uf === uf && r.number === normalized && r.kind === kind))
      return fail(res, 409, "oab_already_claimed", "Você já informou esta inscrição.");
    if (live.some((r) => r.uf === uf))
      return fail(res, 409, "oab_registration_conflict", "Você já tem uma inscrição ativa nesta seccional.");
    const reg = newRegistration(normalized, uf, kind);
    user.oabRegistrations.push(reg);
    send(res, 201, reg);
  },

  "POST /api/me/password": async (req, res, b) => {
    const user = authUser(req);
    if (!user) return fail(res, 401, "unauthorized", "Não autenticado.");
    if (b.current_password !== user.password)
      return fail(res, 400, "invalid_current_password", "Senha atual incorreta.");
    const pw = passwordProblem(b.new_password);
    if (pw) return invalid(res, "new_password", pw);
    user.password = b.new_password;
    send(res, 204);
  },
};

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", "http://x").pathname;
  const handler = routes[`${req.method} ${path}`];
  const started = Date.now();
  res.on("finish", () =>
    console.log(`[mock] ${req.method} ${path} -> ${res.statusCode} (${Date.now() - started} ms)`),
  );
  if (!handler) return send(res, 404, { detail: "Not Found" });
  const body = req.method === "GET" ? {} : await readBody(req);
  if (body === null) return send(res, 422, { detail: "JSON inválido" });
  await handler(req, res, body);
}).listen(PORT, () => console.log(`[mock] gateway em http://localhost:${PORT}`));
