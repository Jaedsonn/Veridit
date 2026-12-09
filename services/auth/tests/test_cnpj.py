"""Value object do CNPJ alfanumérico (#104, IN RFB 2.229/2024)"""

import pytest

from auth_service.domain.cnpj import CNPJ_PATTERN, Cnpj, parse_cnpj
from auth_service.domain.errors import InvalidCnpjError


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("11.222.333/0001-81", "11222333000181"),
        ("11222333000181", "11222333000181"),
        (" 11 222 333 0001 81 ", "11222333000181"),
        # Exemplo oficial da Receita para o formato alfanumérico
        ("12.ABC.345/01DE-35", "12ABC34501DE35"),
        ("12abc34501de35", "12ABC34501DE35"),
    ],
)
def test_valid_cnpj_is_normalized(raw: str, normalized: str) -> None:
    assert parse_cnpj(raw) == Cnpj(normalized)


@pytest.mark.parametrize(
    "raw",
    [
        "11222333000180",  # 2º dígito errado
        "11222333000191",  # 1º dígito errado
        "12ABC34501DE36",
        "12ABC34501DE3A",  # letra nos dígitos verificadores
        "1122233300018",  # 13
        "112223330001811",  # 15
        "00000000000000",
        "11111111111111",
        "11_222_333_0001_81",
        "１１222333000181",  # dígitos de largura cheia
        "12ABC34501DEſ5",
        "",
        None,
        11222333000181,
    ],
)
def test_invalid_cnpj(raw: object) -> None:
    with pytest.raises(InvalidCnpjError) as error:
        parse_cnpj(raw)
    assert (error.value.code, error.value.field) == ("invalid_cnpj", "cnpj")


def test_pattern_is_the_one_of_the_database_check() -> None:
    assert CNPJ_PATTERN == "^[0-9A-Z]{12}[0-9]{2}$"
