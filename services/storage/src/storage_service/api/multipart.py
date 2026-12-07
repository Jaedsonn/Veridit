"""Leitura do multipart em streaming, sem spool em disco nem o arquivo inteiro em memória

O `request.form()` do Starlette grava cada arquivo num temporário antes de devolver; aqui
cada pedaço do corpo passa pelo parser e segue direto para o envio da prova. A ordem das
partes importa: `metadata` (JSON) primeiro, depois um arquivo por tipo (`screenshot`,
`video`, `html`), cada um com o `X-Content-SHA256` opcional nos headers da parte.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final

from pydantic import ValidationError
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from storage_service.domain import (
    CaptureMetadata,
    Evidence,
    InvalidEvidenceError,
    UnsupportedMediaTypeError,
)
from storage_service.schemas import CaptureMetadataIn
from storage_service.use_cases.store_evidence import EvidenceUpload

METADATA_FIELD: Final = "metadata"
MAX_METADATA_BYTES: Final = 96 * 1024
SHA256_HEADER: Final = b"x-content-sha256"
_HEX = frozenset("0123456789abcdef")

Start = Callable[[CaptureMetadata], Awaitable[EvidenceUpload]]


@dataclass(slots=True)
class _Events:
    """Os callbacks do parser são síncronos: guardam eventos que o laço async consome"""

    items: list[tuple[str, object]] = field(default_factory=list)
    headers: dict[bytes, bytes] = field(default_factory=dict)
    field_name: bytearray = field(default_factory=bytearray)
    field_value: bytearray = field(default_factory=bytearray)

    def on_part_begin(self) -> None:
        self.headers = {}

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self.field_name += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self.field_value += data[start:end]

    def on_header_end(self) -> None:
        self.headers[bytes(self.field_name).lower()] = bytes(self.field_value)
        self.field_name.clear()
        self.field_value.clear()

    def on_headers_finished(self) -> None:
        self.items.append(("headers", self.headers))

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        self.items.append(("data", data[start:end]))

    def on_part_end(self) -> None:
        self.items.append(("end", None))


def boundary_of(content_type: str | None) -> bytes:
    media, params = parse_options_header(content_type)
    boundary = params.get(b"boundary")
    if media != b"multipart/form-data" or not boundary:
        raise UnsupportedMediaTypeError()
    return boundary


def _expected_sha256(headers: dict[bytes, bytes]) -> str | None:
    raw = headers.get(SHA256_HEADER)
    if raw is None:
        return None
    value = raw.decode("latin-1").strip().lower()
    if len(value) != 64 or not set(value) <= _HEX:
        raise InvalidEvidenceError("X-Content-SHA256 precisa de 64 caracteres hexadecimais.")
    return value


def _parse_metadata(raw: bytes) -> CaptureMetadata:
    try:
        return CaptureMetadataIn.model_validate_json(raw).to_domain()
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in e["loc"]) or "metadata" for e in exc.errors())
        raise InvalidEvidenceError(f"Metadados da captura inválidos: {fields}.") from None


class _Reader:
    def __init__(self, start: Start) -> None:
        self._start = start
        self.upload: EvidenceUpload | None = None
        self._part: str | None = None
        self._metadata = bytearray()

    async def on_headers(self, headers: dict[bytes, bytes]) -> None:
        _, params = parse_options_header(headers.get(b"content-disposition"))
        name = params.get(b"name", b"").decode("latin-1")
        if name == METADATA_FIELD:
            if self.upload is not None or self._metadata:
                raise InvalidEvidenceError("Metadados enviados mais de uma vez.")
            self._part = name
            return
        if self.upload is None:
            raise InvalidEvidenceError("A parte metadata precisa vir antes dos arquivos.")
        media, _ = parse_options_header(headers.get(b"content-type"))
        await self.upload.begin_file(
            name, media.decode("latin-1").lower(), _expected_sha256(headers)
        )
        self._part = name

    async def on_data(self, data: bytes) -> None:
        if self._part == METADATA_FIELD:
            self._metadata += data
            if len(self._metadata) > MAX_METADATA_BYTES:
                raise InvalidEvidenceError("Metadados acima de 96 KiB.")
            return
        assert self.upload is not None
        await self.upload.write(data)

    async def on_end(self) -> None:
        if self._part == METADATA_FIELD:
            self.upload = await self._start(_parse_metadata(bytes(self._metadata)))
        else:
            assert self.upload is not None
            await self.upload.end_file()
        self._part = None


async def store_from_multipart(
    body: AsyncIterator[bytes], content_type: str | None, start: Start
) -> Evidence:
    """Consome o corpo e devolve a prova gravada; em qualquer falha aborta o envio"""
    events = _Events()
    parser = MultipartParser(
        boundary_of(content_type),
        callbacks={
            "on_part_begin": events.on_part_begin,
            "on_header_field": events.on_header_field,
            "on_header_value": events.on_header_value,
            "on_header_end": events.on_header_end,
            "on_headers_finished": events.on_headers_finished,
            "on_part_data": events.on_part_data,
            "on_part_end": events.on_part_end,
        },
    )
    reader = _Reader(start)
    try:
        async for chunk in body:
            try:
                parser.write(chunk)
            except MultipartParseError:
                raise InvalidEvidenceError("Corpo multipart malformado.") from None
            items, events.items = events.items, []
            for kind, value in items:
                if kind == "headers":
                    assert isinstance(value, dict)
                    await reader.on_headers(value)
                elif kind == "data":
                    assert isinstance(value, bytes)
                    await reader.on_data(value)
                else:
                    await reader.on_end()
        parser.finalize()
        if reader.upload is None:
            raise InvalidEvidenceError("Faltou a parte metadata.")
        return await reader.upload.finish()
    except BaseException:
        if reader.upload is not None:
            await reader.upload.abort()
        raise
