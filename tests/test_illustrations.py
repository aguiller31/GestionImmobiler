from types import SimpleNamespace

from app.models import PropertyKind
from app.services.illustrations import property_art, scene


def _property(id_, kind, name="Bien", enclosed=False, lot=None, notes=None):
    return SimpleNamespace(id=id_, kind=kind, name=name, enclosed=enclosed, lot=lot, notes=notes)


def test_property_drawing_follows_the_kind():
    assert scene(_property(1, PropertyKind.APARTMENT, "Studio Capitole")) == "apartment"
    assert scene(_property(1, PropertyKind.APARTMENT, "Maison de ville")) == "house"
    assert scene(_property(1, PropertyKind.OTHER, "Villa des Pins")) == "house"
    assert scene(_property(1, PropertyKind.OTHER, "Local commercial")) == "other"
    assert scene(_property(1, PropertyKind.PARKING)) == "parking"
    assert scene(_property(1, PropertyKind.PARKING, enclosed=True)) == "box"
    assert scene(_property(1, PropertyKind.CELLAR)) == "cellar"
    art = str(property_art(_property(3, PropertyKind.PARKING, lot="Place 76")))
    assert art.startswith('<svg class="property-art property-art-parking"') and 'aria-hidden="true"' in art
    assert ">76</text>" in art  # the bay shows the lot number


def test_property_drawings_vary_and_never_hold_user_text():
    drawings = {str(property_art(_property(id_, PropertyKind.PARKING, "Parking"))) for id_ in range(1, 6)}
    assert len(drawings) == 5  # five parking spaces, five different drawings
    again = property_art(_property(2, PropertyKind.PARKING, "Parking"))
    assert str(again) in drawings  # stable from one page to the next
    hostile = str(property_art(_property(9, PropertyKind.PARKING, '<script>alert(1)</script>',
                                         lot='<b>12</b>"')))
    assert "<script" not in hostile and "<b>" not in hostile and ">12</text>" in hostile
