import pytest
from sqlmodel import select

from app.config import load_settings
from app.models import KeyInfo, MemberRole, Property, PropertyMember
from app.services.key_info import (
    add_key_info,
    delete_key_info,
    edit_key_info,
    list_key_infos,
    move_key_info,
)
from app.services.properties import (
    create_property,
    get_property_for_member,
    list_user_properties,
    parse_property_form,
)
from app.services.users import create_user, delete_user


def property_form(name):
    return {
        "kind": "apartment",
        "name": name,
        "address": f"{name}, Paris",
        "surface_m2": "42.5",
        "purchase_price": "125000.00",
        "purchase_date": "2022-05-04",
    }


def create_test_property(session, user, name):
    values = parse_property_form(property_form(name), user, session)
    return create_property(session, user.id, values)


def test_user_and_property_creation_assigns_creator_as_owner(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement Alice")

    membership = session.exec(
        select(PropertyMember).where(
            PropertyMember.user_id == user.id,
            PropertyMember.property_id == property_.id,
        )
    ).one()
    assert membership.role == MemberRole.OWNER
    assert property_.purchase_price_cents == 12_500_000
    assert property_.purchase_date.isoformat() == "2022-05-04"


def test_users_only_see_properties_they_belong_to(session):
    alice = create_user(session, "Alice")
    bob = create_user(session, "Bob")
    alice_property = create_test_property(session, alice, "Appartement Alice")
    bob_property = create_test_property(session, bob, "Appartement Bob")

    assert [item.id for item in list_user_properties(session, alice.id)] == [
        alice_property.id
    ]
    assert [item.id for item in list_user_properties(session, bob.id)] == [
        bob_property.id
    ]
    with pytest.raises(LookupError, match="Bien introuvable"):
        get_property_for_member(session, alice_property.id, bob.id)


def test_key_info_crud_and_reordering(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement Alice")

    syndic = add_key_info(session, property_.id, "Syndic", "Immo Conseil")
    meter = add_key_info(session, property_.id, "Compteur", "123456")
    move_key_info(session, property_.id, meter, "up")
    assert [item.label for item in list_key_infos(session, property_.id)] == [
        "Compteur",
        "Syndic",
    ]

    edit_key_info(session, syndic, "Gestionnaire", "Agence Nouvelle")
    assert syndic.label == "Gestionnaire"
    assert syndic.value == "Agence Nouvelle"

    delete_key_info(session, syndic)
    assert session.get(KeyInfo, syndic.id) is None
    assert session.get(KeyInfo, meter.id) is not None


def test_invalid_surface_and_inaccessible_link_are_rejected(session):
    user = create_user(session, "Alice")
    other_user = create_user(session, "Bob")
    apartment = create_test_property(session, other_user, "Appartement Bob")

    with pytest.raises(ValueError, match="surface"):
        parse_property_form(
            {**property_form("Appartement Alice"), "surface_m2": "NaN"},
            user,
            session,
        )
    with pytest.raises(ValueError, match="accessible"):
        parse_property_form(
            {
                "kind": "parking",
                "name": "Parking Alice",
                "address": "Paris",
                "parent_id": str(apartment.id),
            },
            user,
            session,
        )


def test_sqlite_pragmas_are_enabled(session):
    connection = session.connection()
    assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_configuration_reads_environment_and_creates_directories(tmp_path, monkeypatch):
    data_dir = tmp_path / "application-data"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_HOST", "0.0.0.0")
    monkeypatch.setenv("APP_PORT", "8123")

    configuration = load_settings()

    assert configuration.data_dir == data_dir.resolve()
    assert configuration.host == "0.0.0.0"
    assert configuration.port == 8123
    assert (data_dir / "library").is_dir()
    assert (data_dir / "thumbs").is_dir()


def test_deleting_last_owner_promotes_a_viewer(session):
    owner = create_user(session, "Owner")
    viewer = create_user(session, "Viewer")
    property_ = create_test_property(session, owner, "Appartement partagé")
    session.add(
        PropertyMember(
            user_id=viewer.id,
            property_id=property_.id,
            role=MemberRole.VIEWER,
        )
    )
    session.commit()

    delete_user(session, owner)

    membership = session.get(PropertyMember, (viewer.id, property_.id))
    assert membership.role == MemberRole.OWNER
    assert session.get(Property, property_.id) is not None
