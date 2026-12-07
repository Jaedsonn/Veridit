import importlib.resources
from pathlib import Path

import pytest
from jinja2 import FileSystemLoader, TemplateNotFound, UndefinedError
from pydantic import JsonValue

from notification_service.adapters.jinja_renderer import JinjaEmailRenderer
from notification_service.catalog import WelcomeData, build_registry
from notification_service.domain import InvalidTemplateDataError, RenderedEmail, TemplateRenderError
from notification_service.registry import TemplateRegistry, TemplateSpec

SNAPSHOTS = Path(__file__).parent / "snapshots"
WEB_URL = "http://localhost:3000"
VERIFICATION: dict[str, JsonValue] = {"name": "João", "code": "042137", "expires_in_minutes": 15}
XSS_NAME = '<script>alert(1)</script> & "x"'
RESET_TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_AbCdE"
RESET: dict[str, JsonValue] = {"name": "João", "token": RESET_TOKEN, "expires_in_minutes": 30}
MFA: dict[str, JsonValue] = {"name": "João", "code": "731905", "expires_in_minutes": 10}
RECEIPT: dict[str, JsonValue] = {
    "name": "João",
    "package": "Médio",
    "credits": 20,
    "amount_cents": 8000,
    "paid_at": "2026-11-19T12:30:00Z",
    "order_id": "0b6c3a6e-2b1e-4c9b-9a51-6f1d2d3e4f50",
}
CAPTURE: dict[str, JsonValue] = {
    "title": "Publicação ofensiva",
    "url": "https://exemplo.com/post/1",
    "type": "screenshot",
    "sha256": "a" * 64,
    "evidence_id": "7d7c2a2e-1f3a-4f0e-8b0a-1c2d3e4f5a6b",
    "captured_at": "2026-11-20T15:00:00Z",
}
FAILED: dict[str, JsonValue] = {
    "title": "Publicação ofensiva",
    "url": "https://exemplo.com/post/1",
    "type": "video",
    "reason": "O site não respondeu em 30 segundos.",
    "refunded_credits": 1,
}


ANCHOR: dict[str, JsonValue] = {
    "checked_at": "2026-12-07T09:00:00Z",
    "valid": True,
    "checked": 1284,
    "last_id": 1284,
    "last_hash": "ab" * 32,
}
BROKEN_ANCHOR: dict[str, JsonValue] = {
    "checked_at": "2026-12-07T09:00:00Z",
    "valid": False,
    "checked": 41,
    "last_id": 41,
    "last_hash": "ab" * 32,
    "broken_id": 42,
    "reason": "hash",
}


def _render(template: str, data: dict[str, JsonValue], web_url: str = WEB_URL) -> RenderedEmail:
    renderer = JinjaEmailRenderer(web_url=web_url)
    return renderer.render(template, build_registry().parse(template, data))


@pytest.mark.parametrize(
    ("snapshot", "template", "data"),
    [
        ("email_verification", "email_verification", VERIFICATION),
        ("welcome", "welcome", {"name": "João"}),
        ("email_verification.no_name", "email_verification", {**VERIFICATION, "name": " \r\n "}),
        ("welcome.no_name", "welcome", {"name": ""}),
        ("password_reset", "password_reset", RESET),
        ("password_changed", "password_changed", {"name": "João"}),
        ("credits_low", "credits_low", {"balance": 1}),
        ("credits_low.zero", "credits_low", {"balance": 0}),
        ("mfa_code", "mfa_code", MFA),
        ("payment_receipt", "payment_receipt", RECEIPT),
        ("capture_receipt.screenshot", "capture_receipt", CAPTURE),
        ("capture_receipt.video", "capture_receipt", {**CAPTURE, "type": "video", "name": "João"}),
        ("capture_failed", "capture_failed", FAILED),
        ("capture_failed.none_refunded", "capture_failed", {**FAILED, "refunded_credits": 0}),
        ("audit_anchor", "audit_anchor", ANCHOR),
        ("audit_anchor.broken", "audit_anchor", BROKEN_ANCHOR),
    ],
)
@pytest.mark.parametrize("part", ["txt", "html"])
def test_bodies_match_reviewed_snapshots(
    snapshot: str, template: str, data: dict[str, JsonValue], part: str
) -> None:
    rendered = _render(template, data)
    body = rendered.text if part == "txt" else rendered.html

    assert body == (SNAPSHOTS / f"{snapshot}.body.{part}").read_text(encoding="utf-8")


def test_subjects_are_exact() -> None:
    assert _render("audit_anchor", ANCHOR).subject == "Âncora da trilha de auditoria: evento 1284"
    assert _render("audit_anchor", BROKEN_ANCHOR).subject == (
        "ALERTA: trilha de auditoria adulterada no evento 42"
    )
    assert _render("email_verification", VERIFICATION).subject == (
        "Seu código de verificação Veriditi"
    )
    assert _render("welcome", {"name": "Ana"}).subject == "Bem-vindo(a) ao Veriditi"
    assert _render("password_reset", RESET).subject == "Redefinição de senha do Veriditi"
    assert _render("password_changed", {"name": "Ana"}).subject == (
        "Sua senha do Veriditi foi alterada"
    )
    assert _render("credits_low", {"balance": 1}).subject == (
        "Seus créditos do Veriditi estão acabando"
    )
    assert _render("mfa_code", MFA).subject == "Seu código de acesso Veriditi"
    assert _render("payment_receipt", RECEIPT).subject == (
        "Pagamento confirmado: 20 créditos no Veriditi"
    )
    assert _render("payment_receipt", {**RECEIPT, "credits": 1}).subject == (
        "Pagamento confirmado: 1 crédito no Veriditi"
    )
    # REQ10 e REQ11b: gravação e captura de tela têm e-mails distintos, com o título (REQ08)
    assert _render("capture_receipt", CAPTURE).subject == (
        "Captura de tela concluída: Publicação ofensiva"
    )
    assert _render("capture_receipt", {**CAPTURE, "type": "video"}).subject == (
        "Gravação concluída: Publicação ofensiva"
    )
    assert _render("capture_failed", FAILED).subject == (
        "Não foi possível concluir o registro: Publicação ofensiva"
    )


@pytest.mark.parametrize(("template", "base"), [("email_verification", VERIFICATION)])
def test_one_minute_is_singular(template: str, base: dict[str, JsonValue]) -> None:
    rendered = _render(template, {**base, "expires_in_minutes": 1})

    assert "expira em 1 minuto." in rendered.text
    assert "expira em 1 minuto." in rendered.html


def test_reset_link_expiry_is_singular_for_one_minute() -> None:
    rendered = _render("password_reset", {**RESET, "expires_in_minutes": 1})

    assert "expira em 1 minuto e" in rendered.text
    assert "expira em 1 minuto e" in rendered.html


BASES: dict[str, dict[str, JsonValue]] = {
    "email_verification": VERIFICATION,
    "welcome": {},
    "password_reset": RESET,
    "password_changed": {},
}


@pytest.mark.parametrize("template", sorted(BASES))
def test_html_escapes_name_and_text_keeps_it_raw(template: str) -> None:
    data: dict[str, JsonValue] = {**BASES[template], "name": XSS_NAME}

    rendered = _render(template, data)

    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &#34;x&#34;" in rendered.html
    assert "<script>" not in rendered.html
    assert f"Olá, {XSS_NAME}!" in rendered.text


def test_links_use_web_url() -> None:
    verification = _render("email_verification", VERIFICATION, web_url="https://veriditi.app")
    welcome = _render("welcome", {"name": "Ana"}, web_url="https://veriditi.app")

    assert 'href="https://veriditi.app/verificar-email"' in verification.html
    assert "https://veriditi.app/verificar-email" in verification.text
    assert 'href="https://veriditi.app/entrar"' in welcome.html
    assert "https://veriditi.app/entrar" in welcome.text


def test_reset_links_carry_the_token_and_changed_links_to_forgot() -> None:
    reset = _render("password_reset", RESET, web_url="https://veriditi.app")
    changed = _render("password_changed", {"name": "Ana"}, web_url="https://veriditi.app")
    link = f"https://veriditi.app/redefinir-senha?token={RESET_TOKEN}"

    assert f'href="{link}"' in reset.html
    assert link in reset.text
    assert 'href="https://veriditi.app/esqueci-senha"' in changed.html
    assert "https://veriditi.app/esqueci-senha" in changed.text


def test_body_repr_hides_the_code() -> None:
    assert "042137" not in repr(_render("email_verification", VERIFICATION))


def test_reset_token_stays_out_of_reprs() -> None:
    parsed = build_registry().parse("password_reset", RESET)

    assert RESET_TOKEN not in repr(parsed)
    assert RESET_TOKEN not in repr(_render("password_reset", RESET))


def _write(root: Path, name: str, subject: str, text: str = "x", html: str = "<p>x</p>") -> None:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "subject.txt").write_text(subject, encoding="utf-8")
    (folder / "body.txt").write_text(text, encoding="utf-8")
    (folder / "body.html").write_text(html, encoding="utf-8")


def _fs_render(tmp_path: Path, name: str = "welcome", **data: JsonValue) -> RenderedEmail:
    renderer = JinjaEmailRenderer(web_url=WEB_URL, loader=FileSystemLoader(tmp_path))
    registry = TemplateRegistry([TemplateSpec(name, WelcomeData)])
    return renderer.render(name, registry.parse(name, data or {"name": "Ana"}))


@pytest.mark.parametrize(
    "subject",
    ["Olá\n{{ name }}", "Olá\r{{ name }}", "Olá {{ name }}", "Olá\x1b{{ name }}", "   \n"],
    ids=["lf", "cr", "line-separator", "escape", "blank"],
)
def test_subject_with_line_break_or_control_char_is_a_render_error(
    tmp_path: Path, subject: str
) -> None:
    _write(tmp_path, "welcome", subject)

    with pytest.raises(TemplateRenderError):
        _fs_render(tmp_path)


def test_subject_trailing_newline_is_stripped_and_bodies_end_with_one(tmp_path: Path) -> None:
    _write(tmp_path, "welcome", "Oi, {{ name }}\n\n", text="corpo\n\n\n", html="<p>x</p>")

    rendered = _fs_render(tmp_path)

    assert rendered.subject == "Oi, Ana"
    assert rendered.text == "corpo\n"
    assert rendered.html == "<p>x</p>\n"


def test_undefined_variable_fails_instead_of_rendering_empty(tmp_path: Path) -> None:
    _write(tmp_path, "welcome", "Oi", text="{{ code }}")

    with pytest.raises(UndefinedError):
        _fs_render(tmp_path)


def test_check_fails_when_a_file_is_missing(tmp_path: Path) -> None:
    _write(tmp_path, "welcome", "Oi")
    (tmp_path / "welcome" / "body.html").unlink()
    renderer = JinjaEmailRenderer(web_url=WEB_URL, loader=FileSystemLoader(tmp_path))

    with pytest.raises(TemplateNotFound):
        renderer.check(["welcome"])


def test_check_accepts_every_registered_template() -> None:
    JinjaEmailRenderer(web_url=WEB_URL).check(build_registry().names)


def test_template_files_ship_inside_the_package() -> None:
    root = importlib.resources.files("notification_service") / "templates"

    assert (root / "_layout.html").is_file()
    for name in build_registry().names:
        for filename in ("subject.txt", "body.txt", "body.html"):
            assert (root / name / filename).is_file(), f"{name}/{filename}"


@pytest.mark.parametrize("template", ["email_verification", "welcome"])
def test_line_breaks_in_name_never_reach_subject_or_bodies(template: str) -> None:
    data: dict[str, JsonValue] = {"name": "Ana\r\nBcc: x@evil.com \tSilva"}
    if template == "email_verification":
        data = {**VERIFICATION, **data}

    rendered = _render(template, data)

    assert "Olá, Ana Bcc: x@evil.com Silva!" in rendered.text
    assert "Olá, Ana Bcc: x@evil.com Silva!" in rendered.html
    for part in (rendered.subject, rendered.text, rendered.html):
        assert "\r" not in part
        assert " " not in part
        assert "\t" not in part
    assert "\n" not in rendered.subject


@pytest.mark.parametrize("data", [{"balance": -1}, {"balance": "1"}, {"balance": 1, "name": "x"}])
def test_credits_low_rejects_invalid_data(data: dict[str, JsonValue]) -> None:
    with pytest.raises(InvalidTemplateDataError):
        build_registry().parse("credits_low", data)


@pytest.mark.parametrize(
    ("template", "data"),
    [
        # O link da prova é montado aqui: URL não http(s) nunca entra no e-mail
        ("capture_receipt", {**CAPTURE, "url": "javascript:alert(1)"}),
        ("capture_receipt", {**CAPTURE, "sha256": "A" * 64}),
        ("capture_receipt", {**CAPTURE, "evidence_id": "../../admin"}),
        ("capture_receipt", {**CAPTURE, "captured_at": "2026-11-20T15:00:00"}),
        ("capture_receipt", {**CAPTURE, "type": "pdf"}),
        ("capture_receipt", {**CAPTURE, "evidence_url": "https://golpe.com"}),
        ("capture_failed", {**FAILED, "refunded_credits": -1}),
        ("payment_receipt", {**RECEIPT, "amount_cents": 0}),
        ("payment_receipt", {**RECEIPT, "paid_at": "2026-11-19T12:30:00"}),
        ("mfa_code", {**MFA, "code": "12345"}),
    ],
)
def test_new_templates_reject_invalid_data(template: str, data: dict[str, JsonValue]) -> None:
    with pytest.raises(InvalidTemplateDataError):
        build_registry().parse(template, data)


def test_capture_receipt_links_only_to_the_evidence_page_and_escapes_the_title() -> None:
    rendered = _render("capture_receipt", {**CAPTURE, "title": XSS_NAME})

    assert "<script>" not in rendered.html
    assert "&lt;script&gt;" in rendered.html
    hrefs = [part.split('"')[0] for part in rendered.html.split('href="')[1:]]
    assert hrefs == [
        f"{WEB_URL}/provas/7d7c2a2e-1f3a-4f0e-8b0a-1c2d3e4f5a6b",
        f"{WEB_URL}/perfil",
    ]
