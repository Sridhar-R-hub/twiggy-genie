"""Typed contracts for restaurant discovery and menu retrieval."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]

VegType = Literal["veg", "egg", "nonveg"]

AllergenType = Literal[
    "dairy",
    "gluten",
    "soy",
    "peanut",
    "tree_nut",
    "egg",
    "shellfish",
]

CityType = Literal[
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
]

AllergenMetadataStatus = Literal["known", "unknown"]

LocationSource = Literal["delivery_address", "city_center"]

AvailabilityReason = Literal[
    "open",
    "catalog_closed",
    "outside_operating_hours",
    "invalid_operating_hours",
]

RestaurantSort = Literal[
    "recommended",
    "rating",
    "price",
    "distance",
    "eta",
]

MenuSort = Literal[
    "recommended",
    "rating",
    "price_asc",
    "price_desc",
    "prep_time",
]

RankingModeValue = Literal["legacy", "balanced", "budget", "express", "quality"]

RankingStrategy = Literal["auto", "legacy", "balanced", "budget", "express", "quality"]

UnitScore = Annotated[Decimal, Field(ge=0, le=1, allow_inf_nan=False)]

NonEmptyText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=200,
    ),
]

RestaurantId = Annotated[
    str,
    StringConstraints(pattern=r"^R[0-9]{3}$"),
]

DishId = Annotated[
    str,
    StringConstraints(pattern=r"^D[0-9]{4}$"),
]

MoneyPaise = Annotated[
    int,
    Field(ge=0, le=9_223_372_036_854_775_807),
]

PositiveMoneyPaise = Annotated[
    int,
    Field(gt=0, le=9_223_372_036_854_775_807),
]

Rating = Annotated[
    Decimal,
    Field(ge=0, le=5, allow_inf_nan=False),
]

Latitude = Annotated[
    float,
    Field(ge=-90, le=90, allow_inf_nan=False),
]

Longitude = Annotated[
    float,
    Field(ge=-180, le=180, allow_inf_nan=False),
]

SpiceLevel = Annotated[int, Field(ge=0, le=5)]

PriceBand = Annotated[int, Field(ge=1, le=4)]


class CatalogModel(BaseModel):
    """Reject unexpected fields in catalog contracts."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class Coordinates(CatalogModel):
    """Validated geographic coordinates."""

    latitude: Latitude
    longitude: Longitude


class PaginationQuery(CatalogModel):
    """Bounded pagination parameters."""

    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10_000)


class FoodFilters(CatalogModel):
    """Shared filters for restaurant and dish discovery."""

    diet: DietType | None = None

    exclude_allergens: list[AllergenType] = Field(
        default_factory=list,
        max_length=7,
    )

    min_price_paise: MoneyPaise | None = None
    max_price_paise: MoneyPaise | None = None

    min_spice_level: SpiceLevel | None = None
    max_spice_level: SpiceLevel | None = None

    min_dish_rating: Rating | None = None

    max_prep_minutes: int | None = Field(
        default=None,
        ge=1,
        le=180,
    )

    @field_validator("exclude_allergens", mode="before")
    @classmethod
    def normalize_allergens(cls, value: object) -> object:
        """Normalize canonical allergen names."""
        if isinstance(value, list):
            return [
                item.strip().lower() if isinstance(item, str) else item
                for item in value
            ]
        return value

    @field_validator("exclude_allergens")
    @classmethod
    def validate_unique_allergens(
        cls,
        value: list[AllergenType],
    ) -> list[AllergenType]:
        """Reject duplicate allergen filters."""
        if len(value) != len(set(value)):
            raise ValueError("Duplicate allergens are not allowed.")
        return sorted(value)

    @model_validator(mode="after")
    def validate_ranges(self) -> "FoodFilters":
        """Reject contradictory price and spice ranges."""
        if (
            self.min_price_paise is not None
            and self.max_price_paise is not None
            and self.min_price_paise > self.max_price_paise
        ):
            raise ValueError("Minimum price cannot exceed maximum price.")

        if (
            self.min_spice_level is not None
            and self.max_spice_level is not None
            and self.min_spice_level > self.max_spice_level
        ):
            raise ValueError("Minimum spice level cannot exceed maximum spice level.")

        return self


class RestaurantSearchQuery(PaginationQuery, FoodFilters):
    """Validated restaurant discovery request."""

    city: CityType | None = None
    cuisine: NonEmptyText | None = None
    query: NonEmptyText | None = None

    min_restaurant_rating: Rating | None = None
    max_price_band: PriceBand | None = None

    open_only: bool = True

    max_distance_km: float | None = Field(
        default=None,
        gt=0,
        le=100,
    )

    max_eta_minutes: int | None = Field(
        default=None,
        ge=1,
        le=240,
    )

    sort_by: RestaurantSort = "recommended"
    ranking_mode: RankingStrategy = "auto"

    @field_validator("city", mode="before")
    @classmethod
    def normalize_city(cls, value: object) -> object:
        """Accept case-insensitive supported city names."""
        if not isinstance(value, str):
            return value

        cities = {
            "bengaluru": "Bengaluru",
            "bangalore": "Bengaluru",
            "mumbai": "Mumbai",
            "delhi": "Delhi",
            "hyderabad": "Hyderabad",
            "chennai": "Chennai",
            "pune": "Pune",
        }

        normalized = value.strip().casefold()
        return cities.get(normalized, value.strip())


class MenuQuery(PaginationQuery, FoodFilters):
    """Validated menu retrieval request."""

    query: NonEmptyText | None = None

    max_eta_minutes: int | None = Field(
        default=None,
        ge=1,
        le=240,
    )

    sort_by: MenuSort = "recommended"
    ranking_mode: RankingStrategy = "auto"


class RestaurantAvailability(CatalogModel):
    """Effective restaurant availability."""

    is_open: bool
    reason: AvailabilityReason

    @model_validator(mode="after")
    def validate_consistency(self) -> "RestaurantAvailability":
        if self.is_open != (self.reason == "open"):
            raise ValueError("Availability status and reason disagree.")
        return self


class DeliveryEstimate(CatalogModel):
    """Estimated delivery information, not a delivery guarantee."""

    distance_km: float = Field(ge=0)
    travel_minutes: int = Field(ge=0)
    prep_minutes: int = Field(gt=0)
    eta_minutes: int = Field(gt=0)
    location_source: LocationSource

    @model_validator(mode="after")
    def validate_eta(self) -> "DeliveryEstimate":
        if self.eta_minutes != self.prep_minutes + self.travel_minutes:
            raise ValueError("ETA must equal preparation time plus travel time.")
        return self


class RankingWeightBreakdown(CatalogModel):
    """Weights used by the selected SmartRank strategy."""

    model_config = ConfigDict(from_attributes=True)

    quality: UnitScore
    affordability: UnitScore
    speed: UnitScore

    @model_validator(mode="after")
    def validate_weights(self) -> "RankingWeightBreakdown":
        if self.quality + self.affordability + self.speed != Decimal("1"):
            raise ValueError("Ranking weights must sum to one.")
        return self


class RankingExplanation(CatalogModel):
    """Deterministic score breakdown for recommended results only."""

    model_config = ConfigDict(from_attributes=True)

    mode: RankingModeValue
    weights: RankingWeightBreakdown
    quality_score: UnitScore
    affordability_score: UnitScore
    speed_score: UnitScore
    total_score: UnitScore
    score_out_of_100: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    reasons: tuple[NonEmptyText, ...]
    version: NonEmptyText

    @model_validator(mode="after")
    def validate_display_score(self) -> "RankingExplanation":
        expected = (self.total_score * Decimal("100")).quantize(Decimal("0.01"))
        if self.score_out_of_100 != expected:
            raise ValueError("Ranking display score disagrees with total score.")
        return self


class RestaurantSummary(CatalogModel):
    """Allowlisted restaurant information for API and MCP consumers."""

    id: RestaurantId
    name: NonEmptyText
    city: CityType
    cuisine: NonEmptyText
    rating: Rating
    price_band: PriceBand
    open_hours: NonEmptyText

    availability: RestaurantAvailability

    matching_dish_count: int = Field(ge=0)

    min_matching_price_paise: PositiveMoneyPaise | None = None

    delivery_estimate: DeliveryEstimate | None = None
    ranking: RankingExplanation | None = None


class DishSummary(CatalogModel):
    """Allowlisted menu item with explicit food safety metadata."""

    id: DishId
    restaurant_id: RestaurantId

    name: NonEmptyText
    veg_type: VegType
    jain_friendly: bool
    spice_level: SpiceLevel

    price_paise: PositiveMoneyPaise
    prep_minutes: int = Field(gt=0)
    rating: Rating

    allergens: list[AllergenType] = Field(max_length=7)
    allergen_metadata_status: AllergenMetadataStatus

    delivery_estimate: DeliveryEstimate | None = None
    ranking: RankingExplanation | None = None

    @field_validator("allergens")
    @classmethod
    def validate_allergens(
        cls,
        value: list[AllergenType],
    ) -> list[AllergenType]:
        if len(value) != len(set(value)):
            raise ValueError("Duplicate dish allergens are not allowed.")
        return sorted(value)


class PageMetadata(CatalogModel):
    """Consistent pagination metadata."""

    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    has_more: bool

    @model_validator(mode="after")
    def validate_has_more(self) -> "PageMetadata":
        expected = self.offset + self.limit < self.total
        if self.has_more != expected:
            raise ValueError("Invalid pagination continuation state.")
        return self


class RestaurantSearchResponse(CatalogModel):
    """Paginated restaurant search results."""

    items: list[RestaurantSummary]
    pagination: PageMetadata


class MenuResponse(CatalogModel):
    """Restaurant menu and effective availability."""

    restaurant_id: RestaurantId
    restaurant_name: NonEmptyText
    availability: RestaurantAvailability

    items: list[DishSummary]
    pagination: PageMetadata

    @model_validator(mode="after")
    def validate_restaurant_ownership(self) -> "MenuResponse":
        if any(item.restaurant_id != self.restaurant_id for item in self.items):
            raise ValueError("Menu contains a dish from another restaurant.")
        return self
