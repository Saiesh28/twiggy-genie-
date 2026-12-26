from math import asin, cos, radians, sin, sqrt

from backend.app.core.config import get_settings

CITY_ANCHORS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 coordinates, in kilometers."""
    phi1, phi2 = radians(lat1), radians(lat2)
    delta_phi = radians(lat2 - lat1)
    delta_lambda = radians(lon2 - lon1)
    value = sin(delta_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(delta_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(min(1.0, sqrt(value)))


def estimate_delivery_eta(
    prep_minutes: int | float | None,
    restaurant_latitude: float | None,
    restaurant_longitude: float | None,
    delivery_latitude: float | None = None,
    delivery_longitude: float | None = None,
    city: str | None = None,
    average_speed_kmh: float | None = None,
) -> tuple[int, float]:
    """Return (total ETA minutes, straight-line distance km) with a 1.25 road factor."""
    if average_speed_kmh is None:
        average_speed_kmh = get_settings().average_travel_speed_kmh
    if average_speed_kmh <= 0:
        raise ValueError("average_speed_kmh must be greater than zero")
    if restaurant_latitude is None or restaurant_longitude is None:
        distance_km = 0.0
    else:
        if delivery_latitude is None or delivery_longitude is None:
            anchor = CITY_ANCHORS.get(city or "")
            if anchor is None:
                distance_km = 0.0
            else:
                delivery_latitude, delivery_longitude = anchor
                distance_km = haversine_km(
                    restaurant_latitude, restaurant_longitude, delivery_latitude, delivery_longitude
                )
        else:
            distance_km = haversine_km(
                restaurant_latitude, restaurant_longitude, delivery_latitude, delivery_longitude
            )
    travel_minutes = (distance_km * 1.25 / average_speed_kmh) * 60
    return max(0, int(round((prep_minutes or 0) + travel_minutes))), distance_km
