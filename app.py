
from flask import (
    Flask, render_template, request, jsonify,
    redirect, url_for
)
import requests
import os
import sqlite3
import re
import hashlib
import time
import threading
from dotenv import load_dotenv

# APP SETUP
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, ".env")
load_dotenv(ENV_FILE, override=True)


app = Flask(__name__,
            template_folder="templates",
            static_folder="static"
)

# Identify this app when using OpenStreetMap public services.
# Set OSM_CONTACT in your environment to a project contact email if available.
HEADERS = {
    "User-Agent": (
        "SmartTravelPlanner/1.0 "
        f"(contact: {os.getenv('OSM_CONTACT', 'configure-OSM_CONTACT')})"
    )
}
NOMINATIM_URL = "https://nominatim.openstreetmap.org"
_nominatim_lock = threading.Lock()
_last_nominatim_request = 0.0


def nominatim_get(endpoint, params):
    """Respect the public Nominatim limit of at most one request per second."""
    global _last_nominatim_request
    with _nominatim_lock:
        wait = 1.05 - (time.monotonic() - _last_nominatim_request)
        if wait > 0:
            time.sleep(wait)
        response = requests.get(
            f"{NOMINATIM_URL}/{endpoint}",
            params=params,
            headers=HEADERS,
            timeout=20,
        )
        _last_nominatim_request = time.monotonic()
    response.raise_for_status()
    return response


# Public Overpass instances. If one is busy or unavailable, try the next.
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

# DATABASE SETUP
DATABASE = os.path.join(BASE_DIR, "database", "travel.db")
os.makedirs(os.path.dirname(DATABASE), exist_ok=True)


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS packages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            package_name TEXT NOT NULL,
            destination TEXT NOT NULL,
            travel_date TEXT DEFAULT '',
            days INTEGER DEFAULT 1,
            travel_type TEXT DEFAULT '',
            budget REAL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS package_places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            package_id INTEGER NOT NULL,
            place_id TEXT DEFAULT '',
            place_name TEXT NOT NULL,
            address TEXT DEFAULT '',
            image TEXT DEFAULT '',
            latitude REAL,
            longitude REAL,
            category TEXT DEFAULT '',
            FOREIGN KEY (package_id)
                REFERENCES packages(id)
                ON DELETE CASCADE,
            UNIQUE(package_id, place_name, address)
        )
    """)


    conn.execute("""
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            package_id INTEGER NOT NULL,
            traveller_name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            travellers INTEGER NOT NULL CHECK (travellers >= 1),
            price_per_person REAL NOT NULL,
            total_amount REAL NOT NULL,
            booked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (package_id) REFERENCES packages(id) ON DELETE CASCADE
        )
    """)

    # Public feedback shared across all visitors of this website.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            message TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()


init_db()


# INTEREST CATEGORIES
INTEREST_CONFIG = {
    "nature": {
        "title": "🌿 Nature",
        "categories": (
            "leisure.park,leisure.park.garden,"
            "natural.forest,natural.coastal,natural.mountain"
        ),
        "keyword": "nature park",
        "image": (
            "https://images.unsplash.com/photo-1441974231531-c6227db76b6e"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "food": {
        "title": "🍴 Food",
        "categories": (
            "catering.restaurant,catering.cafe,"
            "catering.fast_food,catering.food_court"
        ),
        "keyword": "restaurant food",
        "image": (
            "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "historical": {
        "title": "🏛️ Historical",
        "categories": "tourism.sights,building.historic",
        "keyword": "historic monument",
        "image": (
            "https://images.unsplash.com/photo-1464822759023-fed622ff2c3b"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "beach": {
        "title": "🏖️ Beach",
        "categories": "beach,natural.coastal,tourism.attraction",
        "keyword": "beach",
        "image": (
            "https://images.unsplash.com/photo-1507525428034-b723cf961d3e"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "shopping": {
        "title": "🛍️ Shopping",
        "categories": "commercial.shopping_mall,commercial.marketplace",
        "keyword": "shopping mall",
        "image": (
            "https://images.unsplash.com/photo-1441986300917-64674bd600d8"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "entertainment": {
        "title": "🎡 Entertainment",
        "categories": "entertainment,activity",
        "keyword": "entertainment",
        "image": (
            "https://images.unsplash.com/photo-1492684223066-81342ee5ff30"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "adventure": {
        "title": "🧗 Adventure",
        "categories": "tourism.attraction,leisure.park",
        "keyword": "adventure hiking",
        "image": (
            "https://images.unsplash.com/photo-1551632811-561732d1e306"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },
    "photography": {
        "title": "📸 Photography",
        "categories": (
            "tourism.attraction.viewpoint,tourism.attraction,"
            "natural.coastal,natural.forest,leisure.park"
        ),
        "keyword": "scenic landscape",
        "image": (
            "https://images.unsplash.com/photo-1470770841072-f978cf4d019e"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    }
}

# GEOCODING (OpenStreetMap Nominatim)

def _address_parts(result):
    """Return a consistent address dictionary from a Nominatim result."""
    address = result.get("address") or {}
    country = clean_text(address.get("country"))
    city = (
        clean_text(address.get("city"))
        or clean_text(address.get("town"))
        or clean_text(address.get("village"))
        or clean_text(address.get("municipality"))
        or clean_text(address.get("county"))
    )
    state = (
        clean_text(address.get("state"))
        or clean_text(address.get("state_district"))
        or clean_text(address.get("region"))
    )
    return city, state, country


def _normalize_geocode_result(item):
    city, state, country = _address_parts(item)
    name = clean_text(item.get("name"))
    address = clean_text(item.get("display_name"))
    result_type = clean_text(
        item.get("addresstype") or item.get("type") or item.get("class")
    ).casefold()

    # Nominatim's display_name is usually a full address. Use the most
    # meaningful locality as the visible destination name when possible.
    if not name:
        name = city or clean_text(item.get("display_name", "").split(",")[0])

    return {
        "name": name,
        "formatted": address,
        "city": city,
        "state": state,
        "country": country,
        "lat": item.get("lat"),
        "lon": item.get("lon"),
        "result_type": result_type,
        "osm_type": item.get("osm_type"),
        "osm_id": item.get("osm_id"),
        # Nominatim bounding box order: south, north, west, east.
        "boundingbox": item.get("boundingbox"),
    }


def geocode_destination(place, limit=5):
    """Search a destination with OpenStreetMap Nominatim."""
    original_place = clean_text(place)
    if original_place.casefold() in {"thanjavur", "tanjore"}:
        place = "Thanjavur, Tamil Nadu, India"

    response = nominatim_get("search", {
        "q": place,
        "format": "jsonv2",
        "addressdetails": 1,
        "namedetails": 1,
        "limit": limit,
        "accept-language": "en",
    })
    return [
        _normalize_geocode_result(item)
        for item in response.json()
    ]


# LOCATION HELPERS

def clean_text(value):
    if isinstance(value, str):
        return value.strip()
    return ""


def get_city(result):
    # Normalized search/place records already expose city.
    city = clean_text(result.get("city"))
    if city:
        return city
    address = result.get("address") or {}
    country = clean_text(address.get("country"))
    for key in ("city", "town", "village", "municipality", "county", "locality"):
        value = clean_text(address.get(key))
        if value and value.casefold() != country.casefold():
            return value
    return ""


def get_state(result):
    state = clean_text(result.get("state"))
    if state:
        return state
    address = result.get("address") or {}
    return (
        clean_text(address.get("state"))
        or clean_text(address.get("state_district"))
        or clean_text(address.get("region"))
    )


def select_best_result(results, original_query):
    if not results:
        return None

    query = clean_text(original_query).casefold()
    if query in {"thanjavur", "tanjore"}:
        query = "thanjavur"

    exact_matches = [
        item for item in results
        if any(
            clean_text(value).casefold() == query
            for value in (
                item.get("name"),
                item.get("city"),
                item.get("formatted"),
            )
            if clean_text(value)
        )
    ]
    candidates = exact_matches or results

    if query == "thanjavur":
        tamil_nadu_matches = [
            item for item in candidates
            if clean_text(item.get("state")).casefold() == "tamil nadu"
            and clean_text(item.get("country")).casefold() == "india"
        ]
        if tamil_nadu_matches:
            candidates = tamil_nadu_matches

    locality_types = {
        "city", "town", "village", "municipality", "suburb",
        "district", "locality", "administrative",
    }
    for item in candidates:
        if (
            clean_text(item.get("result_type")).casefold() in locality_types
            and get_city(item)
        ):
            return item

    for item in candidates:
        if get_city(item).casefold() == query:
            return item

    return candidates[0]


def make_destination_data(result, original_query):
    city = get_city(result)
    state = get_state(result)
    country = clean_text(result.get("country"))
    result_type = clean_text(result.get("result_type")).casefold()
    name = (
        clean_text(result.get("name"))
        or city or state or country or original_query
    )

    if result_type == "country":
        city = name or country
        state = "Not applicable"

    return {
        "name": name,
        "formatted": clean_text(result.get("formatted")) or original_query,
        "city": city or name or clean_text(original_query) or "Not available",
        "state": state or "Not available",
        "country": country or "Not available",
        "latitude": result.get("lat"),
        "longitude": result.get("lon"),
    }


# NEXT PART STARTS WITH IMAGE SEARCH

# IMAGE SEARCH

def get_place_image(place_name, destination, keyword, avoid_urls=None):
    """Find a relevant, place-specific photo on Wikimedia Commons.

    Several query variations are tried. Results are filtered using the
    place name so an unrelated destination/stock image is not displayed.
    """
    place_name = clean_text(place_name)
    destination = clean_text(destination)

    if not place_name:
        return {"image": "", "source": ""}

    avoided = set(avoid_urls or [])
    search_queries = [
        f'"{place_name}" "{destination}"'.strip(),
        f'"{place_name}"'.strip(),
        f'{place_name} {destination}'.strip(),
    ]

    commons_headers = {
        **HEADERS,
        "Accept": "application/json",
    }

    # Ignore very short words because they often match unrelated filenames.
    place_words = {
        word.casefold()
        for word in re.findall(r"[a-zA-Z0-9]+", place_name)
        if len(word) > 2
    }

    for search_text in search_queries:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": search_text,
            "gsrnamespace": 6,
            "gsrlimit": 15,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiurlwidth": 1000,
        }

        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params=params,
                headers=commons_headers,
                timeout=12,
            )
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages") or {}
        except (requests.RequestException, ValueError) as error:
            print(f"Wikimedia image search failed for {place_name!r}: {error}")
            continue

        candidates = []
        for page in pages.values():
            title = clean_text(page.get("title")).casefold()
            if not title:
                continue

            matching_words = sum(1 for word in place_words if word in title)
            # Do not show a photo whose filename has no connection to the place.
            if place_words and matching_words == 0:
                continue

            info_list = page.get("imageinfo") or []
            if not info_list:
                continue

            info = info_list[0]
            image_url = info.get("thumburl") or info.get("url") or ""
            if not image_url or image_url in avoided:
                continue
            if not image_url.lower().split("?", 1)[0].endswith(
                (".jpg", ".jpeg", ".png", ".webp")
            ):
                continue

            candidates.append((
                matching_words,
                image_url,
                info.get("descriptionurl", ""),
            ))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, image_url, source_url = candidates[0]
            return {"image": image_url, "source": source_url}

    print(f"No matching Wikimedia Commons photo found for {place_name!r}.")
    return {"image": "", "source": ""}


# SEARCH PLACES NEAR DESTINATION

def search_places(latitude, longitude, categories, destination, keyword):
    """Find named places in the searched destination and filter by interest."""
    if latitude is None or longitude is None:
        return []

    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        return []

    key = clean_text(keyword).casefold()

    # Interest-specific OpenStreetMap tags. Avoid treating every attraction,
    # sports centre or ordinary shop as a match for an unrelated interest.
    if "food" in key or "restaurant" in key:
        filters = ['["amenity"~"^(restaurant|cafe|fast_food|food_court|ice_cream)$"]']
        allowed = {"amenity": {"restaurant", "cafe", "fast_food", "food_court", "ice_cream"}}
    elif "beach" in key:
        filters = ['["natural"="beach"]', '["leisure"="beach_resort"]', '["sport"="surfing"]']
        allowed = {"natural": {"beach"}, "leisure": {"beach_resort"}, "sport": {"surfing"}}
    elif "historic" in key or "monument" in key:
        filters = ['["historic"]', '["tourism"~"^(museum|gallery)$"]', '["heritage"]']
        allowed = {"historic": None, "tourism": {"museum", "gallery"}, "heritage": None}
    elif "shopping" in key:
        filters = ['["shop"~"^(mall|department_store|shopping_centre)$"]', '["amenity"="marketplace"]', '["shop"~"^(clothes|supermarket|gift|jewelry|shoes)$"]']
        allowed = {"shop": {"mall", "department_store", "shopping_centre", "clothes", "supermarket", "gift", "jewelry", "shoes"}, "amenity": {"marketplace"}}
    elif "entertainment" in key:
        filters = ['["amenity"~"^(cinema|theatre|arts_centre|nightclub)$"]', '["leisure"~"^(water_park|amusement_arcade|bowling_alley|escape_game|miniature_golf)$"]', '["tourism"="theme_park"]']
        allowed = {"amenity": {"cinema", "theatre", "arts_centre", "nightclub"}, "leisure": {"water_park", "amusement_arcade", "bowling_alley", "escape_game", "miniature_golf"}, "tourism": {"theme_park"}}
    elif "adventure" in key or "hiking" in key:
        filters = ['["sport"~"^(climbing|surfing|diving|paragliding)$"]', '["route"="hiking"]', '["natural"~"^(peak|cave|waterfall|cliff)$"]', '["leisure"="water_park"]']
        allowed = {"sport": {"climbing", "surfing", "diving", "paragliding"}, "route": {"hiking"}, "natural": {"peak", "cave", "waterfall", "cliff"}, "leisure": {"water_park"}}
    elif "nature" in key or "scenic" in key:
        filters = ['["leisure"~"^(park|nature_reserve)$"]', '["natural"~"^(wood|forest|water|peak|waterfall|wetland|beach)$"]', '["tourism"="viewpoint"]']
        allowed = {"leisure": {"park", "nature_reserve"}, "natural": {"wood", "forest", "water", "peak", "waterfall", "wetland", "beach"}, "tourism": {"viewpoint"}}
    else:
        return []

    def matches_interest(tags):
        for tag, values in allowed.items():
            value = clean_text(tags.get(tag)).casefold()
            if tag in tags and (values is None or value in values):
                return True
        return False

    # Prefer the actual searched area's Nominatim bounding box. This works
    # for cities, towns, districts and states instead of assuming every
    # destination is a 50-km circle around its centre point.
    bbox_clause = None
    try:
        geo_results = geocode_destination(destination, limit=5)
        best = select_best_result(geo_results, destination)
        if best:
            bbox = best.get("boundingbox") or []
            if len(bbox) == 4:
                south, north, west, east = map(float, bbox)
                if south < north and west < east:
                    bbox_clause = f"({south},{west},{north},{east})"
    except (requests.RequestException, ValueError, TypeError) as error:
        print("Could not get destination boundary; using nearby radius:", error)

    selectors = []
    for tag_filter in filters:
        if bbox_clause:
            selectors.append(f'nwr{bbox_clause}{tag_filter}["name"];')
        else:
            selectors.append(f'nwr(around:50000,{latitude},{longitude}){tag_filter}["name"];')

    query = "[out:json][timeout:45];(" + "".join(selectors) + ");out center tags;"
    elements = []
    last_error = None

    for server in OVERPASS_URLS:
        try:
            response = requests.post(server, data={"data": query}, headers=HEADERS, timeout=60)
            response.raise_for_status()
            elements = response.json().get("elements", [])
            last_error = None
            break
        except (requests.RequestException, ValueError) as error:
            last_error = error
            print(f"Overpass server failed ({server}): {error}")

    # If Overpass fails or returns no matching entries, use Nominatim search.
    if last_error or not any(matches_interest(e.get("tags") or {}) for e in elements):
        try:
            fallback = nominatim_get("search", {
                "q": f"{clean_text(keyword)} in {clean_text(destination)}",
                "format": "jsonv2", "addressdetails": 1,
                "namedetails": 1, "limit": 30, "accept-language": "en"
            }).json()
            for item in fallback:
                osm_type = clean_text(item.get("osm_type")).lower()
                osm_id = item.get("osm_id")
                name = clean_text(item.get("name")) or clean_text(item.get("display_name", "").split(",")[0])
                if osm_type not in {"node", "way", "relation"} or not osm_id or not name:
                    continue
                cls = clean_text(item.get("class")).casefold()
                typ = clean_text(item.get("type")).casefold()
                mapped = {cls: typ} if cls else {}
                if cls in {"amenity", "shop", "leisure", "natural", "historic", "tourism", "sport", "route"}:
                    mapped[cls] = typ
                if not matches_interest(mapped):
                    continue
                lat, lon = item.get("lat"), item.get("lon")
                if lat is None or lon is None:
                    continue
                address = item.get("address") or {}
                elements.append({
                    "type": osm_type, "id": osm_id,
                    "lat": float(lat), "lon": float(lon),
                    "tags": {
                        "name": name, **mapped,
                        "addr:city": address.get("city") or address.get("town") or address.get("village", ""),
                        "addr:state": address.get("state", ""),
                        "addr:country": address.get("country", "")
                    }
                })
        except (requests.RequestException, ValueError, TypeError) as error:
            print("Nominatim place fallback failed:", error)

    generic_names = {"park", "restaurant", "cafe", "shop", "mall", "playground", "attraction", "tourist attraction", "market"}
    places = []
    seen_ids, seen_names, seen_coords = set(), set(), set()

    for element in elements:
        tags = element.get("tags") or {}
        if not matches_interest(tags):
            continue
        name = clean_text(tags.get("name"))
        if not name or name.casefold() in generic_names:
            continue

        osm_type, osm_id = clean_text(element.get("type")), element.get("id")
        if not osm_type or not osm_id:
            continue
        place_id = f"{osm_type}:{osm_id}"
        if place_id in seen_ids:
            continue

        center = element.get("center") or element
        lat, lon = center.get("lat"), center.get("lon")
        if lat is None or lon is None:
            continue
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            continue

        # When a bounding box is known, ensure each returned feature lies
        # inside it. This prevents nearby places outside the chosen area.
        if bbox_clause:
            if not (south <= lat <= north and west <= lon <= east):
                continue
        else:
            # Fallback radius check when no destination boundary is available.
            from math import radians, sin, cos, sqrt, atan2
            r = 6371
            p1, p2 = radians(latitude), radians(lat)
            dp = radians(lat - latitude)
            dl = radians(lon - longitude)
            a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
            distance = 2 * r * atan2(sqrt(a), sqrt(1 - a))
            if distance > 50:
                continue

        coord_key = (round(lat, 4), round(lon, 4))
        normalized_name = re.sub(r"[^a-z0-9]+", " ", name.casefold()).strip()
        if normalized_name in seen_names or coord_key in seen_coords:
            continue

        category = next((f"{tag}={value}" for tag, value in tags.items() if tag in allowed and value), "OpenStreetMap place")
        address_parts = [
            clean_text(tags.get("addr:street")),
            clean_text(tags.get("addr:city") or tags.get("addr:town")),
            clean_text(tags.get("addr:state")),
            clean_text(tags.get("addr:country"))
        ]
        address = ", ".join(part for part in address_parts if part) or clean_text(destination)

        media_image = clean_text(tags.get("image"))
        image_source = ""
        if not media_image:
            image_data = get_place_image(name, destination, keyword)
            media_image = image_data.get("image", "")
            image_source = image_data.get("source", "")

        seen_ids.add(place_id)
        seen_names.add(normalized_name)
        seen_coords.add(coord_key)
        places.append({
            "name": name, "address": address,
            "city": clean_text(tags.get("addr:city") or tags.get("addr:town")) or clean_text(destination),
            "state": clean_text(tags.get("addr:state")),
            "country": clean_text(tags.get("addr:country")),
            "latitude": lat, "longitude": lon,
            "place_id": place_id, "category": category,
            "image": media_image, "image_source": image_source
        })
        if len(places) >= 15:
            break

    print(f"OSM search destination={destination!r}, interest={keyword!r}: {len(places)} matches")
    return places


# NEXT PART STARTS WITH FLASK ROUTES

# HOME

@app.route("/")
def home():
    return render_template("index.html")


# ABOUT PAGE

@app.route("/about")
def about():
    return render_template("about.html")


# ==================================================
# FEEDBACK PAGE - ALL VISITORS CAN READ PUBLIC FEEDBACK
# ==================================================

@app.route("/feedback", methods=["GET", "POST"])
def feedback():
    error = None
    success = request.args.get("success", "")

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        message = request.form.get("message", "").strip()

        try:
            rating = int(request.form.get("rating", "0"))
        except (TypeError, ValueError):
            rating = 0

        if not name or not email or not message:
            error = "Please fill in all fields."
        elif len(name) > 80 or len(email) > 254 or len(message) > 2000:
            error = "Please keep your name, email and feedback within the allowed length."
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            error = "Please enter a valid email address."
        elif rating < 1 or rating > 5:
            error = "Please select a rating from 1 to 5."
        else:
            conn = get_db()
            try:
                conn.execute(
                    """
                    INSERT INTO feedback (name, email, rating, message)
                    VALUES (?, ?, ?, ?)
                    """,
                    (name, email, rating, message)
                )
                conn.commit()
            finally:
                conn.close()

            return redirect(url_for("feedback", success="Your feedback was submitted successfully."))

    conn = get_db()
    try:
        # Email is deliberately not sent to the template or shown publicly.
        feedbacks = conn.execute(
            """
            SELECT id, name, rating, message, created_at
            FROM feedback
            ORDER BY id DESC
            """
        ).fetchall()
    finally:
        conn.close()

    return render_template(
        "feedback.html",
        feedbacks=feedbacks,
        error=error,
        success=success
    )


# DESTINATIONS PAGE

@app.route("/destinations")
def destinations():
    return render_template("destinations.html")


# DESTINATION SEARCH API

@app.route("/search-destination", methods=["GET"])
def search_destination():
    place = request.args.get("q", "").strip()
    if not place:
        return jsonify({"results": [], "error": "Please enter a destination."}), 400

    try:
        results_data = geocode_destination(place, limit=5)
        results = []
        for item in results_data:
            result_type = clean_text(item.get("result_type")).casefold()
            country_name = clean_text(item.get("country")) or "Not available"
            city_name = get_city(item)
            state_name = get_state(item)
            if result_type == "country":
                city_name = clean_text(item.get("name")) or country_name
                state_name = "Not applicable"

            results.append({
                "name": clean_text(item.get("name")) or city_name or country_name or place,
                "address": clean_text(item.get("formatted")) or place,
                "city": city_name or "Not available",
                "state": state_name or "Not available",
                "country": country_name,
                "lat": item.get("lat"),
                "lon": item.get("lon"),
                "result_type": result_type,
            })
        return jsonify({"results": results})

    except requests.RequestException as error:
        print("Nominatim destination search error:", error)
        return jsonify({
            "results": [],
            "error": "Unable to connect to OpenStreetMap destination search. Please try again later.",
        }), 502


# PLACE DETAILS

@app.route("/place/<path:place_id>")
def place_details(place_id):
    destination_name = request.args.get("destination", "")
    selected_image = request.args.get("image", "")
    image_source = request.args.get("image_source", "")

    try:
        # Place IDs are stored as "node:123", "way:123", or "relation:123".
        try:
            osm_type, osm_id = place_id.split(":", 1)
            osm_prefix = {"node": "N", "way": "W", "relation": "R"}[osm_type]
            if not osm_id.isdigit():
                raise ValueError("Invalid OpenStreetMap place ID")
        except (ValueError, KeyError):
            return render_template(
                "place_details.html",
                error="Invalid place identifier.",
                packages=[],
            )

        response = nominatim_get("lookup", {
            "osm_ids": f"{osm_prefix}{osm_id}",
            "format": "jsonv2",
            "addressdetails": 1,
            "namedetails": 1,
        })
        records = response.json()
        if not records:
            return render_template(
                "place_details.html",
                error="Place details not found in OpenStreetMap.",
                packages=[],
            )

        item = records[0]
        tags_name = clean_text((item.get("namedetails") or {}).get("name"))
        name = tags_name or clean_text(item.get("name")) or "Unknown Place"
        address = clean_text(item.get("display_name")) or destination_name or "Not available"
        city, state, country = _address_parts(item)
        category = clean_text(item.get("type") or item.get("class")) or "Tourist Place"

        image = selected_image
        if not image:
            image_data = get_place_image(name, destination_name, "scenic landscape")
            image = image_data["image"]
            image_source = image_source or image_data["source"]

        place_data = {
            "place_id": place_id,
            "name": name,
            "address": address,
            "city": city or "Not available",
            "state": state or "Not available",
            "country": country or "Not available",
            "latitude": item.get("lat"),
            "longitude": item.get("lon"),
            "category": category,
            "image": image,
            "image_source": image_source,
            "destination": destination_name or city,
        }

        conn = get_db()
        try:
            packages = conn.execute("""
                SELECT id, package_name, destination
                FROM packages
                ORDER BY created_at DESC, id DESC
            """).fetchall()
        finally:
            conn.close()

        return render_template(
            "place_details.html",
            place=place_data,
            packages=packages,
        )

    except (requests.RequestException, ValueError) as error:
        print("OpenStreetMap place details error:", error)
        return render_template(
            "place_details.html",
            error="Unable to load place details. Please try again later.",
            packages=[],
        )


# CREATE A NEW PACKAGE

@app.route("/create-package", methods=["POST"])
def create_package():
    destination = request.form.get(
        "destination", ""
    ).strip()

    package_name = request.form.get(
        "package_name", ""
    ).strip()

    travel_date = request.form.get("travel_date", "").strip()
    travel_type = request.form.get("travel_type", "").strip()

    try:
        days = max(1, int(request.form.get("days", 1)))
    except (TypeError, ValueError):
        days = 1

    try:
        budget = max(
            0, float(request.form.get("budget", 0) or 0)
        )
    except (TypeError, ValueError):
        budget = 0

    if not destination:
        return redirect(url_for(
            "my_packages",
            message="Enter a destination first."
        ))

    if not package_name:
        package_name = destination + " Trip"

    conn = get_db()

    cursor = conn.execute("""
        INSERT INTO packages (
            package_name, destination, travel_date,
            days, travel_type, budget
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        package_name, destination, travel_date,
        days, travel_type, budget
    ))

    package_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return redirect(url_for(
        "my_packages",
        message="Package created successfully.",
        selected=package_id
    ))


# NEXT PART: ADD PLACES, MY PACKAGES & PLAN TRIP

# ==================================================
# ADD PLACE TO PACKAGE
# ==================================================

@app.route("/add-to-package", methods=["POST"])
def add_to_package():
    place_id = request.form.get("place_id", "").strip()
    place_name = request.form.get("place_name", "").strip()
    address = request.form.get("address", "").strip()
    image = request.form.get("image", "").strip()
    category = request.form.get("category", "").strip()

    latitude = request.form.get("latitude", "").strip()
    longitude = request.form.get("longitude", "").strip()

    package_id_input = request.form.get("package_id", "").strip()
    destination = (
        request.form.get("new_destination", "").strip()
        or request.form.get("destination", "").strip()
        or address
        or place_name
    )
    package_name = (
        request.form.get("new_package_name", "").strip()
        or f"{destination} Trip"
    )

    try:
        days = max(1, int(request.form.get("days", 1)))
    except (ValueError, TypeError):
        days = 1

    try:
        budget = max(0, float(request.form.get("budget", 0) or 0))
    except (ValueError, TypeError):
        budget = 0

    travel_date = request.form.get("travel_date", "").strip()
    travel_type = request.form.get("travel_type", "Solo").strip()

    if not place_name:
        return redirect(url_for("my_packages", message="Place name is missing."))

    try:
        latitude = float(latitude) if latitude else None
    except ValueError:
        latitude = None

    try:
        longitude = float(longitude) if longitude else None
    except ValueError:
        longitude = None

    conn = get_db()

    try:
        package_id = None

        if package_id_input.isdigit():
            existing = conn.execute(
                "SELECT id FROM packages WHERE id = ?",
                (int(package_id_input),)
            ).fetchone()

            if existing:
                package_id = existing["id"]

        if package_id is None:
            cursor = conn.execute(
                """
                INSERT INTO packages
                (destination, package_name, travel_date, days,
                 travel_type, budget)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    destination,
                    package_name,
                    travel_date,
                    days,
                    travel_type,
                    budget
                )
            )
            package_id = cursor.lastrowid

        conn.execute(
            """
            INSERT OR IGNORE INTO package_places
            (package_id, place_id, place_name, address, image,
             latitude, longitude, category)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                package_id,
                place_id or place_name,
                place_name,
                address,
                image,
                latitude,
                longitude,
                category
            )
        )

        conn.commit()

    except sqlite3.Error as error:
        conn.rollback()
        print("Database error:", error)
        return redirect(
            url_for("my_packages", message="Could not save this place.")
        )

    finally:
        conn.close()

    return redirect(url_for("package_details", package_id=package_id))


# ==================================================
# MY PACKAGES
# ==================================================

@app.route("/my-packages")
def my_packages():
    message = request.args.get("message", "")
    selected_package = request.args.get("selected_package", "")

    conn = get_db()

    try:
        packages = conn.execute(
            """
            SELECT p.*,
                   COUNT(pp.id) AS place_count
            FROM packages p
            LEFT JOIN package_places pp
                ON p.id = pp.package_id
            GROUP BY p.id
            ORDER BY p.id DESC
            """
        ).fetchall()

    finally:
        conn.close()

    return render_template(
        "my_packages.html",
        packages=packages,
        message=message,
        selected_package=selected_package
    )


# ==================================================
# PACKAGE DETAILS
# ==================================================

@app.route("/package/<int:package_id>")
def package_details(package_id):
    conn = get_db()

    try:
        package = conn.execute(
            "SELECT * FROM packages WHERE id = ?",
            (package_id,)
        ).fetchone()

        if package is None:
            return redirect(
                url_for("my_packages", message="Package not found.")
            )

        places = conn.execute(
            """
            SELECT *
            FROM package_places
            WHERE package_id = ?
            ORDER BY id DESC
            """,
            (package_id,)
        ).fetchall()

    finally:
        conn.close()

    return render_template(
        "packages_details.html",
        package=package,
        places=places
    )


# ==================================================
# PACKAGE BOOKING
# ==================================================

@app.route("/book/<int:package_id>", methods=["GET", "POST"])
def book_package(package_id):
    conn = get_db()

    try:
        package = conn.execute(
            "SELECT * FROM packages WHERE id = ?",
            (package_id,)
        ).fetchone()

        if package is None:
            return redirect(
                url_for("my_packages", message="Package not found.")
            )

        if request.method == "POST":
            traveller_name = request.form.get("traveller_name", "").strip()
            email = request.form.get("email", "").strip()
            phone = request.form.get("phone", "").strip()

            try:
                travellers = int(request.form.get("travellers", "1"))
            except (ValueError, TypeError):
                travellers = 0

            try:
                price_per_person = float(package["budget"] or 0)
            except (ValueError, TypeError):
                price_per_person = 0.0

            if (
                not traveller_name
                or not email
                or not phone
                or travellers < 1
            ):
                return render_template(
                    "booking.html",
                    package=package,
                    error="Please fill all fields and enter at least 1 traveller."
                )

            total_amount = price_per_person * travellers

            cursor = conn.execute(
                """
                INSERT INTO bookings (
                    package_id, traveller_name, email, phone, travellers,
                    price_per_person, total_amount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    package_id,
                    traveller_name,
                    email,
                    phone,
                    travellers,
                    price_per_person,
                    total_amount
                )
            )
            booking_id = cursor.lastrowid
            conn.commit()

            return redirect(
                url_for("booking_confirmation", booking_id=booking_id)
            )

    finally:
        conn.close()

    return render_template("booking.html", package=package, error=None)


@app.route("/booking-confirmation/<int:booking_id>")
def booking_confirmation(booking_id):
    conn = get_db()

    try:
        booking = conn.execute(
            """
            SELECT bookings.*, packages.package_name, packages.destination
            FROM bookings
            JOIN packages ON bookings.package_id = packages.id
            WHERE bookings.id = ?
            """,
            (booking_id,)
        ).fetchone()
    finally:
        conn.close()

    if booking is None:
        return "Booking not found.", 404

    return render_template(
        "booking_confirmation.html",
        booking=booking
    )


# ==================================================
# REMOVE PLACE FROM PACKAGE
# ==================================================

@app.route(
    "/remove-from-package/<int:place_row_id>",
    methods=["POST"]
)
def remove_from_package(place_row_id):
    conn = get_db()

    try:
        place = conn.execute(
            """
            SELECT package_id
            FROM package_places
            WHERE id = ?
            """,
            (place_row_id,)
        ).fetchone()

        if place is None:
            return redirect(
                url_for("my_packages", message="Place not found.")
            )

        package_id = place["package_id"]

        conn.execute(
            "DELETE FROM package_places WHERE id = ?",
            (place_row_id,)
        )

        conn.commit()

    finally:
        conn.close()

    return redirect(
        url_for("package_details", package_id=package_id)
    )


# ==================================================
# DELETE COMPLETE PACKAGE
# ==================================================

@app.route(
    "/delete-package/<int:package_id>",
    methods=["POST"]
)
def delete_package(package_id):
    conn = get_db()

    try:
        conn.execute(
            "DELETE FROM package_places WHERE package_id = ?",
            (package_id,)
        )

        conn.execute(
            "DELETE FROM packages WHERE id = ?",
            (package_id,)
        )

        conn.commit()

    finally:
        conn.close()

    return redirect(
        url_for("my_packages", message="Package deleted.")
    )


# ==================================================
# PLAN TRIP
# ==================================================

@app.route("/plan-trip", methods=["GET", "POST"])
def plan_trip():
    if request.method == "GET":
        return render_template("plan_trip.html")

    destination = request.form.get("destination", "").strip()
    travel_date = request.form.get("travel_date", "").strip()
    travel_type = request.form.get("travel_type", "Solo").strip()

    try:
        days = max(1, int(request.form.get("days", 1)))
    except (ValueError, TypeError):
        days = 1

    try:
        budget = max(0, float(request.form.get("budget", 0) or 0))
    except (ValueError, TypeError):
        budget = 0

    interests = request.form.getlist("interests")
    recommendations = []
    interest_results = {}

    if not destination:
        return render_template(
            "plan_trip.html",
            error="Please enter a destination.",
            destination=destination,
            destination_name=destination,
            recommendations=recommendations,
            interest_results=interest_results,
            selected_interests=interests,
            travel_date=travel_date, days=days,
            travel_type=travel_type, budget=budget
        )

    destination_data = None
    try:
        geo_results = geocode_destination(destination)
        if not geo_results:
            return render_template(
                "plan_trip.html",
                error=f"Destination '{destination}' was not found. Try a city name such as Goa or Chennai.",
                destination=destination,
                destination_name=destination,
                recommendations=recommendations,
                interest_results=interest_results,
                selected_interests=interests,
                travel_date=travel_date, days=days,
                travel_type=travel_type, budget=budget
            )

        best_result = select_best_result(geo_results, destination)
        if not best_result:
            return render_template(
                "plan_trip.html",
                error="Could not identify this destination. Please try another name.",
                destination=destination,
                destination_name=destination,
                recommendations=recommendations,
                interest_results=interest_results,
                selected_interests=interests,
                travel_date=travel_date, days=days,
                travel_type=travel_type, budget=budget
            )

        destination_data = make_destination_data(best_result, destination)

        latitude = destination_data.get("latitude")
        longitude = destination_data.get("longitude")
        if latitude is None or longitude is None:
            raise ValueError("The destination search did not return coordinates. Try a city or town name.")

        for interest in interests:
            config = INTEREST_CONFIG.get(interest)
            if not config:
                continue

            try:
                places = search_places(
                    latitude,
                    longitude,
                    config["categories"],
                    destination,
                    config["keyword"]
                )

                for place in places:
                    place["interest"] = interest
                    place["interest_title"] = config["title"]

                # Keep the results available by interest key.
                interest_results[interest] = places

                # plan_trip.html expects each recommendation to contain
                # a section title and a list of places.
                recommendations.append({
                    "title": config["title"],
                    "places": places
                })

            except (requests.RequestException, ValueError) as error:
                print(f"Search error for {interest}: {error}")
                interest_results[interest] = []
                recommendations.append({
                    "title": config["title"],
                    "places": []
                })

        if interests and not any(section.get("places") for section in recommendations):
            print("No places returned. Check OpenStreetMap service availability and selected interests.")

        return render_template(
            "plan_trip.html",
            destination=destination_data,
            destination_data=destination_data,
            destination_info=destination_data,
            destination_name=(destination_data.get("name", destination) if destination_data else destination),
            recommendations=recommendations,
            interest_results=interest_results,
            selected_interests=interests,
            travel_date=travel_date,
            days=days,
            travel_type=travel_type,
            budget=budget,
            error=("No places were returned for the selected interests. Try another interest or destination." if interests and not any(section.get("places") for section in recommendations) else None)
        )

    except requests.RequestException as error:
        print("OpenStreetMap connection error:", error)
        return render_template(
            "plan_trip.html",
            error="Could not connect to OpenStreetMap services. Check your internet connection and try again.",
            destination=destination,
            destination_data=destination_data,
            destination_info=destination_data,
            destination_name=(destination_data.get("name", destination) if destination_data else destination),
            recommendations=recommendations,
            interest_results=interest_results,
            selected_interests=interests,
            travel_date=travel_date, days=days,
            travel_type=travel_type, budget=budget
        )
    except (ValueError, KeyError, TypeError) as error:
        print("Trip planning error:", error)
        return render_template(
            "plan_trip.html",
            error=str(error),
            destination=destination,
            destination_data=destination_data,
            destination_info=destination_data,
            destination_name=(destination_data.get("name", destination) if destination_data else destination),
            recommendations=recommendations,
            interest_results=interest_results,
            selected_interests=interests,
            travel_date=travel_date, days=days,
            travel_type=travel_type, budget=budget
        )


# ==================================================
# RUN APPLICATION
# ==================================================

if __name__ == "__main__":
    app.run(debug=True)
