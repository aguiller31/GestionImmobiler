from enum import Enum


class InventoryCondition(str, Enum):
    NEW = "new"
    GOOD = "good"
    WORN = "worn"
    POOR = "poor"
    BROKEN = "broken"
    MISSING = "missing"


class InventoryCategory(str, Enum):
    STRUCTURE = "structure"
    OPENINGS = "openings"
    ELECTRICAL = "electrical"
    PLUMBING = "plumbing"
    HEATING_VENTILATION = "heating_ventilation"
    FURNITURE = "furniture"
    APPLIANCE = "appliance"
    KITCHENWARE = "kitchenware"
    TEXTILE = "textile"
    DECORATION = "decoration"
    OTHER = "other"


INVENTORY_CONDITION_LABELS = {
    InventoryCondition.NEW: "Neuf",
    InventoryCondition.GOOD: "Bon état",
    InventoryCondition.WORN: "État d’usage",
    InventoryCondition.POOR: "Mauvais état",
    InventoryCondition.BROKEN: "Hors service",
    InventoryCondition.MISSING: "Absent",
}

INVENTORY_CONDITION_ICONS = {
    InventoryCondition.NEW: "✦",
    InventoryCondition.GOOD: "✓",
    InventoryCondition.WORN: "◷",
    InventoryCondition.POOR: "!",
    InventoryCondition.BROKEN: "×",
    InventoryCondition.MISSING: "—",
}

INVENTORY_CATEGORY_LABELS = {
    InventoryCategory.STRUCTURE: "Murs, sols, plafond",
    InventoryCategory.OPENINGS: "Fenêtres, portes, volets",
    InventoryCategory.ELECTRICAL: "Électricité",
    InventoryCategory.PLUMBING: "Plomberie",
    InventoryCategory.HEATING_VENTILATION: "Chauffage, ventilation",
    InventoryCategory.FURNITURE: "Mobilier",
    InventoryCategory.APPLIANCE: "Électroménager",
    InventoryCategory.KITCHENWARE: "Vaisselle et ustensiles",
    InventoryCategory.TEXTILE: "Textile",
    InventoryCategory.DECORATION: "Décoration",
    InventoryCategory.OTHER: "Autre",
}
