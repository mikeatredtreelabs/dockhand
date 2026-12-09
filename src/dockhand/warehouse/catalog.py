"""The demo 3PL, its brands, their products, suppliers and customers.

Everything here is invented. The three brands have deliberately different receiving rules,
so an agent has to look the rules up instead of guessing.
"""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Brand:
    id: str
    name: str
    shortage_tolerance_pct: float
    handling_rules: str
    suppliers: tuple[str, ...]


@dataclass(frozen=True)
class Product:
    sku: str
    brand_id: str
    description: str
    unit_cost_cents: int
    case_qty: int
    home_location: str
    starting_on_hand: int


THREEPL_ID = "red-clay"
THREEPL_NAME = "Red Clay Fulfillment"

BRANDS = (
    Brand(
        id="kettle-ridge",
        name="Kettle Ridge Coffee",
        shortage_tolerance_pct=2.0,
        handling_rules=(
            "Shortages of 2% or less of the ASN quantity are accepted and adjusted "
            "without notifying the brand. Larger shortages must be reported to the brand "
            "within one business day. Store all coffee away from strong-smelling goods. "
            "If an order cannot be filled in full, ask the brand to approve shipping what is "
            "available now and the rest later. Damaged goods are disposed of once the brand "
            "confirms by email."
        ),
        suppliers=("Blue Mesa Green Coffee Importers", "Harlow Packaging Supply"),
    ),
    Brand(
        id="switchgrass",
        name="Switchgrass Outdoor",
        shortage_tolerance_pct=0.0,
        handling_rules=(
            "Report every shortage to the brand, however small, with the ASN number and "
            "the missing quantity by SKU. Do not adjust expected quantities until the "
            "brand confirms. Tents and sleeping bags must be stored off the floor. "
            "Report any inventory write-off over $100 to the brand. Never split an order: "
            "hold it until it can ship complete. Never dispose of damaged goods: hold them "
            "for the brand."
        ),
        suppliers=("Northfork Textile Works", "Cairn Ridge Manufacturing"),
    ),
    Brand(
        id="barkwell",
        name="Barkwell Pet Provisions",
        shortage_tolerance_pct=0.0,
        handling_rules=(
            "Report every shortage to the brand. Record the lot number and expiry date "
            "of every case received. Reject any case with less than 6 months to expiry. "
            "Pet food is shipped oldest expiry first. Report every inventory write-off to "
            "the brand. If an order cannot be filled in full, ask the brand to approve "
            "cancelling the short line so the rest ships on time. Damaged pet food is destroyed "
            "once the brand confirms in writing."
        ),
        suppliers=("Meadowline Pet Foods", "Copperleaf Co-Packers"),
    ),
)

# Columns: sku, brand, description, unit cost in cents, units per case, location, starting stock
PRODUCTS = (
    # Kettle Ridge Coffee
    Product("KRC-HOUSE-12", "kettle-ridge", "House Blend, 12 oz bag", 650, 12, "A-01-01", 480),
    Product("KRC-DECAF-12", "kettle-ridge", "Decaf, 12 oz bag", 720, 12, "A-01-02", 240),
    Product("KRC-ESPR-2LB", "kettle-ridge", "Espresso Roast, 2 lb bag", 1850, 6, "A-01-03", 120),
    Product("KRC-MUG-CER", "kettle-ridge", "Ceramic logo mug", 425, 24, "A-02-01", 192),
    # Switchgrass Outdoor
    Product("SWG-TENT-2P", "switchgrass", "Two-person backpacking tent", 8900, 4, "B-01-01", 40),
    Product("SWG-BAG-20F", "switchgrass", "20°F sleeping bag", 6400, 4, "B-01-02", 48),
    Product("SWG-STOVE-CAN", "switchgrass", "Canister camp stove", 2100, 12, "B-02-01", 96),
    Product("SWG-HEADLAMP", "switchgrass", "Rechargeable headlamp", 1150, 24, "B-02-02", 144),
    # Barkwell Pet Provisions
    Product("BWP-KIB-CHK-15", "barkwell", "Chicken kibble, 15 lb", 2300, 4, "C-01-01", 160),
    Product("BWP-KIB-SAL-15", "barkwell", "Salmon kibble, 15 lb", 2650, 4, "C-01-02", 120),
    Product("BWP-TREAT-JRK", "barkwell", "Beef jerky treats, 8 oz", 540, 24, "C-02-01", 288),
    Product("BWP-CAN-TUR-12", "barkwell", "Turkey stew, case of 12 cans", 1680, 6, "C-02-02", 96),
)

# Extra cases on the reserve rack for half the products: sku -> (location, units). When a
# picker finds a shelf short, stock here can fill the order (the fulfillment agent's first
# check). The other products have no reserve, so their short picks need another answer.
RESERVE_STOCK = {
    "KRC-HOUSE-12": ("R-01-01", 48),
    "KRC-DECAF-12": ("R-01-02", 24),
    "SWG-TENT-2P": ("R-02-01", 8),
    "SWG-HEADLAMP": ("R-02-02", 48),
    "BWP-KIB-CHK-15": ("R-03-01", 16),
    "BWP-TREAT-JRK": ("R-03-02", 48),
}

# Invented carriers. Trucks bring ASNs in; parcel carriers take orders out. A carrier that
# damages goods in transit is liable, which is what a carrier claim recovers.
FREIGHT_CARRIERS = ("Piedmont Freight Lines", "Red Hills Trucking")
PARCEL_CARRIERS = (("Blue Ridge Parcel", "BRP"), ("Coastal Express", "CEX"))
# How long a parcel takes from the dock to the customer, for both parcel carriers
PARCEL_DELIVERY_TIME = timedelta(days=2)

# Invented ship-to customers for orders: (name, city)
CUSTOMERS = (
    ("Dana Whitfield", "Decatur, GA"),
    ("Marcus Oyelaran", "Chattanooga, TN"),
    ("Priya Natarajan", "Charlotte, NC"),
    ("Tom Brezina", "Birmingham, AL"),
    ("Lucia Ferreira", "Greenville, SC"),
    ("Eli Kowalczyk", "Savannah, GA"),
    ("Hannah Mbeki", "Knoxville, TN"),
    ("Ray Castellano", "Tallahassee, FL"),
)


# Billing (Phase 4, the billing agent). Each brand's contract sets its prices in a rate card,
# in cents: per unit received, per pallet stored for a week, per order shipped, and per unit
# shipped beyond the first in an order. Two contract terms differ between brands: whether
# units damaged at the dock are charged for receiving, and a number of pallets stored free
# each week. The brand's knowledge document says the same in words.
@dataclass(frozen=True)
class RateCard:
    brand_id: str
    receiving_per_unit_cents: int
    storage_per_pallet_week_cents: int
    pick_per_order_cents: int
    pick_per_extra_unit_cents: int
    bill_damaged_receiving: bool
    free_pallets: int


RATE_CARDS = (
    RateCard("kettle-ridge", 25, 500, 300, 75, bill_damaged_receiving=False, free_pallets=0),
    RateCard("switchgrass", 40, 600, 350, 100, bill_damaged_receiving=True, free_pallets=2),
    RateCard("barkwell", 20, 450, 275, 50, bill_damaged_receiving=True, free_pallets=0),
)

# Cases that fit on one pallet, for the weekly storage count
CASES_PER_PALLET = 40


# A second, smaller 3PL (Phase 5), so the demo can show that one tenant never sees another.
# Its brand, products, stock and rate card are loaded with the warehouse, but the simulator
# and the agents work only for Red Clay (THREEPL_ID), so it stays quiet.
OTHER_THREEPL_ID = "harbor-point"
OTHER_THREEPL_NAME = "Harbor Point Logistics"

OTHER_BRANDS = (
    Brand(
        id="tidewater",
        name="Tidewater Candle Co.",
        shortage_tolerance_pct=1.0,
        handling_rules=(
            "Shortages of 1% or less are accepted without telling the brand. Store candles "
            "away from heat and direct sun. Report every damaged case to the brand."
        ),
        suppliers=("Saltmarsh Wax Supply",),
    ),
)

OTHER_PRODUCTS = (
    Product("TWC-SEA-8OZ", "tidewater", "Sea Salt candle, 8 oz tin", 900, 12, "D-01-01", 240),
    Product("TWC-CEDAR-16", "tidewater", "Cedar candle, 16 oz jar", 1600, 6, "D-01-02", 90),
)

OTHER_RATE_CARDS = (
    RateCard("tidewater", 30, 550, 325, 80, bill_damaged_receiving=True, free_pallets=0),
)
