import pytest

from rodokmen.errors import RodokmenError
from rodokmen.images.folio import folio_estimate, folio_order, folio_pairs

PAIRS = [(10, 14), (27, 31), (48, 52)]  # 14=5r 31=13v 52=24r


def test_folio_order() -> None:
    assert folio_order("5r", pagina=False) == 10
    assert folio_order("13V", pagina=False) == 27
    assert folio_order(" 24 ", pagina=False) == 48
    assert folio_order("24", pagina=True) == 24


@pytest.mark.parametrize(("text", "pagina"), [("5r", True), ("v", False), ("12x", False)])
def test_folio_order_rejects(text: str, pagina: bool) -> None:
    with pytest.raises(RodokmenError) as err:
        folio_order(text, pagina=pagina)
    assert err.value.message == (
        f"nerozumím „{text}“ – dvojice piš jako snímek=folio (14=5r, 31=13v), hledané folio jako 30r"
        + (" (s --pagina jen čísla stran, bez r/v)" if pagina else "")
    )


def test_folio_help_table() -> None:
    pairs, warnings = folio_pairs(["52=24r", "14=5r", "31=13v"], pagina=False)

    assert (pairs, warnings) == (PAIRS, [])
    assert folio_estimate(pairs, folio_order("9v", pagina=False)) == (23.0, "")
    assert folio_estimate(pairs, folio_order("20r", pagina=False)) == (44.0, "")


def test_folio_single_pair() -> None:
    assert folio_estimate([(10, 14)], 20) == (
        19.0,
        "jen jedna dvojice – počítám se 2 stránkami na snímek (dvoustrana); přidej druhou",
    )


def test_folio_outside_known_points() -> None:
    assert folio_estimate(PAIRS, 4) == (8.0, "mimo známé body (o 6 stran) – přidej dvojici blíž")
    assert folio_estimate(PAIRS, 69) == (73.0, "mimo známé body (o 21 stran) – přidej dvojici blíž")


def test_folio_repeated_pair_does_not_divide_by_zero() -> None:
    assert folio_estimate([(10, 14), (10, 14), (27, 31)], 10) == (14.0, "")


def test_folio_one_folio_on_two_frames() -> None:
    with pytest.raises(RodokmenError) as err:
        folio_pairs(["14=5r", "15=5r"], pagina=False)
    assert err.value.message == "folio 5r je u dvou snímků (14 a 15) – oprav dvojice"
    with pytest.raises(RodokmenError):
        folio_estimate([(10, 14), (10, 15)], 12)


def test_folio_bad_pair_and_no_pair() -> None:
    for items in (["x=5r"], ["14=abc"], ["14"]):
        with pytest.raises(RodokmenError, match="nerozumím"):
            folio_pairs(items, pagina=False)
    with pytest.raises(RodokmenError, match="aspoň jednu dvojici snímek=folio"):
        folio_pairs([], pagina=False)


def test_folio_errors_carry_a_hint() -> None:
    calls = [
        lambda: folio_order("x", pagina=False),
        lambda: folio_pairs([], pagina=False),
        lambda: folio_pairs(["14=5r", "15=5r"], pagina=False),
        lambda: folio_estimate([(10, 14), (10, 15)], 12),
    ]
    for call in calls:
        with pytest.raises(RodokmenError) as err:
            call()
        assert err.value.code == "usage" and err.value.hint


def test_folio_warns_about_frames_going_backwards() -> None:
    _, warnings = folio_pairs(["40=2r", "10=3r"], pagina=False)

    assert warnings == [
        "POZOR: snímek 10 (3r) je před snímkem 40 (2r) – jiný oddíl s vlastním číslováním, "
        "nebo překlep? Oddíly počítej zvlášť."
    ]
