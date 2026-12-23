"""Read-only demonstration of filtered restaurant menus."""

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.app.core.config import get_settings
from backend.app.db.session import DatabaseManager
from backend.app.schemas.catalog import MenuQuery
from backend.app.services.geospatial import (
    resolve_delivery_location,
)
from backend.app.services.menu import get_menu


def main() -> None:
    database = DatabaseManager(get_settings())

    try:
        location = resolve_delivery_location(city="Bengaluru")

        timestamp = datetime(
            2026,
            12,
            23,
            19,
            0,
            tzinfo=ZoneInfo("Asia/Kolkata"),
        )

        query = MenuQuery(
            diet="veg",
            exclude_allergens=["peanut"],
            max_price_paise=30000,
            min_spice_level=3,
            max_eta_minutes=30,
            sort_by="recommended",
            limit=25,
        )

        with database.session() as session:
            result = get_menu(
                session,
                restaurant_id="R109",
                query=query,
                customer_location=location,
                now=timestamp,
            )

            print("=" * 60)
            print("TWIGGY GENIE - MENU DISCOVERY")
            print("=" * 60)

            print(
                "Restaurant:",
                result.restaurant_name,
            )
            print(
                "Restaurant ID:",
                result.restaurant_id,
            )
            print(
                "Availability:",
                result.availability.reason,
            )
            print(
                "Simulated time:",
                timestamp.isoformat(),
            )
            print(
                "Matching dishes:",
                result.pagination.total,
            )

            for index, dish in enumerate(
                result.items,
                start=1,
            ):
                print()
                print(f"{index}. {dish.name} ({dish.id})")
                print(
                    f"   Price: INR "
                    f"{dish.price_paise // 100}."
                    f"{dish.price_paise % 100:02d}"
                )
                print("   Diet:", dish.veg_type)
                print(
                    "   Jain friendly:",
                    dish.jain_friendly,
                )
                print(
                    "   Spice level:",
                    dish.spice_level,
                )
                print("   Rating:", dish.rating)
                print(
                    "   Declared allergens:",
                    ", ".join(dish.allergens) or "None declared",
                )
                print(
                    "   Allergen metadata:",
                    dish.allergen_metadata_status,
                )
                print(
                    "   Preparation:",
                    dish.prep_minutes,
                    "minutes",
                )

                if dish.delivery_estimate is not None:
                    print(
                        "   Estimated ETA:",
                        dish.delivery_estimate.eta_minutes,
                        "minutes",
                    )

            violations = {
                "diet": sum(dish.veg_type != "veg" for dish in result.items),
                "allergen": sum("peanut" in dish.allergens for dish in result.items),
                "unknown_allergen_metadata": sum(
                    dish.allergen_metadata_status != "known" for dish in result.items
                ),
                "price": sum(dish.price_paise > 30000 for dish in result.items),
                "spice": sum(dish.spice_level < 3 for dish in result.items),
                "eta": sum(
                    dish.delivery_estimate is None
                    or dish.delivery_estimate.eta_minutes > 30
                    for dish in result.items
                ),
                "restaurant": sum(
                    dish.restaurant_id != "R109" for dish in result.items
                ),
            }

            print()
            print("-" * 60)
            print("CONSTRAINT VERIFICATION")

            for name, count in violations.items():
                print(f"{name}: {count}")

            print(
                "Total violations:",
                sum(violations.values()),
            )

            print()
            print("STRUCTURED RESPONSE")
            print(result.model_dump_json(indent=2))

            if any(violations.values()):
                raise RuntimeError("Menu constraint verification failed.")

            if not result.items:
                raise RuntimeError("Expected matching menu items.")

            print()
            print("[PASS] Menu constraints verified.")

    finally:
        database.dispose()


if __name__ == "__main__":
    main()
