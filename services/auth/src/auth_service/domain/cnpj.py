"""Value object do CNPJ: normaliza e valida os dígitos verificadores (#104, D-U9)

CNPJ alfanumérico da IN RFB 2.229/2024: 12 caracteres `0-9A-Z` e 2 dígitos verificadores. O
numérico antigo é um caso particular, com o mesmo cálculo. O CNPJ é só declarado (formato, DV e
unicidade): ninguém confere na Receita.
"""

import re
from dataclasses import dataclass
from typing import Final

from auth_service.domain.errors import InvalidCnpjError

# O MESMO regex do CHECK `ck_organizations_cnpj_format` (migration 0010)
CNPJ_PATTERN: Final = r"^[0-9A-Z]{12}[0-9]{2}$"
_FORMAT: Final = re.compile(CNPJ_PATTERN)
_SEPARATORS: Final = str.maketrans("", "", "./- ")
# Pesos do 2º dígito; os do 1º são os mesmos sem o primeiro
_WEIGHTS: Final = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)


def _check_digit(chars: str) -> str:
    # Valor de cada caractere = ord - 48: '0'..'9' valem 0..9, 'A' vale 17 e 'Z' vale 42
    total = sum(
        (ord(char) - 48) * weight
        for char, weight in zip(chars, _WEIGHTS[-len(chars) :], strict=True)
    )
    remainder = total % 11
    return str(0 if remainder < 2 else 11 - remainder)


def _is_valid(value: str) -> bool:
    # 14 caracteres iguais passam na conta do DV (ex.: zeros), mas não são CNPJ
    if _FORMAT.fullmatch(value) is None or len(set(value)) == 1:
        return False
    first = _check_digit(value[:12])
    return value[12:] == first + _check_digit(value[:12] + first)


@dataclass(frozen=True, slots=True)
class Cnpj:
    """CNPJ válido: 14 caracteres, maiúsculo e sem máscara"""

    value: str

    def __post_init__(self) -> None:
        if not _is_valid(self.value):
            raise InvalidCnpjError()


def parse_cnpj(raw: object) -> Cnpj:
    """Aceita `12.ABC.345/01DE-35` ou `12abc34501de35`; qualquer outra coisa é `InvalidCnpjError`"""
    # isascii antes do upper(): 'ſ'.upper() é 'S' e passaria pelo regex
    if not isinstance(raw, str) or not raw.isascii():
        raise InvalidCnpjError()
    return Cnpj(raw.strip().translate(_SEPARATORS).upper())
