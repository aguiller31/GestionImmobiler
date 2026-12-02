from sqlmodel import Session, select

from app.models import KeyInfo


def list_key_infos(session: Session, property_id: int) -> list[KeyInfo]:
    return list(
        session.exec(
            select(KeyInfo)
            .where(KeyInfo.property_id == property_id)
            .order_by(KeyInfo.sort_order, KeyInfo.id)
        ).all()
    )


def add_key_info(
    session: Session, property_id: int, label: str, value: str
) -> KeyInfo:
    label = label.strip()
    value = value.strip()
    if not label or not value:
        raise ValueError("Le libellé et la valeur sont obligatoires.")
    if len(label) > 100 or len(value) > 500:
        raise ValueError("Le libellé ou la valeur dépasse la longueur maximale.")
    key_info = KeyInfo(
        property_id=property_id,
        label=label,
        value=value,
        sort_order=len(list_key_infos(session, property_id)),
    )
    session.add(key_info)
    session.commit()
    session.refresh(key_info)
    return key_info


def get_key_info(session: Session, property_id: int, key_info_id: int) -> KeyInfo:
    key_info = session.get(KeyInfo, key_info_id)
    if key_info is None or key_info.property_id != property_id:
        raise LookupError("Information introuvable")
    return key_info


def edit_key_info(
    session: Session, key_info: KeyInfo, label: str, value: str
) -> KeyInfo:
    label = label.strip()
    value = value.strip()
    if not label or not value:
        raise ValueError("Le libellé et la valeur sont obligatoires.")
    if len(label) > 100 or len(value) > 500:
        raise ValueError("Le libellé ou la valeur dépasse la longueur maximale.")
    key_info.label = label
    key_info.value = value
    session.add(key_info)
    session.commit()
    return key_info


def delete_key_info(session: Session, key_info: KeyInfo) -> None:
    session.delete(key_info)
    session.commit()


def move_key_info(
    session: Session, property_id: int, key_info: KeyInfo, direction: str
) -> list[KeyInfo]:
    if direction not in {"up", "down"}:
        raise ValueError("Déplacement invalide")
    items = list_key_infos(session, property_id)
    index = items.index(key_info)
    target_index = index - 1 if direction == "up" else index + 1
    if 0 <= target_index < len(items):
        items[index], items[target_index] = items[target_index], items[index]
    for order, item in enumerate(items):
        item.sort_order = order
        session.add(item)
    session.commit()
    return items
