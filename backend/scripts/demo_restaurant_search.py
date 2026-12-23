"""Read-only demonstration of restaurant discovery."""

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.app.core.config import get_settings
from backend.app.db.session import DatabaseManager
from backend.app.schemas.catalog import RestaurantSearchQuery
from backend.app.services.geospatial import resolve_delivery_location
from backend.app.services.restaurant_search import search_restaurants


def main() -> None:
    database = DatabaseManager(get_settings())

    try:
        location = resolve_delivery_location(city="Bengaluru")

        query = RestaurantSearchQuery(
            city="Bengaluru",
            diet="veg",
            exclude_allergens=["peanut"],
            max_price_paise=30000,
            max_eta_minutes=30,
            min_spice_level=3,
            open_only=True,
            sort_by="recommended",
            limit=5,
        )

        # Fixed timestamp for reproducible demonstrations.
        # Production requests must use the server clock.
        timestamp = datetime(
            2026,
            12,
            23,
            19,
            0,
            tzinfo=ZoneInfo("Asia/Kolkata"),
        )

        with database.session() as session:
            result = search_restaurants(
                session,
                query=query,
                customer_location=location,
                now=timestamp,
            )

            print("=" * 60)
            print("TWIGGY GENIE - RESTAURANT DISCOVERY")
            print("=" * 60)

            print("City:", location.city)
            print("Diet:", query.diet)
            print("Excluded allergens:", query.exclude_allergens)
            print("Maximum dish price: INR 300")
            print("Maximum estimated ETA: 30 minutes")
            print("Minimum spice level: 3")
            print("Simulated time:", timestamp.isoformat())
            print("Location source:", location.source)

            print("-" * 60)

            print(
                "Matching restaurants:",
                result.pagination.total,
            )

            for index, restaurant in enumerate(
                result.items,
                start=1,
            ):
                print()
                print(f"{index}. {restaurant.name} ({restaurant.id})")
                print("   Cuisine:", restaurant.cuisine)
                print("   Rating:", restaurant.rating)
                print(
                    "   Matching dishes:",
                    restaurant.matching_dish_count,
                )

                price = restaurant.min_matching_price_paise

                if price is not None:
                    print(f"   Starting price: INR {price // 100}.{price % 100:02d}")

                estimate = restaurant.delivery_estimate

                if estimate is not None:
                    print(f"   Distance: {estimate.distance_km:.2f} km")
                    print(
                        "   Fastest estimated ETA:",
                        estimate.eta_minutes,
                        "minutes",
                    )

                print(
                    "   Availability:",
                    restaurant.availability.reason,
                )

            print()
            print("-" * 60)
            print(
                "More results:",
                result.pagination.has_more,
            )

            print()
            print("STRUCTURED RESPONSE")
            print(result.model_dump_json(indent=2))

    finally:
        database.dispose()


if __name__ == "__main__":
    main()
